"""Cutover simulation endpoints (docs/phase2/W4-programme-spec.md section 9.3).

GET    /api/v1/migration/waves/{wave_id}/cutover/steps         the runbook with timings and the actual stage spans
POST   /api/v1/migration/waves/{wave_id}/cutover/seed          build the first runbook from the load plan
POST   /api/v1/migration/waves/{wave_id}/cutover/steps         add a step (422 on a loop or a foreign predecessor)
PATCH  /api/v1/migration/cutover/steps/{step_id}               change a step
DELETE /api/v1/migration/cutover/steps/{step_id}               remove a step (409 while another depends on it)
POST   /api/v1/migration/cutover/steps/{step_id}/timings       enter a timing by hand
POST   /api/v1/migration/waves/{wave_id}/cutover/capture       time the stage's runs (202, job)
GET    /api/v1/migration/waves/{wave_id}/cutover/simulation    the newest stored simulation
POST   /api/v1/migration/waves/{wave_id}/cutover/simulate      predict now; a what-if is stored only with save
GET    /api/v1/migration/waves/{wave_id}/cutover/runbook.{fmt} xlsx or pdf, kept in the report history

Every write is audited and runs under the tenant's row-level security.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.config import settings
from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import cutover as svc
from api.services import jobs
from api.services.branded_xlsx import content_disposition
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path, write_audit


def _on() -> None:
    if not settings.cutover_sim:
        raise HTTPException(status_code=404, detail="Cutover simulation is switched off.")


router = APIRouter(prefix="/api/v1", tags=["cutover"], dependencies=[Depends(licensed_module()), Depends(_on)])

Stage = Literal["mock1", "mock2", "dress", "cutover"]


class StepIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    kind: str
    module: Optional[str] = None
    owner_label: Optional[str] = Field(None, max_length=200)
    depends_on: list[uuid.UUID] = Field(default_factory=list)
    fixed_minutes: Optional[float] = Field(None, ge=0)
    scales_with: Literal["none", "records"] = "none"
    in_window: bool = True
    seq: Optional[int] = None


class StepPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    kind: Optional[str] = None
    module: Optional[str] = None
    owner_label: Optional[str] = Field(None, max_length=200)
    depends_on: Optional[list[uuid.UUID]] = None
    fixed_minutes: Optional[float] = Field(None, ge=0)
    scales_with: Optional[Literal["none", "records"]] = None
    in_window: Optional[bool] = None
    seq: Optional[int] = None


class TimingIn(BaseModel):
    stage: Stage
    started_at: datetime
    finished_at: Optional[datetime] = None
    ok: Optional[bool] = None
    note: Optional[str] = Field(None, max_length=2000)


class CaptureIn(BaseModel):
    stage: Stage


class Overrides(BaseModel):
    durations: dict[uuid.UUID, float] = Field(default_factory=dict)
    parallel_loads: Optional[int] = Field(None, ge=0)
    exclude: list[uuid.UUID] = Field(default_factory=list)


class SimulateIn(BaseModel):
    overrides: Optional[Overrides] = None
    save: bool = False


def _fail(e: svc.StepError) -> JSONResponse:
    body: dict = {"detail": e.detail}
    if e.cycle:
        body["cycle"] = e.cycle
    return JSONResponse(status_code=e.status, content=body)


def _plain(step: dict) -> dict:
    return {k: v for k, v in step.items() if k != "removed_at"}


async def _wave(db: AsyncSession, tenant: Tenant, wave_id: uuid.UUID):
    from api.routes.migration import _load_wave

    await _rls(db, tenant)
    return await _load_wave(db, tenant.id, wave_id)


async def _step_wave(db: AsyncSession, tenant: Tenant, step_id: uuid.UUID) -> str:
    await _rls(db, tenant)
    wid = await db.run_sync(lambda s: svc.step_wave(s, str(tenant.id), str(step_id)))
    if wid is None:
        raise HTTPException(status_code=404, detail="Step not found.")
    return wid


def _body(m: BaseModel) -> dict:
    d = m.model_dump(exclude_unset=True)
    if d.get("depends_on") is not None:
        d["depends_on"] = [str(x) for x in d["depends_on"]]
    return d


@router.get("/migration/waves/{wave_id}/cutover/steps")
async def list_steps(wave_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    t, w = str(tenant.id), str(wave_id)
    items = await db.run_sync(lambda s: svc.steps(s, t, w))
    stages = await db.run_sync(lambda s: svc.stage_summary(s, t, w))
    return {"items": [_plain(i) for i in items], "stages": stages}


@router.post("/migration/waves/{wave_id}/cutover/seed")
async def seed_steps(wave_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))) -> dict:
    wave = await _wave(db, tenant, wave_id)
    added = await db.run_sync(lambda s: svc.seed(s, str(tenant.id), wave))
    await write_audit(db, tenant.id, request, "cutover_seeded", "migration_wave", str(wave_id), None, {"added": added})
    await db.commit()
    return {"added": added}


@router.post("/migration/waves/{wave_id}/cutover/steps", response_model=dict[str, Any])
async def add_step(wave_id: uuid.UUID, body: StepIn, request: Request, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant),
                   _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))):
    await _wave(db, tenant, wave_id)
    try:
        step = await db.run_sync(lambda s: svc.upsert_step(s, str(tenant.id), str(wave_id), _body(body),
                                                           current_user_id(request)))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    await write_audit(db, tenant.id, request, "cutover_step_added", "cutover_step", step["id"], None,
                      {"wave_id": str(wave_id), "name": step["name"], "kind": step["kind"]})
    await db.commit()
    return _plain(step)


@router.patch("/migration/cutover/steps/{step_id}", response_model=dict[str, Any])
async def change_step(step_id: uuid.UUID, body: StepPatch, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant),
                      _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))):
    wid = await _step_wave(db, tenant, step_id)
    try:
        step = await db.run_sync(lambda s: svc.upsert_step(s, str(tenant.id), wid, {**_body(body), "id": str(step_id)},
                                                           current_user_id(request)))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    await write_audit(db, tenant.id, request, "cutover_step_changed", "cutover_step", str(step_id), None,
                      {"wave_id": wid, "changed": sorted(_body(body))})
    await db.commit()
    return _plain(step)


@router.delete("/migration/cutover/steps/{step_id}", status_code=204)
async def delete_step(step_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant),
                      _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))):
    wid = await _step_wave(db, tenant, step_id)
    try:
        await db.run_sync(lambda s: svc.remove_step(s, str(tenant.id), str(step_id), current_user_id(request)))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    await write_audit(db, tenant.id, request, "cutover_step_removed", "cutover_step", str(step_id), None,
                      {"wave_id": wid})
    await db.commit()
    return Response(status_code=204)


@router.post("/migration/cutover/steps/{step_id}/timings", response_model=dict[str, Any])
async def add_timing(step_id: uuid.UUID, body: TimingIn, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("apply", scope=scope_from_path))):
    wid = await _step_wave(db, tenant, step_id)
    try:
        timing = await db.run_sync(lambda s: svc.record_manual(
            s, str(tenant.id), str(step_id), body.stage, body.started_at, body.finished_at, body.ok, body.note,
            current_user_id(request)))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    await write_audit(db, tenant.id, request, "cutover_timing_entered", "cutover_step", str(step_id), None,
                      {"wave_id": wid, "stage": body.stage, "timing_id": timing["id"]})
    await db.commit()
    return timing


@router.post("/migration/waves/{wave_id}/cutover/capture", status_code=202)
async def capture(wave_id: uuid.UUID, body: CaptureIn, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("analyse", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    t = str(tenant.id)
    job_id = f"cutovercapture-{uuid.uuid4()}"
    jobs.start_job(t, job_id, "cutover_capture", "Capture cutover step timings", status="queued",
                   wave_id=str(wave_id), stage=body.stage)
    from workers.celery_app import celery_app
    celery_app.send_task("workers.tasks.cutover.capture_stage", args=[t, str(wave_id), body.stage, job_id])
    return {"job_id": job_id}


@router.get("/migration/waves/{wave_id}/cutover/simulation")
async def newest_simulation(wave_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant),
                            _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    await _wave(db, tenant, wave_id)
    sim = await db.run_sync(lambda s: svc.latest_simulation(s, str(tenant.id), str(wave_id)))
    if sim is None:
        raise HTTPException(status_code=404, detail="No cutover simulation has been stored for this wave.")
    return sim


def _overrides(body: SimulateIn) -> Optional[dict]:
    if body.overrides is None:
        return None
    o = body.overrides
    return {"durations": {str(k): v for k, v in o.durations.items()}, "parallel_loads": o.parallel_loads,
            "exclude": [str(x) for x in o.exclude]}


@router.post("/migration/waves/{wave_id}/cutover/simulate", response_model=dict[str, Any])
async def simulate(wave_id: uuid.UUID, body: SimulateIn, request: Request, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant),
                   _role: str = Depends(require_permission("view", scope=scope_from_path))):
    if body.save:  # saving a simulation is a settings-level act
        await require_permission("manage_settings", scope=scope_from_path)(request, tenant, db)
    wave = await _wave(db, tenant, wave_id)
    uid = current_user_id(request)
    try:
        sim = await db.run_sync(lambda s: svc.simulate(s, str(tenant.id), wave, _overrides(body), body.save, uid))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    if body.save:
        await write_audit(db, tenant.id, request, "cutover_simulation_saved", "migration_wave", str(wave_id), None,
                          {"simulation_id": sim["id"], "verdict": sim["verdict"]})
        await db.commit()
    return sim


@router.get("/migration/waves/{wave_id}/cutover/runbook.{fmt}")
async def runbook(wave_id: uuid.UUID, fmt: Literal["xlsx", "pdf"], request: Request,
                  db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("export", scope=scope_from_path))):
    from api.services import pdf_reports
    from api.services.report_history import CONTENT_TYPES, store_report_file

    wave = await _wave(db, tenant, wave_id)
    t, uid = str(tenant.id), current_user_id(request)
    try:
        sim = await db.run_sync(lambda s: svc.simulate(s, t, wave))
    except svc.StepError as e:
        await db.rollback()
        return _fail(e)
    sts = await db.run_sync(lambda s: svc.steps(s, t, str(wave_id)))
    if fmt == "xlsx":
        data = await asyncio.to_thread(svc.runbook_xlsx, tenant.name, wave, sim, sts)
    else:
        data = await asyncio.to_thread(pdf_reports.render, "cutover_runbook.html",
                                       svc.runbook_pdf_context(tenant.name, wave, sim, sts))
    file_name = f"cutover_runbook_{wave.name.replace(' ', '_')}.{fmt}"
    await db.run_sync(lambda s: store_report_file(
        s, t, kind="cutover_runbook", data=data, file_name=file_name, content_type=CONTENT_TYPES[fmt],
        params={"wave_id": str(wave_id), "verdict": sim["verdict"]}, created_by=uid,
        created_by_email=current_user_label(), name=f"Cutover runbook: {wave.name}"))
    await db.commit()
    return Response(content=data, media_type=CONTENT_TYPES[fmt],
                    headers={"Content-Disposition": content_disposition(file_name)})
