"""Source guard endpoints (docs/phase2/W1-foundation-spec.md section 10.4).

GET  /api/v1/source-guard/runs   what the guard checked after each delta extraction, and what it could not check
POST /api/v1/source-guard/run    run it again for one version (idempotent: no second review for the same decision)

Permissions view and manage_settings (administrators); RLS; every query carries the tenant id.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import source_guard
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1/source-guard", tags=["source-guard"], dependencies=[Depends(licensed_module())])


class GuardRunOut(BaseModel):
    version_id: str = Field(description="The delta extraction that was checked.")
    baseline_version_id: Optional[str] = Field(None, description="The extraction it was compared with.")
    status: str = Field(description="done, skipped or failed.")
    decisions_checked: int = Field(description="Standing decisions looked at.")
    flagged: int = Field(description="Decisions on a record changed in SAP since.")
    flagged_named: int = Field(description="Of those, how many name the SAP user who changed it.")
    tables_compared: int = Field(description="Tables with decisions that could be checked.")
    tables_not_compared: list[str] = Field(description="Tables with decisions that could not be checked.")
    changedocs: bool = Field(description="True when change documents were extracted for this run.")
    field_detail: str = Field("none", description="none, partial or full: how much of the changed-field detail (CDPOS) the run had.")
    flagged_judged: int = Field(0, description="Reviews opened where a field the decision judged was changed.")
    created_at: datetime = Field(description="When the guard ran.")


class GuardRunsOut(BaseModel):
    items: list[GuardRunOut]


class GuardRunIn(BaseModel):
    version_id: str = Field(description="The delta extraction to check.")


class JobOut(BaseModel):
    job_id: str


@router.get("/runs", response_model=GuardRunsOut, dependencies=[Depends(require_permission("view"))])
async def list_runs(system_id: Optional[str] = Query(None, max_length=100, description="source system id, or 'upload'"),
                    limit: int = Query(20, ge=1, le=500),
                    db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    return {"items": await db.run_sync(lambda s: source_guard.last_runs(s, str(tenant.id), system_id, limit))}


@router.post("/run", response_model=JobOut, status_code=202, dependencies=[Depends(require_permission("manage_settings"))])
async def run_guard(body: GuardRunIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    from api.config import settings
    if not settings.source_guard:
        raise HTTPException(status_code=409, detail="The source edit guard is turned off on this installation.")
    await _rls(db, tenant)
    try:
        found = (await db.execute(text(
            "SELECT 1 FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
            {"v": body.version_id, "t": str(tenant.id)})).scalar()
    except Exception:  # a malformed id
        await db.rollback()
        found = None
    if not found:
        raise HTTPException(status_code=404, detail="No such run.")
    from workers.tasks.decision_guard import run_source_guard
    return {"job_id": run_source_guard.delay(str(tenant.id), body.version_id).id}
