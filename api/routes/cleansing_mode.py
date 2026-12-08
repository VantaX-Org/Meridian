"""Cleansing mode per object and rule, steward queues, and allocation of fixes within a steward's team.

Auto mode accepts evidence-backed high-confidence proposals only; approval, export and the SAP load stay with
people (api/services/cleansing_mode.py).
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _row, _rls
from api.services import cleansing_mode as cm
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1/cleansing", tags=["cleansing"])


class ModeBody(BaseModel):
    module: str = Field(..., min_length=1, max_length=100)
    rule_id: Optional[str] = Field(None, max_length=200, description="set for one rule; empty for the whole object")
    mode: Literal["manual", "auto"]
    threshold: Optional[float] = Field(None, ge=0, le=1, description="auto-accept at or above this confidence; "
                                                                      "empty for the default 0.9")


class AllocateBody(BaseModel):
    item_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=5000)
    to_user: uuid.UUID


class ModeRow(BaseModel):
    module: str
    rule_id: Optional[str] = None
    mode: str
    threshold: Optional[float] = None
    set_at: Optional[str] = None
    set_by: Optional[str] = None


class ModesOut(BaseModel):
    default: str
    default_threshold: float = cm.DEFAULT_THRESHOLD
    modes: list[ModeRow]


class ModeSetOut(BaseModel):
    module: str
    rule_id: Optional[str] = None
    mode: str
    threshold: Optional[float] = None
    set_by: Optional[str] = None


class ThresholdSuggestion(BaseModel):
    threshold: float
    calibrated: bool
    n: int
    kept: Optional[int] = None
    low: Optional[float] = None
    reason: str


class QueueOut(BaseModel):
    scope: str
    items: list[dict[str, Any]]


class TeamOut(BaseModel):
    members: list[dict[str, Any]]


class AllocateOut(BaseModel):
    allocated: int
    skipped: int
    to_user: str


class GapsOut(BaseModel):
    objects: list[dict[str, Any]]


class AutoBatch(BaseModel):
    id: str
    name: Optional[str] = None
    status: Optional[str] = None
    created_at: Optional[str] = None
    version_id: Optional[str] = None
    modules: list[str] = []
    items: int = 0
    auto_accepted: int = 0
    held: int = 0
    unrouted: int = 0


class AutoBatchesOut(BaseModel):
    batches: list[AutoBatch]


class UndoAutoOut(BaseModel):
    id: str
    undone: int


def _actor(request: Request) -> str:
    uid = current_user_id(request)
    if not uid:
        raise HTTPException(status_code=401, detail="Sign in to work on fixes.")
    return uid


@router.get("/modes", response_model=ModesOut)
async def list_modes(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _perm: str = Depends(require_permission("view"))):
    """Every mode set, object rows first. Objects and rules not listed run in manual."""
    await _rls(db, tenant)
    rows = (await db.execute(text(
        "SELECT m.module, m.rule_id, m.mode, m.threshold, m.set_at, u.email AS set_by FROM cleansing_modes m "
        "LEFT JOIN users u ON u.id = m.set_by WHERE m.tenant_id = :tid "
        "ORDER BY m.module, m.rule_id NULLS FIRST"), {"tid": str(tenant.id)})).mappings().all()
    return {"default": "manual", "modes": [_row(r) for r in rows]}


@router.put("/modes", response_model=ModeSetOut)
async def set_mode(body: ModeBody, request: Request, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_settings"))):
    """Set an object's mode, or one rule's mode inside it.

    Needs manage_settings, like the Aletheia auto-approve opt-in: auto mode accepts fixes on people's behalf, so a
    steward (who holds approve) must not switch it on for their own queue."""
    await _rls(db, tenant)
    await db.execute(text(cm.UPSERT_MODE_SQL), {"tid": str(tenant.id), "module": body.module,
                                                "rule_id": body.rule_id or None, "mode": body.mode,
                                                "threshold": body.threshold, "uid": current_user_id(request)})
    await db.commit()
    return {"module": body.module, "rule_id": body.rule_id or None, "mode": body.mode, "threshold": body.threshold,
            "set_by": current_user_label()}


@router.get("/threshold-suggestion", response_model=ThresholdSuggestion)
async def threshold_suggestion(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _perm: str = Depends(require_permission("view"))):
    """The auto-accept threshold the tenant's own steward decisions support (fix_calibration's rule curve)."""
    from api.services import fix_calibration

    await _rls(db, tenant)
    curves = await db.run_sync(lambda s: fix_calibration.load(s, str(tenant.id)))
    return cm.suggest_threshold(curves.get("rule"))


@router.get("/queue", response_model=QueueOut)
async def queue(request: Request, scope: Literal["mine", "team"] = "mine",
                limit: int = Query(500, ge=1, le=5000), db: AsyncSession = Depends(get_db),
                tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("view"))):
    """Held fixes in draft batches: mine, or held by anyone reporting to me, each with why auto mode held it
    (held_reason: manual_mode, not_rule_proposal, low_confidence, no_value or not_applied)."""
    actor = _actor(request)
    await _rls(db, tenant)
    who = ("it.assigned_to = CAST(:actor AS uuid)" if scope == "mine"
           else "it.assigned_to IN (SELECT id FROM team)")
    sql = (cm.TEAM_CTE if scope == "team" else "") + cm.QUEUE_SQL.replace("{who}", who)
    rows = (await db.execute(text(sql), {"tid": str(tenant.id), "actor": actor, "limit": limit})).mappings().all()
    return {"scope": scope, "items": [_row(r) for r in rows]}


class AcceptQueueOut(BaseModel):
    accepted: int


class AcceptQueueBody(BaseModel):
    item_ids: Optional[list[uuid.UUID]] = Field(None, max_length=5000, description="limit to these; empty = all mine")


@router.post("/queue/accept", response_model=AcceptQueueOut)
async def accept_queue(body: AcceptQueueBody, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("approve"))):
    """Accept the suggested values in my own queue. Items with no value, and batches I created, stay held."""
    actor = _actor(request)
    await _rls(db, tenant)
    ids = [str(r[0]) for r in (await db.execute(text(cm.ACCEPT_QUEUE_SQL), {
        "tid": str(tenant.id), "actor": actor, "ids": [str(i) for i in body.item_ids] if body.item_ids else None})).all()]
    if ids:
        await db.execute(text(cm.event_sql()), {"uid": actor, "label": current_user_label(), "action": "accepted",
                                                "ids": ids})
    await db.commit()
    return {"accepted": len(ids)}


@router.get("/queue/export", response_class=Response)
async def export_queue(request: Request, scope: Literal["mine", "team"] = "mine", db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("view"))):
    """My queue (or my team's) as an Excel file."""
    actor = _actor(request)
    await _rls(db, tenant)
    who = ("it.assigned_to = CAST(:actor AS uuid)" if scope == "mine" else "it.assigned_to IN (SELECT id FROM team)")
    sql = (cm.TEAM_CTE if scope == "team" else "") + cm.QUEUE_SQL.replace("{who}", who)
    rows = (await db.execute(text(sql), {"tid": str(tenant.id), "actor": actor, "limit": 5000})).mappings().all()
    return Response(content=cm.queue_xlsx([dict(r) for r in rows]),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="queue-{scope}.xlsx"'})


@router.get("/auto-batches", response_model=AutoBatchesOut)
async def auto_batches(module: Optional[str] = Query(None, max_length=100), version_id: Optional[uuid.UUID] = None,
                       limit: int = Query(100, ge=1, le=1000), db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("view"))):
    """Batches auto mode acted on, newest first: status, items, auto accepted, held and unrouted counts."""
    await _rls(db, tenant)
    rows = (await db.execute(text(cm.AUTO_BATCHES_SQL), {
        "tid": str(tenant.id), "module": module, "vid": str(version_id) if version_id else None,
        "limit": limit})).mappings().all()
    return {"batches": [_row(r) for r in rows]}


@router.get("/team", response_model=TeamOut)
async def team(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
               _perm: str = Depends(require_permission("view"))):
    """Everyone reporting to me, directly or through others, with their open fixes."""
    actor = _actor(request)
    await _rls(db, tenant)
    rows = (await db.execute(text(cm.TEAM_SQL), {"tid": str(tenant.id), "actor": actor})).mappings().all()
    return {"members": [_row(r) for r in rows]}


@router.post("/allocate", response_model=AllocateOut)
async def allocate(body: AllocateBody, request: Request, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("apply"))):
    """Give fixes I hold, or my team holds, to myself or someone reporting to me."""
    actor = _actor(request)
    await _rls(db, tenant)
    p = {"tid": str(tenant.id), "actor": actor, "to": str(body.to_user)}
    if not (await db.execute(text(cm.TARGET_OK_SQL), p)).scalar():
        raise HTTPException(status_code=403, detail="You can allocate fixes only to yourself or an active person "
                                                    "who reports to you.")
    ids = [r[0] for r in (await db.execute(text(cm.ALLOCATABLE_SQL),
                                           {**p, "ids": [str(i) for i in body.item_ids]})).all()]
    if not ids:
        raise HTTPException(status_code=403, detail="None of these fixes is held by you or your team.")
    await db.execute(text(cm.ALLOCATE_SQL), {**p, "ids": ids})
    await db.execute(text(cm.event_sql(True)), {"uid": actor, "label": current_user_label(), "action": "allocated",
                                                "ids": ids, "to": str(body.to_user)})
    await db.commit()
    return {"allocated": len(ids), "skipped": len(body.item_ids) - len(ids), "to_user": str(body.to_user)}


@router.get("/gaps", response_model=GapsOut)
async def gaps(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
               _perm: str = Depends(require_permission("view"))):
    """Objects with no steward, and fixes waiting with nobody to route to."""
    await _rls(db, tenant)
    rows = (await db.execute(text(cm.GAPS_SQL), {"tid": str(tenant.id)})).mappings().all()
    return {"objects": [_row(r) for r in rows]}


@router.post("/batches/{batch_id}/undo-auto", response_model=UndoAutoOut)
async def undo_auto(batch_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("approve"))):
    """Take back what auto mode accepted in a draft batch; a person's own acceptances stay."""
    await _rls(db, tenant)
    status = (await db.execute(text("SELECT status FROM remediation_batches WHERE id = :bid AND tenant_id = :tid"),
                               {"bid": str(batch_id), "tid": str(tenant.id)})).scalar()
    if status is None:
        raise HTTPException(status_code=404, detail="Batch not found.")
    if status != "draft":
        raise HTTPException(status_code=409, detail=f"Batch is already {status}.")
    ids = [str(r[0]) for r in (await db.execute(text(cm.UNDO_AUTO_SQL), {"bid": str(batch_id)})).all()]
    if ids:
        await db.execute(text(cm.event_sql()), {"uid": current_user_id(request), "label": current_user_label(),
                                                "action": "auto_undone", "ids": ids})
    await db.commit()
    return {"id": str(batch_id), "undone": len(ids)}
