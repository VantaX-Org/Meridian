"""Unattended auto-cleanse: settings (default off), dry run, apply and one-click rollback.

Every send goes through api/services/auto_cleanse.py, which refuses unless live write-back is on
(MERIDIAN_LIVE_WRITEBACK_ENABLED). Settings need manage_workflows; running needs approve.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.services import auto_cleanse as ac
from api.services.rbac import current_user_label, require_permission

router = APIRouter(prefix="/api/v1/auto-cleanse", tags=["auto-cleanse"])


class SettingsBody(BaseModel):
    enabled: Optional[bool] = None
    min_lower_bound: Optional[float] = Field(None, ge=0.5, le=1, description="calibrated lower bound a fix must reach")
    max_records: Optional[int] = Field(None, ge=1, le=ac.HARD_CAP)
    max_share: Optional[float] = Field(None, gt=0, le=1, description="largest share of a batch one run may change")


class SettingsOut(BaseModel):
    enabled: bool
    min_lower_bound: float
    max_records: int
    max_share: float
    hard_cap: int = ac.HARD_CAP
    updated_by: Optional[str] = None
    updated_at: Optional[str] = None


class PlanBody(BaseModel):
    batch_id: uuid.UUID


class RunOut(BaseModel):
    run_id: str
    status: str
    report: Optional[dict[str, Any]] = None
    writeback_run_id: Optional[str] = None


async def _guard(call):
    try:
        return await call
    except ac.Blocked as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/settings", response_model=SettingsOut, dependencies=[Depends(require_permission("approve"))])
async def read_settings(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> SettingsOut:
    await _rls(db, tenant)
    return SettingsOut(**await ac.get_settings(db, str(tenant.id)))


@router.put("/settings", response_model=SettingsOut, dependencies=[Depends(require_permission("manage_workflows"))])
async def write_settings(body: SettingsBody, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> SettingsOut:
    await _rls(db, tenant)
    out = await ac.save_settings(db, str(tenant.id), current_user_label(), body.model_dump(exclude_none=True))
    await db.commit()
    return SettingsOut(**out)


@router.post("/plan", response_model=RunOut, dependencies=[Depends(require_permission("approve"))])
async def dry_run(body: PlanBody, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> RunOut:
    """The dry-run report: what would change and why the rest was left alone. Sends nothing."""
    await _rls(db, tenant)
    out = await _guard(ac.plan(db, str(tenant.id), str(body.batch_id), current_user_label()))
    await db.commit()
    return RunOut(**out)


@router.post("/runs/{run_id}/apply", response_model=RunOut, dependencies=[Depends(require_permission("approve"))])
async def apply_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> RunOut:
    await _rls(db, tenant)
    return RunOut(**await _guard(ac.apply(db, str(tenant.id), str(run_id), current_user_label())))


@router.post("/runs/{run_id}/rollback", response_model=RunOut, dependencies=[Depends(require_permission("approve"))])
async def rollback_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)) -> RunOut:
    await _rls(db, tenant)
    return RunOut(**await _guard(ac.rollback(db, str(tenant.id), str(run_id), current_user_label())))


@router.get("/runs", response_model=list[RunOut], dependencies=[Depends(require_permission("approve"))])
async def list_runs(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[RunOut]:
    await _rls(db, tenant)
    rows = (await db.execute(text("SELECT id, status, report, writeback_run_id FROM auto_cleanse_runs "
                                  "WHERE tenant_id = :t ORDER BY created_at DESC LIMIT 50"),
                             {"t": str(tenant.id)})).fetchall()
    return [RunOut(run_id=str(r[0]), status=r[1], report=r[2], writeback_run_id=str(r[3]) if r[3] else None)
            for r in rows]
