"""Process evidence endpoints (docs/phase2/W3-process-spec.md section 13.1).

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
The work is in api/services/process_evidence (sync); the routes call it through ``AsyncSession.run_sync`` so it
sees the same transaction and the same row level security.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from typing import Any, Optional

from celery import chain
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.config import settings
from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services import process_evidence as pe
from api.services.purge import Actor
from api.services.rbac import require_permission, scope_from_path

logger = logging.getLogger("meridian.process_evidence")
router = APIRouter(prefix="/api/v1", tags=["process-evidence"], dependencies=[Depends(licensed_module())])

VIEW = [Depends(require_permission("view", scope=scope_from_path))]


class Run(BaseModel):
    id: str
    system_id: str
    version_id: Optional[str] = None
    status: str
    changedoc_from: Optional[date] = None
    doc_from: Optional[date] = None
    evidence_date: Optional[date] = None
    values_mode: str
    coverage: dict[str, dict[str, Any]] = {}
    stages: dict[str, dict[str, Any]] = {}
    manifest_sha256: Optional[str] = None
    error: Optional[str] = None
    requested_by_label: Optional[str] = None
    created_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class RunList(BaseModel):
    items: list[Run]


class Started(BaseModel):
    run_id: str
    job_id: str


class Current(BaseModel):
    run: Optional[Run] = None
    stale: bool
    age_days: Optional[int] = None


class Flow(BaseModel):
    items: list[dict[str, Any]]


def _uuid(value: str, what: str = "id") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found") from None


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


def _model(run: dict) -> Run:
    return Run(**{k: run.get(k) for k in Run.model_fields if k in run})


@router.post("/systems/{system_id}/process-evidence/runs", response_model=Started, status_code=202,
             dependencies=[Depends(require_permission("run_process_discovery", scope=scope_from_path))])
async def start_run(system_id: str, request: Request, tenant: Tenant = Depends(get_tenant),
                    db: AsyncSession = Depends(get_db)) -> Started:
    sid = _uuid(system_id, "System")
    await _rls(db, tenant)
    if not (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                             {"s": sid, "t": str(tenant.id)})).fetchone():
        raise HTTPException(status_code=404, detail="System not found")
    actor = Actor(user_id=getattr(request.state, "local_user_id", None),
                  email=getattr(request.state, "local_user_email", None))
    licensed = getattr(request.state, "licensed_modules", None)
    try:
        out = await db.run_sync(lambda s: pe.start(s, str(tenant.id), sid, actor, chain=chain, licensed=licensed))
    except pe.EvidenceError as e:
        raise HTTPException(status_code=e.status, detail=e.message) from None
    return Started(**out)


@router.get("/systems/{system_id}/process-evidence/runs", dependencies=VIEW, response_model=RunList)
async def list_runs(system_id: str, limit: int = Query(50, ge=1, le=500), tenant: Tenant = Depends(get_tenant),
                    db: AsyncSession = Depends(get_db)) -> RunList:
    sid = _uuid(system_id, "System")
    await _rls(db, tenant)
    runs = await db.run_sync(lambda s: pe.list_runs(s, str(tenant.id), sid, limit))
    return RunList(items=[_model(r) for r in runs])


@router.get("/process-evidence/runs/{run_id}", dependencies=VIEW, response_model=Run)
async def get_run(run_id: str, tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db)) -> Run:
    rid = _uuid(run_id, "Run")
    await _rls(db, tenant)
    run = await db.run_sync(lambda s: pe.get_run(s, str(tenant.id), rid))
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return _model(run)


@router.get("/systems/{system_id}/process-evidence/current", dependencies=VIEW, response_model=Current)
async def current(system_id: str, tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db)) -> Current:
    sid = _uuid(system_id, "System")
    await _rls(db, tenant)
    run = await db.run_sync(lambda s: pe.current(s, str(tenant.id), sid))
    return Current(run=_model(run) if run else None, stale=pe.is_stale(run, settings.blast_max_age_days),
                   age_days=pe.age_days(run))


@router.get("/process-evidence/runs/{run_id}/flow", dependencies=VIEW, response_model=Flow)
async def flow(run_id: str, doc_type: str = Query(..., min_length=1, max_length=40),
               doc_key: str = Query(..., min_length=1, max_length=60), tenant: Tenant = Depends(get_tenant),
               db: AsyncSession = Depends(get_db)) -> Flow:
    """Documents before and after one document, from predecessor fields: ``items`` is at most 50 of
    ``{from: {table, key}, to: {table, key}, type, date}``. A run whose tables were not read answers an empty list."""
    rid = _uuid(run_id, "Run")
    await _rls(db, tenant)
    run = await db.run_sync(lambda s: pe.get_run(s, str(tenant.id), rid))
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if run["status"] not in ("done", "partial") or not run.get("version_id"):
        return Flow(items=[])

    def read(session) -> list[dict]:
        from api.services import columnar
        from api.services.process_evidence import docflow
        from sap.extraction_plan import evidence_flow

        tables = sorted({t for e in evidence_flow() for t in (e["from"], e["to"])})
        with columnar.connect() as con:
            views = pe.views(con, session, run, tables)
            return docflow.chain(con, views, doc_type, doc_key, 50)

    try:
        items = await db.run_sync(read)
    except Exception:  # noqa: BLE001 - storage or engine trouble is not the caller's to debug
        logger.exception("document flow of run %s failed", rid)
        raise HTTPException(status_code=503, detail="The document flow could not be read") from None
    return Flow(items=items)
