"""Cleaning engine API routes — 13 endpoints for cleaning queue + dedup."""

import io
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.cache import cached_json, mark_work_changed
from api.services.branded_xlsx import content_disposition
from api.routes.dq_firewall import DdicEvidence
from api.services import undo
from api.services.cleansing_mode import DEFAULT_THRESHOLD
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path

logger = logging.getLogger("meridian.cleaning")

router = APIRouter(prefix="/api/v1", tags=["cleaning"])


# ── Pydantic models ──────────────────────────────────────────────────────────


class ApproveBody(BaseModel):
    notes: Optional[str] = None
    # The approver's edit of the proposed value, field -> value. Only fields the proposal changes may be edited; the
    # edited value is what is approved and later applied, and the audit keeps both.
    override_data: Optional[dict[str, str]] = None


class RejectBody(BaseModel):
    reason: str


class BulkApproveBody(BaseModel):
    rule_id: Optional[str] = None
    severity: Optional[str] = None
    max_count: int = Field(500, ge=1, le=5000)
    # Exactly these waiting items (a batch page's named selection); bypasses the automatic-rule gate.
    ids: Optional[list[uuid.UUID]] = Field(None, max_length=500)
    # Or the waiting items of one review page: a run, a kind, or both (kind alone covers proposals
    # with no run), at or above a confidence; a person names this scope too, so it also bypasses
    # the automatic-rule gate.
    version_id: Optional[uuid.UUID] = None
    kind: Optional[str] = Field(None, max_length=200)
    min_confidence: Optional[float] = Field(None, ge=0, le=1)


class ApplyBody(BaseModel):
    override_data: Optional[dict] = None


class DedupPreviewBody(BaseModel):
    record_key_a: str
    record_key_b: str
    object_type: str


class DedupDismissBody(BaseModel):
    candidate_id: str
    # Why the two records are different, kept on the candidate and on the do_not_match pair rule.
    reason: str = Field(min_length=1, max_length=2000)


class DedupDismissOut(BaseModel):
    id: str
    status: str
    dismissed_at: str
    reason: str


class DedupMergeBody(BaseModel):
    candidate_id: str
    survivor_key: str
    field_overrides: Optional[dict] = None
    # Required, as for a match-score merge (POST /match-scores/{id}/merge): kept on the candidate
    # (merge_reason), in the golden record's merge history (mdm_merge_events.reason) and the cleaning audit.
    reason: str = Field(min_length=1, max_length=2000)


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _set_rls(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.execute(text(f"SET app.tenant_id = '{str(tenant_id)}'"))


async def _create_audit(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    queue_id: str,
    action: str,
    record_key: str,
    object_type: str,
    data_before: dict | None = None,
    data_after: dict | None = None,
    actor_name: str | None = None,
    rule_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Insert audit record. Uses a savepoint so failures don't poison the session."""
    try:
        async with db.begin_nested():
            await db.execute(
                text("""
                    INSERT INTO cleaning_audit (id, tenant_id, queue_id, rule_id, action,
                        actor_name, record_key, object_type, data_before, data_after, metadata_, created_at)
                    VALUES (gen_random_uuid(), :tenant_id, :queue_id, :rule_id, :action,
                        :actor_name, :record_key, :object_type,
                        CAST(:data_before AS jsonb), CAST(:data_after AS jsonb),
                        CAST(:metadata AS jsonb), now())
                """),
                {
                    "tenant_id": str(tenant_id),
                    "queue_id": queue_id,
                    "rule_id": rule_id,
                    "action": action,
                    "actor_name": actor_name or current_user_label(),
                    "record_key": record_key,
                    "object_type": object_type,
                    "data_before": _json_dumps(data_before),
                    "data_after": _json_dumps(data_after),
                    "metadata": _json_dumps(metadata),
                },
            )
    except Exception as e:
        logger.error(f"cleaning_audit insert failed for queue={queue_id} action={action}: {e}")


def _json_dumps(obj: dict | None) -> str:
    import json
    return json.dumps(obj) if obj else "{}"


def _row_to_dict(row) -> dict:
    """Convert a SQLAlchemy Row to dict."""
    return dict(row._mapping) if row else {}


# ── the worklist total ────────────────────────────────────────────────────────

# Exact COUNT(*) per filter, held briefly. Keyed by the SQL predicate plus the filter
# values, so each distinct filter the UI offers caches independently.
_TOTAL_TTL_S = 30.0
_TOTAL_CACHE: dict[tuple, tuple[float, int]] = {}
_TOTAL_CACHE_MAX = 64


def _total_key(where: str, params: dict) -> tuple:
    # Every bound value is part of the key, the tenant included: a total cached for one tenant is never served to another.
    return (where, tuple(sorted((k, str(v)) for k, v in params.items())))


def _cached_queue_total(where: str, params: dict) -> Optional[int]:
    import time
    hit = _TOTAL_CACHE.get(_total_key(where, params))
    if hit is None:
        return None
    stored_at, value = hit
    if time.monotonic() - stored_at > _TOTAL_TTL_S:
        _TOTAL_CACHE.pop(_total_key(where, params), None)
        return None
    return value


def _store_queue_total(where: str, params: dict, total: int) -> None:
    import time
    if len(_TOTAL_CACHE) >= _TOTAL_CACHE_MAX:  # bounded: never a per-filter memory leak
        _TOTAL_CACHE.clear()
    _TOTAL_CACHE[_total_key(where, params)] = (time.monotonic(), int(total or 0))


# ── GET /api/v1/cleaning/queue ────────────────────────────────────────────────


@router.get("/cleaning/queue", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_cleaning_queue(
    object_type: Optional[str] = None,
    status: Optional[str] = None,
    rule_id: Optional[str] = None,
    assigned_to: Optional[str] = None,
    batch_id: Optional[uuid.UUID] = None,
    version_id: Optional[uuid.UUID] = None,
    kind: Optional[str] = None,  # what the proposals do: a cleaning rule id, 'duplicate' or a field
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    where_clauses = ["tenant_id = :tid"]
    params: dict = {"tid": str(tenant.id)}

    if object_type:
        where_clauses.append("object_type = :ot")
        params["ot"] = object_type
    # One status, or several comma-separated ("detected,recommended": every proposal still waiting, the
    # same set /cleaning/queue/groups counts and bulk approve acts on).
    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    if len(statuses) == 1:
        where_clauses.append("status = :st")
        params["st"] = statuses[0]
    elif statuses:
        where_clauses.append(f"status IN ({', '.join(f':st{i}' for i in range(len(statuses)))})")
        params.update({f"st{i}": s for i, s in enumerate(statuses)})
    if rule_id:
        where_clauses.append("rule_id = :rid")
        params["rid"] = rule_id
    if assigned_to:
        where_clauses.append("assigned_to = :ato")
        params["ato"] = assigned_to
    if batch_id:
        where_clauses.append("batch_id = :bid")
        params["bid"] = str(batch_id)
    if version_id:
        where_clauses.append("version_id = :vid")
        params["vid"] = str(version_id)
    if kind:
        where_clauses.append(kind_filter(kind, params))

    where = " AND ".join(where_clauses)

    # The list itself is an index scan that stops after one page; an exact COUNT(*) of the
    # same predicate is not — it walks every matching index entry. On a pilot customer
    # deployment that is 1.59 M rows and ~380 ms, paid on every request for a screen the
    # user pages through, purely to render "N of total". Exact counts are cached for
    # _TOTAL_TTL_S per distinct filter (a paging session reuses one), which keeps the
    # displayed total honest while removing the repeated scan; the count is not held
    # across a write, so a mutation is visible on the next request at worst _TOTAL_TTL_S
    # later. Empty/absent filters are the common case and share one key.
    total = _cached_queue_total(where, params)
    if total is None:
        count_result = await db.execute(
            text(f"SELECT COUNT(*) FROM cleaning_queue WHERE {where}"), params
        )
        total = count_result.scalar()
        _store_queue_total(where, params, total)

    params["limit"] = per_page
    params["offset"] = (page - 1) * per_page

    result = await db.execute(
        text(f"""
            SELECT id, object_type, status, {CONF_SQL} AS confidence, record_key, priority,
                   detected_at, applied_at, rollback_deadline, rule_id, batch_id,
                   version_id, merge_preview, record_data_before, record_data_after,
                   golden_record_id, golden_field_value, approved_by
            FROM cleaning_queue
            WHERE {where}
            ORDER BY priority DESC, detected_at DESC
            LIMIT :limit OFFSET :offset
        """),
        params,
    )
    items = []
    for r in result.fetchall():
        row = _row_to_dict(r)
        row['golden_record_exists'] = row.get('golden_record_id') is not None
        if row.get('golden_record_id') is not None:
            row['golden_record_id'] = str(row['golden_record_id'])
        items.append(row)

    return {"items": items, "total": total, "page": page, "per_page": per_page}


# ── GET /api/v1/cleaning/queue/groups ────────────────────────────────────────

_GROUPS_TTL_S = 300

# Confidence is 0..100 from the cleaning engine and 0..1 from the match engine; read it as 0..1.
CONF_SQL = "(CASE WHEN confidence > 1 THEN confidence / 100.0 ELSE confidence END)"
_HAS_MERGE = "(merge_preview IS NOT NULL AND merge_preview <> '{}'::jsonb)"
_NO_CHANGE = "(record_data_after IS NULL OR record_data_after = '{}'::jsonb)"
# What a proposal does, the unit one person decides on: its cleaning rule when it has one, a
# duplicate merge, the field it changes, or else 'match': a candidate pair the match engine
# queued for review (api/services/match_engine.py writes those with no run, value or preview).
KIND_SQL = f"""(CASE WHEN rule_id IS NOT NULL THEN rule_id::text WHEN {_HAS_MERGE} THEN 'duplicate'
    ELSE COALESCE((SELECT k FROM jsonb_object_keys(COALESCE(record_data_after, '{{}}'::jsonb)) k ORDER BY k LIMIT 1),
                  'match') END)"""


def kind_filter(kind: str, params: dict) -> str:
    """SQL predicate for one kind as KIND_SQL names it; adds its bind values to ``params``."""
    if kind == "duplicate":
        return f"rule_id IS NULL AND {_HAS_MERGE}"
    if kind == "match":
        return f"rule_id IS NULL AND NOT {_HAS_MERGE} AND {_NO_CHANGE}"
    try:
        params["kind_rid"] = str(uuid.UUID(kind))
        return "rule_id = :kind_rid"
    except ValueError:
        params["kind_field"] = kind
        return f"rule_id IS NULL AND NOT {_HAS_MERGE} AND record_data_after ? :kind_field"


@router.get("/cleaning/queue/groups")
async def list_cleaning_groups(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
):
    """Open proposals grouped by the run that found them, the object and what they do (KIND_SQL):
    one row per decision on the Fix screen. Cleaning items carry their run (version_id) but no
    batch, so the run is the batch; items with no run (the match engine's review pairs) group
    under version_id null, never dropped. Cached in Redis for _GROUPS_TTL_S, shared by every
    API worker; approve, reject, apply, rollback and merge invalidate it. The table holds millions of rows."""
    await _set_rls(db, tenant.id)
    return await cached_json("cleaning", "groups", tenant.id, {}, _GROUPS_TTL_S,
                             lambda: _cleaning_groups(db, str(tenant.id)), memo_fallback=True)


async def _cleaning_groups(db: AsyncSession, tid: str) -> dict:
    # Aggregate first, then join the ~dozens of groups: joining before the GROUP BY hashed every open row
    # (millions, ~850 bytes each) to disk and took 44 s on 3.2M rows.
    # "Confident" is the object's auto-accept threshold (cleansing_modes.threshold, set on the Remediation screen
    # from fix_calibration), else the default 0.9.
    rows = (await db.execute(text(f"""
        WITH t AS (
            SELECT module, threshold FROM cleansing_modes
             WHERE tenant_id = :tid AND rule_id IS NULL AND threshold IS NOT NULL
        ), g AS (
            SELECT q.version_id, q.object_type, {KIND_SQL} AS kind, COUNT(*) AS records,
                   AVG({CONF_SQL}) AS avg_confidence,
                   COUNT(*) FILTER (WHERE {CONF_SQL} >= COALESCE(t.threshold, :dflt) - 1e-9) AS confident,
                   MAX(COALESCE(t.threshold, :dflt)) AS threshold,
                   MIN(q.check_id) FILTER (WHERE left(q.check_id, 5) = 'NORM_') AS norm_rule
              FROM cleaning_queue q LEFT JOIN t ON t.module = q.object_type
             WHERE q.tenant_id = :tid AND q.status IN ('detected', 'recommended')
             GROUP BY 1, 2, 3
        )
        SELECT g.version_id, g.object_type, g.kind, g.records, g.avg_confidence, g.confident, g.threshold, g.norm_rule,
               r.name AS rule_name, v.label AS run_label, v.run_at AS run_at
          FROM g
          LEFT JOIN analysis_versions v ON v.id = g.version_id AND v.tenant_id = :tid
          LEFT JOIN cleaning_rules r ON r.id::text = g.kind AND r.tenant_id = :tid
         ORDER BY g.records DESC, g.avg_confidence DESC
    """), {"tid": tid, "dflt": DEFAULT_THRESHOLD})).mappings().all()
    groups = [{
        "version_id": str(r["version_id"]) if r["version_id"] else None, "object_type": r["object_type"], "kind": r["kind"],
        "rule_name": r["rule_name"], "check_id": r["norm_rule"],  # the NORM_* rule string lives in check_id, not kind
        "records": int(r["records"]), "avg_confidence": float(r["avg_confidence"] or 0),
        "confident": int(r["confident"]), "threshold": float(r["threshold"]), "run_label": r["run_label"],
        "run_at": r["run_at"].isoformat() if r["run_at"] else None,
    } for r in rows]
    return {
        "groups": groups,
        "records": sum(g["records"] for g in groups),
        "confident": sum(g["confident"] for g in groups),
        "runs": len({g["version_id"] for g in groups if g["version_id"]}),
    }


# ── GET /api/v1/cleaning/queue/safety ────────────────────────────────────────

SAFETY_MAX = 500


class SafetyItem(BaseModel):
    id: str
    record_key: Optional[str] = None
    object_type: Optional[str] = None
    field: Optional[str] = None  # TABLE.FIELD the after-value was checked against; null when it could not be resolved
    value: Optional[str] = None
    verdict: Literal["safe", "reject", "unknown"]  # reject: SAP would refuse the value; unknown: not checked
    reasons: list[str] = []
    evidence: Optional[DdicEvidence] = None


class SafetyTotals(BaseModel):
    checked: int
    safe: int
    reject: int
    unknown: int


class SafetyOut(BaseModel):
    items: list[SafetyItem]
    totals: SafetyTotals
    truncated: bool


def resolve_field(key: str, item_field: Optional[str], check_id: Optional[str], module: Optional[str]) -> Optional[str]:
    """The TABLE.FIELD an after-value key names. Engine proposals key by bare column (MEINS), flat uploads by
    TABLE.FIELD. In order: the key itself when qualified; the queue row's field or its rule's field when that ends in
    the key; the one field (or one data element) of the module's rules that ends in the key, else None."""
    from api.services import dq_firewall as fw
    from sap.ddic import dictionary_for_system
    from checks.runner import module_rules
    k = key.strip().upper()
    if "." in k:
        return k
    known = fw.module_fields(module) if module in fw.modules() else frozenset()
    hints = [item_field or ""] + [r.get("field") or "" for r in (module_rules(module) if module in fw.modules() else [])
                                  if check_id and r.get("id") == check_id]
    for h in hints:
        if h.upper().endswith("." + k):
            return h.upper()
    hits = sorted(f for f in known if f.endswith("." + k))
    # MARA.GEWEI and MARM.GEWEI are one data element, so one check: take the first when every candidate shares it
    elements = {getattr(dictionary_for_system("ecc").resolve(h), "data_element", h) for h in hits}
    return hits[0] if hits and len(elements) == 1 else None


def safety_of(row: dict, dictionary, live, baseline) -> list[dict]:
    """One result per after-value of one pending proposal (ddic_value_check.check_value per field)."""
    from api.services import ddic_value_check as dvc
    out = []
    for key, value in (row.get("record_data_after") or {}).items():
        if isinstance(value, (dict, list)):
            continue
        q = resolve_field(str(key), row.get("field"), row.get("check_id"), row.get("object_type"))
        base = {"id": str(row["id"]), "record_key": row.get("record_key"), "object_type": row.get("object_type"),
                "field": q, "value": None if value is None else str(value)}
        if q is None or dictionary.resolve(q) is None:
            if q is None and "." not in str(key) and not any(f.endswith("." + str(key).upper()) for f in _all_fields()):
                continue  # not a field at all (suggested_action, notes): nothing SAP would store
            out.append({**base, "verdict": "unknown",
                        "reasons": [f"{key} could not be matched to one SAP field, so it was not checked"]})
            continue
        ev = dvc.check_value(dictionary, q, value, live, baseline)
        out.append({**base, "verdict": ev["verdict"], "reasons": ev["reasons"], "evidence": ev})
    return out


def _all_fields() -> frozenset[str]:
    from api.services import dq_firewall as fw
    return frozenset().union(*(fw.module_fields(m) for m in fw.modules()))


@router.get("/cleaning/queue/safety", response_model=SafetyOut)
async def cleaning_queue_safety(
    version_id: Optional[uuid.UUID] = None,
    kind: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=SAFETY_MAX),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
) -> SafetyOut:
    """Would SAP accept each waiting proposal's new value? Every after-value is checked against the target system's
    ABAP Dictionary (type, length, decimals, conversion exit, case, domain fixed values, check table with the live
    configuration first and the SAP-standard baseline second) by api/services/ddic_value_check.py. Read only."""
    from api.services import ddic_value_check as dvc
    from sap.ddic import dictionary_for_system
    await _set_rls(db, tenant.id)
    tid = str(tenant.id)
    where = ["tenant_id = :tid", "status IN ('detected', 'recommended')",
             "record_data_after IS NOT NULL", "record_data_after <> '{}'::jsonb"]
    params: dict[str, Any] = {"tid": tid}
    if version_id:
        where.append("version_id = :vid")
        params["vid"] = str(version_id)
    if kind:
        where.append(kind_filter(kind, params))
    params["lim"] = limit + 1
    rows = (await db.execute(text(f"""
        SELECT id, record_key, object_type, field, check_id, record_data_after, version_id::text AS version_id
          FROM cleaning_queue
         WHERE {' AND '.join(where)}
         ORDER BY priority DESC, detected_at DESC
         LIMIT :lim"""), params)).mappings().all()
    vids = sorted({r["version_id"] for r in rows if r["version_id"]})
    system_of = dict((await db.execute(text(
        "SELECT id::text, metadata->>'system_id' FROM analysis_versions WHERE tenant_id = :tid AND id::text = ANY(:v)"),
        {"tid": tid, "v": vids})).all()) if vids else {}
    ctx: dict = {}
    items: list[dict] = []
    for r in rows[:limit]:
        sid = system_of.get(r["version_id"])
        if sid not in ctx:
            _s, st, live = await dvc.load_live(db, tid, sid)
            ctx[sid] = (dictionary_for_system(st), live, dvc.baseline_values(st))
        items.extend(safety_of(dict(r), *ctx[sid]))
    count = {v: sum(i["verdict"] == v for i in items) for v in ("safe", "reject", "unknown")}
    return SafetyOut(items=items, totals=SafetyTotals(checked=len(items), **count), truncated=len(rows) > limit)


# ── GET /api/v1/cleaning/queue/{id} ──────────────────────────────────────────


@router.get("/cleaning/queue/{item_id}/propagation", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_cleaning_propagation(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
) -> dict:
    """Other extensions and merged duplicates with the same open defect: the fixes this proposal also applies to."""
    from api.services import fix_propagation

    await _set_rls(db, tenant.id)
    out = await db.run_sync(lambda s: fix_propagation.preview_cleaning(s, str(tenant.id), str(item_id)))
    if out is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return out


@router.get("/cleaning/queue/{item_id}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_cleaning_item(
    item_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM cleaning_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    item = result.fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    # Last 10 audit entries — graceful fallback if table doesn't exist yet
    audit: list[dict] = []
    try:
        async with db.begin_nested():
            audit_result = await db.execute(
                text("""
                    SELECT id, action, actor_name, record_key, data_before, data_after, metadata, created_at
                    FROM cleaning_audit
                    WHERE queue_id = :qid AND tenant_id = :tid
                    ORDER BY created_at DESC LIMIT 10
                """),
                {"qid": item_id, "tid": str(tenant.id)},
            )
            audit = [_row_to_dict(r) for r in audit_result.fetchall()]
    except Exception as e:
        logger.warning(f"cleaning_audit read failed for item={item_id}: {e}")

    row = _row_to_dict(item)
    row["golden_record_exists"] = row.get("golden_record_id") is not None
    if row.get("golden_record_id") is not None:
        row["golden_record_id"] = str(row["golden_record_id"])
    return {**row, "audit": audit}


# ── POST /api/v1/cleaning/approve/{id} ───────────────────────────────────────

_PENDING = ("detected", "recommended")  # the only states an approval may move from
# True unless the user named by :me proposed the item (the 'proposed' audit row). Background jobs are 'system'.
_NOT_PROPOSER = """NOT EXISTS (SELECT 1 FROM cleaning_audit pa WHERE pa.queue_id = cq.id AND pa.action = 'proposed'
                               AND pa.actor_name = :me AND :me <> 'system')"""


@router.post("/cleaning/approve/{item_id}")
async def approve_cleaning_item(
    item_id: str,
    body: ApproveBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM cleaning_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    item = result.fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    row = _row_to_dict(item)
    if row["status"] not in _PENDING:
        raise HTTPException(status_code=409, detail=f"This item is {row['status']}; only a waiting item can be approved")
    me = current_user_label()
    proposed = (await db.execute(text(f"SELECT 1 FROM cleaning_queue cq WHERE cq.id = :id AND NOT {_NOT_PROPOSER}"),
                                 {"id": item_id, "me": me})).first()
    if proposed:
        raise HTTPException(status_code=403, detail="You proposed this change, so another user must approve it")
    proposal = row.get("record_data_after") or {}
    if isinstance(proposal, str):
        proposal = json.loads(proposal)
    edited = {k: v for k, v in (body.override_data or {}).items() if proposal.get(k) != v}
    unknown = sorted(k for k in edited if k not in proposal)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Only proposed fields can be edited: {', '.join(unknown)}")
    after = {**proposal, **edited}
    rec = undo.Recorder()
    await rec.cleaning_rows(db, tenant, [item_id])
    await db.execute(
        text("""
            UPDATE cleaning_queue SET status = 'approved', approved_by = :approver,
                   record_data_after = CASE WHEN :edited THEN CAST(:after AS jsonb) ELSE record_data_after END
            WHERE id = :id AND tenant_id = :tid AND status IN ('detected', 'recommended')
        """),
        {"id": item_id, "tid": str(tenant.id), "approver": current_user_id(), "edited": bool(edited),
         "after": json.dumps(after)},
    )
    meta: dict[str, Any] = {"notes": body.notes} if body.notes else {}
    if edited:
        meta.update({"proposed": proposal, "edited": edited})
    await _create_audit(
        db, tenant.id, item_id, "approved", row["record_key"], row["object_type"],
        data_before=row.get("record_data_before"),
        data_after=after if edited else row.get("record_data_after"),
        metadata=meta or None,
    )
    action_id = await rec.save(db, tenant, request, "cleaning_approve", {"id": item_id})
    mark_work_changed(db, tenant.id)
    await db.commit()

    return {"id": item_id, "status": "approved", "action_id": action_id, "edited": bool(edited)}


# ── POST /api/v1/cleaning/reject/{id} ────────────────────────────────────────


@router.post("/cleaning/reject/{item_id}", dependencies=[Depends(require_permission("approve", scope=scope_from_path))])
async def reject_cleaning_item(
    item_id: str,
    body: RejectBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM cleaning_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    item = result.fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    row = _row_to_dict(item)
    rec = undo.Recorder()
    await rec.cleaning_rows(db, tenant, [item_id])
    await db.execute(
        text("UPDATE cleaning_queue SET status = 'rejected' WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )

    await _create_audit(
        db, tenant.id, item_id, "rejected", row["record_key"], row["object_type"],
        metadata={"reason": body.reason},
    )
    action_id = await rec.save(db, tenant, request, "cleaning_reject", {"id": item_id})
    mark_work_changed(db, tenant.id)
    await db.commit()

    return {"id": item_id, "status": "rejected", "action_id": action_id}


# ── POST /api/v1/cleaning/bulk-approve ───────────────────────────────────────


@router.post("/cleaning/bulk-approve")
async def bulk_approve(
    body: BulkApproveBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    await _set_rls(db, tenant.id)

    where = "cq.status = 'detected' AND cq.tenant_id = :tid"
    params: dict = {"tid": str(tenant.id), "max_count": body.max_count}

    if body.ids is not None:
        # A person named these items (like approving each row), so no automatic-rule gate.
        where = "cq.status IN ('detected', 'recommended') AND cq.tenant_id = :tid AND cq.id = ANY(:ids)"
        params.update(ids=[str(i) for i in body.ids], max_count=len(body.ids))
    elif body.version_id is not None or body.kind:
        where = "cq.status IN ('detected', 'recommended') AND cq.tenant_id = :tid"
        if body.version_id is not None:
            where += " AND cq.version_id = :vid"
            params["vid"] = str(body.version_id)
        if body.kind:
            where += " AND " + kind_filter(body.kind, params)
        if body.min_confidence is not None:
            where += f" AND {CONF_SQL} >= :minc"
            params["minc"] = body.min_confidence
    else:
        # Only auto-approve items linked to rules with automation_level=auto
        where += """
            AND (cq.rule_id IS NULL OR EXISTS (
                SELECT 1 FROM cleaning_rules cr
                WHERE cr.id = cq.rule_id AND cr.automation_level = 'auto'
            ))
        """

    if body.rule_id:
        where += " AND cq.rule_id = :rid"
        params["rid"] = body.rule_id
    where += " AND " + _NOT_PROPOSER  # nobody approves a change they proposed (four-eyes)

    rec = undo.Recorder()
    picked = (await db.execute(
        text(f"SELECT id FROM cleaning_queue cq WHERE {where} ORDER BY priority DESC LIMIT :max_count"),
        {**params, "me": current_user_label()})).fetchall()
    await rec.cleaning_rows(db, tenant, [str(r[0]) for r in picked])
    result = await db.execute(
        text(f"""
            UPDATE cleaning_queue cq SET status = 'approved', approved_by = :approver
            WHERE cq.id IN (
                SELECT id FROM cleaning_queue cq
                WHERE {where}
                ORDER BY priority DESC
                LIMIT :max_count
            )
            RETURNING cq.id, cq.record_key, cq.object_type
        """),
        {**params, "approver": current_user_id(), "me": current_user_label()},
    )
    approved = result.fetchall()
    approved_ids = [str(r[0]) for r in approved]
    # One audit row per item, like the single approve route, so a batch's trail covers bulk approvals.
    actor = current_user_label()
    for r in approved:
        await _create_audit(db, tenant.id, str(r[0]), "approved", r[1], r[2], actor_name=actor, metadata={"bulk": True})
    # only rows the update really changed go in the undo
    rec.cleaning = {k: v for k, v in rec.cleaning.items() if k in set(approved_ids)}
    action_id = await rec.save(db, tenant, request, "cleaning_bulk_approve", {"count": len(approved_ids)})
    mark_work_changed(db, tenant.id)
    await db.commit()

    return {"approved_count": len(approved_ids), "skipped_count": 0, "action_id": action_id}


class BulkRejectBody(BaseModel):
    reason: str
    version_id: Optional[uuid.UUID] = None
    kind: Optional[str] = None
    ids: Optional[list[uuid.UUID]] = Field(None, max_length=500)


@router.post("/cleaning/bulk-reject")
async def bulk_reject(
    body: BulkRejectBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
) -> dict[str, Any]:
    """Reject every waiting proposal in a group (or the named ids) with one reason, one audit row each."""
    if not body.reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required")
    if body.ids is None and body.version_id is None and not body.kind:
        raise HTTPException(status_code=422, detail="Name a group or the ids to reject")
    await _set_rls(db, tenant.id)
    where = "status IN ('detected', 'recommended') AND tenant_id = :tid"
    params: dict = {"tid": str(tenant.id)}
    if body.ids is not None:
        where += " AND id = ANY(:ids)"
        params["ids"] = [str(i) for i in body.ids]
    else:
        if body.version_id is not None:
            where += " AND version_id = :vid"
            params["vid"] = str(body.version_id)
        if body.kind:
            where += " AND " + kind_filter(body.kind, params)
    rec = undo.Recorder()
    await rec.cleaning_rows(db, tenant, [str(r[0]) for r in (await db.execute(
        text(f"SELECT id FROM cleaning_queue WHERE {where}"), params)).fetchall()])
    result = await db.execute(
        text(f"UPDATE cleaning_queue SET status = 'rejected' WHERE {where} RETURNING id, record_key, object_type"),
        params,
    )
    rejected = result.fetchall()
    actor = current_user_label()
    for r in rejected:
        await _create_audit(db, tenant.id, str(r[0]), "rejected", r[1], r[2], actor_name=actor, metadata={"reason": body.reason.strip(), "bulk": True})
    action_id = await rec.save(db, tenant, request, "cleaning_bulk_reject", {"count": len(rejected)})
    mark_work_changed(db, tenant.id)
    await db.commit()
    return {"rejected_count": len(rejected), "action_id": action_id}


# ── POST /api/v1/cleaning/apply/{id} ─────────────────────────────────────────


@router.post("/cleaning/apply/{item_id}")
async def apply_cleaning_item(
    item_id: str,
    body: ApplyBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM cleaning_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    item = result.fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    row = _row_to_dict(item)
    if row["status"] != "approved":
        raise HTTPException(status_code=400, detail="Item must be approved before applying")
    # Four-eyes: the person who approved a change cannot also mark it written, and an edit made now would
    # skip the approval, so edited values go back through approve.
    me = current_user_id()
    if row.get("approved_by") and (me is None or str(row["approved_by"]) == str(me)):
        raise HTTPException(status_code=403, detail="A different user must write a change they approved")
    if body.override_data and any((row.get("record_data_after") or {}).get(k) != v for k, v in body.override_data.items()):
        raise HTTPException(status_code=409, detail="Edited values need a new approval")

    now = datetime.now(timezone.utc)
    deadline = now + timedelta(hours=72)

    # Apply override data if provided
    after_data = row.get("record_data_after") or {}
    if body.override_data:
        after_data.update(body.override_data)

    import json
    rec = undo.Recorder()
    await rec.cleaning_rows(db, tenant, [item_id])
    await db.execute(
        text("""
            UPDATE cleaning_queue
            SET status = 'applied', applied_at = :now, rollback_deadline = :deadline,
                record_data_after = CAST(:after AS jsonb)
            WHERE id = :id AND tenant_id = :tid
        """),
        {
            "id": item_id, "tid": str(tenant.id),
            "now": now, "deadline": deadline,
            "after": json.dumps(after_data),
        },
    )

    await _create_audit(
        db, tenant.id, item_id, "applied", row["record_key"], row["object_type"],
        data_before=row.get("record_data_before"),
        data_after=after_data,
    )
    action_id = await rec.save(db, tenant, request, "cleaning_apply", {"id": item_id})
    mark_work_changed(db, tenant.id)
    await db.commit()

    return {"id": item_id, "status": "applied", "rollback_deadline": deadline.isoformat(), "action_id": action_id}


# ── POST /api/v1/cleaning/rollback/{id} ──────────────────────────────────────


@router.post("/cleaning/rollback/{item_id}")
async def rollback_cleaning_item(
    item_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM cleaning_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    item = result.fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    row = _row_to_dict(item)
    if row["status"] != "applied":
        raise HTTPException(status_code=400, detail="Only applied items can be rolled back")

    now = datetime.now(timezone.utc)
    deadline = row.get("rollback_deadline")
    if deadline and now > deadline:
        raise HTTPException(status_code=400, detail="Rollback window has expired")

    # Swap before/after for rollback
    await db.execute(
        text("""
            UPDATE cleaning_queue
            SET status = 'rolled_back',
                record_data_after = record_data_before
            WHERE id = :id AND tenant_id = :tid
        """),
        {"id": item_id, "tid": str(tenant.id)},
    )

    await _create_audit(
        db, tenant.id, item_id, "rolled_back", row["record_key"], row["object_type"],
        data_before=row.get("record_data_after"),
        data_after=row.get("record_data_before"),
    )
    mark_work_changed(db, tenant.id)
    await db.commit()

    return {"id": item_id, "status": "rolled_back"}


# ── GET /api/v1/cleaning/export/{format} ─────────────────────────────────────


@router.get("/cleaning/export-options")
async def get_cleaning_export_options(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """Return the object types and statuses actually present in this tenant's
    cleaning queue, along with row counts. Used by the export modal to build
    the dropdowns so the options always match what's exportable — no
    hardcoded lists.
    """
    await _set_rls(db, tenant.id)

    object_types_result = await db.execute(
        text("""
            SELECT object_type, COUNT(*) AS total
            FROM cleaning_queue
            WHERE tenant_id = :tid
            GROUP BY object_type
            ORDER BY object_type
        """),
        {"tid": str(tenant.id)},
    )
    object_types = [
        {"value": r[0], "count": int(r[1])} for r in object_types_result.fetchall()
    ]

    statuses_result = await db.execute(
        text("""
            SELECT status, COUNT(*) AS total
            FROM cleaning_queue
            WHERE tenant_id = :tid
            GROUP BY status
            ORDER BY status
        """),
        {"tid": str(tenant.id)},
    )
    statuses = [
        {"value": r[0], "count": int(r[1])} for r in statuses_result.fetchall()
    ]

    return {"object_types": object_types, "statuses": statuses}


@router.get("/cleaning/export/{export_format}")
async def export_cleaning_data(
    export_format: str,
    status: str = Query(..., description="Cleaning queue status to export"),
    object_type: Optional[str] = Query(
        None, description="Optional object type filter — omit to export across all object types"
    ),
    batch_id: Optional[uuid.UUID] = Query(
        None, description="Optional cleaning-queue batch filter — omit to export across all batches"
    ),
    version_id: Optional[uuid.UUID] = None,  # only items found by this run
    kind: Optional[str] = None,  # only items of this kind (see the queue)
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    valid_formats = ("csv", "lsmw", "bapi", "idoc", "sf_csv", "xlsx")
    if export_format not in valid_formats:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {export_format}")

    await _set_rls(db, tenant.id)

    where = "status = :st AND tenant_id = :tid"
    params: dict = {"st": status, "tid": str(tenant.id)}
    if object_type:
        where += " AND object_type = :ot"
        params["ot"] = object_type
    if batch_id:
        where += " AND batch_id = :bid"
        params["bid"] = str(batch_id)
    if version_id:
        where += " AND version_id = :vid"
        params["vid"] = str(version_id)
    if kind:
        where += " AND " + kind_filter(kind, params)

    result = await db.execute(
        text(f"""
            SELECT record_key, object_type, record_data_before, record_data_after, version_id
            FROM cleaning_queue WHERE {where}
            ORDER BY detected_at DESC
        """),
        params,
    )
    rows = result.fetchall()

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No cleaning items found with status='{status}'"
                + (f" and object_type='{object_type}'" if object_type else "")
                + ". Nothing to export."
            ),
        )

    # Group records by object_type so a mixed export preserves the right SAP
    # field mapping per row. When the caller specifies object_type the groups
    # collapse to a single entry.
    records_by_type: dict[str, list[dict]] = {}
    changes: list[dict] = []
    for r in rows:
        row = _row_to_dict(r)
        row_object_type = row.get("object_type")
        if not row_object_type:
            continue
        after = row.get("record_data_after") or row.get("record_data_before") or {}
        record = {k: v for k, v in after.items() if k not in ("issue", "error")}
        before = row.get("record_data_before") or {}
        for k, v in record.items():
            if k in before and before.get(k) != v:
                changes.append({"record_key": row.get("record_key"), "object_type": row_object_type,
                                "field": k, "current_value": before.get(k), "suggested_value": v,
                                "_version": row.get("version_id")})
        # every format carries the SAP record key: none of them is a load file (see export_engine.REVIEW_ONLY)
        record = {"RECORD_KEY": row.get("record_key"), **record}
        records_by_type.setdefault(row_object_type, []).append(record)

    if not records_by_type:
        raise HTTPException(
            status_code=404,
            detail="Cleaning items matched but none carried a usable object_type or record payload.",
        )

    from api.services import fix_sheet as fs

    by_run: dict = {}
    for c in changes:  # country and employee status of each changed record, from the run that found it
        by_run.setdefault(c.get("_version"), []).append(c)
    for vid, cs in by_run.items():
        ctx = await fs.record_contexts(db, tenant.id, vid, [c["record_key"] for c in cs]) if vid else {}
        for c in cs:
            c.update(fs.context_fields(ctx.get(c["record_key"])))
    change_columns = await fs.full_records(db, tenant.id, changes, "_version")  # every field of each changed record

    from api.services.export_engine import ExportEngine
    engine = ExportEngine()

    # xlsx with multiple object types → one sheet per type. For a single type
    # this is still correct and produces one sheet named after that type.
    if export_format == "xlsx":
        from api.services.branded_xlsx import xlsx_filename, xlsx_response

        content_bytes = engine.export_xlsx_multi(records_by_type, tenant_name=tenant.name, changes=changes,
                                                  change_columns=change_columns)
        filename_suffix = object_type if object_type else "all"
        return xlsx_response(content_bytes, xlsx_filename(f"cleaning-{status}", filename_suffix))

    format_dispatch = {
        "csv": engine.export_csv,
        "lsmw": engine.export_lsmw,
        "bapi": engine.export_bapi,
        "idoc": engine.export_idoc,
        "sf_csv": engine.export_sf_csv,
    }

    # Text formats concatenate groups with a separator between object types
    # when multiple are present. For a single type (the object_type filter
    # path) this produces a straight single-type export with no separator.
    segments: list[str] = []
    for ot, recs in records_by_type.items():
        header = f"# object_type={ot} count={len(recs)}"
        body = format_dispatch[export_format](recs, ot)
        if len(records_by_type) > 1:
            segments.append(f"{header}\n{body}")
        else:
            segments.append(body)
    content = "\n\n".join(segments)

    media_types = {
        "csv": "text/csv",
        "lsmw": "text/plain",
        "bapi": "application/json",
        "idoc": "application/json",
        "sf_csv": "text/csv",
    }
    extensions = {
        "csv": "csv",
        "lsmw": "txt",
        "bapi": "json",
        "idoc": "json",
        "sf_csv": "csv",
    }

    media_type = media_types[export_format]
    ext = extensions[export_format]
    filename_suffix = object_type if object_type else "all"
    filename = f"cleaning_export_{export_format}_{status}_{filename_suffix}.{ext}"

    return StreamingResponse(
        io.BytesIO(content.encode()),
        media_type=media_type,
        headers={"Content-Disposition": content_disposition(filename)},
    )


# ── GET /api/v1/cleaning/metrics ─────────────────────────────────────────────


@router.get("/cleaning/metrics", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_cleaning_metrics(
    period_type: str = "daily",
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("""
            SELECT * FROM cleaning_metrics
            WHERE tenant_id = :tid AND period_type = :pt
            ORDER BY period DESC LIMIT 90
        """),
        {"tid": str(tenant.id), "pt": period_type},
    )
    rows = [_row_to_dict(r) for r in result.fetchall()]

    # Compute totals
    totals = {
        "detected": sum(r.get("detected", 0) for r in rows),
        "recommended": sum(r.get("recommended", 0) for r in rows),
        "approved": sum(r.get("approved", 0) for r in rows),
        "rejected": sum(r.get("rejected", 0) for r in rows),
        "applied": sum(r.get("applied", 0) for r in rows),
        "verified": sum(r.get("verified", 0) for r in rows),
        "rolled_back": sum(r.get("rolled_back", 0) for r in rows),
        "auto_approved": sum(r.get("auto_approved", 0) for r in rows),
    }

    return {"metrics": rows, "totals": totals}


# ── GET /api/v1/cleaning/audit ────────────────────────────────────────────────


@router.get("/cleaning/audit")
async def list_cleaning_audit(
    queue_id: Optional[str] = None,
    batch_id: Optional[uuid.UUID] = Query(None, description="Only rows for items of this cleaning-queue batch"),
    version_id: Optional[uuid.UUID] = None,  # only rows for items found by this run
    action: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    await _set_rls(db, tenant.id)

    where_clauses = ["tenant_id = :tid"]
    params: dict = {"tid": str(tenant.id)}

    if queue_id:
        where_clauses.append("queue_id = :qid")
        params["qid"] = queue_id
    if batch_id:
        where_clauses.append(
            "queue_id IN (SELECT id FROM cleaning_queue WHERE batch_id = :bid AND tenant_id = :tid)"
        )
        params["bid"] = str(batch_id)
    if version_id:
        where_clauses.append(
            "queue_id IN (SELECT id FROM cleaning_queue WHERE version_id = :vid AND tenant_id = :tid)"
        )
        params["vid"] = str(version_id)
    if action:
        where_clauses.append("action = :act")
        params["act"] = action

    where = " AND ".join(where_clauses)

    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM cleaning_audit WHERE {where}"), params
    )
    total = count_result.scalar()

    params["limit"] = per_page
    params["offset"] = (page - 1) * per_page

    result = await db.execute(
        text(f"""
            SELECT * FROM cleaning_audit
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT :limit OFFSET :offset
        """),
        params,
    )
    items = [_row_to_dict(r) for r in result.fetchall()]

    return {"items": items, "total": total, "page": page, "per_page": per_page}


# ── GET /api/v1/dedup/candidates ─────────────────────────────────────────────


@router.get("/dedup/candidates", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_all_dedup_candidates(
    object_type: Optional[str] = None,
    min_score: int = Query(default=60, ge=0, le=100),
    status: str = "pending",
    record: Optional[str] = Query(default=None, min_length=1, max_length=2000,
                                  description="Only the pairs one of whose two records is this record key"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Candidate pairs across every object type (the matcher keys them by SAP module), one page at a
    time: a deployment holds millions of pairs. ``record`` keeps one record's pairs (Match review's
    "Pairs of" filter), matched as the whole key or the bare value of its first part (MATNR=1 -> 1)."""
    from api.routes.work import _key_candidates

    await _set_rls(db, tenant.id)
    where = "tenant_id = :tid AND match_score >= :ms AND status = :st"
    params: dict[str, object] = {"tid": str(tenant.id), "ms": min_score, "st": status}
    if object_type:
        where += " AND object_type = :ot"
        params["ot"] = object_type
    if record:
        where += " AND (record_key_a = ANY(:keys) OR record_key_b = ANY(:keys))"
        params["keys"] = _key_candidates(record)
    total = (await db.execute(text(f"SELECT COUNT(*) FROM dedup_candidates WHERE {where}"), params)).scalar() or 0
    result = await db.execute(
        text(f"SELECT * FROM dedup_candidates WHERE {where} ORDER BY match_score DESC, object_type, id"
             " LIMIT :limit OFFSET :offset"),
        {**params, "limit": per_page, "offset": (page - 1) * per_page},
    )
    items = [_row_to_dict(r) for r in result.fetchall()]
    return {"items": items, "total": total, "page": page, "per_page": per_page}


# ── GET /api/v1/dedup/candidates/{object_type} ───────────────────────────────


class DedupCandidatesOut(BaseModel):
    items: list[dict[str, Any]]
    total: int


@router.get("/dedup/candidates/{object_type}", response_model=DedupCandidatesOut, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_dedup_candidates(
    object_type: str,
    min_score: int = Query(default=60, ge=0, le=100),
    status: str = "pending",
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("""
            SELECT * FROM dedup_candidates
            WHERE tenant_id = :tid AND object_type = :ot
                AND match_score >= :ms AND status = :st
            ORDER BY match_score DESC
        """),
        {"tid": str(tenant.id), "ot": object_type, "ms": min_score, "st": status},
    )
    items = [_row_to_dict(r) for r in result.fetchall()]

    return {"items": items, "total": len(items)}


# ── POST /api/v1/dedup/preview ────────────────────────────────────────────────


@router.post("/dedup/preview", dependencies=[Depends(require_permission("mdm.read", scope=scope_from_path))])
async def dedup_preview(
    body: DedupPreviewBody,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    # Find matching cleaning_queue items by record keys
    result_a = await db.execute(
        text("""
            SELECT record_data_before FROM cleaning_queue
            WHERE tenant_id = :tid AND record_key LIKE :key
            LIMIT 1
        """),
        {"tid": str(tenant.id), "key": f"%{body.record_key_a}%"},
    )
    result_b = await db.execute(
        text("""
            SELECT record_data_before FROM cleaning_queue
            WHERE tenant_id = :tid AND record_key LIKE :key
            LIMIT 1
        """),
        {"tid": str(tenant.id), "key": f"%{body.record_key_b}%"},
    )

    row_a = result_a.fetchone()
    row_b = result_b.fetchone()

    data_a = _row_to_dict(row_a).get("record_data_before", {}) if row_a else {}
    data_b = _row_to_dict(row_b).get("record_data_before", {}) if row_b else {}

    # Merge preview — for each field pick non-empty, longer value
    all_fields = set(list(data_a.keys()) + list(data_b.keys()))
    merge_preview: dict = {}
    for field in sorted(all_fields):
        val_a = str(data_a.get(field, "")) if data_a.get(field) else ""
        val_b = str(data_b.get(field, "")) if data_b.get(field) else ""
        survivor = val_a if len(val_a) >= len(val_b) else val_b
        merge_preview[field] = {"a": val_a, "b": val_b, "survivor": survivor}

    return {"merge_preview": merge_preview, "record_key_a": body.record_key_a, "record_key_b": body.record_key_b}


# ── POST /api/v1/dedup/merge ─────────────────────────────────────────────────


@router.post("/dedup/dismiss", response_model=DedupDismissOut, dependencies=[Depends(require_permission("approve", scope=scope_from_path))])
async def dedup_dismiss(
    body: DedupDismissBody,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Steward says the pair is not a duplicate. The pair becomes do_not_match so reruns never re-propose it."""
    await _set_rls(db, tenant.id)
    row = (await db.execute(
        text("SELECT * FROM dedup_candidates WHERE id = :id AND tenant_id = :tid"),
        {"id": body.candidate_id, "tid": str(tenant.id)},
    )).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Candidate not found")
    row = _row_to_dict(row)
    if row.get("status") == "merged":
        raise HTTPException(status_code=409, detail="Candidate already merged. Unmerge the records instead.")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required")

    from api.services.mdm_merge import _event, _upsert_constraint
    a, b, ot = row["record_key_a"], row["record_key_b"], row.get("object_type", "")
    uid = current_user_id()
    event_id = await _event(db, str(tenant.id), ot, "pair_reject", None, [a, b], uid, reason,
                            {"status": row.get("status")}, {"status": "dismissed", "constraint": "do_not_match"})
    await _upsert_constraint(db, str(tenant.id), ot, a, b, "do_not_match", reason, uid, event_id)

    now = datetime.now(timezone.utc)
    await db.execute(
        text("UPDATE dedup_candidates SET status = 'dismissed', merged_at = :now, merged_by = :mb, "
             "merge_reason = :reason WHERE id = :id AND tenant_id = :tid"),
        {"id": body.candidate_id, "tid": str(tenant.id), "now": now, "mb": uid, "reason": reason},
    )
    # The matching worklist proposal closes too, so the pair leaves every list at once.
    queue_key = f"{a}|{b}"
    queue_row = (await db.execute(
        text("UPDATE cleaning_queue SET status = 'rejected' WHERE tenant_id = :tid AND record_key = :rk "
             "AND status = 'detected' RETURNING id"),
        {"rk": queue_key, "tid": str(tenant.id)},
    )).first()
    if queue_row:
        await _create_audit(db, tenant.id, str(queue_row[0]), "rejected", queue_key, ot,
                            metadata={"dedup_dismissed": True, "reason": reason})

    mark_work_changed(db, tenant.id)
    await db.commit()
    return {"id": body.candidate_id, "status": "dismissed", "dismissed_at": now.isoformat(), "reason": reason}


@router.post("/dedup/merge", dependencies=[Depends(require_permission("approve", scope=scope_from_path))])
async def dedup_merge(
    body: DedupMergeBody,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("SELECT * FROM dedup_candidates WHERE id = :id AND tenant_id = :tid"),
        {"id": body.candidate_id, "tid": str(tenant.id)},
    )
    candidate = result.fetchone()
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")

    row = _row_to_dict(candidate)
    keys = {row.get("record_key_a"), row.get("record_key_b")}
    if body.survivor_key not in keys:
        raise HTTPException(status_code=400, detail="survivor_key must be one of the candidate's two records.")
    if row.get("status") == "merged":
        raise HTTPException(status_code=409, detail="Candidate already merged.")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required to merge")

    # Consolidate the master records when both exist (golden-record fusion);
    # otherwise the decision is recorded and applied when golden records are built.
    from api.services.mdm_merge import MergeHeld, PairConstraintError, merge_master_records
    merged_key = (keys - {body.survivor_key}).pop()
    try:
        consolidation = await merge_master_records(db, str(tenant.id), row.get("object_type", ""),
                                                   body.survivor_key, merged_key, current_user_id(),
                                                   body.field_overrides, reason=reason)
    except MergeHeld as h:
        # No match-score row to hang a second-approver request on: refuse, and point at the reviewed path.
        await db.commit()  # keep the assessment and its audit row
        raise HTTPException(status_code=409, detail={
            "detail": "These records have open documents. Merge them from match review, where a second approver can "
                      "release the merge.", "blast": {"level": h.assessment["level"],
                                                     "risks": [r["code"] for r in h.assessment["risks"]]}})
    except PairConstraintError as e:
        raise HTTPException(status_code=409, detail=str(e))

    now = datetime.now(timezone.utc)
    await db.execute(
        text("""
            UPDATE dedup_candidates
            SET status = 'merged', survivor_key = :sk, merged_at = :now, merged_by = :mb, merge_reason = :reason
            WHERE id = :id AND tenant_id = :tid
        """),
        {
            "id": body.candidate_id, "tid": str(tenant.id),
            "sk": body.survivor_key, "now": now, "mb": current_user_id(), "reason": reason,
        },
    )

    # Create audit entry via cleaning_queue link if one exists
    queue_key = f"{row.get('record_key_a')}|{row.get('record_key_b')}"
    queue_result = await db.execute(
        text("SELECT id FROM cleaning_queue WHERE record_key = :rk AND tenant_id = :tid LIMIT 1"),
        {"rk": queue_key, "tid": str(tenant.id)},
    )
    queue_row = queue_result.fetchone()
    if queue_row:
        queue_id = str(_row_to_dict(queue_row)["id"])
        await _create_audit(
            db, tenant.id, queue_id, "applied", queue_key, row.get("object_type", ""),
            metadata={"merge": True, "survivor_key": body.survivor_key, "field_overrides": body.field_overrides,
                      "reason": reason},
        )

    # The loser's open issues close; its pending fixes move to the survivor as a linked draft batch.
    from api.services.fix_propagation import merge_handover
    ot, uid, label = row.get("object_type", ""), current_user_id(), current_user_label()
    handover = await db.run_sync(lambda s: merge_handover(s, str(tenant.id), ot, body.survivor_key, str(merged_key),
                                                          uid, label))

    mark_work_changed(db, tenant.id)
    await db.commit()

    return {
        "id": body.candidate_id,
        "status": "merged",
        "handover": handover,
        "survivor_key": body.survivor_key,
        "merged_at": now.isoformat(),
        "merge_reason": reason,
        "consolidated": consolidation,
    }
