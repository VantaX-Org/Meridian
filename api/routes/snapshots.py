"""Snapshots endpoints (docs/phase2/W1-foundation-spec.md section 10.1).

GET  /api/v1/snapshots/{version_id}/manifest        the sealed manifest: digests, objects, events, pending tombstones
POST /api/v1/snapshots/{version_id}/verify          queue a digest check of every stored object (manage_settings, the admin permission)
GET  /api/v1/snapshots/{version_id}/delta           per table inserted, updated, deleted counts and whether keys exist
GET  /api/v1/snapshots/{version_id}/delta/{table}   one page of the changed keys of a table

Tenant row level security applies to every query, and every query also carries the tenant id.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import columnar, jobs, snapshot_store
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1/snapshots", tags=["snapshots"], dependencies=[Depends(licensed_module())])

MAX_PAGE = 500


class ObjectOut(BaseModel):
    kind: str = Field(description="table, delta or changedocs.")
    table: str = Field(description="SAP table or entity set; CDHDR for change documents.")
    generation: int = Field(description="1 at seal; higher after an erasure rewrite.")
    row_count: int
    bytes: int
    sha256: str = Field(description="sha256 of the stored bytes of this generation.")
    schema_hash: str
    reason: Optional[str] = Field(None, description="erasure for a rewritten generation.")


class EventOut(BaseModel):
    event: str = Field(description="tombstone, compacted, verified, verify_failed or purged.")
    table: Optional[str] = None
    detail: dict[str, Any] = Field(default_factory=dict, description="Counts and digests only.")
    at: datetime


class LastVerified(BaseModel):
    at: datetime
    ok: bool


class ManifestOut(BaseModel):
    version_id: str
    manifest_sha256: str
    sealed_at: datetime
    sealed_by: str = Field(description="extraction, or backfill (it proves no change since sealed_at only).")
    extraction_mode: str
    system_id: Optional[str] = None
    baseline_version_id: Optional[str] = None
    table_count: int
    row_count: int
    bytes: int
    purged: bool = Field(description="The stored objects were purged; the manifest stays as evidence.")
    objects: list[ObjectOut]
    events: list[EventOut]
    pending_tombstones: list[str] = Field(description="Tables whose erased rows are hidden but not yet rewritten.")
    last_verified: Optional[LastVerified] = None


class VerifyQueued(BaseModel):
    job_id: str


class DeltaTable(BaseModel):
    table: str
    inserted: Optional[int] = None
    updated: Optional[int] = None
    deleted: Optional[int] = None
    has_keys: bool = Field(description="A delta set of changed keys is stored for this table.")


class DeltaOut(BaseModel):
    tables: list[DeltaTable]


class DeltaKey(BaseModel):
    record_key: str
    op: str = Field(description="I inserted, U updated, D deleted.")


class DeltaPage(BaseModel):
    items: list[DeltaKey]
    next: Optional[str] = Field(None, description="Pass as after for the next page; null on the last page.")


def _version(version_id: str) -> str:
    try:
        return str(uuid.UUID(version_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="No snapshot for this version.") from None


@router.get("/{version_id}/manifest", response_model=ManifestOut,
            dependencies=[Depends(require_permission("view"))])
async def get_manifest(version_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    v, t = _version(version_id), str(tenant.id)
    await _rls(db, tenant)
    m = await db.run_sync(lambda s: snapshot_store.manifest(s, t, v))
    if m is None:
        raise HTTPException(status_code=404, detail="No snapshot for this version.")
    return m


@router.post("/{version_id}/verify", response_model=VerifyQueued, status_code=202,
             dependencies=[Depends(require_permission("manage_settings"))])
async def verify(version_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    v, t = _version(version_id), str(tenant.id)
    await _rls(db, tenant)
    if await db.run_sync(lambda s: snapshot_store.manifest(s, t, v)) is None:
        raise HTTPException(status_code=404, detail="No snapshot for this version.")
    job_id = f"snapverify-{uuid.uuid4()}"
    jobs.start_job(t, job_id, "snapshot_verify", "Verify snapshot digests", status="queued", version_id=v)
    from workers.celery_app import celery_app
    celery_app.send_task("workers.tasks.snapshots.verify_snapshot", args=[t, v, job_id])
    return {"job_id": job_id}


@router.get("/{version_id}/delta", response_model=DeltaOut, dependencies=[Depends(require_permission("view"))])
async def get_delta(version_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    v, t = _version(version_id), str(tenant.id)
    await _rls(db, tenant)
    if await db.run_sync(lambda s: snapshot_store.manifest(s, t, v)) is None:
        raise HTTPException(status_code=404, detail="No snapshot for this version.")
    rows = (await db.execute(text(
        "SELECT table_name, inserted, updated, deleted FROM extraction_changes "
        "WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) ORDER BY table_name"),
        {"t": t, "v": v})).mappings().all()
    keyed = set(await db.run_sync(lambda s: snapshot_store.current_objects(s, t, v, "delta")))
    return {"tables": [{"table": r["table_name"], "inserted": r["inserted"], "updated": r["updated"],
                        "deleted": r["deleted"], "has_keys": r["table_name"] in keyed} for r in rows]}


@router.get("/{version_id}/delta/{table:path}", response_model=DeltaPage,
            dependencies=[Depends(require_permission("view"))])
async def get_delta_page(version_id: str, table: str, op: Optional[str] = Query(None, pattern="^[IUD]$"),
                         limit: int = Query(50, ge=1, le=MAX_PAGE), after: Optional[str] = Query(None, max_length=500),
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    v, t = _version(version_id), str(tenant.id)
    await _rls(db, tenant)
    if await db.run_sync(lambda s: snapshot_store.manifest(s, t, v)) is None:
        raise HTTPException(status_code=404, detail="No snapshot for this version.")
    if table not in await db.run_sync(lambda s: snapshot_store.current_objects(s, t, v, "delta")):
        raise HTTPException(status_code=404, detail="No stored delta keys for this table.")
    # ponytail: the bounded read (one page, 256 MB, one thread) runs on the request's connection and blocks the
    # event loop for its duration; move to a thread once delta pages are slow
    rows = await db.run_sync(lambda s: columnar.delta_page(s, t, v, table, op=op, limit=limit + 1, after=after))
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": rows, "next": rows[-1]["record_key"] if more and rows else None}
