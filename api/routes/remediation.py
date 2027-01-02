"""Remediation batches — fix files for a human-controlled SAP load.

draft (steward edits proposed values; a second person may bulk-accept the
high-confidence auto_fix proposals) → approved (a second person) → awaiting_load
(the load file is exported: Migration Cockpit staging XLSX/CSV or a generic LSMW /
mass-change CSV) → exported, read "Sent to SAP" (an approver or SAP Basis confirmed
the load: POST /batches/{id}/loaded; or live write-back committed it by BAPI).
Meridian never posts to SAP; see api/services/remediation.py.
"""

import asyncio
import hashlib
import json
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _row, _rls, _where
from api.services import (attention, fix_propagation, handoff_notices, policy_packs, remediation, rescore, undo,
                          webhooks, workflow, worklist)
from api.services.rbac import (current_user_id, current_user_label, require_any_permission, require_permission,
                               scope_from_path, write_audit)
from api.services.step_up import require_step_up

router = APIRouter(prefix="/api/v1/remediation", tags=["remediation"])

MAX_ITEMS = 50_000


class BatchFilter(BaseModel):
    status: Optional[str] = None
    module: Optional[str] = None
    check_id: Optional[str] = None
    severity: Optional[str] = None
    assigned_to: Optional[str] = None
    scope: Optional[str] = None
    search: Optional[str] = None
    version_id: Optional[uuid.UUID] = None
    issue_ids: Optional[list[uuid.UUID]] = Field(None, max_length=MAX_ITEMS)
    # The records a steward ticked in the workbench: the batch holds only those.
    record_keys: Optional[list[str]] = Field(None, max_length=MAX_ITEMS)


class BatchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    filter: BatchFilter = BatchFilter()


class ItemUpdate(BaseModel):
    proposed_value: Optional[str] = Field(None, max_length=4000)  # None = back to manual


async def _batch(db: AsyncSession, tenant: Tenant, batch_id: uuid.UUID) -> dict:
    await _rls(db, tenant)
    row = (await db.execute(text("SELECT * FROM remediation_batches WHERE id = :id AND tenant_id = :tid"),
                            {"id": batch_id, "tid": str(tenant.id)})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Batch not found")
    return _row(row)


_SEV_NAME = {0: "critical", 1: "high", 2: "medium", 3: "low"}  # work_records.sev_rank

_EXTRAS_SQL = """
    WITH recs AS (SELECT DISTINCT i.batch_id, i.scope, i.module, i.record_key FROM remediation_items i
                   WHERE i.tenant_id = CAST(:t AS uuid) AND i.batch_id = ANY(CAST(:ids AS uuid[]))),
         latest AS (SELECT DISTINCT ON (r.batch_id, r.scope, r.module, r.record_key)
                           r.batch_id, w.version_id, w.checks, w.sev_rank
                      FROM recs r
                      JOIN work_records w ON w.tenant_id = CAST(:t AS uuid) AND w.scope = r.scope AND w.module = r.module
                                         AND w.record_key = r.record_key
                      JOIN analysis_versions v ON v.id = w.version_id
                     ORDER BY r.batch_id, r.scope, r.module, r.record_key, v.run_at DESC, w.version_id)
    SELECT b.id::text AS id,
           (SELECT count(*) FROM recs r WHERE r.batch_id = b.id) AS records,
           (SELECT min(l.sev_rank) FROM latest l WHERE l.batch_id = b.id) AS top_rank,
           (SELECT array_agg(DISTINCT r.module) FROM recs r WHERE r.batch_id = b.id) AS modules,
           (SELECT sum(x.per) FROM latest l CROSS JOIN LATERAL (
                SELECT sum(f.cost_at_risk / f.affected_count) AS per
                  FROM unnest(l.checks) c
                  JOIN findings f ON f.tenant_id = CAST(:t AS uuid) AND f.version_id = l.version_id AND f.check_id = c
                 WHERE f.cost_at_risk IS NOT NULL AND f.affected_count > 0) x
             WHERE l.batch_id = b.id) AS value_at_risk,
           COALESCE(NULLIF(u.name, ''), b.created_by_label) AS steward_label
      FROM remediation_batches b LEFT JOIN users u ON u.id = b.created_by AND u.tenant_id = b.tenant_id
     WHERE b.tenant_id = CAST(:t AS uuid) AND b.id = ANY(CAST(:ids AS uuid[]))"""


async def _batch_extras(db: AsyncSession, tenant: Tenant, batches: list[dict]) -> dict[str, dict]:
    """Per batch (one read for all of them, no query per batch): ``records`` (distinct records with an item),
    ``value_at_risk`` (each record's attribution as the work API sums it: every failing check's cost at risk shared over
    the records it fails on, read from the record's latest work row; None when no check is priced), ``verification``
    (the latest run's verdict: run, fixed, still failing; None before a run covered the batch), ``steward_label``
    (the creator's display name) and ``due_at`` (the batch's creation time plus the SLA policy of its highest severity,
    in business hours when the policy says so; None without a policy or a severity)."""
    if not batches:
        return {}
    from datetime import datetime

    from api.services import triage
    t = str(tenant.id)
    ids = [str(b["id"]) for b in batches]
    rows = {r["id"]: r for r in (await db.execute(text(_EXTRAS_SQL), {"t": t, "ids": ids})).mappings().all()}
    from api.services import batch_verification
    verdicts = batch_verification.latest((await db.execute(text(batch_verification.LATEST_SQL),
                                                           {"t": t, "ids": ids})).mappings().all())
    pols = (await db.execute(text("SELECT severity, module, resolve_minutes, business_hours, at_risk_pct, ack_minutes FROM sla_policies "
                                  "WHERE tenant_id = CAST(:t AS uuid)"), {"t": t})).mappings().all()
    cal = None
    if any(p["business_hours"] for p in pols):
        st = (await db.execute(text("SELECT timezone, work_days, work_start, work_end, holidays FROM triage_settings "
                                    "WHERE tenant_id = CAST(:t AS uuid)"), {"t": t})).first()
        cal = triage.Calendar(st.timezone, tuple(st.work_days), st.work_start, st.work_end, frozenset(st.holidays)) if st \
            else triage.Calendar()
    out: dict[str, dict] = {}
    for b in batches:
        r = rows.get(str(b["id"]))
        sev = _SEV_NAME.get(r["top_rank"]) if r and r["top_rank"] is not None else None
        mods = set(r["modules"] or []) if r else set()
        fits = [p for p in pols if p["severity"] == sev and (p["module"] is None or p["module"] in mods)]
        pol = min(fits, key=lambda p: p["resolve_minutes"]) if fits else None
        created = b.get("created_at")
        if isinstance(created, str):
            created = datetime.fromisoformat(created)
        due = triage.deadlines(created, dict(pol), cal)["due_at"] if pol and created else None
        out[str(b["id"])] = {
            "records": int(r["records"]) if r else 0,
            "value_at_risk": round(float(r["value_at_risk"]), 2) if r and r["value_at_risk"] is not None else None,
            "due_at": due.isoformat() if due else None,
            "steward_label": r["steward_label"] if r else b.get("created_by_label"),
            # the latest run's verdict on the batch's records (F09), None before a run has covered them
            "verification": verdicts.get(str(b["id"])),
        }
    return out


async def _items(db: AsyncSession, batch_id) -> list[dict]:
    rows = await db.execute(text("SELECT * FROM remediation_items WHERE batch_id = :id "
                                 "ORDER BY module, check_id, record_key"), {"id": batch_id})
    return [{**(i := _row(r)), "auto_approvable": _auto_approvable(i),
             "no_value": not remediation.has_value(i.get("proposed_value"))} for r in rows.fetchall()]


_auto_approvable = remediation.auto_approvable

# An approval holds this long; a batch approved earlier is sent back and approved again before it goes to SAP.
APPROVAL_TTL_DAYS = 7


def items_sha256(items: list[dict]) -> str:
    """Hash of the changes an approver signs: every item with a field and a value (the ones a send can carry), by
    module, record, field, proposed and current value. A send whose items hash differently is refused."""
    rows = sorted([str(i.get("module") or ""), str(i.get("record_key") or ""), str(i.get("field") or ""),
                   json.dumps(i.get("proposed_value"), sort_keys=True, default=str),
                   json.dumps(i.get("current_value"), sort_keys=True, default=str)]
                  for i in items if i.get("field") and remediation.has_value(i.get("proposed_value")))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


async def _tell_owners(db: AsyncSession, tenant: Tenant, batch_id) -> list:
    """The batch waits for approval: its objects' owners and their deputies are told (inbox and email), once per
    batch and round. Returns the emails to queue after the commit (api/services/handoff_notices.py)."""
    return await db.run_sync(lambda s: handoff_notices.batch_waiting(s, str(tenant.id), str(batch_id)))


async def _event(db, tenant, batch_id, action, request, item_ids=None, to_value=None):
    """One audit row per item (or one batch-level row when no items given)."""
    p = {"tid": str(tenant.id), "bid": str(batch_id), "action": action, "to": to_value,
         "uid": current_user_id(request), "label": current_user_label()}
    if item_ids is None:
        await db.execute(text("INSERT INTO remediation_events (tenant_id, batch_id, item_id, user_id, user_label, "
                              "action, to_value) SELECT :tid, :bid, id, CAST(:uid AS uuid), :label, :action, :to "
                              "FROM remediation_items WHERE batch_id = :bid"), p)
    for iid in item_ids or ():
        await db.execute(text("INSERT INTO remediation_events (tenant_id, batch_id, item_id, user_id, user_label, "
                              "action, to_value) VALUES (:tid, :bid, :iid, CAST(:uid AS uuid), :label, :action, :to)"),
                         {**p, "iid": str(iid)})


@router.post("/batches")
async def create_batch(
    body: BatchCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Batch from a filtered set of open record issues (same filters as the work list)."""
    f = body.filter
    await _rls(db, tenant)
    where, p = _where(f.status, f.module, f.check_id, f.severity, f.assigned_to, f.scope, f.search, request,
                      f.version_id)
    if f.issue_ids:
        where += " AND ri.id = ANY(:ids)"
        p["ids"] = [str(i) for i in f.issue_ids]
    if f.record_keys:
        where += " AND ri.record_key = ANY(:record_keys)"
        p["record_keys"] = f.record_keys
    rows = (await db.execute(text(f"""
        SELECT ri.id AS issue_id, ri.scope, ri.module, ri.check_id, ri.record_key, ri.grain,
               ri.last_seen_version, f.details->>'field_checked' AS field
          FROM record_issues ri
          LEFT JOIN findings f ON f.version_id = ri.last_seen_version AND f.check_id = ri.check_id
         WHERE {where} AND ri.status IN ('open', 'in_progress')
         LIMIT {MAX_ITEMS + 1}"""), p)).fetchall()
    if not rows:
        raise HTTPException(status_code=400, detail="No open issues match this filter.")
    if len(rows) > MAX_ITEMS:
        raise HTTPException(status_code=400, detail=f"More than {MAX_ITEMS} records; narrow the filter.")

    issues = [dict(r._mapping) for r in rows]
    uid, label = current_user_id(request), current_user_label()
    out = await db.run_sync(lambda s: remediation.draft_batch(s, str(tenant.id), body.name, f.model_dump_json(),
                                                              issues, uid, label))
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), out["id"]))
    from api.services.collab import notify_batch_waiting_sync  # watchers of its objects (migration 104)
    await db.run_sync(lambda s: notify_batch_waiting_sync(s, str(tenant.id), str(out["id"]), body.name,
                                                          [i["module"] for i in issues], uid))
    await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(out["id"]), "batch.waiting"))
    mails = await _tell_owners(db, tenant, out["id"])
    await db.commit()
    handoff_notices.dispatch(mails)
    return out


class FromCleaning(BaseModel):
    """Approved cleaning items by id, or every approved item a run found (optionally of one kind,
    as the cleaning queue names it: a cleaning rule id, 'duplicate' or a field)."""
    name: str = Field(min_length=1, max_length=200)
    ids: Optional[list[uuid.UUID]] = Field(None, min_length=1, max_length=MAX_ITEMS)
    version_id: Optional[uuid.UUID] = None
    kind: Optional[str] = Field(None, max_length=200)


class FromSimulation(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    simulation_id: str = Field(min_length=1, max_length=100)


@router.post("/batches/from-cleaning")
async def create_batch_from_cleaning(
    body: FromCleaning,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Draft batch from approved cleaning items. Still needs a second person's approval before export."""
    if not body.ids and not body.version_id and not body.kind:
        raise HTTPException(status_code=422, detail="Give the cleaning item ids, the run they came from or their kind.")
    await _rls(db, tenant)
    where, p = "tenant_id = :tid AND status = 'approved'", {"tid": str(tenant.id)}
    if body.ids:
        where += " AND id = ANY(:ids)"
        p["ids"] = [str(i) for i in body.ids]
    if body.version_id:
        where += " AND version_id = :vid"
        p["vid"] = str(body.version_id)
    if body.kind:
        from api.routes.cleaning import kind_filter
        where += " AND " + kind_filter(body.kind, p)
    rows = (await db.execute(text(f"""
        SELECT id, object_type, rule_id, record_key, record_data_before, record_data_after FROM cleaning_queue
         WHERE {where} LIMIT {MAX_ITEMS + 1}
    """), p)).mappings().all()
    if len(rows) > MAX_ITEMS:
        raise HTTPException(status_code=400, detail=f"More than {MAX_ITEMS} approved items; draft one kind at a time.")
    items = remediation.items_from_cleaning([dict(r) for r in rows])
    if not items:
        raise HTTPException(status_code=400, detail="None of these cleaning items is approved with a changed value.")
    uid, label = current_user_id(request), current_user_label()
    filt = json.dumps({"source": "cleaning", "ids": sorted(str(r["id"]) for r in rows)})
    out = await db.run_sync(lambda s: remediation.store_batch(s, str(tenant.id), body.name, filt, items, uid, label))
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), out["id"]))
    await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(out["id"]), "batch.waiting"))
    mails = await _tell_owners(db, tenant, out["id"])
    await db.commit()
    handoff_notices.dispatch(mails)
    return out


@router.post("/batches/from-simulation")
async def create_batch_from_simulation(
    body: FromSimulation,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Draft batch from a finished simulation's record fixes (Redis, 24 h)."""
    from api.services.task_progress import _redis_client
    from workers.tasks.run_simulation import result_key

    client = _redis_client()
    raw = client.get(result_key(str(tenant.id), body.simulation_id)) if client is not None else None
    doc = json.loads(raw) if raw else None
    if not doc or not doc.get("record_fixes"):
        raise HTTPException(status_code=404, detail="Simulation not found, expired, or it changed no records.")
    items = remediation.items_from_simulation(doc["record_fixes"])
    await _rls(db, tenant)
    uid, label = current_user_id(request), current_user_label()
    filt = json.dumps({"source": "simulation", "simulation_id": body.simulation_id})
    out = await db.run_sync(lambda s: remediation.store_batch(s, str(tenant.id), body.name, filt, items, uid, label))
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), out["id"]))
    await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(out["id"]), "batch.waiting"))
    mails = await _tell_owners(db, tenant, out["id"])
    await db.commit()
    handoff_notices.dispatch(mails)
    return out


@router.get("/batches")
async def list_batches(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    await _rls(db, tenant)
    rows = await db.execute(text("""
        SELECT b.*, COUNT(i.id) AS items,
               COUNT(i.id) FILTER (WHERE {has}) AS with_proposal,
               COUNT(i.id) FILTER (WHERE NOT {has}) AS no_value,
               COUNT(i.id) FILTER (WHERE i.proposal_source = 'rule' AND i.confidence = 'high') AS auto_approvable,
               COUNT(i.id) FILTER (WHERE i.recon_status = 'fixed') AS fixed,
               COUNT(i.id) FILTER (WHERE i.recon_status = 'still_failing') AS still_failing,
               ARRAY_REMOVE(ARRAY_AGG(DISTINCT i.module), NULL) AS modules
          FROM remediation_batches b LEFT JOIN remediation_items i ON i.batch_id = b.id
         WHERE b.tenant_id = :tid GROUP BY b.id ORDER BY b.created_at DESC
    """.replace("{has}", remediation.has_value_sql("i.proposed_value"))), {"tid": str(tenant.id)})
    items = [_row(r) for r in rows.fetchall()]
    extras = await _batch_extras(db, tenant, items)
    return {"items": [{**b, **extras[b["id"]]} for b in items]}


@router.get("/monitor")
async def monitor_status(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """Per system with a pinned baseline: its newest run compared with that baseline."""
    from api.services import monitor
    from api.routes.objects import rule_names
    await _rls(db, tenant)
    items = await db.run_sync(lambda s: monitor.status(s))
    regressed = [c for i in items if i["monitor"] for c in i["monitor"].get("regressed_checks") or []]
    names = await rule_names(db, tenant, sorted({c["check_id"] for c in regressed}))
    for c in regressed:
        c["name"] = names.get(c["check_id"])
    return {"items": items}


@router.get("/batches/{batch_id}")
async def get_batch(
    batch_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    b = await _batch(db, tenant, batch_id)
    tid = str(tenant.id)

    def _approval(s):  # the batch's latest approval with its steps; none before its first decision
        inst = workflow.latest_instance(s, tid, "fix_batch", str(batch_id))
        return workflow.view(s, tid, inst["id"]) if inst else None
    return {"batch": {**b, **(await _batch_extras(db, tenant, [b]))[b["id"]]}, "items": await _items(db, batch_id),
            "workflow": await db.run_sync(_approval)}


@router.get("/batches/{batch_id}/events")
async def batch_events(
    batch_id: uuid.UUID,
    item_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """Per-record audit trail (all items, or one)."""
    await _batch(db, tenant, batch_id)
    rows = await db.execute(text(
        "SELECT item_id, action, from_value, to_value, user_label, version_id, created_at FROM remediation_events "
        "WHERE batch_id = :bid AND (CAST(:iid AS uuid) IS NULL OR item_id = CAST(:iid AS uuid)) ORDER BY created_at"),
        {"bid": batch_id, "iid": str(item_id) if item_id else None})
    return {"items": [_row(r) for r in rows.fetchall()]}


@router.patch("/batches/{batch_id}/items/{item_id}")
async def update_item(
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    body: ItemUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Steward enters (or clears) the proposed value. Draft batches only."""
    if (await _batch(db, tenant, batch_id))["status"] != "draft":
        raise HTTPException(status_code=409, detail="Only draft batches can be edited.")
    old = (await db.execute(text("SELECT proposed_value FROM remediation_items WHERE id = :id AND batch_id = :bid"),
                            {"id": item_id, "bid": batch_id})).fetchone()
    if not old:
        raise HTTPException(status_code=404, detail="Item not found")
    await db.execute(text("UPDATE remediation_items SET proposed_value = :v, proposal_source = :src, "
                          "confidence = NULL, accepted = false, updated_at = now() WHERE id = :id"),
                     {"v": body.proposed_value, "id": item_id,
                      "src": "manual" if body.proposed_value is None else "steward"})
    await db.execute(text("INSERT INTO remediation_events (tenant_id, batch_id, item_id, user_id, user_label, action, "
                          "from_value, to_value) VALUES (:tid, :bid, :iid, CAST(:uid AS uuid), :label, 'proposed', "
                          ":old, :new)"),
                     {"tid": str(tenant.id), "bid": batch_id, "iid": item_id, "uid": current_user_id(request),
                      "label": current_user_label(), "old": old[0], "new": body.proposed_value})
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), batch_id))
    await db.commit()
    return {"id": str(item_id), "proposed_value": body.proposed_value}


@router.post("/batches/{batch_id}/accept-high-confidence")
async def accept_high_confidence(
    batch_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    """Accept every high-confidence rule proposal in a draft batch. Four eyes: not the batch creator."""
    b = await _batch(db, tenant, batch_id)
    if b["status"] != "draft":
        raise HTTPException(status_code=409, detail=f"Batch is already {b['status']}.")
    uid = current_user_id(request)
    if b["created_by"] and uid == b["created_by"]:
        raise HTTPException(status_code=403, detail="The batch creator cannot accept its proposals.")
    ids = [r[0] for r in (await db.execute(text(
        "UPDATE remediation_items SET accepted = true, updated_at = now() WHERE batch_id = :bid "
        f"AND proposal_source = 'rule' AND confidence = 'high' AND {remediation.has_value_sql('proposed_value')} "
        "AND NOT accepted "
        "RETURNING id"), {"bid": batch_id})).fetchall()]
    await _event(db, tenant, batch_id, "accepted", request, item_ids=ids)
    await db.commit()
    return {"id": str(batch_id), "accepted": len(ids), "accepted_by": current_user_label()}


class ApproveBody(BaseModel):
    comment: Optional[str] = Field(None, max_length=4000, description="told to the steward who built the batch")
    without_blank: bool = Field(False, description="approve the changes that have a new value; the ones without "
                                                   "(blank, or a placeholder such as 'no value yet') are held out: "
                                                   "never exported or sent")


@router.post("/batches/{batch_id}/approve")
async def approve_batch(
    batch_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("approve", scope=scope_from_path)),
    body: Optional[ApproveBody] = None,
    _step_up: None = Depends(require_step_up),
):
    """Four eyes: the approver must not be the person who built the batch. Once approved, the steward who built it is
    told (inbox and email), with the comment when one is given."""
    comment = ((body.comment if body else None) or "").strip() or None
    b = await _batch(db, tenant, batch_id)
    if b["status"] != "draft":
        raise HTTPException(status_code=409, detail=f"Batch is already {b['status']}.")
    uid = current_user_id(request)
    if b["created_by"] and uid == b["created_by"]:
        raise HTTPException(status_code=403, detail="The batch creator cannot approve it.")
    if not b["created_by"] and uid and (await db.execute(text(
            "SELECT 1 FROM remediation_events WHERE batch_id = :bid AND action = 'accepted' "
            "AND user_id = CAST(:uid AS uuid) LIMIT 1"), {"bid": batch_id, "uid": uid})).first():
        # a monitor-drafted batch has no human creator: whoever accepted its proposals is the first pair of eyes
        raise HTTPException(status_code=403, detail="You accepted this batch's proposals; a second person must approve it.")
    drafted_by = (b.get("filter") or {}).get("drafted_by") if isinstance(b.get("filter"), dict) else None
    if not b["created_by"] and uid and drafted_by and str(drafted_by) == str(uid):
        # an auto batch (cleansing_mode.apply_mode): Meridian is its maker, but whoever drafted the run that fed it
        # is not the second pair of eyes either
        raise HTTPException(status_code=403, detail="You drafted the batch these automatic fixes came from; a second "
                                                    "person must approve it.")
    # F12: changes without a new value are never approved unseen: refused with the records, or held out on request
    items = await _items(db, batch_id)
    blank = remediation.blank_items(items)
    if blank and not (body and body.without_blank):
        valued = len({(i["module"], i["record_key"]) for i in items} - {(i["module"], i["record_key"]) for i in blank})
        raise HTTPException(status_code=409, detail=remediation.blank_sentence(blank, valued))
    if blank and len(blank) == len(items):
        raise HTTPException(status_code=409, detail="No change of this batch has a new value; there is nothing to "
                                                    "approve. Enter the values or send the batch back.")
    # A policy class set to block (policy_submit_gates) refuses the batch as it refuses a change request at submit: while
    # a rule of the class fails on a new value of one of its fields. The batch stays a draft; the refusal is audited.
    await policy_gate(db, tenant, request, b, [i for i in items if remediation.has_value(i.get("proposed_value"))])
    # The approval runs through the tenant's workflow for fix batches (api/services/workflow.py); its default, one
    # four-eyes step for anyone holding approve except the creator, is the rule above. The batch is approved once the
    # workflow is: a definition with more steps leaves it a draft until its last step is approved.
    facts = await batch_facts(db, tenant, b)
    try:
        res = await db.run_sync(lambda s: workflow.decide_object(
            s, str(tenant.id), "fix_batch", str(batch_id), b["created_by"], b.get("created_by_label"), facts, uid,
            current_user_label(), "approve", comment, {"approve"}))
    except workflow.WorkflowError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    if res["status"] != "approved":
        await db.commit()
        return {"id": str(batch_id), "status": b["status"], "approved_by": None, "action_id": None,
                "workflow": _workflow_summary(res["instance"])}
    rec = undo.Recorder()
    rec.batch = await undo.batch_snapshot(db, tenant, batch_id, "approved")
    # the claim: only one approval moves the batch out of draft; a second one, at the same moment, gets 409
    # the approval binds the systems the batch writes to as they are now (api/services/live_write_gate.py)
    from api.services.live_write_gate import bound_targets_async
    bound = await bound_targets_async(db, str(tenant.id), {i.get("scope") for i in items})
    claimed = (await db.execute(text(
        "UPDATE remediation_batches SET status = 'approved', approved_by = CAST(:uid AS uuid), "
        "approved_by_label = :label, approved_at = now(), approved_sha256 = :sha, bound_targets = CAST(:b AS jsonb) "
        "WHERE id = :id AND tenant_id = :tid AND status = 'draft' RETURNING id"),
        {"uid": uid, "label": current_user_label(), "id": batch_id, "tid": str(tenant.id),
         "sha": items_sha256(items), "b": json.dumps(bound)})).fetchone()
    if not claimed:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This batch was approved or changed by someone else a moment ago; "
                                                    "reload it.")
    await _event(db, tenant, batch_id, "approved", request)
    if blank:  # the approver saw them and approved the rest: each held-out change keeps that in its trail
        await _event(db, tenant, batch_id, "held_out", request, item_ids=[i["id"] for i in blank], to_value="no value")
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), batch_id))
    action_id = await rec.save(db, tenant, request, "approve_batch", {"batch_id": str(batch_id), "name": b["name"]})
    await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(batch_id), "batch.approved"))
    # the same fix for the key's other extensions and merged duplicates: a linked draft, the approver its maker
    also = await db.run_sync(lambda s: fix_propagation.draft(s, str(tenant.id), str(batch_id), b["name"], uid,
                                                             current_user_label()))
    mails = await db.run_sync(lambda s: handoff_notices.batch_decided(
        s, str(tenant.id), str(batch_id), "approved", uid, current_user_label(), comment, res["instance"]["id"]))
    await db.commit()
    handoff_notices.dispatch(mails)
    attention.invalidate(tenant.id)
    return {"id": str(batch_id), "status": "approved", "approved_by": current_user_label(), "action_id": action_id,
            "workflow": _workflow_summary(res["instance"]),
            "propagated": {"batch_id": also["id"], "items": also["items"]} if also else None}


@router.get("/batches/{batch_id}/propagation")
async def batch_propagation(
    batch_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_any_permission("view_findings", "apply")),
):
    """The other extensions and merged duplicates with the same open defect, offered as linked fixes on approval."""
    await _rls(db, tenant)
    await _batch(db, tenant, batch_id)
    return await db.run_sync(lambda s: fix_propagation.preview(s, str(tenant.id), str(batch_id)))


@router.post("/batches/{batch_id}/rescore")
async def batch_rescore(
    batch_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Targeted re-score: the batch's records with its fixes laid over their stored values, only the rules that read
    the changed fields. Records that now pass are resolved; the object's DQS comes back marked provisional."""
    await _rls(db, tenant)
    b = await _batch(db, tenant, batch_id)
    if b["status"] == "draft":
        raise HTTPException(status_code=409, detail="Approve the batch first; a draft's fixes are not applied yet.")
    out = await rescore.rescore_batch(db, str(tenant.id), str(batch_id), current_user_id(request),
                                      current_user_label())
    await db.commit()
    attention.invalidate(tenant.id)
    return out


async def policy_gate(db: AsyncSession, tenant: Tenant, request: Request, b: dict, items: list[dict]) -> None:
    """Refuse (422, the change request's shape) a batch whose new values fail a rule of a gated policy class."""
    from api.services import change_requests as crs

    tid = str(tenant.id)
    fields = sorted({str(i["field"]).upper() for i in items if i.get("field")})
    if not fields or not (await db.execute(text("SELECT 1 FROM policy_submit_gates WHERE tenant_id = CAST(:t AS uuid) "
                                                "LIMIT 1"), {"t": tid})).first():
        return
    overrides, authored = await db.run_sync(lambda s: crs.governance(s))
    failures = await asyncio.to_thread(remediation.rule_failures, tid, items, overrides, authored)
    blocks = await policy_packs.submit_blocks(db, tid, fields, failures)
    if not blocks:
        return
    names = ", ".join(f"{x['label']} ({x['authority']})" for x in blocks)
    await write_audit(db, tenant.id, request, "policy_blocked", "remediation_batch", str(b["id"]), None,
                      {"name": b["name"], "policy_blocks": blocks})
    await db.commit()
    raise HTTPException(status_code=422, detail={"detail": f"Blocked by policy: {names}. Fix the failing rules, then "
                                                           "approve again.", "policy_blocks": blocks})


def _workflow_summary(inst: dict) -> dict:
    """The batch's approval in a few words: the workflow, its status and the step waiting, if any."""
    waiting = next((t for t in inst["tasks"] if t["status"] == "pending"), None)
    return {"instance_id": inst["id"], "workflow": inst["definition_key"], "version": inst["definition_version"],
            "status": inst["status"], "waiting_step": waiting["step_name"] if waiting else None,
            "steps": [{"name": t["step_name"], "status": t["status"], "decided_by": t["decided_by_label"]}
                      for t in inst["tasks"]]}


async def batch_facts(db: AsyncSession, tenant: Tenant, b: dict) -> dict:
    """What a workflow condition may test about a fix batch (api/services/workflow.py FACTS)."""
    rows = (await db.execute(text(
        "SELECT DISTINCT module, upper(field) AS field FROM remediation_items WHERE batch_id = :b AND tenant_id = :t"),
        {"b": b["id"], "t": str(tenant.id)})).fetchall()
    extras = (await _batch_extras(db, tenant, [b]))[b["id"]]
    fields = sorted({r[1] for r in rows if r[1]})
    classes = await db.run_sync(lambda s: workflow.policy_classes(s, str(tenant.id), fields))
    facts = {"title": f"Fix batch {b['name']}", "modules": sorted({r[0] for r in rows if r[0]}), "fields": fields,
             "records": extras["records"], "value_at_risk": extras["value_at_risk"], "policy_classes": classes}
    return {**facts, **await _blast_facts(db, tenant, b)}


async def _blast_facts(db: AsyncSession, tenant: Tenant, b: dict) -> dict:
    """The open-document assessment of the batch (api/services/blast.py): its facts, and ``blast_required`` when the gate
    enforces and a second approver is needed (workflow.start then appends the hard step BLAST_STEP)."""
    from api.services import blast

    if blast.gate() == "off":
        return {}
    items = await _items(db, b["id"])
    changes = [{"module": i["module"], "record_key": i["record_key"], "field": i["field"],
                "old_value": i.get("current_value"), "new_value": i.get("proposed_value")} for i in items if i.get("field")]
    a = await db.run_sync(lambda s: blast.assess(s, str(tenant.id), "fix_batch", str(b["id"]), changes,
                                                 content_sha256=items_sha256(items)))
    return {**blast.facts(a), "blast_required": blast.needs_second_approver(a, blast.gate())}


class Reassign(BaseModel):
    assignee_id: uuid.UUID


class ReassignOut(BaseModel):
    batch_id: str
    reassigned: int
    action_id: Optional[str] = None


@router.post("/batches/{batch_id}/reassign", response_model=ReassignOut)
async def reassign_batch(
    batch_id: uuid.UUID,
    body: Reassign,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("assign", scope=scope_from_path)),
):
    """Give every record in the batch to one person: what /work/decide's assign does to a record (its open issues get the
    assignee, an assign event each, the work rows are recomputed), for all the batch's records at once. Undoable through
    /actions/undo. ``reassigned`` counts the records that had an open issue to hand over."""
    from api.routes.work import _event

    b = await _batch(db, tenant, batch_id)
    t = str(tenant.id)
    if not (await db.execute(text("SELECT 1 FROM users WHERE id = :u AND tenant_id = CAST(:t AS uuid)"),
                             {"u": body.assignee_id, "t": t})).scalar():
        raise HTTPException(status_code=404, detail="Assignee not found.")
    rows = (await db.execute(text("""
        SELECT ri.id::text AS id, ri.scope, ri.module, ri.record_key
          FROM record_issues ri
         WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.status IN ('open', 'in_progress')
           AND (ri.scope, ri.module, ri.record_key) IN (SELECT i.scope, i.module, i.record_key FROM remediation_items i
                                                          WHERE i.batch_id = :b AND i.tenant_id = CAST(:t AS uuid))"""),
                            {"t": t, "b": batch_id})).mappings().all()
    rec = undo.Recorder()  # no single scope: undo recomputes the work rows from the issues themselves
    ids = [r["id"] for r in rows]
    await rec.issue_rows(db, tenant, ids)
    if ids:
        await db.execute(text("UPDATE record_issues SET assigned_to = :a, assigned_at = now(), updated_at = now() "
                              "WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:ids AS uuid[]))"),
                         {"a": body.assignee_id, "t": t, "ids": ids})
        await _event(db, tenant, request, ids, "assign", None, str(body.assignee_id), f"Batch {b['name']} reassigned")
        await db.run_sync(lambda s: worklist.refresh_issues(s, t, ids))
    action_id = await rec.save(db, tenant, request, "reassign_batch",
                               {"batch_id": str(batch_id), "name": b["name"], "assignee_id": str(body.assignee_id)})
    await db.commit()
    attention.invalidate(tenant.id)
    from api.services import work_analytics
    work_analytics.forget(tenant.id)
    return {"batch_id": str(batch_id), "reassigned": len({(r["scope"], r["module"], r["record_key"]) for r in rows}),
            "action_id": action_id}


class SendBack(BaseModel):
    note: str = Field(min_length=1, max_length=4000, description="what the author has to change")


@router.post("/batches/{batch_id}/send-back")
async def send_back_batch(
    batch_id: uuid.UUID,
    body: SendBack,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    """An approver returns a batch to its author with a reason. An approved batch goes back to draft (its approval
    is withdrawn); a draft stays a draft and is marked returned in its filter. Not once it is exported, and not by
    the batch creator (four eyes)."""
    b = await _batch(db, tenant, batch_id)
    if b["status"] not in ("draft", "approved"):
        raise HTTPException(status_code=409, detail=f"Batch is already {b['status']}; it can no longer be sent back.")
    uid = current_user_id(request)
    if b["created_by"] and uid == b["created_by"]:
        raise HTTPException(status_code=403, detail="The batch creator cannot send it back.")
    note = body.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="Say what the author has to change.")
    rec = undo.Recorder()
    rec.batch = await undo.batch_snapshot(db, tenant, batch_id, "draft")
    # its approval in progress ends rejected with the note; an approval already given is withdrawn
    closed = await db.run_sync(lambda s_: workflow.close(s_, str(tenant.id), "fix_batch", str(batch_id), "rejected", uid,
                                                         current_user_label(), note)
                               or workflow.close(s_, str(tenant.id), "fix_batch", str(batch_id), "withdrawn", uid,
                                                 current_user_label(), note))
    await db.execute(text("""
        UPDATE remediation_batches SET status = 'draft', approved_by = NULL, approved_by_label = NULL, approved_at = NULL,
               approved_sha256 = NULL, bound_targets = NULL,
               filter = COALESCE(filter, '{}'::jsonb) || jsonb_build_object('returned', jsonb_build_object(
                          'by', CAST(:label AS text), 'note', CAST(:note AS text), 'at', to_jsonb(now())))
         WHERE id = :id AND tenant_id = :tid"""),
        {"label": current_user_label(), "note": note, "id": batch_id, "tid": str(tenant.id)})
    await db.execute(text("INSERT INTO remediation_events (tenant_id, batch_id, item_id, user_id, user_label, action, "
                          "from_value, to_value) VALUES (:tid, :bid, NULL, CAST(:uid AS uuid), :label, 'sent_back', "
                          ":frm, :note)"),
                     {"tid": str(tenant.id), "bid": batch_id, "uid": uid, "label": current_user_label(),
                      "frm": b["status"], "note": note})
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), batch_id))
    action_id = await rec.save(db, tenant, request, "send_back_batch",
                               {"batch_id": str(batch_id), "name": b["name"], "note": note})
    mails = await db.run_sync(lambda s: handoff_notices.batch_decided(
        s, str(tenant.id), str(batch_id), "sent_back", uid, current_user_label(), note, closed))
    await db.commit()
    handoff_notices.dispatch(mails)
    attention.invalidate(tenant.id)
    return {"id": str(batch_id), "status": "draft", "sent_back_by": current_user_label(), "action_id": action_id}


_MEDIA = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "zip": "application/zip", "json": "application/json"}

ExportFormat = Literal["cockpit_xlsx", "cockpit_csv", "mass_change_csv",
                       "ltmc_xlsx", "mass_maintenance_zip", "mdg_cr_json"]


@router.post("/batches/{batch_id}/export")
async def export_batch(
    batch_id: uuid.UUID,
    request: Request,
    format: ExportFormat = Query("cockpit_xlsx"),
    cr_type: Optional[str] = Query(None, max_length=40, pattern=r"^[A-Z0-9_]+$",
                                   description="mdg_cr_json only: the change-request type"),
    loader_id: Optional[uuid.UUID] = Query(None, description="who loads the file into SAP; told in the inbox and by "
                                                             "email (default: the SAP Basis people)"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """Approved batch as a load file. Items without a proposed value are left out.

    The first export of an approved batch moves it to ``awaiting_load`` ("Exported, waiting for the SAP load") with
    who exported it and when: nothing reached SAP yet. The loader (``loader_id``, else the SAP Basis people) and the
    steward are told; ``POST /batches/{id}/loaded`` confirms the load and the batch reads Sent to SAP (``exported``).
    Exporting again (another format, a lost file) changes nothing but the package trail."""
    b = await _batch(db, tenant, batch_id)
    if b["status"] == "draft":
        raise HTTPException(status_code=409, detail="Approve the batch before exporting it.")
    uid = current_user_id(request)
    if b["created_by"] and uid and uid == b["created_by"]:
        # the batch creator may never export it either, even once someone else has approved it
        raise HTTPException(status_code=403, detail="The batch creator cannot export it.")
    items = await _items(db, batch_id)
    from api.services import sap_packages
    from api.services.branded_xlsx import guard_frame
    if format == "mass_change_csv":
        # SAP load file: every column is reimported, so the narrowed guard (as kind="raw").
        mc = remediation.mass_change(items)
        data, ext = guard_frame(mc, mc.columns).to_csv(index=False).encode(), "csv"
    elif format == "mass_maintenance_zip":
        data, ext = sap_packages.mass_maintenance_zip(items), "zip"
    elif format == "mdg_cr_json":
        if not cr_type:
            raise HTTPException(status_code=422, detail="cr_type is required for mdg_cr_json")
        data, ext = sap_packages.mdg_change_request(
            items, batch_id=str(batch_id), batch_name=b["name"], cr_type=cr_type), "json"
    else:
        from sap.ddic import get_dictionary
        d = get_dictionary("s4hana")
        if format == "cockpit_csv":
            cc = remediation.cockpit_csv(items, d)
            data, ext = guard_frame(cc, cc.columns).to_csv(index=False).encode(), "csv"
        elif format == "ltmc_xlsx":
            data, ext = sap_packages.ltmc_workbook(items, d), "xlsx"
        else:
            from api.services.branded_xlsx import ColumnSpec, SheetSpec, build_workbook
            sheets_by_table = remediation.cockpit_sheets(items, d)
            sheet_specs = []
            for table, df in (sheets_by_table or {}).items():
                # kind="raw": narrowed formula guard (still blocks "=", "@", tab,
                # CR) that leaves a leading "-"/"+" on a negative quantity or
                # SAP code untouched, since this file is reimported into SAP
                # rather than opened by a human. See N3 in the re-review.
                columns = [ColumnSpec(col, col, kind="raw") for col in df.columns]
                sheet_specs.append(SheetSpec(title=table[:31], columns=columns, rows=df.to_dict("records")))
            # human review sheet first: what SAP holds now beside what the load writes, per changed field
            from api.services import fix_sheet as fs

            changes = [ColumnSpec("record_key", "Record key", kind="mono", muted=True, help="The SAP record the change writes to."),
                       ColumnSpec("module", "Object", help="The data object."),
                       *fs.context_specs(),
                       ColumnSpec("check_id", "Rule", kind="mono", help="The rule the current value fails."),
                       ColumnSpec("field", "Field", kind="mono", help="The SAP field the change writes."),
                       ColumnSpec("current_value", "Current value", kind="raw", help="The value SAP held when the batch was built."),
                       ColumnSpec("proposed_value", "Suggested value", kind="raw", help="The approved value the load writes."),
                       ColumnSpec("proposal_source", "Suggestion source", help="Where the suggested value came from."),
                       ColumnSpec("confidence", "Confidence", help="How sure the proposal is.")]
            review = [dict(i) for i in items if not i["no_value"]]
            issue_rows = (await db.execute(text(
                "SELECT id, last_seen_version, grain FROM record_issues WHERE tenant_id = :t AND id = ANY(:ids)"),
                {"t": str(tenant.id), "ids": [str(i["issue_id"]) for i in review if i.get("issue_id")]})).all()
            runs = {str(r[0]): str(r[1]) for r in issue_rows if r[1]}
            grains = {str(r[0]): r[2] for r in issue_rows if r[2]}
            by_run: dict = {}
            for i in review:  # country and employee status of each record, from the run that last flagged it
                by_run.setdefault(runs.get(str(i.get("issue_id"))), []).append(i)
            for vid, its in by_run.items():
                ctx = await fs.record_contexts(db, tenant.id, vid, [i["record_key"] for i in its]) if vid else {}
                for i in its:
                    i.update(fs.context_fields(ctx.get(i["record_key"])))
                    i["_version"], i["grain"] = vid, grains.get(str(i.get("issue_id")))
            changes += await fs.full_records(db, tenant.id, review, "_version")  # every field of each changed record
            sheet_specs.insert(0, SheetSpec(title="Changes", columns=changes,
                                            rows=review,
                                            note="Review sheet only; the table sheets after it are the load file."))
            data = build_workbook(
                tenant_name=tenant.name,
                run_label=str(batch_id),
                run_id=str(batch_id),
                title="Remediation cockpit export",
                sheets=sheet_specs,
            )
            ext = "xlsx"
    digest = hashlib.sha256(data).hexdigest()
    if format == "cockpit_xlsx":
        from api.services.branded_xlsx import xlsx_filename
        filename = xlsx_filename(f"remediation-{format}", str(batch_id))
    else:
        filename = f"remediation_{batch_id}_{format}.{ext}"
    first = b["status"] == "approved"
    if loader_id is not None and not (await db.execute(
            text("SELECT 1 FROM users WHERE id = :u AND tenant_id = :t AND is_active"),
            {"u": loader_id, "t": str(tenant.id)})).scalar():
        raise HTTPException(status_code=404, detail="The person to load the file was not found.")
    # one statement: the first export of an approved batch waits for the SAP load; a re-export keeps the status
    await db.execute(text("""
        UPDATE remediation_batches
           SET status = CASE WHEN status = 'approved' THEN 'awaiting_load' ELSE status END,
               exported_at = CASE WHEN status = 'approved' THEN now() ELSE COALESCE(exported_at, now()) END,
               exported_by = CASE WHEN status = 'approved' THEN CAST(:uid AS uuid) ELSE exported_by END,
               exported_by_label = CASE WHEN status = 'approved' THEN CAST(:label AS text) ELSE exported_by_label END,
               filter = CASE WHEN status = 'approved' AND CAST(:loader AS text) IS NOT NULL
                             THEN COALESCE(filter, '{}'::jsonb) || jsonb_build_object('loader_id', CAST(:loader AS text))
                             ELSE filter END
         WHERE id = :id AND tenant_id = :tid"""),
        {"id": batch_id, "tid": str(tenant.id), "uid": uid, "label": current_user_label(),
         "loader": str(loader_id) if loader_id else None})
    await db.execute(text(
        "INSERT INTO export_packages (tenant_id, batch_id, format, filename, sha256, size_bytes, item_count, "
        "created_by, created_by_label, approved_by_label) VALUES (:tid, :bid, :fmt, :fn, :sha, :size, :cnt, "
        "CAST(:uid AS uuid), :label, :approved_label)"),
        {"tid": str(tenant.id), "bid": batch_id, "fmt": format, "fn": filename, "sha": digest, "size": len(data),
         "cnt": len(items), "uid": uid, "label": current_user_label(), "approved_label": b["approved_by_label"]})
    await _event(db, tenant, batch_id, "exported", request, to_value=format)
    mails: list = []
    if first:
        await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), batch_id))
        await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(batch_id), "batch.exported"))
        mails = await db.run_sync(lambda s: handoff_notices.batch_awaiting_load(
            s, str(tenant.id), str(batch_id), str(loader_id) if loader_id else None, uid, current_user_label()))
    await db.commit()
    handoff_notices.dispatch(mails)
    if first:
        attention.invalidate(tenant.id)
    return Response(content=data, media_type=_MEDIA[ext], headers={
        "Content-Disposition": f"attachment; filename={filename}",
        "X-Content-SHA256": digest,
        "Access-Control-Expose-Headers": "X-Content-SHA256"})


class LoadedBody(BaseModel):
    note: Optional[str] = Field(None, max_length=4000, description="how it was loaded, e.g. the LTMC project")


@router.post("/batches/{batch_id}/loaded",
             dependencies=[Depends(require_any_permission("approve", "manage_systems"))])
async def confirm_loaded(
    batch_id: uuid.UUID,
    request: Request,
    body: Optional[LoadedBody] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """The batch's load file was loaded in SAP: an approver or SAP Basis confirms it, and the batch and its records
    read Sent to SAP (``exported``), with who confirmed and when. The next run that covers its records verifies the
    load (GET /batches/{id}: ``verification``). Not by the person who built the batch."""
    b = await _batch(db, tenant, batch_id)
    if b["status"] != "awaiting_load":
        raise HTTPException(status_code=409, detail=(
            "This batch is already sent to SAP." if b["status"] == "exported" else
            f"This batch is {b['status']}: only a batch whose load file waits for the SAP load can be confirmed."))
    uid = current_user_id(request)
    if b["created_by"] and uid and uid == b["created_by"]:
        raise HTTPException(status_code=403, detail="The batch creator cannot confirm its load; a second person does.")
    note = ((body.note if body else None) or "").strip() or None
    await db.execute(text(
        "UPDATE remediation_batches SET status = 'exported', loaded_at = now(), loaded_by = CAST(:uid AS uuid), "
        "loaded_by_label = :label, load_note = :note WHERE id = :id AND tenant_id = :tid AND status = 'awaiting_load'"),
        {"uid": uid, "label": current_user_label(), "note": note, "id": batch_id, "tid": str(tenant.id)})
    await _event(db, tenant, batch_id, "loaded", request, to_value=note)
    await db.run_sync(lambda s: worklist.refresh_batch(s, str(tenant.id), batch_id))
    await db.run_sync(lambda s: webhooks.batch_event(s, str(tenant.id), str(batch_id), "batch.sent"))
    mails = await db.run_sync(lambda s: handoff_notices.batch_loaded(s, str(tenant.id), str(batch_id), uid,
                                                                     current_user_label(), note))
    await db.commit()
    handoff_notices.dispatch(mails)
    attention.invalidate(tenant.id)
    return {"id": str(batch_id), "status": "exported", "loaded_by": current_user_label(), "load_note": note}


@router.get("/batches/{batch_id}/diff")
async def batch_diff_route(
    batch_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """Before/after per record, grouped — what this batch actually changes."""
    await _batch(db, tenant, batch_id)
    return {"records": remediation.batch_diff(await _items(db, batch_id))}


@router.get("/batches/{batch_id}/packages")
async def batch_packages(
    batch_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """Audit trail of every file exported for this batch: format, sha256, who, when."""
    await _batch(db, tenant, batch_id)
    rows = await db.execute(text(
        "SELECT id, format, filename, sha256, size_bytes, item_count, created_by_label, approved_by_label, "
        "created_at FROM export_packages WHERE batch_id = :bid ORDER BY created_at DESC"), {"bid": batch_id})
    return {"items": [_row(r) for r in rows.fetchall()]}
