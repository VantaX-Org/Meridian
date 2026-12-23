"""Pruning endpoints (docs/phase2/W3-process-spec.md section 13.4).

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
"""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import pruning
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1", tags=["pruning"])


class IdsIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


class DecideIn(IdsIn):
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=2000)


def _actor() -> pruning.Actor:
    return pruning.Actor(user_id=current_user_id(), label=current_user_label())


async def _tenant_set(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text(f"SET app.tenant_id = '{tenant.id}'"))


@router.get("/systems/{system_id}/dormant", dependencies=[Depends(require_permission("view"))])
async def list_dormant(system_id: str, object: Optional[Literal["vendor", "customer", "material"]] = None,
                       level: Optional[Literal["record", "extension", "config_value"]] = None,
                       eligible: Optional[bool] = None,
                       status: Optional[Literal["candidate", "proposed", "approved", "rejected"]] = None,
                       limit: int = Query(100, ge=1, le=500), after: Optional[str] = None,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _tenant_set(db, tenant)
    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    found = (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = CAST(:s AS uuid) "
                                   "AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"),
                              {"s": system_id})).scalar()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")
    return await db.run_sync(lambda s: pruning.candidates(
        s, str(tenant.id), system_id, object=object, level=level, eligible=eligible, status=status,
        limit=limit, after=after))


@router.post("/dormant/propose", dependencies=[Depends(require_permission("analyse"))])
async def propose_dormant(body: IdsIn, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> dict:
    await _tenant_set(db, tenant)
    out = await db.run_sync(lambda s: pruning.propose(s, str(tenant.id), body.ids, _actor()))
    await db.commit()
    return out


@router.post("/dormant/decide", dependencies=[Depends(require_permission("approve"))])
async def decide_dormant(body: DecideIn, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> dict:
    await _tenant_set(db, tenant)
    try:
        out = await db.run_sync(lambda s: pruning.decide(s, str(tenant.id), body.ids, body.decision, body.note,
                                                         _actor()))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await db.commit()
    return out


@router.post("/dormant/draft-batch", dependencies=[Depends(require_permission("analyse"))])
async def draft_dormant_batch(body: IdsIn, db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)) -> dict:
    await _tenant_set(db, tenant)
    out = await db.run_sync(lambda s: pruning.draft_batch(s, str(tenant.id), body.ids, _actor()))
    if out["batch_id"] is None:
        raise HTTPException(status_code=409, detail={"message": "No approved candidate could be drafted",
                                                     "skipped": out["skipped"]})
    await db.commit()
    return out
