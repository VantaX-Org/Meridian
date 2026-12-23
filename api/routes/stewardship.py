"""Stewardship workbench API endpoints.

GET  /api/v1/stewardship                — list queue items with filters
GET  /api/v1/stewardship/{id}           — single queue item with source context
PUT  /api/v1/stewardship/{id}/assign    — assign to a steward (user_id null releases it)
PUT  /api/v1/stewardship/{id}/resolve   — resolve (approve/reject) an item
PUT  /api/v1/stewardship/{id}/escalate  — escalate an item
POST /api/v1/stewardship/handoff        — hand one blocking rule to a steward (handoff_rule)
GET  /api/v1/stewardship/handoff/stewards — who a rule can be handed to (users who can fix)
POST /api/v1/stewardship/bulk-approve   — bulk approve high-confidence items
GET  /api/v1/stewardship/metrics        — steward productivity metrics
"""

import uuid as uuid_mod
from datetime import date, datetime, time, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import app_links
from api.services.cleansing_mode import object_threshold
from api.services.notifications import create_notification
from api.services.rbac import (actions_for, current_user_id, current_user_label, dev_role_override,
                               has_permission, require_permission, scope_from_path, user_grants)


def sees_steward_breakdown(role: str) -> bool:
    """Per-steward stats: manage_rules holders (admin, steward and their personas), never ai_reviewer."""
    return has_permission(role, "manage_rules")

router = APIRouter(prefix="/api/v1", tags=["stewardship"])

# Enforce UUID format on {item_id} params so FastAPI doesn't match literal
# routes like /stewardship/metrics or /stewardship/bulk-approve through
# the UUID-typed handler (which would 500 inside asyncpg's bind step).
_UUID_RE = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


# ── Request/Response models ──────────────────────────────────────────────────


class QueueItemOut(BaseModel):
    id: str
    tenant_id: str
    item_type: str
    source_id: str
    domain: str
    priority: int
    due_at: Optional[str] = None
    assigned_to: Optional[str] = None
    status: str
    sla_hours: Optional[int] = None
    created_at: str
    updated_at: str
    ai_recommendation: Optional[str] = None
    ai_confidence: Optional[float] = None
    assigned_team_id: Optional[str] = None
    acknowledged_at: Optional[str] = None
    resolved_at: Optional[str] = None
    ack_due_at: Optional[str] = None
    sla_state: Optional[str] = None
    sla_paused_at: Optional[str] = None
    snoozed_until: Optional[str] = None
    snooze_reason: Optional[str] = None
    #: What an exception task is about, read from its exception (and the finding it links): the inbox names the
    #: task by them ("Material description is missing in Material master") instead of a bare "Exception".
    source_title: Optional[str] = None
    source_check_id: Optional[str] = None
    source_module: Optional[str] = None


class QueueListResponse(BaseModel):
    items: list[QueueItemOut]
    total: int


class AssignBody(BaseModel):
    # Required, but may be null: an explicit null releases the task back to the unassigned pool.
    user_id: Optional[str] = Field(..., description="steward user id, or null to release")


class AssignOut(BaseModel):
    id: str
    status: str
    assigned_to: Optional[str] = None


class ResolveOut(BaseModel):
    id: str
    status: str
    action: str


class EscalateOut(BaseModel):
    id: str
    status: str


class ResolveBody(BaseModel):
    action: str = Field(..., description="approve | reject")
    notes: Optional[str] = None
    confirm_open_documents: bool = Field(False, description="Under MERIDIAN_BLAST_GATE=enforce: the approver has read the "
                                         "open documents of a golden-record write-back (or that they could not be checked).")


class BulkApproveBody(BaseModel):
    item_ids: list[str]
    min_confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="empty = the item's object threshold")


class BulkApproveResponse(BaseModel):
    approved: int
    history_rows_created: int


class MetricsResponse(BaseModel):
    items_by_type: dict[str, int]
    items_by_status: dict[str, int]
    avg_resolution_hours_by_type: dict[str, float]
    backlog_total: int
    #: open, in-progress and escalated tasks past their due date (or created + SLA hours), as the inbox counts them
    overdue_count: int = 0
    sla_compliance_rate: float
    ai_acceptance_rate: Optional[float] = None
    steward_breakdown: Optional[list[dict]] = None


# ── Helpers ──────────────────────────────────────────────────────────────────


def _row_to_item(row) -> QueueItemOut:
    """Convert a database row to a QueueItemOut, respecting column order."""
    return QueueItemOut(
        id=str(row[0]),
        tenant_id=str(row[1]),
        item_type=row[2],
        source_id=str(row[3]),
        domain=row[4],
        priority=row[5],
        due_at=row[6].isoformat() if row[6] else None,
        assigned_to=str(row[7]) if row[7] else None,
        status=row[8],
        sla_hours=row[9],
        created_at=row[10].isoformat() if row[10] else "",
        updated_at=row[11].isoformat() if row[11] else "",
        ai_recommendation=row[12],
        ai_confidence=float(row[13]) if row[13] is not None else None,
        **{k: (str(v) if isinstance(v, uuid_mod.UUID) else v.isoformat() if hasattr(v, "isoformat") else v)
           for k, v in zip(_TRIAGE_COLS, row[14:])},
    )


QUEUE_COLUMNS = (
    "id, tenant_id, item_type, source_id, domain, priority, due_at, "
    "assigned_to, status, sla_hours, created_at, updated_at, "
    "ai_recommendation, ai_confidence, assigned_team_id, acknowledged_at, resolved_at, ack_due_at, "
    "sla_state, sla_paused_at, snoozed_until, snooze_reason"
)
_TRIAGE_COLS = ("assigned_team_id", "acknowledged_at", "resolved_at", "ack_due_at", "sla_state", "sla_paused_at",
                "snoozed_until", "snooze_reason")


def exception_source_module(linked_module: Optional[str], affected_records: object, exc_type: Optional[str],
                            category: Optional[str]) -> Optional[str]:
    """The SAP object an exception is about: its linked finding's module, else the first object its SAP signal
    names (``affected_records.modules``), else a custom business rule's object type (its category). The same
    order the inbox reads an exception it has loaded in full (frontend/app/(app)/inbox/task-source.ts)."""
    if linked_module:
        return linked_module
    if isinstance(affected_records, dict):
        modules = affected_records.get("modules")
        if isinstance(modules, list):
            first = next((m for m in modules if isinstance(m, str) and m.strip()), None)
            if first:
                return first
    if exc_type == "custom_business" and category:
        return category
    return None


def apply_exception_sources(items: list[QueueItemOut], sources: dict[str, dict]) -> list[QueueItemOut]:
    """Copy each exception task's title, check and object from its exception (by ``source_id``) onto the task."""
    for item in items:
        src = sources.get(item.source_id) if item.item_type == "exception" else None
        if src:
            item.source_title = (src.get("title") or "").strip() or None
            item.source_check_id = src.get("check_id") or None
            item.source_module = src.get("module") or None
    return items


async def _exception_sources(db: AsyncSession, tid: str, ids: list[str]) -> dict[str, dict]:
    """Title, check and object of the given exceptions, by id. Best effort: a failed read names no task."""
    if not ids:
        return {}
    try:
        # A savepoint, so a failed read leaves the request's transaction usable.
        async with db.begin_nested():
            rows = (await db.execute(text("""
                SELECT e.id::text, e.title, e.type, e.category, e.affected_records, f.check_id, f.module
                  FROM exceptions e
                  LEFT JOIN findings f ON f.id = e.linked_finding_id AND f.tenant_id = e.tenant_id
                 WHERE e.tenant_id = :tid AND e.id::text = ANY(:ids)"""), {"tid": tid, "ids": ids})).fetchall()
    except Exception:  # noqa: BLE001 — naming is a nicety; the list itself must still load
        return {}
    return {
        r[0]: {"title": r[1], "check_id": r[5], "module": exception_source_module(r[6], r[4], r[2], r[3])}
        for r in rows
    }


async def _resolve_user_id(db: AsyncSession, tenant: Tenant, request: Request) -> str:
    # Use local auth user ID if available, else generate dev user
    local_user_id = getattr(request.state, "local_user_id", None)
    if local_user_id:
        return str(local_user_id)
    return str(uuid_mod.uuid5(uuid_mod.NAMESPACE_DNS, f"dev-user-{tenant.id}"))


async def _get_user_role(db: AsyncSession, tenant: Tenant, request: Request) -> str:
    """Resolve user role for fine-grained access checks."""
    dev_role = dev_role_override(request)
    if dev_role:
        return dev_role
    # Use local auth user ID to look up role
    local_user_id = getattr(request.state, "local_user_id", None)
    if local_user_id:
        result = await db.execute(
            text("SELECT role FROM users WHERE id = :uid AND tenant_id = :tid"),
            {"uid": local_user_id, "tid": str(tenant.id)},
        )
        row = result.fetchone()
        if row:
            return row[0]
    return "analyst"


# ── GET /stewardship — list with filters ─────────────────────────────────────


@router.get("/stewardship", response_model=QueueListResponse)
async def list_queue_items(
    request: Request,
    item_type: Optional[str] = None,
    domain: Optional[str] = None,
    status: str = "open",
    assigned_to: Optional[str] = None,
    priority: Optional[int] = None,
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """List stewardship queue items with optional filters."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    role = await _get_user_role(db, tenant, request)

    where_clauses = ["sq.tenant_id = :tid", "sq.status = :status"]
    params: dict = {"tid": str(tenant.id), "status": status}

    if item_type:
        where_clauses.append("sq.item_type = :item_type")
        params["item_type"] = item_type
    if domain:
        where_clauses.append("sq.domain = :domain")
        params["domain"] = domain
    if assigned_to:
        where_clauses.append("sq.assigned_to = CAST(:assigned_to AS uuid)")
        # "me" is the caller, the same word the Work queue takes
        who = current_user_id(request) if assigned_to == "me" else assigned_to
        try:
            params["assigned_to"] = str(uuid_mod.UUID(str(who)))
        except ValueError:
            raise HTTPException(status_code=422, detail="assigned_to is a user id or me.") from None
    if priority is not None:
        where_clauses.append("sq.priority = :priority")
        params["priority"] = priority

    where_sql = " AND ".join(where_clauses)

    # Strip AI fields for users without view_ai_confidence permission
    if has_permission(role, "view_ai_confidence"):
        select_cols = QUEUE_COLUMNS
    else:
        select_cols = QUEUE_COLUMNS.replace("ai_recommendation", "NULL as ai_recommendation").replace(
            "ai_confidence", "NULL as ai_confidence"
        )

    # Count total
    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM stewardship_queue sq WHERE {where_sql}"),
        params,
    )
    total = count_result.scalar() or 0

    # Fetch page
    result = await db.execute(
        text(
            f"SELECT {select_cols} FROM stewardship_queue sq "
            f"WHERE {where_sql} "
            f"ORDER BY sq.priority ASC, sq.due_at ASC NULLS LAST "
            f"LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": limit, "offset": offset},
    )
    rows = result.fetchall()
    items = [_row_to_item(r) for r in rows]
    exc_ids = [i.source_id for i in items if i.item_type == "exception"]
    apply_exception_sources(items, await _exception_sources(db, str(tenant.id), exc_ids))

    return QueueListResponse(
        items=items,
        total=total,
    )


# ── GET /stewardship/metrics ─────────────────────────────────────────────────


@router.get("/stewardship/metrics", response_model=MetricsResponse)
async def get_stewardship_metrics(
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """Steward productivity dashboard metrics.

    ai_reviewer sees AI Acceptance Rate and proposed rules count,
    but NOT individual steward breakdown.
    """
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))
    tid = str(tenant.id)

    role = await _get_user_role(db, tenant, request)

    # Items by type
    result = await db.execute(
        text("SELECT item_type, COUNT(*) FROM stewardship_queue WHERE tenant_id = :tid GROUP BY item_type"),
        {"tid": tid},
    )
    items_by_type = {r[0]: r[1] for r in result.fetchall()}

    # Items by status
    result = await db.execute(
        text("SELECT status, COUNT(*) FROM stewardship_queue WHERE tenant_id = :tid GROUP BY status"),
        {"tid": tid},
    )
    items_by_status = {r[0]: r[1] for r in result.fetchall()}

    # Backlog
    result = await db.execute(
        text("SELECT COUNT(*) FROM stewardship_queue WHERE tenant_id = :tid AND status IN ('open', 'in_progress')"),
        {"tid": tid},
    )
    backlog_total = result.scalar() or 0

    # Overdue: the inbox's rule (lib slaOf), over every waiting task rather than the rows a page has loaded
    result = await db.execute(
        text("""
            SELECT COUNT(*) FROM stewardship_queue
            WHERE tenant_id = :tid AND status IN ('open', 'in_progress', 'escalated')
              AND COALESCE(due_at, created_at + make_interval(hours => sla_hours)) < now()
        """),
        {"tid": tid},
    )
    overdue_count = result.scalar() or 0

    # Avg resolution time by type
    result = await db.execute(
        text("""
            SELECT item_type,
                AVG(EXTRACT(EPOCH FROM (updated_at - created_at)) / 3600) as avg_hours
            FROM stewardship_queue
            WHERE tenant_id = :tid AND status = 'resolved'
            GROUP BY item_type
        """),
        {"tid": tid},
    )
    avg_resolution = {r[0]: round(float(r[1]), 1) for r in result.fetchall()}

    # SLA compliance rate
    result = await db.execute(
        text("""
            SELECT
                COUNT(*) FILTER (WHERE status = 'resolved' AND (due_at IS NULL OR updated_at <= due_at)) as on_time,
                COUNT(*) FILTER (WHERE status = 'resolved') as total_resolved
            FROM stewardship_queue
            WHERE tenant_id = :tid
        """),
        {"tid": tid},
    )
    sla_row = result.fetchone()
    on_time = sla_row[0] or 0 if sla_row else 0
    total_resolved = sla_row[1] or 0 if sla_row else 0
    sla_compliance = round(on_time / total_resolved, 3) if total_resolved > 0 else 1.0

    # AI Acceptance Rate — visible to admin, steward, ai_reviewer
    ai_acceptance_rate = None
    if has_permission(role, "view_ai_confidence"):
        result = await db.execute(
            text("""
                SELECT
                    COUNT(*) FILTER (WHERE ai_recommendation IS NOT NULL) as with_ai,
                    COUNT(*) FILTER (WHERE ai_recommendation IS NOT NULL AND status = 'resolved') as ai_followed
                FROM stewardship_queue
                WHERE tenant_id = :tid
            """),
            {"tid": tid},
        )
        ai_row = result.fetchone()
        with_ai = ai_row[0] or 0 if ai_row else 0
        ai_followed = ai_row[1] or 0 if ai_row else 0
        ai_acceptance_rate = round(ai_followed / with_ai, 3) if with_ai > 0 else None

    # Steward breakdown — NOT visible to ai_reviewer
    steward_breakdown = None
    if sees_steward_breakdown(role):
        result = await db.execute(
            text("""
                SELECT
                    sq.assigned_to::text as user_id,
                    COALESCE(MAX(u.name), sq.assigned_to::text, 'Unassigned') as steward_name,
                    COUNT(*) FILTER (WHERE sq.status = 'resolved') as resolved,
                    COUNT(*) as total,
                    AVG(EXTRACT(EPOCH FROM (sq.updated_at - sq.created_at)) / 3600)
                        FILTER (WHERE sq.status = 'resolved') as avg_hours,
                    COUNT(*) FILTER (WHERE sq.status IN ('open', 'in_progress', 'escalated')) as open,
                    COUNT(*) FILTER (WHERE sq.status IN ('open', 'in_progress', 'escalated')
                        AND COALESCE(sq.due_at, sq.created_at + make_interval(hours => sq.sla_hours)) < now()) as overdue
                FROM stewardship_queue sq
                LEFT JOIN users u ON u.id = sq.assigned_to
                WHERE sq.tenant_id = :tid
                  AND sq.created_at >= now() - interval '30 days'
                GROUP BY sq.assigned_to
                ORDER BY resolved DESC
            """),
            {"tid": tid},
        )
        # user_id, name, open, resolved and overdue are what the Stewardship screen's By steward table reads;
        # steward_name, total and avg_resolution_hours stay for older callers.
        steward_breakdown = [
            {
                "user_id": r[0] or "unassigned",
                "name": r[1],
                "steward_name": r[1],
                "resolved": r[2],
                "total": r[3],
                "avg_resolution_hours": round(float(r[4]), 1) if r[4] else None,
                "open": r[5],
                "overdue": r[6],
            }
            for r in result.fetchall()
        ]

    return MetricsResponse(
        items_by_type=items_by_type,
        items_by_status=items_by_status,
        avg_resolution_hours_by_type=avg_resolution,
        backlog_total=backlog_total,
        overdue_count=overdue_count,
        sla_compliance_rate=sla_compliance,
        ai_acceptance_rate=ai_acceptance_rate,
        steward_breakdown=steward_breakdown,
    )


# ── GET /stewardship/{id} — single item with context ────────────────────────


@router.get("/stewardship/{item_id}", response_model=QueueItemOut)
async def get_queue_item(
    item_id: Annotated[str, Path(pattern=_UUID_RE)],
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view", scope=scope_from_path)),
):
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    role = await _get_user_role(db, tenant, request)
    if has_permission(role, "view_ai_confidence"):
        select_cols = QUEUE_COLUMNS
    else:
        select_cols = QUEUE_COLUMNS.replace("ai_recommendation", "NULL as ai_recommendation").replace(
            "ai_confidence", "NULL as ai_confidence"
        )

    result = await db.execute(
        text(f"SELECT {select_cols} FROM stewardship_queue sq WHERE sq.id = :id AND sq.tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Queue item not found")

    item = _row_to_item(row)
    if item.item_type == "exception":
        apply_exception_sources([item], await _exception_sources(db, str(tenant.id), [item.source_id]))
    return item


# ── Rule hand-off (process owner -> steward) ─────────────────────────────────
#
# A process analyst can see a rule blocking a process but not fix it, and holds no `assign` over the inbox.
# handoff_rule lets them create exactly one task: an exception tracking the rule, assigned to a user who can fix
# (holds `apply`), with their note as its first comment and their due date as its deadline. Every `assign`
# holder (leads, stewards, admins) holds handoff_rule too.

_SEV_PRIORITY = {"critical": 1, "high": 2, "medium": 3, "low": 4}


def can_fix(role: str) -> bool:
    """A hand-off target: a user whose role may apply fixes."""
    return has_permission(role, "apply")


async def user_can_fix(db: AsyncSession, tenant_id: uuid_mod.UUID, user_id: str, role: str,
                       module: Optional[str] = None) -> bool:
    """A hand-off target: users.role or any role grant (built-in or custom, scoped or not) holds `apply`.

    With ``module`` only grants covering that module count; the system is not known at hand-off,
    so a grant scoped to one system still counts.
    """
    for key, scope in await user_grants(db, tenant_id, user_id, role):
        if module is not None and scope.module is not None and scope.module != module:
            continue
        if "apply" in await actions_for(key, tenant_id, db):
            return True
    return False


class HandoffBody(BaseModel):
    check_id: str = Field(..., min_length=1, max_length=128)
    module: str = Field(..., min_length=1, max_length=64, description="the object (module) the rule runs on")
    assignee_id: uuid_mod.UUID
    note: str = Field(..., min_length=1, max_length=2000)
    due_date: date
    version_id: Optional[uuid_mod.UUID] = None
    finding_id: Optional[uuid_mod.UUID] = None
    #: where the rule blocks, for the task title: an L1 process name or a step
    process: Optional[str] = Field(None, max_length=200)
    field: Optional[str] = Field(None, max_length=128)


class HandoffOut(BaseModel):
    task_id: str
    exception_id: str
    assigned_to: str
    due_at: str


class StewardOut(BaseModel):
    id: str
    name: Optional[str] = None
    email: str
    role: str


@router.get("/stewardship/handoff/stewards", response_model=list[StewardOut])
async def handoff_stewards(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("handoff_rule")),
) -> list[StewardOut]:
    """Active users a blocking rule can be handed to: those who can fix (no admin rights needed to list them)."""
    await db.execute(text(f"SET app.tenant_id = '{str(tenant.id)}'"))
    rows = await db.execute(text("SELECT id, name, email, role FROM users WHERE tenant_id = :tid AND is_active "
                                 "ORDER BY name, email"), {"tid": str(tenant.id)})
    return [StewardOut(id=str(r[0]), name=r[1], email=r[2], role=r[3]) for r in rows.fetchall()
            if await user_can_fix(db, tenant.id, str(r[0]), r[3])]


@router.post("/stewardship/handoff", response_model=HandoffOut, status_code=201)
async def handoff_rule(
    body: HandoffBody,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("handoff_rule")),
) -> HandoffOut:
    """Hand one blocking rule to a steward: an exception on the rule plus its inbox task, both assigned."""
    tid = str(tenant.id)
    await db.execute(text(f"SET app.tenant_id = '{tid}'"))
    if body.due_date < datetime.now(timezone.utc).date():
        raise HTTPException(status_code=422, detail="The due date is in the past")
    who = (await db.execute(text("SELECT role, is_active FROM users WHERE id = :u AND tenant_id = :tid"),
                            {"u": str(body.assignee_id), "tid": tid})).fetchone()
    if not who or not who[1] or not await user_can_fix(db, tenant.id, str(body.assignee_id), who[0], body.module):
        raise HTTPException(status_code=422, detail="Hand the rule to an active user who can fix data")

    # The finding the task tracks: the one named, else the rule's finding on that object in that run.
    finding = None
    if body.finding_id or body.version_id:
        sql = ("SELECT id, severity FROM findings WHERE tenant_id = :tid AND "
               + ("id = :f" if body.finding_id else "version_id = :v AND check_id = :c AND module = :m")
               + " LIMIT 1")
        finding = (await db.execute(text(sql), {"tid": tid, "f": str(body.finding_id), "v": str(body.version_id),
                                                "c": body.check_id, "m": body.module})).fetchone()
        if body.finding_id and not finding:
            raise HTTPException(status_code=404, detail="Finding not found")
    severity = finding[1] if finding and finding[1] in _SEV_PRIORITY else "high"
    due_at = datetime.combine(body.due_date, time(23, 59, 59), tzinfo=timezone.utc)
    where = f" blocks {body.process}" if body.process else f" fails on {body.module}"
    title = f"Hand-off: {body.check_id}{where}"
    author = current_user_label()
    exc_id, task_id = str(uuid_mod.uuid4()), str(uuid_mod.uuid4())

    await db.execute(text("""
        INSERT INTO exceptions (id, tenant_id, type, category, severity, status, title, description,
            assigned_to, escalation_tier, sla_deadline, created_at, linked_finding_id, source_reference)
        VALUES (:id, :tid, 'dq_rule', :module, :sev, 'investigating', :title, :note,
            CAST(:assignee AS uuid), 1, :due, now(), CAST(:finding AS uuid), :ref)
    """), {"id": exc_id, "tid": tid, "module": body.module, "sev": severity, "title": title, "note": body.note,
           "assignee": str(body.assignee_id), "due": due_at, "finding": str(finding[0]) if finding else None,
           "ref": f"{body.version_id}:{body.check_id}" if body.version_id else body.check_id})
    await db.execute(text("""
        INSERT INTO exception_comments (id, exception_id, tenant_id, user_name, text, created_at)
        VALUES (gen_random_uuid(), :eid, :tid, :who, :txt, now())
    """), {"eid": exc_id, "tid": tid, "who": author,
           "txt": f"Handed over by {author}" + (f" ({body.field})" if body.field else "") + f": {body.note}"})
    # The task carries the chosen due date as its clock: sla_started_at is set so apply_sla leaves it alone.
    await db.execute(text("""
        INSERT INTO stewardship_queue (id, tenant_id, item_type, source_id, domain, priority, due_at, assigned_to,
            status, assigned_at, sla_started_at, sla_state)
        VALUES (:id, :tid, 'exception', :src, :module, :prio, :due, CAST(:assignee AS uuid), 'in_progress',
            now(), now(), 'on_track')
        ON CONFLICT DO NOTHING
    """), {"id": task_id, "tid": tid, "src": exc_id, "module": body.module, "prio": _SEV_PRIORITY[severity],
           "due": due_at, "assignee": str(body.assignee_id)})
    await create_notification(tid, str(body.assignee_id), "assignment", f"Handed to you: {body.check_id}",
                              body.note[:200], app_links.work(assigned="me"), db)
    await db.commit()
    return HandoffOut(task_id=task_id, exception_id=exc_id, assigned_to=str(body.assignee_id),
                      due_at=due_at.isoformat())


# ── PUT /stewardship/{id}/assign ─────────────────────────────────────────────


@router.put("/stewardship/{item_id}/assign", response_model=AssignOut)
async def assign_queue_item(
    item_id: Annotated[str, Path(pattern=_UUID_RE)],
    body: AssignBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    if body.user_id is None:
        return await _release_queue_item(db, str(tenant.id), item_id)

    try:
        assignee = str(uuid_mod.UUID(body.user_id))
    except ValueError:
        raise HTTPException(status_code=422, detail="Assign the task to an active user of this tenant")
    if not (await db.execute(text("SELECT 1 FROM users WHERE id = :u AND tenant_id = :t AND is_active"),
                             {"u": assignee, "t": str(tenant.id)})).scalar():
        raise HTTPException(status_code=422, detail="Assign the task to an active user of this tenant")

    result = await db.execute(
        text("UPDATE stewardship_queue SET assigned_to = :uid, status = 'in_progress', updated_at = now(), assigned_at = now(), assigned_team_id = NULL, assigned_by_rule = NULL WHERE id = :id AND tenant_id = :tid RETURNING id"),
        {"uid": body.user_id, "id": item_id, "tid": str(tenant.id)},
    )
    if not result.fetchone():
        raise HTTPException(status_code=404, detail="Queue item not found")

    from api.services.triage import apply_sla
    tid = str(tenant.id)
    await db.run_sync(lambda s: apply_sla(s, tid, "queue", [item_id]))
    await create_notification(tid, body.user_id, "assignment", "A task was assigned to you",
                              "Open your work to start on it.", app_links.work(assigned="me"), db)
    await db.commit()
    return {"id": item_id, "status": "in_progress", "assigned_to": body.user_id}


async def _release_queue_item(db: AsyncSession, tid: str, item_id: str) -> dict:
    """Clear owner and team; a claimed (in_progress) task goes back to open. assigned_at stays set so
    the auto-assign sweep, which only routes never-assigned items, does not hand it straight back.
    The SLA clock keeps running: the task is still due, it only lost its owner."""
    row = (await db.execute(
        text("""
            UPDATE stewardship_queue SET assigned_to = NULL, assigned_team_id = NULL, assigned_by_rule = NULL,
                   status = CASE WHEN status = 'in_progress' THEN 'open' ELSE status END, updated_at = now()
             WHERE id = :id AND tenant_id = :tid AND status NOT IN ('resolved', 'accepted')
            RETURNING status"""),
        {"id": item_id, "tid": tid},
    )).fetchone()
    if not row:
        exists = (await db.execute(text("SELECT 1 FROM stewardship_queue WHERE id = :id AND tenant_id = :tid"),
                                   {"id": item_id, "tid": tid})).scalar()
        if not exists:
            raise HTTPException(status_code=404, detail="Queue item not found")
        raise HTTPException(status_code=409, detail="A closed task cannot be released")
    await db.commit()
    return {"id": item_id, "status": row[0], "assigned_to": None}


# ── PUT /stewardship/{id}/resolve ────────────────────────────────────────────


#: A task the inbox still lists (and the shell badge counts); anything else is closed.
_OPEN_STATUSES = ("open", "in_progress", "escalated")

@router.put("/stewardship/{item_id}/resolve", response_model=ResolveOut)
async def resolve_queue_item(
    item_id: Annotated[str, Path(pattern=_UUID_RE)],
    body: ResolveBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    """Resolve a queue item — approve or reject.

    ai_reviewer role CANNOT resolve data actions (HTTP 403).
    """
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    role = await _get_user_role(db, tenant, request)
    if role == "ai_reviewer":
        raise HTTPException(
            status_code=403,
            detail="AI Reviewer role cannot approve data actions. Contact a Steward or Admin.",
        )

    if body.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'")

    # Fetch the queue item
    result = await db.execute(
        text(f"SELECT {QUEUE_COLUMNS} FROM stewardship_queue WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Queue item not found")

    item = _row_to_item(row)
    # Already closed (resolved elsewhere, or a stale write-back closed by an earlier attempt): nothing to decide,
    # and the source record must not be touched again.
    if item.status not in _OPEN_STATUSES:
        raise HTTPException(status_code=409, detail="This task is already closed; nothing was changed.")
    if item.item_type == "golden_writeback":
        # An SAP write: the same four-eyes decision as POST /master-records/{id}/writeback/approve,
        # with the real authenticated user (never the dev fallback id).
        from api.routes.writeback import _require_user
        from api.services import golden_writeback as gw
        decider = _require_user(request)
        if body.action == "approve":
            from api.routes.golden_writeback import blast_confirm_gate
            await blast_confirm_gate(db, str(tenant.id), item.source_id, decider, body.confirm_open_documents)
        try:
            rid = await gw.decide(db, str(tenant.id), item.source_id, body.action, decider)
        except gw.DecisionError as e:
            await db.rollback()
            raise HTTPException(status_code=e.status, detail=e.detail) from None
        await db.commit()
        if body.action == "approve":
            gw.enqueue(rid, str(tenant.id), "apply")
        return {"id": item_id, "status": "resolved", "action": body.action}
    user_id = await _resolve_user_id(db, tenant, request)

    # Apply the resolution to the source record
    try:
        await _apply_source_action(db, item, body.action, user_id, body.notes)
    except HTTPException as e:
        if e.status_code == 409 and item.item_type == "writeback_approval":
            # Close the stale task so the inbox stops offering it, then report the conflict.
            await db.execute(
                text("UPDATE stewardship_queue SET status = 'resolved', updated_at = now(), resolved_at = now() "
                     "WHERE id = :id AND tenant_id = :tid AND status IN ('open', 'in_progress', 'escalated')"),
                {"id": item_id, "tid": str(tenant.id)},
            )
            await db.commit()
        raise

    # Mark queue item resolved
    await db.execute(
        text("UPDATE stewardship_queue SET status = 'resolved', updated_at = now(), resolved_at = now(), acknowledged_at = COALESCE(acknowledged_at, now()) WHERE id = :id AND tenant_id = :tid"),
        {"id": item_id, "tid": str(tenant.id)},
    )

    await db.commit()
    return {"id": item_id, "status": "resolved", "action": body.action}


async def _apply_source_action(
    db: AsyncSession, item: QueueItemOut, action: str, user_id: str, notes: str | None
) -> None:
    """Apply the steward's decision to the source record."""
    if item.item_type == "merge_decision":
        if action == "approve":
            await _execute_merge(db, item, user_id, notes)
        elif action == "reject":
            # Rejected pair becomes do_not_match so a cleaning rerun does not re-queue it.
            from api.services.mdm_merge import record_pair_decision
            await record_pair_decision(db, item.tenant_id, item.source_id, "reject", notes, user_id)

    elif item.item_type == "golden_record_review":
        if action == "approve":
            await db.execute(
                text("UPDATE master_records SET status = 'golden', promoted_by = :uid, promoted_at = now() WHERE id = :sid"),
                {"uid": user_id, "sid": item.source_id},
            )
            # Create individual audit trail entry
            await db.execute(
                text("""
                    INSERT INTO master_record_history (id, tenant_id, master_record_id, action, changed_by, changed_at, details)
                    VALUES (gen_random_uuid(), :tid, :mid, 'promoted_via_workbench', :uid, now(), :details)
                """),
                {"tid": item.tenant_id, "mid": item.source_id, "uid": user_id, "details": f'{{"notes": "{notes or ""}"}}'},
            )
        elif action == "reject":
            await db.execute(
                text("UPDATE master_records SET status = 'candidate' WHERE id = :sid"),
                {"sid": item.source_id},
            )

    elif item.item_type == "exception":
        if action == "approve":
            await db.execute(
                text("UPDATE exceptions SET status = 'resolved', resolved_at = now(), resolution_notes = :notes WHERE id = :sid"),
                {"sid": item.source_id, "notes": notes or "Resolved via stewardship workbench"},
            )

    elif item.item_type == "writeback_approval" and action in ("approve", "reject"):
        if action == "approve":
            res = await db.execute(
                # Same semantics as POST /cleaning/apply: the corrected value is
                # accepted in Meridian (export/load file) with a 72h rollback
                # window. No SAP write happens here.
                text("UPDATE cleaning_queue SET status = 'applied', applied_at = now(), "
                     "rollback_deadline = now() + interval '72 hours', "
                     "approved_by = COALESCE(approved_by, CAST(:uid AS uuid)) "
                     "WHERE id = :sid AND tenant_id = :tid AND status = 'approved'"),
                {"sid": item.source_id, "tid": item.tenant_id, "uid": current_user_id()},
            )
        else:
            res = await db.execute(
                text("UPDATE cleaning_queue SET status = 'rejected' "
                     "WHERE id = :sid AND tenant_id = :tid AND status = 'approved'"),
                {"sid": item.source_id, "tid": item.tenant_id},
            )
        if res.rowcount == 0:
            # The proposal was applied, rejected or rolled back on Fix after this
            # item was queued; acting on it again would rewrite its history.
            raise HTTPException(
                status_code=409,
                detail="This fix was already applied, rejected or rolled back. Refresh the inbox.",
            )

    elif item.item_type == "glossary_review":
        if action == "approve":
            await db.execute(
                text("UPDATE glossary_terms SET last_reviewed_at = now(), updated_at = now() WHERE id = :sid"),
                {"sid": item.source_id},
            )
    elif item.item_type == "config_value_match" and action in ("approve", "reject"):
        res = await db.execute(
            text("UPDATE transfer_value_mappings SET status = :st, updated_by = CAST(:uid AS uuid), "
                 "updated_at = now() WHERE id = :sid "
                 "AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"),
            {"st": "confirmed" if action == "approve" else "rejected", "uid": user_id, "sid": item.source_id})
        if res.rowcount == 0:
            from api.services.config_pairing import CONFLICT_RECOMMENDATION
            if CONFLICT_RECOMMENDATION in (item.ai_recommendation or ""):
                # A same-name, different-behaviour pair has no mapping (its source id is a stable id of the pair):
                # the steward has looked at it, and nothing is mapped either way.
                return
            # The mapping was deleted (or belongs to another tenant) after the item was queued.
            raise HTTPException(status_code=409, detail="The value mapping for this item no longer exists.")


async def _execute_merge(
    db: AsyncSession, item: QueueItemOut, user_id: str, notes: str | None
) -> None:
    """Approve a merge_decision — consolidate the two matched master records.

    The survivor is the higher-confidence master record; its blanks are filled
    from the other, which is marked ``superseded`` (api/services/mdm_merge.py).
    If golden records don't yet exist for the matched keys the match is still
    marked reviewed so the queue item resolves cleanly.
    """
    ms = (
        await db.execute(
            text(
                "SELECT candidate_a_key, candidate_b_key, domain "
                "FROM match_scores WHERE id = :sid AND tenant_id = :tid"
            ),
            {"sid": item.source_id, "tid": item.tenant_id},
        )
    ).fetchone()

    if ms is not None:
        from api.services import blast
        from api.services.mdm_merge import MergeHeld, PairConstraintError, merge_master_records, record_pair_decision

        a_key, b_key, domain = ms[0], ms[1], ms[2]
        conf = dict((await db.execute(
            text("SELECT sap_object_key, overall_confidence FROM master_records WHERE tenant_id = :tid "
                 "AND domain = :d AND sap_object_key IN (:a, :b) AND status <> 'superseded'"),
            {"tid": item.tenant_id, "d": domain, "a": a_key, "b": b_key})).fetchall())
        if len(conf) == 2:
            survivor, merged = sorted((a_key, b_key), key=lambda k: conf[k] or 0.0, reverse=True)
            try:
                await merge_master_records(db, item.tenant_id, domain, survivor, merged, user_id, reason=notes,
                                           match_score_id=item.source_id)
            except MergeHeld as h:
                # Open documents: no merge. One request for a second person (the workflow engine's merge task).
                req = await blast.hold_merge(db, item.tenant_id, h, user_id, None, notes)
                raise HTTPException(status_code=409, detail={
                    "detail": "These records have open documents; the merge waits for a second approver.",
                    "pending_approval": True, "request_id": req["id"]})
            except PairConstraintError as e:
                raise HTTPException(status_code=409, detail=str(e))
        await record_pair_decision(db, item.tenant_id, item.source_id, "accept", notes, user_id)

    # Mark the match reviewed + merged so the queue item resolves.
    await db.execute(
        text(
            "UPDATE match_scores SET reviewed_by = :uid, reviewed_at = now(), "
            "auto_action = 'merged' WHERE id = :sid AND tenant_id = :tid"
        ),
        {"uid": user_id, "sid": item.source_id, "tid": item.tenant_id},
    )


# ── PUT /stewardship/{id}/escalate ───────────────────────────────────────────


@router.put("/stewardship/{item_id}/escalate", response_model=EscalateOut)
async def escalate_queue_item(
    item_id: Annotated[str, Path(pattern=_UUID_RE)],
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),  # a viewer must not change queue state
):
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    result = await db.execute(
        text(
            "UPDATE stewardship_queue SET status = 'escalated', priority = GREATEST(priority - 1, 1), updated_at = now() "
            "WHERE id = :id AND tenant_id = :tid RETURNING id"
        ),
        {"id": item_id, "tid": str(tenant.id)},
    )
    if not result.fetchone():
        raise HTTPException(status_code=404, detail="Queue item not found")

    await db.commit()
    return {"id": item_id, "status": "escalated"}


# ── POST /stewardship/bulk-approve ───────────────────────────────────────────


@router.post("/stewardship/bulk-approve", response_model=BulkApproveResponse)
async def bulk_approve(
    body: BulkApproveBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("approve", scope=scope_from_path)),
):
    """Bulk approve items above a confidence threshold.

    Creates individual audit trail entries for each item (not one bulk row).
    ai_reviewer role returns 403.
    """
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    role = await _get_user_role(db, tenant, request)
    if role == "ai_reviewer":
        raise HTTPException(
            status_code=403,
            detail="AI Reviewer role cannot approve data actions. Contact a Steward or Admin.",
        )

    user_id = await _resolve_user_id(db, tenant, request)
    approved = 0
    history_rows = 0

    for iid in body.item_ids:
        result = await db.execute(
            text(f"SELECT {QUEUE_COLUMNS} FROM stewardship_queue WHERE id = :id AND tenant_id = :tid AND status IN ('open', 'in_progress')"),
            {"id": iid, "tid": str(tenant.id)},
        )
        row = result.fetchone()
        if not row:
            continue

        item = _row_to_item(row)
        if item.item_type == "golden_writeback":
            continue  # an SAP write-back is approved one at a time, never in bulk

        # Only approve if above confidence threshold
        bar = body.min_confidence if body.min_confidence is not None else await object_threshold(db, str(tenant.id), item.domain)
        if item.ai_confidence is not None and item.ai_confidence < bar:
            continue

        # Apply source action individually
        try:
            await _apply_source_action(db, item, "approve", user_id, "Bulk approved via stewardship workbench")
        except HTTPException as e:
            if e.status_code == 409 and isinstance(e.detail, dict) and e.detail.get("pending_approval"):
                continue  # held for a second approver (open documents): not approved here, not an error
            if e.status_code != 409 or item.item_type != "writeback_approval":
                raise
            # The fix moved on (applied/rejected on Fix): close the stale task, don't count it.
            await db.execute(
                text("UPDATE stewardship_queue SET status = 'resolved', updated_at = now(), resolved_at = now() "
                     "WHERE id = :id AND tenant_id = :tid"),
                {"id": iid, "tid": str(tenant.id)},
            )
            continue
        approved += 1

        # Individual history row for golden_record_review items
        if item.item_type == "golden_record_review":
            history_rows += 1

        # Mark resolved
        await db.execute(
            text("UPDATE stewardship_queue SET status = 'resolved', updated_at = now(), resolved_at = now(), acknowledged_at = COALESCE(acknowledged_at, now()) WHERE id = :id AND tenant_id = :tid"),
            {"id": iid, "tid": str(tenant.id)},
        )

    await db.commit()

    return BulkApproveResponse(approved=approved, history_rows_created=history_rows)


