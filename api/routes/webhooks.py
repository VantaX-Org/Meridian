"""Outbound webhooks and the tenant's automation settings.

GET    /api/v1/webhooks                         the tenant's webhooks (the secret is never returned)
POST   /api/v1/webhooks                         add one; the secret is returned once (generated when not given)
PATCH  /api/v1/webhooks/{id}                    url, events, active, description, a new secret
DELETE /api/v1/webhooks/{id}
POST   /api/v1/webhooks/{id}/test               send a signed webhook.test event now and report the answer
GET    /api/v1/webhooks/{id}/deliveries         the delivery log: event, status, attempts, response code
GET    /api/v1/webhooks/events                  the events a webhook can subscribe to
GET    /api/v1/settings/automation              drift alerts, rule mining and score.dropped thresholds
PUT    /api/v1/settings/automation
GET    /api/v1/settings/chat-alerts             Slack/Teams configured or not (env only) and the events sent to chat
PUT    /api/v1/settings/chat-alerts
POST   /api/v1/settings/chat-alerts/test        one test message to each configured channel
GET    /api/v1/settings/openlineage             the OpenLineage endpoint and whether an API key is stored
PUT    /api/v1/settings/openlineage             set or clear it (api/services/openlineage.py)
POST   /api/v1/settings/openlineage/test        send one test event now

Everything here needs ``manage_settings`` and is audited (audit_log). See api/services/webhooks.py for the signature.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.services import automation_settings, chat_alerts, webhooks
from api.services.rbac import current_user_id, require_permission, write_audit

router = APIRouter(prefix="/api/v1", tags=["webhooks"])
Event = Literal["*", "run.finished", "run.failed", "batch.waiting", "batch.approved", "batch.exported", "batch.sent",
                "batch.verified", "score.dropped",
                "breach.new", "config.drift", "certificate.signed", "digest.sent",
                "change_request.submitted", "change_request.approved", "change_request.rejected",
                "change_request.created", "change_request.failed", "change_request.cancelled",
                "workflow.*", "workflow.started", "workflow.step_waiting", "workflow.step_decided",
                "workflow.escalated", "workflow.completed"]
_COLS = "id::text, url, events, active, description, created_by::text, created_at, updated_at"


def _https(url: str) -> str:
    url = url.strip()
    if not url.startswith("https://") or len(url) < 12:
        raise ValueError("url must be an https:// URL")
    return url


class WebhookCreate(BaseModel):
    url: str = Field(max_length=2048)
    events: list[Event] = Field(min_length=1, max_length=20)
    secret: str | None = Field(None, min_length=16, max_length=256)
    description: str | None = Field(None, max_length=500)
    active: bool = True

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _https(v)


class WebhookUpdate(BaseModel):
    url: str | None = Field(None, max_length=2048)
    events: list[Event] | None = Field(None, min_length=1, max_length=20)
    secret: str | None = Field(None, min_length=16, max_length=256)
    description: str | None = Field(None, max_length=500)
    active: bool | None = None

    @field_validator("url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        return None if v is None else _https(v)


class ScoreDrop(BaseModel):
    below: float | None = Field(None, ge=0, le=100)
    points: float | None = Field(None, ge=0, le=100)


class DriftAlerts(BaseModel):
    enabled: bool = True


class RuleMining(BaseModel):
    min_records: int = Field(25, ge=2, le=100000)


class ProcessEvidenceSettings(BaseModel):
    schedule: Literal["off", "weekly"] = "off"
    fix_after_create_days: int = Field(14, ge=1, le=365)
    dormant_months: int = Field(24, ge=1, le=240)
    usage_min_months: int = Field(12, ge=1, le=240)


class BlastSettings(BaseModel):
    payment_window_days: int = Field(14, ge=0, le=365)
    min_users: int = Field(3, ge=1, le=1000)


class AutomationSettings(BaseModel):
    drift_alerts: DriftAlerts | None = None
    rule_mining: RuleMining | None = None
    score_drop: ScoreDrop | None = None
    process_evidence: ProcessEvidenceSettings | None = None
    blast: BlastSettings | None = None


def _redact(url: str) -> str:
    """The host only: webhook URLs often embed a token in the path."""
    parts = url.split("/")
    return parts[2] if len(parts) > 2 else "?"


def _out(r) -> dict:
    d = dict(r._mapping)
    return {**d, "url": _redact(d["url"]), "events": list(d["events"] or [])}


async def _one(db: AsyncSession, tenant: Tenant, wid: uuid.UUID):
    row = (await db.execute(text(f"SELECT {_COLS} FROM webhooks WHERE id = :w AND tenant_id = :t"),
                            {"w": str(wid), "t": str(tenant.id)})).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Webhook not found")
    return row


@router.get("/webhooks/events", dependencies=[Depends(require_permission("manage_settings"))])
async def list_events() -> dict:
    return {"events": list(webhooks.EVENTS)}


@router.get("/webhooks", dependencies=[Depends(require_permission("manage_settings"))])
async def list_webhooks(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    rows = (await db.execute(text(f"SELECT {_COLS} FROM webhooks WHERE tenant_id = :t ORDER BY created_at"),
                             {"t": str(tenant.id)})).fetchall()
    return {"webhooks": [_out(r) for r in rows]}


@router.post("/webhooks", status_code=201, dependencies=[Depends(require_permission("manage_settings"))])
async def create_webhook(body: WebhookCreate, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    secret = body.secret or webhooks.new_secret()
    row = (await db.execute(text(f"""
        INSERT INTO webhooks (tenant_id, url, secret, events, active, description, created_by)
        VALUES (:t, :u, :s, :e, :a, :d, CAST(:by AS uuid)) RETURNING {_COLS}"""),
        {"t": str(tenant.id), "u": body.url, "s": webhooks.seal(str(tenant.id), secret), "e": sorted(set(body.events)),
         "a": body.active, "d": body.description, "by": current_user_id(request)})).fetchone()
    out = _out(row)
    await write_audit(db, tenant.id, request, "webhook_created", "webhook", out["id"], None,
                      {"host": out["url"], "events": out["events"], "active": out["active"]})
    await db.commit()
    return {**out, "secret": secret}  # shown once


@router.patch("/webhooks/{webhook_id}", dependencies=[Depends(require_permission("manage_settings"))])
async def update_webhook(webhook_id: uuid.UUID, body: WebhookUpdate, request: Request,
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    before = _out(await _one(db, tenant, webhook_id))
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if not changes:
        raise HTTPException(status_code=400, detail="No changes")
    params = {"w": str(webhook_id), "t": str(tenant.id)}
    sets = []
    for k, v in changes.items():  # keys come from the model, never from the caller's free text
        if k == "secret":
            v = webhooks.seal(str(tenant.id), v)
        elif k == "events":
            v = sorted(set(v))
        sets.append(f"{k} = :{k}")
        params[k] = v
    row = (await db.execute(text(f"UPDATE webhooks SET {', '.join(sets)}, updated_at = now() "
                                 f"WHERE id = :w AND tenant_id = :t RETURNING {_COLS}"), params)).fetchone()
    out = _out(row)
    await write_audit(db, tenant.id, request, "webhook_updated", "webhook", out["id"],
                      {k: before[k] for k in ("url", "events", "active")},
                      {**{k: out[k] for k in ("url", "events", "active")}, "secret_changed": "secret" in changes})
    await db.commit()
    return out


@router.delete("/webhooks/{webhook_id}", status_code=204, dependencies=[Depends(require_permission("manage_settings"))])
async def delete_webhook(webhook_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> None:
    await _rls(db, tenant)
    before = _out(await _one(db, tenant, webhook_id))
    await db.execute(text("DELETE FROM webhooks WHERE id = :w AND tenant_id = :t"),
                     {"w": str(webhook_id), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "webhook_deleted", "webhook", str(webhook_id),
                      {"host": before["url"], "events": before["events"]}, None)
    await db.commit()


def _deliver_now(tenant_id: str, delivery_id: str) -> dict | None:
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        out = webhooks.deliver_one(s, tenant_id, delivery_id)
        s.commit()
        return out


@router.post("/webhooks/{webhook_id}/test", dependencies=[Depends(require_permission("manage_settings"))])
async def test_webhook(webhook_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)) -> dict:
    """Queue a signed webhook.test event for this webhook and send it now (one attempt; retried like any other)."""
    await _rls(db, tenant)
    await _one(db, tenant, webhook_id)
    t = str(tenant.id)
    ids = await db.run_sync(lambda s: webhooks.emit(s, t, webhooks.TEST_EVENT, {
        "message": "Test event from Meridian", "webhook_id": str(webhook_id)}, webhook_id=str(webhook_id)))
    await db.commit()
    if not ids:  # sandbox mode: held back and recorded (api/services/sandbox.py)
        return {"delivery_id": None, "status": "skipped", "reason": "sandbox"}
    out = await asyncio.to_thread(_deliver_now, t, ids[0])
    return {"delivery_id": ids[0], **(out or {"status": "pending"})}


@router.get("/webhooks/{webhook_id}/deliveries", dependencies=[Depends(require_permission("manage_settings"))])
async def list_deliveries(webhook_id: uuid.UUID, status: Literal["pending", "retrying", "delivered", "failed"] | None = None,
                          limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    await _one(db, tenant, webhook_id)
    rows = (await db.execute(text("""
        SELECT id::text, event, event_id::text, status, attempts, response_code, error, created_at, last_attempt_at,
               next_attempt_at, delivered_at
          FROM webhook_deliveries WHERE tenant_id = :t AND webhook_id = :w AND (CAST(:s AS text) IS NULL OR status = :s)
         ORDER BY created_at DESC LIMIT :n"""), {"t": str(tenant.id), "w": str(webhook_id), "s": status, "n": limit})).mappings().all()
    total = (await db.execute(text(
        "SELECT count(*) FROM webhook_deliveries WHERE tenant_id = :t AND webhook_id = :w "
        "AND (CAST(:s AS text) IS NULL OR status = :s)"), {"t": str(tenant.id), "w": str(webhook_id), "s": status})).scalar_one()
    return {"deliveries": [dict(r) for r in rows], "total": int(total)}


@router.get("/settings/automation", dependencies=[Depends(require_permission("view"))])
async def get_automation(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return await automation_settings.load(db, str(tenant.id))


@router.put("/settings/automation", dependencies=[Depends(require_permission("manage_settings"))])
async def put_automation(body: AutomationSettings, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services.tenant_settings import put_setting

    await _rls(db, tenant)
    before = await automation_settings.load(db, str(tenant.id))
    after = {**before, **{k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}}
    after = automation_settings.merged(after)
    await put_setting(db, tenant.id, automation_settings.KEY, after, current_user_id(request))
    await write_audit(db, tenant.id, request, "automation_settings", "tenant_settings", automation_settings.KEY,
                      before, after)
    await db.commit()
    return after


ChatEvent = Literal["dqs_drop", "threshold_breach", "run_failed", "sla_breach", "firewall_rejections"]


class ChatAlertsIn(BaseModel):
    events: list[ChatEvent]


async def _chat_view(db, tid: str) -> dict:
    return {"channels": chat_alerts.configured(), **(await chat_alerts.load(db, tid)), "available": list(chat_alerts.EVENTS)}


@router.get("/settings/chat-alerts", dependencies=[Depends(require_permission("view"))])
async def get_chat_alerts(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Whether each chat channel is configured (the URL itself is an environment secret and never leaves the server)
    and which events go to chat."""
    await _rls(db, tenant)
    return await _chat_view(db, str(tenant.id))


@router.put("/settings/chat-alerts", dependencies=[Depends(require_permission("manage_settings"))])
async def put_chat_alerts(body: ChatAlertsIn, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services.tenant_settings import put_setting

    await _rls(db, tenant)
    before = await chat_alerts.load(db, str(tenant.id))
    after = chat_alerts.merged({"events": list(body.events)})
    await put_setting(db, tenant.id, chat_alerts.KEY, after, current_user_id(request))
    await write_audit(db, tenant.id, request, "chat_alerts_settings", "tenant_settings", chat_alerts.KEY, before, after)
    await db.commit()
    return await _chat_view(db, str(tenant.id))


@router.post("/settings/chat-alerts/test", dependencies=[Depends(require_permission("manage_settings"))])
async def test_chat_alerts(request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> dict:
    """Send one test message to each configured channel now and say, per channel, whether it was taken."""
    from workers.tasks.chat_alerts import send

    await _rls(db, tenant)
    out: dict[str, dict] = {}
    for kind, on in chat_alerts.configured().items():
        if not on:
            out[kind] = {"configured": False, "delivered": False, "error": None}
            continue
        try:
            ok = await asyncio.to_thread(send, kind, "test", {"tenant_checks": 1}, chat_alerts.PATHS["test"])
            out[kind] = {"configured": True, "delivered": ok, "error": None}
        except Exception as e:  # noqa: BLE001 - the error names the status, never the URL
            out[kind] = {"configured": True, "delivered": False, "error": str(e)[:200] if "HTTP" in str(e) else type(e).__name__}
    await write_audit(db, tenant.id, request, "chat_alerts_test", "tenant_settings", chat_alerts.KEY, None,
                      {k: v["delivered"] for k, v in out.items()})
    await db.commit()
    return {"channels": out}


class OpenLineageIn(BaseModel):
    url: str = Field("", max_length=2048)  # empty turns lineage off
    api_key: str | None = Field(None, max_length=1024)  # None keeps the stored key, "" removes it

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not v.startswith(("https://", "http://")):
            raise ValueError("url must be an http:// or https:// URL")
        return v


async def _lineage_view(db, tid: str) -> dict:
    from api.services.openlineage import SETTING_KEY
    from api.services.tenant_settings import get_setting

    cfg = await get_setting(db, tid, SETTING_KEY) or {}
    return {"url": cfg.get("url") or "", "api_key_set": bool(cfg.get("api_key"))}


@router.get("/settings/openlineage", dependencies=[Depends(require_permission("manage_settings"))])
async def get_openlineage(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The lineage endpoint and whether an API key is stored (the key itself is never returned)."""
    await _rls(db, tenant)
    return await _lineage_view(db, str(tenant.id))


@router.put("/settings/openlineage", dependencies=[Depends(require_permission("manage_settings"))])
async def put_openlineage(body: OpenLineageIn, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services.openlineage import SETTING_KEY
    from api.services.tenant_settings import get_setting, put_setting

    await _rls(db, tenant)
    t = str(tenant.id)
    stored = await get_setting(db, t, SETTING_KEY) or {}
    key = stored.get("api_key") if body.api_key is None else (webhooks.seal(t, body.api_key) if body.api_key else None)
    before = await _lineage_view(db, t)
    await put_setting(db, tenant.id, SETTING_KEY, {"url": body.url, "api_key": key}, current_user_id(request))
    await write_audit(db, tenant.id, request, "openlineage_settings", "tenant_settings", SETTING_KEY, before,
                      {"url": body.url, "api_key_set": bool(key)})
    await db.commit()
    return await _lineage_view(db, t)


@router.post("/settings/openlineage/test", dependencies=[Depends(require_permission("manage_settings"))])
async def test_openlineage(request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> dict:
    """Send one COMPLETE event for job ``meridian.test`` to the endpoint now and report the answer."""
    from api.services import openlineage
    from api.services.sandbox import held_back

    await _rls(db, tenant)
    t = str(tenant.id)
    cfg = await db.run_sync(lambda s: openlineage.load_sync(s, t))
    if cfg is None:
        raise HTTPException(status_code=400, detail="Set the lineage endpoint first")
    if await held_back(db, tenant.id, "openlineage", "test"):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    out = (await asyncio.to_thread(openlineage.send, cfg["url"], cfg["api_key"], [openlineage.sample_event(t)]))[0]
    await write_audit(db, tenant.id, request, "openlineage_test", "tenant_settings", openlineage.SETTING_KEY, None, out)
    await db.commit()
    return out
