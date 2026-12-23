"""Readiness forecast and stage plan endpoints (docs/phase2/W4-programme-spec.md section 9.2).

GET  /migration/waves/{wave_id}/readiness            by object, organisational unit or process, with the exit forecast
GET  /migration/waves/{wave_id}/readiness/history    the daily score, open counts and P50 exit date
POST /migration/waves/{wave_id}/readiness/refresh    202 {job_id}: take today's snapshot in a worker
GET  /migration/waves/{wave_id}/stage-plan           the four stages, planned dates and actual dates from the stage events
PUT  /migration/waves/{wave_id}/stage-plan/{stage}   plan one stage (audited)
GET  /insights/readiness-forecast                    every wave and the objects that will miss or do not converge

Nothing here ranks or names a steward: throughput is a wave and object figure.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import readiness_forecast as rf
from api.services.rbac import (
    current_user_id,
    require_permission,
    scope_from_path,
    write_audit,
)

router = APIRouter(prefix="/api/v1", tags=["readiness-forecast"], dependencies=[Depends(licensed_module())])


def _enabled() -> None:
    from api.config import settings

    if not settings.readiness_forecast:
        raise HTTPException(status_code=404, detail="The readiness forecast is switched off.")


async def _wave(db: AsyncSession, tenant: Tenant, wave_id: uuid.UUID):
    from api.routes.migration import _load_wave

    await _rls(db, tenant)
    return await _load_wave(db, tenant.id, wave_id)


class StagePlanBody(BaseModel):
    planned_start: Optional[datetime] = None
    planned_end: Optional[datetime] = None
    posting_date: Optional[date] = None
    parallel_loads: int = Field(0, ge=0)
    note: Optional[str] = Field(None, max_length=2000)


@router.get("/migration/waves/{wave_id}/readiness", dependencies=[Depends(_enabled)])
async def get_readiness(wave_id: uuid.UUID, dimension: Literal["object", "org_unit", "process"] = "object",
                        module: Optional[str] = Query(None, max_length=80), db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant),
                        _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    return await db.run_sync(lambda s: rf.read(s, str(tenant.id), str(wave_id), dimension=dimension, module=module))


@router.get("/migration/waves/{wave_id}/readiness/history", dependencies=[Depends(_enabled)])
async def get_history(wave_id: uuid.UUID, module: Optional[str] = Query(None, max_length=80),
                      days: int = Query(90, ge=1, le=400), db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant),
                      _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    return {"items": await db.run_sync(lambda s: rf.history(s, str(tenant.id), str(wave_id), module, days))}


@router.post("/migration/waves/{wave_id}/readiness/refresh", status_code=202, response_model=dict[str, Any], dependencies=[Depends(_enabled)])
async def refresh(wave_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("analyse", scope=scope_from_path))):
    await _wave(db, tenant, wave_id)
    from workers.tasks.readiness_forecast import snapshot_wave

    job = snapshot_wave.delay(str(tenant.id), str(wave_id))
    return JSONResponse(status_code=202, content={"job_id": str(job.id)})


_PLAN_SQL = """
    SELECT s.stage, p.planned_start, p.planned_end, p.posting_date, COALESCE(p.parallel_loads, 0) AS parallel_loads,
           p.note,
           (SELECT min(e.changed_at) FROM wave_stage_events e WHERE e.tenant_id = :t AND e.wave_id = CAST(:w AS uuid)
               AND e.to_stage = s.stage) AS actual_start,
           (SELECT min(e.changed_at) FROM wave_stage_events e WHERE e.tenant_id = :t AND e.wave_id = CAST(:w AS uuid)
               AND e.from_stage = s.stage) AS actual_end
      FROM (VALUES ('mock1', 1), ('mock2', 2), ('dress', 3), ('cutover', 4)) AS s(stage, ord)
      LEFT JOIN wave_stage_plan p ON p.tenant_id = :t AND p.wave_id = CAST(:w AS uuid) AND p.stage = s.stage
     WHERE (CAST(:st AS text) IS NULL OR s.stage = :st) ORDER BY s.ord"""


def _iso(v):
    return v.isoformat() if v is not None else None


async def _plan(db: AsyncSession, tenant_id: str, wave_id: str, stage: str | None = None) -> list[dict]:
    rows = (await db.execute(text(_PLAN_SQL), {"t": tenant_id, "w": wave_id, "st": stage})).mappings().all()
    return [{"stage": r["stage"], "planned_start": _iso(r["planned_start"]), "planned_end": _iso(r["planned_end"]),
             "posting_date": _iso(r["posting_date"]), "parallel_loads": int(r["parallel_loads"]), "note": r["note"],
             "actual_start": _iso(r["actual_start"]), "actual_end": _iso(r["actual_end"])} for r in rows]


@router.get("/migration/waves/{wave_id}/stage-plan")
async def get_stage_plan(wave_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                         _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    return {"items": await _plan(db, str(tenant.id), str(wave_id))}


@router.put("/migration/waves/{wave_id}/stage-plan/{stage}")
async def put_stage_plan(wave_id: uuid.UUID, stage: Literal["mock1", "mock2", "dress", "cutover"], body: StagePlanBody,
                         request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                         _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    if body.planned_start and body.planned_end and body.planned_end <= body.planned_start:
        raise HTTPException(status_code=422, detail="The end of a stage must be after its start.")
    t, w = str(tenant.id), str(wave_id)
    await db.execute(text("""
        INSERT INTO wave_stage_plan (tenant_id, wave_id, stage, planned_start, planned_end, posting_date,
                                     parallel_loads, note, updated_by, updated_at)
        VALUES (CAST(:t AS uuid), CAST(:w AS uuid), :s, :ps, :pe, :pd, :pl, :n, CAST(:u AS uuid), now())
        ON CONFLICT (wave_id, stage) DO UPDATE SET planned_start = EXCLUDED.planned_start,
            planned_end = EXCLUDED.planned_end, posting_date = EXCLUDED.posting_date,
            parallel_loads = EXCLUDED.parallel_loads, note = EXCLUDED.note, updated_by = EXCLUDED.updated_by,
            updated_at = now()"""),
        {"t": t, "w": w, "s": stage, "ps": body.planned_start, "pe": body.planned_end, "pd": body.posting_date,
         "pl": body.parallel_loads, "n": body.note, "u": current_user_id(request)})
    await write_audit(db, tenant.id, request, "stage_plan_set", "wave_stage_plan", f"{w}:{stage}", None,
                      {"wave_id": w, "stage": stage, **body.model_dump(mode="json")})
    await db.commit()
    return (await _plan(db, t, w, stage))[0]


@router.get("/insights/readiness-forecast", dependencies=[Depends(_enabled)])
async def readiness_forecast_insights(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                                      _role: str = Depends(require_permission("view"))) -> dict:
    await _rls(db, tenant)
    return await db.run_sync(lambda s: rf.insights(s, str(tenant.id)))
