"""SuccessFactors pre-flight: run it on its own for a system, read the stored result, or read the one an
extract recorded with its version. ``format=json`` (default) gives the sets, summary and permission checklist;
``csv`` and ``md`` give the checklist of permissions to grant as a download."""
from __future__ import annotations

import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services.rbac import require_permission, scope_from_path
from sap.sf_preflight import checklist, checklist_csv, checklist_markdown, summary

router = APIRouter(prefix="/api/v1", tags=["systems"])
Format = Literal["json", "csv", "md"]


def _answer(sets: list[dict], fmt: Format, name: str, extra: dict | None = None):
    if fmt == "csv":
        return Response(checklist_csv(sets), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="meridian-sf-permissions-{name}.csv"'})
    if fmt == "md":
        return Response(checklist_markdown(sets), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="meridian-sf-permissions-{name}.md"'})
    return {**(extra or {}), "summary": summary(sets), "permissions_to_grant": checklist(sets), "sets": sets}


async def _system_type(db: AsyncSession, tenant: Tenant, system_id: str) -> str:
    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    row = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
                            {"sid": system_id, "tid": str(tenant.id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="System not found")
    return row[0]


@router.post("/systems/{system_id}/sf-preflight", status_code=202)
async def start_preflight(system_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                          role: str = Depends(require_permission("manage_systems", scope=scope_from_path))) -> dict:
    """Queue the pre-flight of a SuccessFactors system: one $count per entity set, no data read."""
    if await _system_type(db, tenant, system_id) != "successfactors":
        raise HTTPException(status_code=422, detail="The pre-flight is for SuccessFactors systems")
    from workers.tasks.run_sf_preflight import run_sf_preflight
    return {"task_id": run_sf_preflight.delay(str(tenant.id), system_id).id, "status": "queued"}


@router.get("/systems/{system_id}/sf-preflight")
async def get_preflight(system_id: str, format: Format = "json", db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant),
                        role: str = Depends(require_permission("view", scope=scope_from_path))):
    """The last stored pre-flight of a system (404 until one has run)."""
    await _system_type(db, tenant, system_id)
    from api.config import settings
    from api.services.storage import download_file
    from workers.tasks.run_sf_preflight import result_key
    try:
        stored = json.loads(download_file(settings.minio_bucket_uploads, result_key(str(tenant.id), system_id)))
    except Exception:
        raise HTTPException(status_code=404, detail="No pre-flight has run for this system")
    return _answer(stored["sets"], format, system_id[:8],
                   {"system_id": system_id, "checked_at": stored.get("checked_at")})


@router.get("/versions/{version_id}/sf-preflight")
async def get_version_preflight(version_id: str, format: Format = "json", db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant),
                                role: str = Depends(require_permission("view", scope=scope_from_path))):
    """The pre-flight an extract ran as its first step, stored with the version."""
    try:
        uuid.UUID(version_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Version not found")
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    row = (await db.execute(text("SELECT metadata->'sf_preflight' FROM analysis_versions "
                                 "WHERE id = :vid AND tenant_id = :tid"),
                            {"vid": version_id, "tid": str(tenant.id)})).first()
    if row is None or not row[0]:
        raise HTTPException(status_code=404, detail="This version has no SuccessFactors pre-flight")
    sets = row[0] if isinstance(row[0], list) else json.loads(row[0])
    return _answer(sets, format, version_id[:8], {"version_id": version_id})
