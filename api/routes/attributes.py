"""Attributes from text (docs/phase2/W5-scale-aletheia-spec.md section 9.3).

GET  /api/v1/attributes/status                         switch, on-premises model state, sources
POST /api/v1/attributes/runs                           queue a run (202, job); 409 when classification tables are missing
GET  /api/v1/attributes/runs, /runs/{id}               runs, with counts and calibration
GET  /api/v1/attributes/runs/{id}/items                review queue, keyset paged
POST /api/v1/attributes/items/decide                   accept | correct | reject
POST /api/v1/attributes/runs/{id}/accept-bulk          through the precision gate (409 sample_review_required)
GET  /api/v1/attributes/objects/{module}/{object_key}  one object's proposals
GET  /api/v1/attributes/runs/{id}/export               classification load file (CSV), audited
GET  /api/v1/attributes/extract-settings               language and class type of the text extract (view)
PUT  /api/v1/attributes/extract-settings               set them (manage_settings), audited; not behind the attribute switch
GET  /api/v1/attributes/lexicon, PUT /lexicon/{id}     steward switch of a lexicon entry
POST /api/v1/attributes/sources                        register an uploaded text file for a module

Nothing is written to SAP. Every write is audited and runs under the tenant's row-level security.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.config import settings
from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import attr_extraction as svc
from api.services import jobs
from api.services.tenant_settings import put_setting
from api.services.object_access import require_object, require_writable
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path, write_audit

router = APIRouter(prefix="/api/v1", tags=["attributes"], dependencies=[Depends(licensed_module())])


def _on() -> None:
    if not settings.attr_extract:
        raise HTTPException(status_code=404, detail="Attribute extraction is switched off.")


class RunIn(BaseModel):
    module: str = Field(..., min_length=1, max_length=64)
    version_id: Optional[uuid.UUID] = None


class DecideIn(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=500)
    action: Literal["accept", "correct", "reject"]
    corrected: Optional[dict] = None


class BulkIn(BaseModel):
    target: str = Field(..., min_length=1, max_length=64)
    method: str = Field(..., min_length=1, max_length=32)


class LexiconPatch(BaseModel):
    enabled: bool


class RunQueuedOut(BaseModel):
    id: str
    job_id: str


class DecideOut(BaseModel):
    updated: int
    skipped: list[dict[str, Any]] = []
    batch_id: Optional[str] = None


class BulkOut(BaseModel):
    accepted: int
    decided: int = 0
    batch_id: Optional[str] = None


class ExtractSettingsIn(BaseModel):
    """None resets that setting to its default; a list replaces it (checked in sap.extraction_registry.clean_codes)."""
    text_languages: Optional[list[str]] = Field(None, max_length=10)
    class_types: Optional[list[str]] = Field(None, max_length=10)


class ExtractSettingsOut(BaseModel):
    text_languages: list[str]
    class_types: list[str]
    defaults: dict[str, list[str]]


class LexiconSetOut(BaseModel):
    id: str
    enabled: bool


class SourceIn(BaseModel):
    module: str = Field(..., min_length=1, max_length=64)
    file_id: uuid.UUID
    label: Optional[str] = Field(None, max_length=200)


_RUN = ("id::text AS id, version_id::text AS version_id, module, status, model_kind, model_name, counts, object_key, "
        "sha256, error, requested_by_label, created_at, finished_at")


def _run_row(r) -> dict:
    d = dict(r._mapping)
    d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
    d["finished_at"] = d["finished_at"].isoformat() if d.get("finished_at") else None
    return d


def _actor(request: Request) -> SimpleNamespace:
    return SimpleNamespace(id=current_user_id(request), label=current_user_label())


async def _module_of_run(db: AsyncSession, tenant: Tenant, run_id: uuid.UUID) -> str:
    await _rls(db, tenant)
    m = (await db.execute(text("SELECT module FROM attr_extraction_runs WHERE id = :r AND tenant_id = :t"),
                          {"r": run_id, "t": tenant.id})).scalar()
    if m is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return m


@router.get("/attributes/status")
async def status(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                 _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    from api.services import aletheia_extract

    modules = sorted({m for m in ("material_master",) if svc.sources(m)})
    return {"enabled": bool(settings.attr_extract), "model": aletheia_extract.status(),
            "sources": [{"module": m, "sources": svc.sources(m)} for m in modules]}


@router.post("/attributes/runs", status_code=202, response_model=RunQueuedOut, dependencies=[Depends(_on)])
async def start_run(body: RunIn, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                    _role: str = Depends(require_permission("analyse", scope=scope_from_path))):
    require_object(request, body.module)
    require_writable(request, "analyse", body.module)
    if not svc.sources(body.module):
        raise HTTPException(status_code=404, detail="This object has no text sources.")
    await _rls(db, tenant)
    t = str(tenant.id)

    def _prepare(s):
        from api.services import snapshot_store

        v = str(body.version_id) if body.version_id else s.execute(text(
            """SELECT m.version_id::text FROM snapshot_manifests m WHERE m.tenant_id = CAST(:t AS uuid)
                  AND EXISTS (SELECT 1 FROM snapshot_objects o WHERE o.manifest_id = m.id AND o.table_name = 'MARA')
                ORDER BY m.sealed_at DESC LIMIT 1"""), {"t": t}).scalar()
        if v is None:
            return None, ["MARA"]
        have = snapshot_store.current_objects(s, t, v)
        return v, [x for x in svc.CLASSIFICATION if x not in have]

    version_id, missing = await db.run_sync(_prepare)
    if version_id is None or missing:
        return JSONResponse(status_code=409, content={"detail": "classification_tables_missing", "tables": missing})
    rid = uuid.uuid4()
    try:
        await db.execute(text("""INSERT INTO attr_extraction_runs (id, tenant_id, version_id, module, requested_by, requested_by_label)
                                 VALUES (:i, :t, CAST(:v AS uuid), :m, CAST(:u AS uuid), :l)"""),
                         {"i": rid, "t": tenant.id, "v": version_id, "m": body.module, "u": current_user_id(request),
                          "l": current_user_label()})
        await write_audit(db, tenant.id, request, "attribute_run_queued", "attr_extraction_run", str(rid), None,
                          {"module": body.module, "version_id": version_id})
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return JSONResponse(status_code=409, content={"detail": "run_already_active"})
    job_id = f"attrextract-{uuid.uuid4()}"
    jobs.start_job(t, job_id, "attribute_extraction", "Extract attributes from text", status="queued", run_id=str(rid))
    from workers.celery_app import celery_app
    celery_app.send_task("workers.tasks.attributes.run_extraction", args=[t, str(rid), job_id])
    return {"id": str(rid), "job_id": job_id}


@router.get("/attributes/runs")
async def list_runs(request: Request, module: str = Query(..., min_length=1), db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant),
                    _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    require_object(request, module)
    await _rls(db, tenant)
    rows = (await db.execute(text(f"SELECT {_RUN} FROM attr_extraction_runs WHERE tenant_id = :t AND module = :m "
                                  "ORDER BY created_at DESC LIMIT 50"), {"t": tenant.id, "m": module})).fetchall()
    return {"items": [_run_row(r) for r in rows]}


@router.get("/attributes/runs/{run_id}")
async def get_run(run_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    module = await _module_of_run(db, tenant, run_id)
    require_object(request, module)
    row = (await db.execute(text(f"SELECT {_RUN} FROM attr_extraction_runs WHERE id = :r"), {"r": run_id})).fetchone()
    cal = await db.run_sync(lambda s: svc.calibration(s, str(tenant.id), module))
    return {**_run_row(row), "calibration": cal}


@router.get("/attributes/runs/{run_id}/items")
async def run_items(run_id: uuid.UUID, request: Request, status: str = "open", target: Optional[str] = None,
                    outcome: Optional[str] = None, limit: int = Query(50, ge=1, le=200), after: Optional[str] = None,
                    db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                    _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    module = await _module_of_run(db, tenant, run_id)
    require_object(request, module)
    try:
        return await db.run_sync(lambda s: svc.page(s, str(tenant.id), str(run_id), status=status, target=target,
                                                    outcome=outcome, limit=limit, after=after))
    except ValueError:
        raise HTTPException(status_code=422, detail="Bad cursor.")


@router.post("/attributes/items/decide", response_model=DecideOut)
async def decide(body: DecideIn, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                 _role: str = Depends(require_permission("propose", scope=scope_from_path))):
    await _rls(db, tenant)
    ids = [str(i) for i in body.ids]
    mods = (await db.execute(text("SELECT DISTINCT module FROM attr_extractions WHERE tenant_id = :t AND id = ANY(CAST(:i AS uuid[]))"),
                             {"t": tenant.id, "i": ids})).scalars().all()
    for m in mods:
        require_object(request, m)
        require_writable(request, "propose", m)
    try:
        out = await db.run_sync(lambda s: svc.decide(s, str(tenant.id), ids, body.action, body.corrected, _actor(request)))
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(e))
    await write_audit(db, tenant.id, request, f"attribute_{body.action}", "attr_extraction", ids[0], None,
                      {"count": out["updated"], "batch_id": out["batch_id"]})
    await db.commit()
    return out


@router.post("/attributes/runs/{run_id}/accept-bulk", response_model=BulkOut)
async def accept_bulk(run_id: uuid.UUID, body: BulkIn, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant),
                      _role: str = Depends(require_permission("approve", scope=scope_from_path))):
    from api.services.rule_gate import GateRequired

    module = await _module_of_run(db, tenant, run_id)
    require_object(request, module)
    require_writable(request, "approve", module)
    try:
        out = await db.run_sync(lambda s: svc.accept_bulk(s, str(tenant.id), str(run_id), body.target, body.method, _actor(request)))
    except GateRequired as g:
        await db.commit()  # the review that was opened stays
        return JSONResponse(status_code=409, content={"detail": "sample_review_required", "review": g.review})
    except LookupError:
        await db.rollback()
        raise HTTPException(status_code=404, detail="The run has no proposals file yet.")
    if out.get("error"):
        await db.rollback()
        return JSONResponse(status_code=413, content={"detail": out["error"], "count": out["count"]})
    await write_audit(db, tenant.id, request, "attribute_bulk_accepted", "attr_extraction_run", str(run_id), None,
                      {"target": body.target, "method": body.method, "accepted": out["accepted"], "decided": out.get("decided", 0)})
    await db.commit()
    return out


@router.get("/attributes/objects/{module}/{object_key:path}")
async def for_object(module: str, object_key: str, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    require_object(request, module)
    await _rls(db, tenant)
    return {"items": await db.run_sync(lambda s: svc.for_object(s, str(tenant.id), module, object_key))}


@router.get("/attributes/runs/{run_id}/export", response_class=Response)
async def export(run_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                 _role: str = Depends(require_permission("approve", scope=scope_from_path))):
    module = await _module_of_run(db, tenant, run_id)
    require_object(request, module)
    data = await db.run_sync(lambda s: svc.export(s, str(tenant.id), str(run_id)))
    await write_audit(db, tenant.id, request, "attribute_export", "attr_extraction_run", str(run_id), None, {"bytes": len(data)})
    await db.commit()
    return Response(content=data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="attribute-values-{run_id}.csv"'})


@router.get("/attributes/lexicon")
async def lexicon(request: Request, module: str = Query(..., min_length=1), db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    require_object(request, module)
    await _rls(db, tenant)
    rows = (await db.execute(text("""SELECT id::text AS id, target, token, value, support, confidence::float AS confidence,
                                            source, enabled FROM attr_lexicon WHERE tenant_id = :t AND module = :m
                                      ORDER BY support DESC, token LIMIT 500"""), {"t": tenant.id, "m": module})).mappings().all()
    return {"items": [dict(r) for r in rows]}


@router.put("/attributes/lexicon/{entry_id}", response_model=LexiconSetOut)
async def set_lexicon(entry_id: uuid.UUID, body: LexiconPatch, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant),
                      _role: str = Depends(require_permission("manage_rules", scope=scope_from_path))):
    await _rls(db, tenant)
    row = (await db.execute(text("UPDATE attr_lexicon SET enabled = :e, updated_at = now() WHERE id = :i AND tenant_id = :t "
                                 "RETURNING module"), {"e": body.enabled, "i": entry_id, "t": tenant.id})).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Lexicon entry not found.")
    require_object(request, row[0])
    await write_audit(db, tenant.id, request, "attribute_lexicon_set", "attr_lexicon", str(entry_id), None, {"enabled": body.enabled})
    await db.commit()
    return {"id": str(entry_id), "enabled": body.enabled}


@router.post("/attributes/sources", status_code=201)
async def add_source(body: SourceIn, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("manage_rules", scope=scope_from_path))):
    require_object(request, body.module)
    if not svc.sources(body.module):
        raise HTTPException(status_code=404, detail="This object has no text sources.")
    await _rls(db, tenant)
    sid = uuid.uuid4()
    await db.execute(text("""INSERT INTO attr_sources (id, tenant_id, module, kind, file_id, label, created_by_label)
                             VALUES (:i, :t, :m, 'upload', :f, :l, :u)"""),
                     {"i": sid, "t": tenant.id, "m": body.module, "f": body.file_id, "l": body.label,
                      "u": current_user_label()})
    await write_audit(db, tenant.id, request, "attribute_source_added", "attr_source", str(sid), None, {"module": body.module})
    await db.commit()
    return {"id": str(sid), "module": body.module, "kind": "upload", "file_id": str(body.file_id), "label": body.label}


def _extract_settings_out(mine: dict) -> dict:
    from sap import extraction_registry as reg

    return {"text_languages": mine["text_languages"] or reg.DEFAULT_TEXT_LANGUAGES,
            "class_types": mine["class_types"] or reg.DEFAULT_CLASS_TYPES,
            "defaults": {"text_languages": reg.DEFAULT_TEXT_LANGUAGES, "class_types": reg.DEFAULT_CLASS_TYPES}}


@router.get("/attributes/extract-settings", response_model=ExtractSettingsOut)
async def get_extract_settings(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("view", scope=scope_from_path))):
    await _rls(db, tenant)
    return _extract_settings_out(await db.run_sync(lambda s: svc.extract_settings(s, str(tenant.id))))


@router.put("/attributes/extract-settings", response_model=ExtractSettingsOut)
async def put_extract_settings(body: ExtractSettingsIn, request: Request, db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("manage_settings", scope=scope_from_path))):
    from sap.extraction_registry import clean_codes

    try:
        new = {"extract.text_languages": clean_codes(body.text_languages, "language") if body.text_languages is not None else None,
               "extract.class_types": clean_codes(body.class_types, "class type") if body.class_types is not None else None}
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await _rls(db, tenant)
    for k, v in new.items():
        if v is None:
            await db.execute(text("DELETE FROM tenant_settings WHERE tenant_id = :t AND key = :k"), {"t": tenant.id, "k": k})
        else:
            await put_setting(db, tenant.id, k, v, current_user_id(request))
    mine = await db.run_sync(lambda s: svc.extract_settings(s, str(tenant.id)))
    await write_audit(db, tenant.id, request, "attributes.extract_settings", "tenant_settings", "extract", None,
                      {k.split(".", 1)[1]: v for k, v in new.items()})
    await db.commit()
    return _extract_settings_out(mine)
