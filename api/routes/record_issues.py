"""Record issues — the steward work list: one row per failing SAP record per check,
tracked across runs (auto-resolved when a later run shows the record passing,
re-opened when it fails again). See api/services/record_issues.py.
"""

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import fix_sheet as fs
from api.services.branded_xlsx import ROW_CAP, ColumnSpec, SheetSpec, build_workbook, csv_response, xlsx_filename, xlsx_response
from api.services.rbac import current_user_id, current_user_label, has_permission, require_any_permission, require_permission
from api.services.version_status import finished_sql

router = APIRouter(prefix="/api/v1/issues", tags=["issues"])

Status = Literal["open", "in_progress", "waiting_sap", "waiting_requester", "accepted", "resolved"]
# accepted = a signed-off exception (risk accepted / false positive) → needs `approve`
_RESOLUTIONS = {"accepted": {"accepted_risk", "false_positive"}, "resolved": {"fixed_in_source"}}


class BulkUpdate(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=5000)
    status: Optional[Status] = None
    resolution: Optional[str] = None
    assigned_to: Optional[str] = None   # user id, or "" to unassign
    note: Optional[str] = None


class CommentBody(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class IssueRow(BaseModel):
    """One row of _SELECT, with uuids and timestamps as strings (see _row)."""
    id: Optional[str] = None  # NOT NULL in the table; defaulted so a partial row (tests) still serialises
    scope: str
    module: Optional[str] = None
    check_id: str
    record_key: str
    grain: Optional[str] = None
    severity: Optional[str] = None
    status: Optional[str] = None
    resolution: Optional[str] = None
    assigned_to: Optional[str] = None
    assignee_email: Optional[str] = None
    first_seen_version: Optional[str] = None
    last_seen_version: Optional[str] = None
    resolved_version: Optional[str] = None
    first_seen_at: Optional[str] = None
    last_seen_at: Optional[str] = None
    resolved_at: Optional[str] = None
    reopened_count: Optional[int] = None
    priority: Optional[int] = None
    assigned_team_id: Optional[str] = None
    acknowledged_at: Optional[str] = None
    due_at: Optional[str] = None
    ack_due_at: Optional[str] = None
    risk_at: Optional[str] = None
    sla_state: Optional[str] = None
    sla_paused_at: Optional[str] = None
    snoozed_until: Optional[str] = None
    snooze_reason: Optional[str] = None
    message: Optional[str] = None
    field: Optional[str] = None


class IssueList(BaseModel):
    total: int
    counts: dict[str, int]
    items: list[IssueRow]


class IssueEventOut(BaseModel):
    action: str
    from_value: Optional[str] = None
    to_value: Optional[str] = None
    note: Optional[str] = None
    user_label: Optional[str] = None
    version_id: Optional[str] = None
    created_at: Optional[str] = None


class IssueRunOut(BaseModel):
    version_id: str
    run_at: Optional[str] = None
    failing: bool


class IssueDetail(BaseModel):
    issue: IssueRow
    events: list[IssueEventOut]
    runs: list[IssueRunOut]


class BulkUpdateOut(BaseModel):
    updated: int


class OkOut(BaseModel):
    ok: bool


def _where(status, module, check_id, severity, assigned_to, scope, search, request,
           version_id: Optional[uuid.UUID] = None) -> tuple[str, dict]:
    where, p = ["1=1"], {}
    for col, val in (("status", status), ("module", module), ("check_id", check_id),
                     ("severity", severity), ("scope", scope)):
        if val:
            where.append(f"ri.{col} = :{col}")
            p[col] = val
    if assigned_to == "unassigned":
        where.append("ri.assigned_to IS NULL")
    elif assigned_to:
        where.append("ri.assigned_to = CAST(:assignee AS uuid)")
        p["assignee"] = current_user_id(request) if assigned_to == "me" else assigned_to
    if search:
        where.append("ri.record_key ILIKE :q")
        p["q"] = f"%{search}%"
    if version_id:
        # issues whose record failed this check in that version
        where.append("EXISTS (SELECT 1 FROM finding_records fr WHERE fr.version_id = CAST(:version_id AS uuid) "
                     "AND fr.check_id = ri.check_id AND fr.record_key = ri.record_key)")
        p["version_id"] = str(version_id)
    return " AND ".join(where), p


_SELECT = """
    SELECT ri.id, ri.scope, ri.module, ri.check_id, ri.record_key, ri.grain, ri.severity, ri.status,
           ri.resolution, ri.assigned_to, u.email AS assignee_email, ri.first_seen_version,
           ri.last_seen_version, ri.resolved_version, ri.first_seen_at, ri.last_seen_at, ri.resolved_at,
           ri.reopened_count, ri.priority, ri.assigned_team_id, ri.acknowledged_at, ri.due_at, ri.ack_due_at,
           ri.risk_at, ri.sla_state, ri.sla_paused_at, ri.snoozed_until, ri.snooze_reason,
           f.details->>'message' AS message, f.details->>'field_checked' AS field
      FROM record_issues ri
      LEFT JOIN users u ON u.id = ri.assigned_to
      LEFT JOIN findings f ON f.version_id = ri.last_seen_version AND f.check_id = ri.check_id
"""
_ORDER = ("ORDER BY CASE ri.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, "
          "ri.first_seen_at, ri.check_id, ri.record_key")
# Column aliases from _SELECT, in order — used to build the xlsx header row when there are no rows.
_SELECT_KEYS = [
    "id", "scope", "module", "check_id", "record_key", "grain", "severity", "status", "resolution",
    "assigned_to", "assignee_email", "first_seen_version", "last_seen_version", "resolved_version",
    "first_seen_at", "last_seen_at", "resolved_at", "reopened_count", "priority", "assigned_team_id",
    "acknowledged_at", "due_at", "ack_due_at", "risk_at", "sla_state", "sla_paused_at", "snoozed_until",
    "snooze_reason", "message", "field",
]


def _row(r) -> dict:
    return {k: (str(v) if isinstance(v, uuid.UUID) else v.isoformat() if hasattr(v, "isoformat") else v)
            for k, v in r._mapping.items()}


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


@router.get("", response_model=IssueList)
async def list_issues(
    request: Request,
    status: Optional[str] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = None,
    assigned_to: Optional[str] = Query(None, description="user id, 'me' or 'unassigned'"),
    scope: Optional[str] = None,
    search: Optional[str] = None,
    version_id: Optional[uuid.UUID] = Query(None, description="Only records failing in this version"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    await _rls(db, tenant)
    where, p = _where(status, module, check_id, severity, assigned_to, scope, search, request, version_id)
    # status counts ignore the status filter so the tabs always show every bucket; the total is read off them
    w2, p2 = _where(None, module, check_id, severity, assigned_to, scope, search, request, version_id)
    counts = dict((await db.execute(text(f"SELECT ri.status, COUNT(*) FROM record_issues ri WHERE {w2} "
                                         f"GROUP BY ri.status"), p2)).fetchall())
    total = counts.get(status, 0) if status else sum(counts.values())
    # The page is cut from record_issues alone, then joined: joining users and findings to every issue before the
    # sort took half a minute on millions of rows.
    page = f"(SELECT ri.* FROM record_issues ri WHERE {where} {_ORDER} LIMIT :limit OFFSET :offset) ri"
    rows = await db.execute(text(f"{_SELECT.replace('FROM record_issues ri', 'FROM ' + page)} {_ORDER}"),
                            {**p, "limit": limit, "offset": offset})
    return {"total": int(total), "counts": counts, "items": [_row(r) for r in rows.fetchall()]}


_MONO = ("id", "check_id", "record_key", "grain", "field")
# (key, header, help) for the work-list export: what the record holds now, what Meridian suggests, and the work state
_EXPORT_COLUMNS = [
    ("check_id", "Rule", "The rule the record fails."),
    ("message", "What is wrong", "The rule's message."),
    ("severity", "Severity", "Critical, high, medium or low."),
    ("module", "Object", "The data object the rule belongs to."),
    ("grain", "Table", "The SAP table the record sits in."),
    ("record_key", "Record key", "The SAP key of the failing record; keep unchanged."),
    ("field", "Field", "The field the rule checks."),
    ("current_value", "Current value", "The value the source system held at the last run that found the issue."),
    *fs.CONTEXT_COLUMNS,
    ("record_context", "Record context", "The record's own codes (country, company, plant, pay scale) to pick the right value."),
    ("how_to_fix", "How to fix", "The rule's instruction for this record or value."),
    ("why", "Why it matters", "What breaks in SAP while the record stays wrong."),
    ("suggested_value", "Suggested value", "Meridian's proposed correction, blank when none can be derived."),
    ("suggestion_source", "Suggestion source", "Run proposal or value suggestion."),
    ("confidence", "Confidence", "How sure the proposal is, where the run gave one."),
    ("status", "Status", "Open, in progress, resolved or accepted."),
    ("priority", "Priority", "The work priority."),
    ("assignee_email", "Assigned to", "Who works the issue."),
    ("due_at", "Due", "When the fix is due."),
    ("sla_state", "SLA", "On track, at risk or breached."),
    ("first_seen_at", "First seen", "When a run first found the issue."),
    ("last_seen_at", "Last seen", "When a run last found the issue."),
    ("reopened_count", "Reopened", "How many times the issue came back after a fix."),
    ("resolution", "Resolution", "How the issue was closed."),
    ("scope", "System", "The system the record comes from."),
    ("id", "Issue ID", "Meridian's issue ID; keep unchanged."),
]


async def _fixes(db: AsyncSession, pairs: set) -> dict:
    """value_fix_map and record_fixes per (version, check) the export touches, read once each, not per row."""
    out: dict = {}
    for vid, cid in pairs:
        row = (await db.execute(text("SELECT value_fix_map, record_fixes, rule_context FROM findings WHERE version_id = CAST(:v AS uuid) "
                                     "AND check_id = :c LIMIT 1"), {"v": vid, "c": cid})).fetchone()
        if row:
            stored = {x.get("record_key"): x for x in (row.record_fixes or []) if isinstance(x, dict)}
            out[(vid, cid)] = (row.value_fix_map or {}, stored, getattr(row, "rule_context", None) or {})
    return out


def _values(d: dict, fix: Optional[tuple]) -> dict:
    """Current value from the stored failing record; suggestion from the run's proposal, else its value map."""
    from api.services.cleaning_workbook import current_value

    fv = d.pop("field_values", None) or {}
    cur = current_value(d.get("field"), fv) if fv else ""
    vfm, stored = (fix or ({}, {}))[:2]
    st = stored.get(d.get("record_key")) or {}
    if st.get("proposed_value") not in (None, ""):
        sv, src, conf = str(st["proposed_value"]), "Run proposal", str(st.get("confidence") or "")
    else:
        raw = ((vfm.get(cur) or {}) if isinstance(vfm, dict) else {}).get("suggested_value")
        sv, src, conf = ("", "", "") if raw in (None, "") else (str(raw), "Value suggestion", "")
    return {"current_value": cur, "suggested_value": sv, "suggestion_source": src, "confidence": conf}


def _detail(d: dict, fix: Optional[tuple]) -> dict:
    """Country, record context, how to fix and why for one export row, as the fix sheet gives them
    (api/routes/work.py _sheet_detail): the finding's own rule text first, else the rule's YAML."""
    from api.routes.work import _sheet_detail

    rc = fix[2] if fix and len(fix) > 2 and isinstance(fix[2], dict) else {}
    out = _sheet_detail({"check_id": d.get("check_id"), "current_value": d.get("current_value"),
                         "context": d.pop("context", None), "rule_fix": rc.get("fix_instruction"),
                         "why_it_matters": rc.get("why_it_matters"), "sap_impact": rc.get("sap_impact")})
    return {k: out[k] for k in (*(c[0] for c in fs.CONTEXT_COLUMNS), "record_context", "how_to_fix", "why")}


@router.get("/export")
async def export_issues(
    request: Request,
    format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
    status: Optional[str] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = None,
    assigned_to: Optional[str] = None,
    scope: Optional[str] = None,
    search: Optional[str] = None,
    version_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("export")),
):
    """The work list with SAP record keys — hand to the team correcting data in SAP."""
    await _rls(db, tenant)
    where, p = _where(status, module, check_id, severity, assigned_to, scope, search, request, version_id)
    # Cap the source query at ROW_CAP + 1 so build_workbook's own truncation
    # detection fires and adds the cover note; the +1 row itself is never rendered.
    select = _SELECT.replace(
        "FROM record_issues ri",
        ", fr.field_values, fr.context FROM record_issues ri").replace(
        "LEFT JOIN users u",
        "LEFT JOIN finding_records fr ON fr.version_id = ri.last_seen_version AND fr.check_id = ri.check_id "
        "AND fr.record_key = ri.record_key\n      LEFT JOIN users u")
    rows = (await db.execute(text(f"{select} WHERE {where} {_ORDER} LIMIT :limit"), {**p, "limit": ROW_CAP + 1})).fetchall()
    dicts = [_row(r) for r in rows]
    fixes = await _fixes(db, {(d["last_seen_version"], d["check_id"]) for d in dicts if d.get("last_seen_version")})
    by_run: dict = {}
    for d in dicts:
        by_run.setdefault(d.get("last_seen_version"), []).append(d)
    for vid, ds in by_run.items():  # employee status and country for runs stored before records carried them
        if not vid:
            continue
        known = {d["record_key"]: d["context"] for d in ds if isinstance(d.get("context"), dict)}
        ctx = await fs.record_contexts(db, tenant.id, vid, [d["record_key"] for d in ds], known)
        for d in ds:
            d["context"] = ctx.get(d["record_key"]) or d.get("context")
    for d in dicts:
        fix = fixes.get((d.get("last_seen_version"), d["check_id"]))
        d.update(_values(d, fix))
        d.update(_detail(d, fix))
    # every field of the record as extracted in the run that last saw it, after the issue's own columns
    record_columns = await fs.full_records(db, tenant.id, dicts, "last_seen_version")

    columns = [ColumnSpec(key=k, header=h, kind="mono" if k in _MONO or k in ("country", "status_code") else "text",
                          muted=k in _MONO, help=hp) for k, h, hp in _EXPORT_COLUMNS] + record_columns
    if format == "csv":
        return csv_response(dicts, columns, "issues", None)

    data = build_workbook(
        tenant_name=tenant.name,
        run_label=None,
        run_id=None,
        title="Record issues export",
        sheets=[SheetSpec(title="Record issues", columns=columns, rows=dicts)],
    )
    return xlsx_response(data, xlsx_filename("issues", None))


@router.get("/{issue_id}", response_model=IssueDetail)
async def get_issue(
    issue_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    await _rls(db, tenant)
    row = (await db.execute(text(f"{_SELECT} WHERE ri.id = :id"), {"id": issue_id})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Issue not found")
    events = await db.execute(text(
        "SELECT action, from_value, to_value, note, user_label, version_id, created_at "
        "FROM record_issue_events WHERE issue_id = :id ORDER BY created_at"), {"id": issue_id})
    history = await db.execute(text(f"""
        SELECT v.id AS version_id, v.run_at, (fr.record_key IS NOT NULL) AS failing
          FROM analysis_versions v
          LEFT JOIN finding_records fr ON fr.version_id = v.id AND fr.check_id = :cid AND fr.record_key = :rk
         WHERE COALESCE(v.metadata->>'system_id', 'upload') = :scope AND {finished_sql('v.status')}
           AND EXISTS (SELECT 1 FROM findings f WHERE f.version_id = v.id AND f.check_id = :cid)
         ORDER BY v.run_at DESC LIMIT 20
    """), {"cid": row.check_id, "rk": row.record_key, "scope": row.scope})
    return {"issue": _row(row), "events": [_row(e) for e in events.fetchall()],
            "runs": [_row(h) for h in history.fetchall()]}


def required_actions(body: BulkUpdate) -> set[str]:
    """The actions a bulk change needs. Accepting an issue (accepted risk, false positive) is an approver's sign-off,
    so it needs `approve` alone (a data owner holds no `assign`); every other status change and any (re)assignment
    needs `assign`; a bare note is a comment and needs `analyse`."""
    need: set[str] = set()
    if body.status == "accepted":
        need.add("approve")
    elif body.status:
        need.add("assign")
    if body.assigned_to is not None:
        need.add("assign")
    if body.note and not body.status:  # a note on a status change is that change's reason
        need.add("analyse")
    return need


@router.post("/bulk", response_model=BulkUpdateOut)
async def bulk_update(
    body: BulkUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view")),
):
    """Change status / assignee of many issues; every change is an audited event."""
    if body.status is None and body.assigned_to is None and not body.note:
        raise HTTPException(status_code=400, detail="Nothing to change.")
    missing = [a for a in required_actions(body) if not has_permission(role, a)]
    if missing:
        raise HTTPException(status_code=403, detail=f"Your role cannot {', '.join(sorted(missing))}.")
    if body.status in _RESOLUTIONS and body.resolution not in _RESOLUTIONS[body.status]:
        raise HTTPException(status_code=400, detail=(
            f"Status '{body.status}' needs a resolution: {', '.join(sorted(_RESOLUTIONS[body.status]))}."))
    if body.resolution == "false_positive" and not (body.note or "").strip():
        raise HTTPException(status_code=400, detail="Say why it is not an issue: a false positive needs a note.")

    await _rls(db, tenant)
    ids = list(body.ids)
    who = {"uid": current_user_id(request), "label": current_user_label()}
    changed = 0
    if body.status:
        res = await db.execute(text("""
            WITH old AS (SELECT id, status FROM record_issues WHERE id = ANY(CAST(:ids AS uuid[])) FOR UPDATE),
                 upd AS (
                    UPDATE record_issues ri SET status = :st, resolution = :res, updated_at = now(),
                           acknowledged_at = COALESCE(ri.acknowledged_at, CASE WHEN :st <> 'open' THEN now() END),
                           resolved_at = CASE WHEN :st IN ('resolved', 'accepted') THEN now() END,
                           -- a steward's judgement; re-opening by hand withdraws it
                           steward_verdict = CASE WHEN :res = 'false_positive' THEN 'false_positive'
                                                  WHEN :res IS NOT NULL THEN 'real' END
                      FROM old WHERE ri.id = old.id AND old.status <> :st
                    RETURNING ri.id, old.status AS prev)
            INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, from_value, to_value, note)
            SELECT :tid, id, CAST(:uid AS uuid), :label, 'status', prev, :st, :note FROM upd
        """), {"ids": ids, "st": body.status, "res": body.resolution if body.status in _RESOLUTIONS else None,
               "tid": str(tenant.id), "note": body.note, **who})
        changed = max(changed, res.rowcount)
    if body.assigned_to is not None:
        assignee = body.assigned_to or None
        if assignee and not (await db.execute(text("SELECT 1 FROM users WHERE id = CAST(:u AS uuid)"),
                                              {"u": assignee})).scalar():
            raise HTTPException(status_code=404, detail="Assignee not found.")
        res = await db.execute(text("""
            WITH old AS (SELECT id, assigned_to FROM record_issues WHERE id = ANY(CAST(:ids AS uuid[])) FOR UPDATE),
                 upd AS (
                    UPDATE record_issues ri SET assigned_to = CAST(:a AS uuid), updated_at = now(),
                           assigned_at = now(), assigned_team_id = NULL, assigned_by_rule = NULL
                      FROM old WHERE ri.id = old.id AND old.assigned_to IS DISTINCT FROM CAST(:a AS uuid)
                    RETURNING ri.id, old.assigned_to AS prev)
            INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, from_value, to_value, note)
            SELECT :tid, id, CAST(:uid AS uuid), :label, 'assign', CAST(prev AS text), :a, :note FROM upd
        """), {"ids": ids, "a": assignee, "tid": str(tenant.id), "note": body.note, **who})
        changed = max(changed, res.rowcount)
    if body.note and body.status is None and body.assigned_to is None:
        res = await db.execute(text("""
            INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, note)
            SELECT :tid, id, CAST(:uid AS uuid), :label, 'comment', :note
              FROM record_issues WHERE id = ANY(CAST(:ids AS uuid[]))
        """), {"ids": ids, "tid": str(tenant.id), "note": body.note, **who})
        changed = res.rowcount
    if body.status or body.assigned_to:
        from api.services import triage
        tid = str(tenant.id)
        await db.run_sync(lambda s: (triage.sync_pause(s, tid, "issue", ids), triage.apply_sla(s, tid, "issue", ids)))
    if changed and (body.status or body.assigned_to is not None):
        from api.services import worklist
        await db.run_sync(lambda s: worklist.refresh_issues(s, str(tenant.id), ids))
    await db.commit()
    return {"updated": changed}


@router.post("/{issue_id}/comments", response_model=OkOut)
async def add_comment(
    issue_id: uuid.UUID,
    body: CommentBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    # Process owners (run_process_discovery) comment on issues blocking their process.
    _perm: str = Depends(require_any_permission("analyse", "run_process_discovery")),
):
    await _rls(db, tenant)
    res = await db.execute(text("""
        INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, note)
        SELECT :tid, id, CAST(:uid AS uuid), :label, 'comment', :note FROM record_issues WHERE id = :id
    """), {"tid": str(tenant.id), "id": issue_id, "uid": current_user_id(request),
           "label": current_user_label(), "note": body.body})
    if not res.rowcount:
        raise HTTPException(status_code=404, detail="Issue not found")
    await db.commit()
    return {"ok": True}
