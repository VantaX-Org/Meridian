"""Data retention and purge.

* ``GET/PUT /api/v1/settings/retention``: the tenant's policy (tenants.retention).
* ``GET /api/v1/settings/retention/preview``: what the policy would purge now, as a dry run.
* ``POST /api/v1/settings/retention/preview``: the same dry run for a draft policy in the
  body (nothing is saved), so a confirm can name what the policy being saved would purge.
* ``GET /api/v1/settings/purge-log``: the purge history, newest first.
* ``DELETE /api/v1/versions/{id}``: purge one archived version for good; the body must
  repeat the version's label (its id when it has none).
* ``POST /api/v1/admin/purge-tenant``: two-step, four eyes. The first call issues a token that
  becomes usable 24 hours later; the second call with that token, made by a different
  administrator than the one who requested it (403 otherwise), purges every
  version, report and audit row, sweeps the tenant's storage prefixes and returns a
  one-page certificate PDF. The audit middleware writes its row for that POST after
  the handler returns; that row and the purge_log row are the record of deletion and
  are kept on purpose.

* ``GET/POST /api/v1/settings/legal-holds`` and ``POST .../{id}/release``: legal holds
  (api/services/legal_hold.py). While one is active the version purge, the nightly task and the tenant purge
  refuse (409, ``blocked_reason`` "legal hold: <reason>"). Placing and releasing are audited; release needs a reason.

All writes need ``manage_settings`` (admin only). The database work runs on the sync
engine in a worker thread (api/services/purge.py), the same way report PDFs do.
"""

from __future__ import annotations

import asyncio
from api.services.log_safe import mask_email
import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.cache import get_redis
from api.services.legal_hold import LOCK_SQL, LegalHoldError, any_active_hold, lock_tenant
from api.services.purge import Actor, VersionNotFound, _trusted_key, purge_version, write_purge_log
from api.services.rate_limiter import rate_limit
from api.services.rbac import current_user_id, current_user_label, require_permission, write_audit
from api.services.retention import (
    OLDEST_NIGHTLY_DRY_RUN_SQL, POLICY_UPDATED_KEY, RetentionPolicy, enforcement, load_policy,
    select_expired_versions,
)

router = APIRouter(prefix="/api/v1", tags=["retention"])
logger = logging.getLogger("meridian.retention")

PURGE_TOKEN_DELAY = timedelta(hours=24)
PURGE_TOKEN_TTL_S = int(timedelta(hours=72).total_seconds())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _actor(request: Request) -> Actor:
    return Actor(user_id=current_user_id(request), email=current_user_label(),
                 method=request.method, path=request.url.path)


def _sync_session(tenant_id: str):
    from workers.db import get_sync_engine, tenant_session
    return tenant_session(get_sync_engine(), tenant_id)


# ── sync helpers, run in a thread ────────────────────────────────────────────

def _preview(tenant_id: str, policy: Optional[RetentionPolicy] = None) -> list[dict[str, Any]]:
    """Dry-run purge of every version a policy selects now: the saved one, or ``policy``
    when given (a draft that is not saved)."""
    out: list[dict[str, Any]] = []
    with _sync_session(tenant_id) as session:
        if policy is None:
            policy = load_policy(session, tenant_id)
        for v in select_expired_versions(session, tenant_id, policy, _now()):
            r = purge_version(session, tenant_id, v.id, dry_run=True, actor=None, source="preview")
            out.append({"version_id": v.id, "label": v.label, "run_at": v.run_at, "system_id": v.system_id,
                        "blocked_reason": r["blocked_reason"], "rows_by_table": r["rows_by_table"],
                        "bytes_freed": r["bytes_freed"]})
    return out


def _version_label(tenant_id: str, version_id: str) -> Optional[tuple[Optional[str], bool]]:
    with _sync_session(tenant_id) as session:
        row = session.execute(text(
            "SELECT label, COALESCE(metadata->>'archived', '') = 'true' FROM analysis_versions "
            "WHERE id = :v AND tenant_id = :t"), {"v": version_id, "t": tenant_id}).fetchone()
    return (row[0], bool(row[1])) if row else None


def _delete_version(tenant_id: str, version_id: str, actor: Actor) -> dict[str, Any]:
    with _sync_session(tenant_id) as session:
        return purge_version(session, tenant_id, version_id, dry_run=False, actor=actor, source="manual")


def _tenant_storage_prefixes(tenant_id: str) -> list[tuple[str, str]]:
    """Every object-storage prefix keyed by this tenant (api/routes/upload.py, run_extraction,
    report_pdf, the findings archive)."""
    from api.config import settings

    return [(settings.minio_bucket_uploads, f"uploads/{tenant_id}/"),
            (settings.minio_bucket_uploads, f"staging/{tenant_id}/"),
            (settings.minio_bucket_uploads, f"migration-snapshots/{tenant_id}/"),
            # Phase 2 wave 4: shadow load predictions and logs, sealed evidence packs (uploads bucket)
            (settings.minio_bucket_uploads, f"migration-shadow/{tenant_id}/"),
            (settings.minio_bucket_uploads, f"evidence/{tenant_id}/"),
            # Phase 2 wave 1: delta sets sit under staging/<tenant>/_delta/ (swept above), rule bundles and replay
            # results have prefixes of their own
            (settings.minio_bucket_uploads, f"rulepacks/{tenant_id}/"),
            (settings.minio_bucket_reports, f"replays/{tenant_id}/"),
            # Phase 2 wave 5: attribute extraction proposals (attrs/<tenant>/<run>/) and exported rule packs
            (settings.minio_bucket_uploads, f"attrs/{tenant_id}/"),
            (settings.minio_bucket_reports, f"rule-packs/{tenant_id}/"),
            (settings.minio_bucket_reports, f"reports/{tenant_id}/"),
            (settings.minio_bucket_reports, f"archive/{tenant_id}/")]


def _refuse_on_hold(session: Any, tenant_id: str, actor: Actor) -> None:
    """Raise LegalHoldError (after a blocked purge_log row) when the tenant has any active hold: a tenant purge
    deletes every version, so a hold on one version stops it too."""
    lock_tenant(session, tenant_id)  # held to the commit: no hold can be placed while the caller deletes
    hold = any_active_hold(session, tenant_id)
    if hold:
        write_purge_log(session, tenant_id, "tenant", None, False, {}, 0, hold.blocked_reason, actor, source="tenant")
        session.commit()
        raise LegalHoldError(hold.blocked_reason)


def _tenant_hold(tenant_id: str) -> Optional[str]:
    with _sync_session(tenant_id) as session:
        hold = any_active_hold(session, tenant_id)
    return hold.blocked_reason if hold else None


def _purge_tenant(tenant_id: str, actor: Actor) -> dict[str, Any]:
    """Every version (open work included), then the remaining reports and audit rows,
    then a sweep of the tenant's whole storage prefixes (uploads, staging, reports)."""
    from api.config import settings
    from api.services import storage

    with _sync_session(tenant_id) as session:
        _refuse_on_hold(session, tenant_id, actor)

    totals: dict[str, int] = {}
    bytes_freed = 0
    errors: list[str] = []
    skipped: list[str] = []

    def add(rows: dict[str, Any]) -> None:
        for k, n in rows.items():
            if isinstance(n, int):
                totals[k] = totals.get(k, 0) + n

    with _sync_session(tenant_id) as session:
        ids = [str(r[0]) for r in session.execute(text(
            "SELECT id FROM analysis_versions WHERE tenant_id = :t ORDER BY run_at"), {"t": tenant_id}).fetchall()]
    for vid in ids:
        with _sync_session(tenant_id) as session:
            r = purge_version(session, tenant_id, vid, dry_run=False, actor=actor, force=True, source="tenant")
        if r["blocked_reason"]:  # a hold placed after the check above; stop before the sweep below
            raise LegalHoldError(r["blocked_reason"])
        add(r["rows_by_table"])
        bytes_freed += r["bytes_freed"]
        errors.extend(r["storage_errors"])
    with _sync_session(tenant_id) as session:
        _refuse_on_hold(session, tenant_id, actor)  # re-check, and lock out new holds until the final commit
        for (path,) in session.execute(text(
                "SELECT pdf_path FROM reports WHERE tenant_id = :t AND pdf_path IS NOT NULL"), {"t": tenant_id}):
            if _trusted_key(path, f"reports/{tenant_id}/") is None:
                skipped.append(str(path))
                continue
            try:
                size = storage.object_size(settings.minio_bucket_reports, path)
                if size is not None:
                    storage.delete_file(settings.minio_bucket_reports, path)
                    bytes_freed += size
            except Exception as e:  # noqa: BLE001
                errors.append(f"delete {path}: {e}")
        n = session.execute(text("DELETE FROM reports WHERE tenant_id = :t"), {"t": tenant_id}).rowcount or 0
        if n:
            totals["reports"] = totals.get("reports", 0) + n
        # the sealed manifests outlive their versions (migration 196); a tenant purge is the one place they go
        session.execute(text("SET LOCAL app.snapshot_purge = 'on'"))
        for table in ("snapshot_events", "snapshot_objects", "snapshot_manifests"):  # children first
            n = session.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant_id}).rowcount or 0
            if n:
                totals[table] = totals.get(table, 0) + n
        session.execute(text("SET LOCAL app.snapshot_purge = 'off'"))
        # the decision ledger holds record keys and before/after values; append-only except for this purge
        session.execute(text("SET LOCAL app.ledger_purge = 'on'"))
        for table in ("decision_reviews", "carry_forward_runs", "source_guard_runs",
                      "decision_current", "decision_ledger", "ledger_chain_head"):
            n = session.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": tenant_id}).rowcount or 0
            if n:
                totals[table] = totals.get(table, 0) + n
        session.execute(text("SET LOCAL app.ledger_purge = 'off'"))
        from api.services.audit_chain import purge_prefix

        n = purge_prefix(session, tenant_id, None, actor)  # leaves one checkpoint row so the chain still verifies
        if n:
            totals["audit_log"] = n
        n = session.execute(text("DELETE FROM purge_log WHERE tenant_id = :t AND kind <> 'tenant'"),
                            {"t": tenant_id}).rowcount or 0
        if n:
            totals["purge_log"] = n
        # whatever the per-version purges did not know about: raw uploads of versions that
        # predate upload_path, staged datasets of failed runs, orphaned reports
        for bucket, prefix in _tenant_storage_prefixes(tenant_id):
            try:
                count, freed = storage.delete_prefix(bucket, prefix)
            except Exception as e:  # noqa: BLE001
                errors.append(f"delete prefix {prefix}: {e}")
                continue
            if count:
                totals[f"storage objects {prefix}"] = count
                bytes_freed += freed
        rows: dict[str, Any] = dict(totals)
        if errors:
            rows["storage_errors"] = errors
        if skipped:
            rows["skipped_untrusted_key"] = skipped
        log_id = write_purge_log(session, tenant_id, "tenant", None, False, rows, bytes_freed, None, actor,
                                 source="tenant")
        session.commit()
    return {"rows_by_table": totals, "bytes_freed": bytes_freed, "versions": len(ids),
            "storage_errors": errors, "purge_log_id": log_id, "purged_at": _now()}


def _certificate_pdf(tenant_name: str, tenant_id: str, outcome: dict[str, Any], actor: Actor) -> bytes:
    from api.services import pdf_reports

    when = outcome["purged_at"]
    ctx = {
        "title": "Certificate of deletion",
        "eyebrow": "Data retention",
        "scope_label": tenant_name,
        "generated_sast": pdf_reports.fmt_sast(when),
        "meta": [("Tenant", tenant_name), ("Purged at", pdf_reports.fmt_dt(when)),
                 ("Requested by", actor.email or "system")],
        "tenant": tenant_name,
        "tenant_id": tenant_id,
        "purged_at": pdf_reports.fmt_dt(when),
        "actor": actor.email or "system",
        "versions": outcome["versions"],
        "bytes_freed": outcome["bytes_freed"],
        "rows": sorted(outcome["rows_by_table"].items()),
        "storage_errors": outcome["storage_errors"],
        "purge_log_id": outcome["purge_log_id"],
    }
    return pdf_reports.render("purge_certificate.html", ctx)


# ── models ───────────────────────────────────────────────────────────────────

class EnforcementStatus(BaseModel):
    flag_enabled: bool
    dry_run_until: Optional[datetime]
    enforced: bool


class RetentionResponse(BaseModel):
    policy: RetentionPolicy
    enforcement: EnforcementStatus


class ConfirmBody(BaseModel):
    confirm: str


class TenantPurgeBody(BaseModel):
    token: Optional[str] = None


# ── settings ─────────────────────────────────────────────────────────────────

async def _status(db: AsyncSession, tenant_id: uuid.UUID) -> EnforcementStatus:
    oldest = (await db.execute(text(OLDEST_NIGHTLY_DRY_RUN_SQL), {"t": str(tenant_id)})).scalar()
    return EnforcementStatus(**enforcement(oldest, _now()))


@router.get("/settings/retention", response_model=RetentionResponse,
            dependencies=[Depends(require_permission("manage_settings"))])
async def get_retention(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    row = (await db.execute(text("SELECT retention FROM tenants WHERE id = :t"), {"t": str(tenant.id)})).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    raw = row[0] if isinstance(row[0], dict) else {}
    policy = RetentionPolicy(**{k: v for k, v in raw.items() if k in RetentionPolicy.model_fields})
    return RetentionResponse(policy=policy, enforcement=await _status(db, tenant.id))


@router.put("/settings/retention", response_model=RetentionResponse,
            dependencies=[Depends(require_permission("manage_settings"))])
async def put_retention(
    body: RetentionPolicy,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    before_row = (await db.execute(text("SELECT retention FROM tenants WHERE id = :t"),
                                   {"t": str(tenant.id)})).fetchone()
    if before_row is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    after = body.model_dump()
    # the dry-run window restarts from this moment (api/services/retention.py)
    stored = {**json.loads(body.model_dump_json()), POLICY_UPDATED_KEY: _now().isoformat()}
    await db.execute(text("UPDATE tenants SET retention = CAST(:r AS jsonb) WHERE id = :t"),
                     {"r": json.dumps(stored), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "update", "retention_policy", str(tenant.id),
                      before_row[0] if isinstance(before_row[0], dict) else {}, after)
    await db.commit()
    return RetentionResponse(policy=body, enforcement=await _status(db, tenant.id))


class PreviewItem(BaseModel):
    version_id: str
    label: Optional[str] = None
    run_at: Optional[datetime] = None
    system_id: str
    blocked_reason: Optional[str] = None
    rows_by_table: dict[str, Any]
    bytes_freed: int


class PreviewOut(BaseModel):
    items: list[PreviewItem]
    generated_at: datetime


class PurgeLogItem(BaseModel):
    id: str
    kind: str
    target_id: Optional[str] = None
    dry_run: bool
    rows_by_table: dict[str, Any]
    bytes_freed: int
    blocked_reason: Optional[str] = None
    actor_email: Optional[str] = None
    created_at: Optional[datetime] = None


class PurgeLogOut(BaseModel):
    items: list[PurgeLogItem]


class VersionPurgedOut(BaseModel):
    version_id: str
    rows_by_table: dict[str, Any]
    bytes_freed: int
    blocked_reason: Optional[str] = None
    storage_errors: list[str]
    purge_log_id: Optional[str] = None


class PurgeTokenOut(BaseModel):
    """Step one of the tenant purge. Step two returns the certificate PDF instead."""
    token: str
    executes_after: datetime


@router.get("/settings/retention/preview", response_model=PreviewOut, dependencies=[Depends(require_permission("manage_settings"))])
async def preview_retention(tenant: Tenant = Depends(get_tenant)):
    """Dry run of the policy as it stands: each version it would purge now, with the
    rows per table, the storage it would free, and why it would be refused."""
    items = await asyncio.to_thread(_preview, str(tenant.id))
    return {"items": items, "generated_at": _now()}


@router.post("/settings/retention/preview", response_model=PreviewOut, dependencies=[Depends(require_permission("manage_settings"))])
async def preview_draft_retention(body: RetentionPolicy, tenant: Tenant = Depends(get_tenant)):
    """Dry run of a draft policy (the body), before it is saved: what saving it would let
    the nightly task purge now. Nothing is stored; the saved policy is unchanged."""
    items = await asyncio.to_thread(_preview, str(tenant.id), body)
    return {"items": items, "generated_at": _now()}


@router.get("/settings/purge-log", response_model=PurgeLogOut, dependencies=[Depends(require_permission("manage_settings"))])
async def purge_log(
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    rows = (await db.execute(text(
        "SELECT id, kind, target_id, dry_run, rows_by_table, bytes_freed, blocked_reason, actor_email, created_at "
        "FROM purge_log WHERE tenant_id = :t ORDER BY created_at DESC LIMIT :n"),
        {"t": str(tenant.id), "n": limit})).fetchall()
    return {"items": [
        {"id": str(r[0]), "kind": r[1], "target_id": str(r[2]) if r[2] else None, "dry_run": bool(r[3]),
         "rows_by_table": r[4] or {}, "bytes_freed": int(r[5] or 0), "blocked_reason": r[6],
         "actor_email": r[7], "created_at": r[8]}
        for r in rows]}


# ── one version ──────────────────────────────────────────────────────────────

@router.delete("/versions/{version_id}", response_model=VersionPurgedOut, dependencies=[Depends(require_permission("manage_settings"))])
async def delete_version(
    version_id: uuid.UUID,
    body: ConfirmBody,
    request: Request,
    tenant: Tenant = Depends(get_tenant),
):
    """Purge one archived version for good. ``confirm`` must equal the version's label
    (or its id when it has no label). 409 with ``blocked_reason`` when open work remains."""
    tid, vid = str(tenant.id), str(version_id)
    found = await asyncio.to_thread(_version_label, tid, vid)
    if found is None:
        raise HTTPException(status_code=404, detail="Version not found")
    label, archived = found
    expected = label or vid
    if body.confirm.strip() != expected:
        raise HTTPException(status_code=400, detail="The confirmation does not match the version label.")
    if not archived:
        raise HTTPException(status_code=409, detail={"blocked_reason": "Archive the run before deleting it."})
    try:
        result = await asyncio.to_thread(_delete_version, tid, vid, _actor(request))
    except VersionNotFound:
        raise HTTPException(status_code=404, detail="Version not found")
    if result["blocked_reason"]:
        raise HTTPException(status_code=409, detail={"blocked_reason": result["blocked_reason"]})
    return {"version_id": vid, **result}


# ── whole tenant ─────────────────────────────────────────────────────────────

def _token_key(tenant_id: str, token: str) -> str:
    return f"meridian:purge-tenant:{tenant_id}:{token}"


@router.post("/admin/purge-tenant", response_model=PurgeTokenOut,
             dependencies=[Depends(require_permission("manage_settings")),
                           Depends(rate_limit("purge_tenant", limit=5, window_s=3600))])
async def purge_tenant(
    body: TenantPurgeBody,
    request: Request,
    tenant: Tenant = Depends(get_tenant),
):
    """Step one (no token): returns ``{token, executes_after}`` 24 hours out and records who asked.
    Step two (token, after that time, by a different administrator, else 403): purges everything and returns
    the certificate PDF."""
    r = get_redis()
    if r is None:
        raise HTTPException(status_code=503, detail="The purge needs Redis to hold the delay token.")
    tid = str(tenant.id)
    actor = _actor(request)

    blocked = await asyncio.to_thread(_tenant_hold, tid)
    if blocked:
        raise HTTPException(status_code=409, detail={"blocked_reason": blocked})

    if not body.token:
        token = secrets.token_urlsafe(24)
        executes_after = _now() + PURGE_TOKEN_DELAY
        # the requester is kept with the token: step two must come from someone else (four eyes)
        r.setex(_token_key(tid, token), PURGE_TOKEN_TTL_S,
                json.dumps({"executes_after": executes_after.isoformat(), "requested_by": actor.user_id}))
        logger.warning("tenant purge requested for %s by %s, executes after %s", tid, mask_email(actor.email), executes_after)
        return {"token": token, "executes_after": executes_after}

    stored = r.get(_token_key(tid, body.token))
    if not stored:
        raise HTTPException(status_code=404, detail="Unknown or expired purge token. Request a new one.")
    raw = stored if isinstance(stored, str) else stored.decode()
    try:
        held = json.loads(raw)
    except ValueError:  # a token issued before the four-eyes rule holds the time only: no requester to compare
        held = {"executes_after": raw, "requested_by": None}
    requester = held.get("requested_by")
    if not requester or not actor.user_id:
        raise HTTPException(status_code=403, detail=(
            "This purge token does not record who requested it, so a second administrator cannot be confirmed. "
            "Request a new token."))
    if str(requester) == str(actor.user_id):
        raise HTTPException(status_code=403, detail=(
            "A different administrator must run the purge. The person who requested the token cannot also run it."))
    executes_after = datetime.fromisoformat(held["executes_after"])
    now = _now()
    if now < executes_after:
        raise HTTPException(status_code=409, detail={
            "error": "too_early", "executes_after": executes_after.isoformat(),
            "message": "The purge token is not usable yet."})
    # Claim the token atomically (GETDEL): of two concurrent step-two calls only one gets it back.
    getdel = getattr(r, "getdel", None)
    if getdel is not None:
        claimed = getdel(_token_key(tid, body.token))
    else:  # a Redis client without GETDEL (< 6.2): get then delete
        claimed = r.get(_token_key(tid, body.token))
        r.delete(_token_key(tid, body.token))
    if not claimed:
        raise HTTPException(status_code=404, detail="Unknown or expired purge token. Request a new one.")
    try:
        outcome = await asyncio.to_thread(_purge_tenant, tid, actor)
    except LegalHoldError as e:
        raise HTTPException(status_code=409, detail={"blocked_reason": str(e)})
    logger.warning("tenant purge executed for %s by %s: %s", tid, mask_email(actor.email), outcome["rows_by_table"])
    pdf = await asyncio.to_thread(_certificate_pdf, tenant.name, tid, outcome, actor)
    return Response(content=pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="deletion-certificate-{tid[:8]}.pdf"',
        "X-Purge-Log-Id": outcome["purge_log_id"],
    })


# ── legal holds ──────────────────────────────────────────────────────────────

class LegalHoldItem(BaseModel):
    id: str
    scope: str
    version_id: Optional[str] = None
    reason: str
    placed_by: Optional[str] = None
    placed_at: datetime
    released_by: Optional[str] = None
    released_at: Optional[datetime] = None
    release_reason: Optional[str] = None


class LegalHoldList(BaseModel):
    items: list[LegalHoldItem]


class ReleaseHoldBody(BaseModel):
    reason: str = Field(max_length=2000)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("A reason is required.")
        return v


class PlaceHoldBody(ReleaseHoldBody):
    scope: str = Field(pattern="^(tenant|version)$")
    version_id: Optional[uuid.UUID] = None


_HOLD_COLS = "id, scope, version_id, reason, placed_by, placed_at, released_by, released_at, release_reason"


def _hold_out(r: Any) -> dict[str, Any]:
    return {"id": str(r[0]), "scope": r[1], "version_id": str(r[2]) if r[2] else None, "reason": r[3],
            "placed_by": r[4], "placed_at": r[5], "released_by": r[6], "released_at": r[7], "release_reason": r[8]}


@router.get("/settings/legal-holds", response_model=LegalHoldList,
            dependencies=[Depends(require_permission("manage_settings"))])
async def list_legal_holds(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Every hold of the tenant, active ones first, then released ones newest first."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    rows = (await db.execute(text(
        f"SELECT {_HOLD_COLS} FROM legal_holds WHERE tenant_id = :t "
        "ORDER BY (released_at IS NULL) DESC, placed_at DESC LIMIT 500"), {"t": str(tenant.id)})).fetchall()
    return {"items": [_hold_out(r) for r in rows]}


@router.post("/settings/legal-holds", response_model=LegalHoldItem, status_code=201,
             dependencies=[Depends(require_permission("manage_settings"))])
async def place_legal_hold(body: PlaceHoldBody, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)):
    """Place a hold on the whole tenant or on one version. 409 when an identical hold is already active."""
    if (body.scope == "version") != (body.version_id is not None):
        raise HTTPException(status_code=422, detail="A version hold needs version_id; a tenant hold must not have one.")
    t, v = str(tenant.id), str(body.version_id) if body.version_id else None
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": t})
    await db.execute(text(LOCK_SQL), {"t": t})  # waits for a purge in flight; released at the commit below
    if v and (await db.execute(text("SELECT 1 FROM analysis_versions WHERE id = :v AND tenant_id = :t"),
                               {"v": v, "t": t})).fetchone() is None:
        raise HTTPException(status_code=404, detail="Version not found")
    dup = (await db.execute(text(
        "SELECT 1 FROM legal_holds WHERE tenant_id = :t AND released_at IS NULL AND scope = :s "
        "AND version_id IS NOT DISTINCT FROM CAST(:v AS uuid)"), {"t": t, "s": body.scope, "v": v})).fetchone()
    if dup:
        raise HTTPException(status_code=409, detail="A hold with this scope is already active.")
    row = (await db.execute(text(
        "INSERT INTO legal_holds (tenant_id, scope, version_id, reason, placed_by) "
        f"VALUES (:t, :s, CAST(:v AS uuid), :r, :by) RETURNING {_HOLD_COLS}"),
        {"t": t, "s": body.scope, "v": v, "r": body.reason, "by": current_user_label()})).fetchone()
    out = _hold_out(row)
    await write_audit(db, tenant.id, request, "legal_hold.place", "legal_hold", out["id"], None,
                      {"scope": body.scope, "version_id": v, "reason": body.reason})
    await db.commit()
    return out


@router.post("/settings/legal-holds/{hold_id}/release", response_model=LegalHoldItem,
             dependencies=[Depends(require_permission("manage_settings"))])
async def release_legal_hold(hold_id: uuid.UUID, body: ReleaseHoldBody, request: Request,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Release a hold; the reason is mandatory and kept with who released it.
    A different user from the one who placed it must release (four-eyes), else 403."""
    t, h = str(tenant.id), str(hold_id)
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": t})
    cur = (await db.execute(text(f"SELECT {_HOLD_COLS} FROM legal_holds WHERE id = :h AND tenant_id = :t"),
                            {"h": h, "t": t})).fetchone()
    if cur is None:
        raise HTTPException(status_code=404, detail="Hold not found")
    if cur[7] is not None:
        raise HTTPException(status_code=409, detail="This hold is already released.")
    me = current_user_label()
    if cur[4] is not None and cur[4] == me:  # four-eyes: the user who placed a hold cannot lift it
        raise HTTPException(status_code=403, detail="A hold must be released by a different user from the one who placed it.")
    row = (await db.execute(text(
        "UPDATE legal_holds SET released_by = :by, released_at = now(), release_reason = :r "
        f"WHERE id = :h AND tenant_id = :t AND released_at IS NULL RETURNING {_HOLD_COLS}"),
        {"by": me, "r": body.reason, "h": h, "t": t})).fetchone()
    if row is None:  # released by someone else between the read and the write
        raise HTTPException(status_code=409, detail="This hold is already released.")
    out = _hold_out(row)
    await write_audit(db, tenant.id, request, "legal_hold.release", "legal_hold", h,
                      {"scope": cur[1], "version_id": out["version_id"], "reason": cur[3]},
                      {"release_reason": body.reason})
    await db.commit()
    return out
