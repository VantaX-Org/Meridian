"""Field actions (L6), field usage, exclusions and fix-after-create (docs/phase2/W3-process-spec.md section 13.2).

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths. No user
name is in any response: roles are SAP user groups and types, users are counts.
"""
from __future__ import annotations

import uuid
import datetime as dt
from types import SimpleNamespace
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import field_usage as svc
from api.services import fix_mining
from api.services.process_discovery import field_actions
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path

router = APIRouter(prefix="/api/v1", tags=["field-usage"], dependencies=[Depends(licensed_module())])
VIEW = Depends(require_permission("view", scope=scope_from_path))


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class Evidence(BaseModel):
    run_id: str
    date: Optional[dt.date] = None
    from_: Optional[dt.date] = Field(None, alias="from")
    model_config = ConfigDict(populate_by_name=True)


class Role(BaseModel):
    role_class: str
    user_type: str
    events: int


class FieldAction(BaseModel):
    tcode: str
    table: str
    field: str
    action: Literal["create", "change", "delete"]
    l5_id: Optional[str] = None
    l4_id: Optional[str] = None
    events: int
    records: int
    users: int
    roles: list[Role]
    first_at: Optional[dt.date] = None
    last_at: Optional[dt.date] = None
    in_dictionary: bool


class FieldActionsOut(BaseModel):
    evidence: Optional[Evidence] = None
    items: list[FieldAction]
    next: Optional[str] = None


class FieldUsage(_Open):
    module: str
    table: str
    field: str
    state: str
    write_events: int
    write_objects: int
    write_steps: int
    read_steps: int
    writers: list[dict]
    readers: list[str]
    first_write_at: Optional[dt.date] = None
    last_write_at: Optional[dt.date] = None
    total_rows: Optional[int] = None
    filled_rows: Optional[int] = None
    distinct_values: Optional[int] = None
    filled_recent: Optional[int] = None
    recent_rows: Optional[int] = None
    rule_count: int
    fill_rate: Optional[float] = None
    excluded: bool


class FieldUsageOut(BaseModel):
    evidence: Optional[Evidence] = None
    items: list[FieldUsage]
    next: Optional[str] = None
    counts: dict[str, int]


class FieldUsageDetail(FieldUsage):
    evidence: Optional[Evidence] = None
    actions: list[FieldAction]
    exclusion: Optional[dict] = None


class Exclusion(_Open):
    id: str
    module: str
    table: str
    field: str
    reason: str
    status: str
    evidence: dict
    decision_note: Optional[str] = None
    decided_by_label: Optional[str] = None
    decided_at: Optional[dt.datetime] = None
    owner_user_id: Optional[str] = None


class ExclusionsOut(BaseModel):
    items: list[Exclusion]


class ProposeOut(BaseModel):
    proposed: int
    refreshed: int
    skipped_reason: Optional[str] = None


class Decide(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    decision: Literal["approve", "reject"]
    note: str = Field("", max_length=2000)


class DecideOut(BaseModel):
    updated: int
    skipped: list[dict]


class Pattern(_Open):
    objectclas: str
    table: str
    field: str
    pattern: Literal["blank_then_filled", "value_corrected"]
    value_old: Optional[str] = None
    value_new: Optional[str] = None
    records: int
    created_in_window: int
    left_unfixed: Optional[int] = None
    median_days: Optional[float] = None
    same_user_share: Optional[float] = None
    by_role: dict[str, int]
    tcode_create: Optional[str] = None
    tcode_change: Optional[str] = None
    sample_keys: list[str]
    proposal_id: Optional[str] = None


class PatternsOut(BaseModel):
    evidence: Optional[Evidence] = None
    items: list[Pattern]
    next: Optional[str] = None


class MineBody(BaseModel):
    min_records: Optional[int] = Field(None, ge=2, le=100000)


class MineOut(BaseModel):
    source: str
    patterns: int
    proposed: int
    refreshed: int
    proposal_ids: list[str]
    skipped_reason: Optional[str] = None


def _evidence(e: dict | None) -> dict | None:
    return None if e is None else {"run_id": e["run_id"], "date": e["date"], "from": e["from"]}


@router.get("/systems/{system_id}/field-actions", response_model=FieldActionsOut)
async def get_field_actions(system_id: uuid.UUID, l5_id: Optional[str] = Query(None, max_length=64),
                            tcode: Optional[str] = Query(None, max_length=20),
                            table: Optional[str] = Query(None, max_length=30),
                            field: Optional[str] = Query(None, max_length=30), outside_model: bool = False,
                            limit: int = Query(50, ge=1, le=500), after: Optional[str] = Query(None, max_length=400),
                            tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                            _p: str = VIEW) -> dict:
    """Field actions of one L5 activity, one transaction, one table (and field), or the writes outside the model."""
    if sum(bool(x) for x in (l5_id, tcode, table, outside_model)) != 1 or (field and not table):
        raise HTTPException(422, "Give exactly one of l5_id, tcode, table (with optional field) or outside_model.")
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: field_actions.query(
        s, str(tenant.id), str(system_id), l5_id=l5_id, tcode=tcode, table=table, field=field, outside=outside_model,
        limit=limit, after=after))
    return {**out, "evidence": _evidence(out["evidence"])}


@router.get("/systems/{system_id}/field-usage", response_model=FieldUsageOut)
async def get_field_usage(system_id: uuid.UUID, module: str = Query(..., min_length=1, max_length=64),
                          state: Optional[Literal["used", "written_not_read", "filled_never_changed", "unused",
                                                  "unknown"]] = None,
                          limit: int = Query(50, ge=1, le=500), after: Optional[str] = Query(None, max_length=80),
                          tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                          _p: str = VIEW) -> dict:
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: svc.usage(s, str(tenant.id), str(system_id), module, state=state, limit=limit,
                                                after=after))
    return {**out, "evidence": _evidence(out["evidence"])}


@router.get("/systems/{system_id}/field-usage/{table}/{field}", response_model=FieldUsageDetail)
async def get_field_usage_one(system_id: uuid.UUID, table: str, field: str, tenant: Tenant = Depends(get_tenant),
                              db: AsyncSession = Depends(get_db), _p: str = VIEW) -> dict:
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: svc.field(s, str(tenant.id), str(system_id), table, field))
    if out is None:
        raise HTTPException(404, "No usage evidence for this field.")
    return {**out, "evidence": _evidence(out["evidence"])}


@router.get("/systems/{system_id}/field-exclusions", response_model=ExclusionsOut)
async def get_exclusions(system_id: uuid.UUID, status: Literal["pending", "approved", "rejected", "withdrawn"] = "pending",
                         module: Optional[str] = Query(None, max_length=64), tenant: Tenant = Depends(get_tenant),
                         db: AsyncSession = Depends(get_db), _p: str = VIEW) -> dict:
    await _rls(db, tenant)
    return {"items": await db.run_sync(lambda s: svc.exclusions(s, str(tenant.id), str(system_id), status, module))}


@router.post("/systems/{system_id}/field-exclusions/propose", response_model=ProposeOut)
async def propose(system_id: uuid.UUID, tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                  _p: str = Depends(require_permission("analyse", scope=scope_from_path))) -> dict:
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: svc.propose_exclusions(s, str(tenant.id), str(system_id)))
    await db.commit()
    return out


@router.post("/field-exclusions/decide", response_model=DecideOut, dependencies=[Depends(require_permission("approve"))])
async def decide(body: Decide, tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db)) -> dict:
    uid = current_user_id()
    if uid is None:
        raise HTTPException(401, "Sign in to decide.")
    actor = SimpleNamespace(id=uid, label=current_user_label())
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: svc.decide_exclusion(s, str(tenant.id), [str(i) for i in body.ids],
                                                               body.decision, body.note, actor))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    await db.commit()
    return out


@router.get("/systems/{system_id}/fix-after-create", response_model=PatternsOut)
async def get_patterns(system_id: uuid.UUID, table: Optional[str] = Query(None, max_length=30),
                       limit: int = Query(50, ge=1, le=500), after: Optional[str] = Query(None, max_length=20),
                       tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db), _p: str = VIEW) -> dict:
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: fix_mining.patterns_page(s, str(tenant.id), str(system_id), table, limit, after))
    return {**out, "evidence": _evidence(out["evidence"])}


@router.post("/systems/{system_id}/fix-after-create/mine", response_model=MineOut)
async def mine(system_id: uuid.UUID, body: MineBody, tenant: Tenant = Depends(get_tenant),
               db: AsyncSession = Depends(get_db),
               _p: str = Depends(require_permission("manage_rules", scope=scope_from_path))) -> dict:
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: fix_mining.mine_source(s, str(tenant.id), str(system_id), body.min_records))
    await db.commit()
    return out
