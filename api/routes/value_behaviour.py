"""Value behaviour endpoints (docs/phase2/W3-process-spec.md section 13.4).

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import value_behaviour
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1", tags=["value-behaviour"])


class ProposeIn(BaseModel):
    min_score: float = Field(default=0.85, ge=0.5, le=1.0)


async def _system(db: AsyncSession, tenant: Tenant, system_id: str) -> str:
    await db.execute(text(f"SET app.tenant_id = '{tenant.id}'"))
    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    found = (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = CAST(:s AS uuid) "
                                   "AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"),
                              {"s": system_id})).scalar()
    if not found:
        raise HTTPException(status_code=404, detail="System not found")
    return system_id


@router.get("/value-behaviour/{system_id}", dependencies=[Depends(require_permission("view"))])
async def get_value_behaviour(system_id: str, field: Optional[str] = None, db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)) -> dict:
    sid = await _system(db, tenant, system_id)
    return await db.run_sync(lambda s: value_behaviour.compare(s, str(tenant.id), sid, field))


@router.post("/value-behaviour/{system_id}/propose", dependencies=[Depends(require_permission("analyse"))])
async def propose_value_behaviour(system_id: str, body: ProposeIn = ProposeIn(), db: AsyncSession = Depends(get_db),
                                  tenant: Tenant = Depends(get_tenant)) -> dict:
    sid = await _system(db, tenant, system_id)
    out = await db.run_sync(lambda s: value_behaviour.propose(s, str(tenant.id), sid, body.min_score))
    await db.commit()
    return out
