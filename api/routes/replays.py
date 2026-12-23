"""Replays endpoints (docs/phase2/W1-foundation-spec.md section 10.5).

POST /api/v1/replays                 re-run a past snapshot: with the rules it ran under, or with today's
GET  /api/v1/replays                 replays of a run, newest first (and the digests recorded when it first finished)
GET  /api/v1/replays/{id}            one replay: digests, whether it matches the original, and what is guaranteed
GET  /api/v1/replays/{id}/diff       what differs from the stored run, one page
GET  /api/v1/replays/{id}/download   one of the three canonical files, byte for byte as hashed

A replay writes nothing to findings, records or the work list. Permissions view and analyse; RLS.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import replay
from api.services.purge import Actor
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1/replays", tags=["replays"], dependencies=[Depends(licensed_module())])


class ReplayIn(BaseModel):
    version_id: str = Field(description="The run to replay.")
    rules: Literal["as_run", "current"] = Field("as_run", description="The rules the run used, or today's.")
    ledger_seq: Optional[int] = Field(None, ge=0, description="Ledger position for the work list; null: the one "
                                                              "recorded with the original run.")
    modules: Optional[list[str]] = Field(None, description="Only these objects of the run; null: all of them.")


class ReplayStarted(BaseModel):
    id: str
    job_id: str


class ReplayOut(BaseModel):
    id: str
    version_id: str
    kind: str = Field(description="original (digests recorded when the run finished) or replay.")
    rules: str
    status: str
    ledger_seq: int
    modules: list[str]
    rule_set: Optional[str] = None
    engine_version: Optional[str] = None
    manifest_sha256: Optional[str] = None
    result_sha256: Optional[str] = None
    findings_sha256: Optional[str] = None
    records_sha256: Optional[str] = None
    worklist_sha256: Optional[str] = None
    counts: Optional[dict[str, Any]] = None
    matches_original: Optional[bool] = None
    diff: Optional[dict[str, Any]] = None
    guarantee: dict[str, Any] = Field(description="byte_exact, and the reasons when it is false.")
    error: Optional[str] = None
    requested_by_label: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class ReplayList(BaseModel):
    items: list[ReplayOut]


class DiffPage(BaseModel):
    items: list[dict[str, Any]]
    next: Optional[str] = None


def _missing(e: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail="No such replay.")


@router.post("", response_model=ReplayStarted, status_code=202, dependencies=[Depends(require_permission("analyse"))])
async def start_replay(body: ReplayIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    try:
        uuid.UUID(body.version_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="No such run.")
    actor = Actor(user_id=current_user_id(), email=current_user_label())
    try:
        out = await db.run_sync(lambda s: replay.request(s, str(tenant.id), body.version_id, rules=body.rules,
                                                         ledger_seq=body.ledger_seq, modules=body.modules, actor=actor))
    except replay.ReplayError as e:
        await db.rollback()
        raise HTTPException(status_code=e.status, detail=e.message)
    await db.commit()  # the job is sent after this commit
    return out


@router.get("", response_model=ReplayList, dependencies=[Depends(require_permission("view"))])
async def list_replays(version_id: Optional[str] = Query(None), limit: int = Query(50, ge=1, le=500),
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    if version_id:
        try:
            uuid.UUID(version_id)
        except ValueError:
            return {"items": []}
    return {"items": await db.run_sync(lambda s: replay.list_replays(s, str(tenant.id), version_id, limit))}


def _id(replay_id: str) -> str:
    try:
        return str(uuid.UUID(replay_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="No such replay.")


@router.get("/{replay_id}", response_model=ReplayOut, dependencies=[Depends(require_permission("view"))])
async def get_replay(replay_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    try:
        return await db.run_sync(lambda s: replay.get_replay(s, str(tenant.id), _id(replay_id)))
    except LookupError as e:
        raise _missing(e)


@router.get("/{replay_id}/diff", response_model=DiffPage, dependencies=[Depends(require_permission("view"))])
async def replay_diff(replay_id: str, kind: Literal["findings", "records"] = Query(...),
                      change: Literal["new", "gone", "changed"] = Query(...),
                      limit: int = Query(50, ge=1, le=500), after: Optional[str] = Query(None, max_length=1000),
                      db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    try:
        return await db.run_sync(lambda s: replay.diff_page(s, str(tenant.id), _id(replay_id), kind, change, limit, after))
    except LookupError as e:
        raise _missing(e)


@router.get("/{replay_id}/download", response_class=StreamingResponse, dependencies=[Depends(require_permission("view"))])
async def download_replay(replay_id: str, part: Literal["findings", "records", "worklist"] = Query(...),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    try:
        chunks = await db.run_sync(lambda s: replay.open_part(s, str(tenant.id), _id(replay_id), part))
    except LookupError as e:
        raise _missing(e)
    return StreamingResponse(chunks, media_type="application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="{part}.jsonl"'})
