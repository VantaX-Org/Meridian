"""SAP Fieldglass as a load destination (phase P4, docs/load/gaps.md R14). What is cited and what is a gap: sap/fieldglass.py.

GET  /api/v1/systems/{system_id}/fieldglass/connectors          the connectors Meridian loads, as the library documents
                                                                them and overlaid with this tenant's settings and
                                                                template: columns, custom, missing, gaps. No call.
PUT  /api/v1/systems/{system_id}/fieldglass/connectors/{object} the tenant's settings of one connector: its upload
                                                                and download connector names, version, Type header,
                                                                and the template downloaded from its Upload Data page.
POST /api/v1/systems/{system_id}/fieldglass/target-rules        generate the target rules from that catalogue and
                                                                store them with the system's other target rules.
POST /api/v1/migration/runs/{run_id}/fieldglass/dry-run         Meridian's dry run (SAP documents no validate mode):
                                                                the stored rules per modification type; keeps the
                                                                records' sha256 on the run for the four-eyes approval.
POST /api/v1/migration/runs/{run_id}/fieldglass/file            one connector's upload file (the template when no
                                                                record is given), for the Upload Data page.
POST /api/v1/migration/runs/{run_id}/fieldglass/file/read       a filled upload file back as {object: [row]}; the
                                                                object is the one whose Type header the file names.
POST /api/v1/migration/runs/{run_id}/fieldglass/upload          the upload, behind every guard: the server flag, no
                                                                sandbox, a second user's approval of exactly these
                                                                records, a target not PRD and flagged as a migration
                                                                target (check_safety), no BULK-FULL connector,
                                                                auth_preflight, the dry run passing again.
GET  /api/v1/migration/runs/{run_id}/fieldglass/uploads         the files the run sent, with their status.
POST /api/v1/migration/runs/{run_id}/fieldglass/reconcile       the read-back through each connector's download
                                                                connector (GET), compared per record.

The dry-run, upload, uploads and reconcile routes are deprecated aliases of the load contract's route family
(api/routes/loads.py, /api/v1/runs/{run_id}/load/fieldglass/...), answering a Deprecation header; their work is the
destination's (api/services/migration/destinations.py Fieldglass). The upload is queued and runs in the worker; each
record of an uploaded file is a row of load_records (fieldglass_uploads is its per-file view for one release).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import _audit, _load_approval, _set_rls
from api.routes.staging_load import StagingReconcileOut
from api.services.rbac import current_user_id, require_permission, scope_from_path
from api.services.step_up import require_step_up
from api.server_error import refused_as_http
from api.routes.loads import deprecated

router = APIRouter(prefix="/api/v1", tags=["migration"], dependencies=[Depends(licensed_module())])
FG = "fieldglass"
MAX_RECORDS = 50_000  # per call; the upload itself runs in the worker (workers/tasks/run_destination_load.py)
RECORD_CAP = 500
CSV = "text/csv"
OBJECT = r"^[a-z_]{2,40}$"

SELECT_SQL = text("SELECT object, connector_name, download_name, version, type_header, template "
                  "FROM fieldglass_connectors WHERE tenant_id = :t AND system_id = :s")


class FgConnectorBody(BaseModel):
    connector_name: Optional[str] = Field(default=None, max_length=200,
                                          description="the tenant's upload connector name (/api/vc/connector/<name>)")
    download_name: Optional[str] = Field(default=None, max_length=200,
                                         description="the tenant's download connector that reads the object back")
    version: Optional[Literal["API-V1.0", "API-A-V1.0", "BULK-DELTA-V1.0", "BULK-FULL-V1.0"]] = None
    type_header: Optional[str] = Field(default=None, max_length=200,
                                       description="the Type header when the tenant's connector uses its own name")
    template: Optional[str] = Field(default=None, max_length=200_000,
                                    description="the template file downloaded from the tenant's Upload Data page")


class FgColumnOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    type: Optional[str] = None
    required: Any = None
    source: Optional[str] = None


class FgConnectorOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    object: str
    name: str
    section: str
    pages: str
    versions: list[str]
    predecessors: list[str]
    unique: str
    connector: Optional[str] = None
    download: Optional[str] = None
    download_standard: str
    version: Optional[str] = None
    template: bool
    columns: list[FgColumnOut]
    custom: list[str]
    extra: list[str]
    missing: list[str]
    refusal: Optional[str] = Field(default=None, description="why an upload through it would be refused")


class FgCatalogueOut(BaseModel):
    connectors: list[FgConnectorOut]
    gaps: list[str]
    catalogue_hash: str


class FgRulesOut(BaseModel):
    rules: int
    by_family: dict[str, int]
    gaps: list[str]
    metadata_hash: str


class FgRecords(BaseModel):
    records: dict[str, list[dict[str, Any]]] = Field(description="connector object to rows, keyed by column header")


class FgFileIn(BaseModel):
    object: str = Field(pattern=OBJECT)
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_RECORDS)


class FgFileReadOut(BaseModel):
    object: str
    records: dict[str, list[dict[str, Any]]]
    unknown_columns: list[str]
    records_sha256: str


class FgDryRunOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    sets: dict[str, dict[str, Any]]
    records: dict[str, dict[str, list[dict[str, Any]]]]
    not_run: Any
    ok: bool
    test_run: str
    records_sha256: str
    order: list[str]
    stale: Optional[str] = None


class FgUploadRowOut(BaseModel):
    object: str
    status: str
    records: int
    http_code: Optional[int] = None
    message: Optional[str] = None
    file_sha256: Optional[str] = None
    uploaded_at: Optional[datetime] = None


class FgUploadOut(BaseModel):
    status: str
    reason: Optional[str] = None
    uploads: list[FgUploadRowOut] = []
    dry_run: Optional[FgDryRunOut] = None
    job_id: Optional[str] = Field(default=None, description="the queued upload (GET /runs/{id}/load/fieldglass/jobs/{job})")


class FgUploadsOut(BaseModel):
    uploads: list[FgUploadRowOut]


def _size(records: dict[str, list]) -> None:
    if sum(len(v) for v in records.values()) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call.")


def _stored(rows: Any) -> dict[str, dict]:
    return {r[0]: {"connector_name": r[1], "download_name": r[2], "version": r[3], "type_header": r[4],
                   "template": r[5]} for r in rows}


async def _fg_system(db: AsyncSession, system_id: str) -> None:
    row = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"), {"s": system_id})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="System not found.")
    if row[0] != FG:
        raise HTTPException(status_code=422, detail="The system is not an SAP Fieldglass system.")


# ── the system's connectors and rules ────────────────────────────────────────


@router.get("/systems/{system_id}/fieldglass/connectors", response_model=FgCatalogueOut)
async def fieldglass_connectors(system_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant),
                                _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The connectors Meridian loads into this Fieldglass system, documented layout and tenant settings."""
    from sap import fieldglass as fg
    await _set_rls(db, tenant.id)
    await _fg_system(db, str(system_id))
    stored = _stored((await db.execute(SELECT_SQL, {"t": str(tenant.id), "s": str(system_id)})).fetchall())
    cat = fg.catalogue(stored)
    return {"connectors": [{**m, "refusal": fg.upload_refusal(m)} for m in cat["sets"].values()],
            "gaps": cat["gaps"], "catalogue_hash": fg.catalogue_hash(stored)}


@router.put("/systems/{system_id}/fieldglass/connectors/{obj}", response_model=FgConnectorOut)
async def put_fieldglass_connector(system_id: uuid.UUID, obj: str, body: FgConnectorBody, request: Request,
                                   db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                                   _role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                   ) -> dict:
    """Keep the tenant's settings of one connector. A field left out keeps the stored value."""
    from sap import fieldglass as fg
    if obj not in fg.layouts():
        raise HTTPException(status_code=404, detail="Not a Fieldglass connector Meridian loads.")
    if body.template is not None and not fg.read_file(body.template)["columns"]:
        raise HTTPException(status_code=422, detail="The template has no column header row.")
    await _set_rls(db, tenant.id)
    await _fg_system(db, str(system_id))
    p = {"t": str(tenant.id), "s": str(system_id), "o": obj, **body.model_dump()}
    await db.execute(text("""
        INSERT INTO fieldglass_connectors (tenant_id, system_id, object, connector_name, download_name, version,
                                           type_header, template)
        VALUES (:t, :s, :o, :connector_name, :download_name, :version, :type_header, :template)
        ON CONFLICT (system_id, object) DO UPDATE SET
            connector_name = COALESCE(EXCLUDED.connector_name, fieldglass_connectors.connector_name),
            download_name = COALESCE(EXCLUDED.download_name, fieldglass_connectors.download_name),
            version = COALESCE(EXCLUDED.version, fieldglass_connectors.version),
            type_header = COALESCE(EXCLUDED.type_header, fieldglass_connectors.type_header),
            template = COALESCE(EXCLUDED.template, fieldglass_connectors.template), updated_at = now()"""), p)
    stored = _stored((await db.execute(SELECT_SQL, {"t": str(tenant.id), "s": str(system_id)})).fetchall())
    from api.services.rbac import write_audit
    await write_audit(db, tenant.id, request, "fieldglass.connector", "fieldglass_connectors", str(system_id), None,
                      {"object": obj, "version": body.version, "template": body.template is not None})
    await db.commit()
    m = fg.catalogue(stored)["sets"][obj]
    return {**m, "refusal": fg.upload_refusal(m)}


@router.post("/systems/{system_id}/fieldglass/target-rules", response_model=FgRulesOut)
async def fieldglass_target_rules(system_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                                  tenant: Tenant = Depends(get_tenant),
                                  _role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                  ) -> dict:
    """Generate the system's target rules from its connectors' catalogue and replace the stored ones (table
    sf_target_rules, shown by GET /systems/{id}/target-rules)."""
    from collections import Counter

    from api.services import sf_target_rules_store as store
    from api.services.rbac import write_audit
    from sap import fieldglass as fg
    await _set_rls(db, tenant.id)
    await _fg_system(db, str(system_id))
    p = {"t": str(tenant.id), "s": str(system_id)}
    stored = _stored((await db.execute(SELECT_SQL, p)).fetchall())
    got = fg.generate(fg.catalogue(stored))
    h = fg.catalogue_hash(stored)
    await db.execute(store.DELETE_SQL, p)
    for row in store.rows(got, h, {}):
        await db.execute(store.INSERT_SQL, {**p, **row})
    await write_audit(db, tenant.id, request, "target_rules.generate", "sf_target_rules", str(system_id), None,
                      {"rules": len(got["rules"]), "kind": FG})
    await db.commit()
    return {"rules": len(got["rules"]), "by_family": dict(Counter(r["family"] for r in got["rules"])),
            "gaps": got["gaps"], "metadata_hash": h}


# ── a run's load ─────────────────────────────────────────────────────────────


def _dest() -> Any:
    from api.services.migration import destinations as dst
    return dst.get(FG)


@router.post("/migration/runs/{run_id}/fieldglass/dry-run", response_model=FgDryRunOut,
             response_model_exclude_none=True, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/fieldglass/dry-run"))])
@refused_as_http
async def fieldglass_dry_run(run_id: uuid.UUID, body: FgRecords, request: Request, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of an upload into the run's Fieldglass target. Sends nothing; keeps the records (by their sha256) and
    counts on the run for the four-eyes approval. Deprecated: POST /api/v1/runs/{run_id}/load/fieldglass/dry-run."""
    from api.routes import loads
    _size(body.records)
    return await loads.dry_run(db, tenant, request, run_id, _dest(), body.records)


def _file_work(tenant_id: str, run_id: uuid.UUID, body: FgFileIn) -> bytes:
    from api.routes.staging_load import _run, _system
    from sap import fieldglass as fg
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id)
        if _system(s, run.dest_system_id).get("system_type") != FG:
            raise HTTPException(status_code=422, detail="The run's target is not an SAP Fieldglass system.")
        stored = _stored(s.execute(SELECT_SQL, {"t": tenant_id, "s": str(run.dest_system_id)}).fetchall())
    meta = fg.catalogue(stored)["sets"].get(body.object)
    if meta is None:
        raise HTTPException(status_code=404, detail="Not a Fieldglass connector Meridian loads.")
    return fg.write_file(meta, body.rows)


@router.post("/migration/runs/{run_id}/fieldglass/file", response_class=Response)
async def fieldglass_file(run_id: uuid.UUID, body: FgFileIn, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("export", scope=scope_from_path))) -> Response:
    """One connector's upload file in its documented layout, for the Upload Data page; with no rows, the blank
    template. Writes nothing to any system."""
    await _set_rls(db, tenant.id)
    content = await run_in_threadpool(_file_work, str(tenant.id), run_id, body)
    await _audit(db, tenant, request, "fieldglass_file", run_id, 200, {"object": body.object, "rows": len(body.rows)})
    await db.commit()
    return Response(content, media_type=CSV,
                    headers={"Content-Disposition": f"attachment; filename=fieldglass_{body.object}_{run_id}.csv"})


def _read_work(tenant_id: str, run_id: uuid.UUID, data: bytes) -> dict:
    from api.routes.staging_load import _run, _system
    from sap import fieldglass as fg
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = _run(s, tenant_id, run_id)
        if _system(s, run.dest_system_id).get("system_type") != FG:
            raise HTTPException(status_code=422, detail="The run's target is not an SAP Fieldglass system.")
        stored = _stored(s.execute(SELECT_SQL, {"t": tenant_id, "s": str(run.dest_system_id)}).fetchall())
    got = fg.read_file(data)
    typ = (got["header"].get("Type") or "").strip().casefold()
    cat = fg.catalogue(stored)
    obj = next((k for k, m in cat["sets"].items() if typ and typ in (m["type_header"].casefold(), m["name"].casefold(),
                                                                       (m["connector"] or "").casefold())), None)
    if obj is None:
        raise HTTPException(status_code=422, detail="The file names no Fieldglass connector Meridian loads in its "
                                                    "Type header.")
    rows = [{k: v for k, v in r.items() if str(v).strip() != ""} for r in got["rows"]]
    if len(rows) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call.")
    names = {c["name"] for c in cat["sets"][obj]["columns"]}
    return {"object": obj, "records": {obj: rows}, "unknown_columns": [c for c in got["columns"] if c not in names],
            "records_sha256": fg.records_hash({obj: rows})}


@router.post("/migration/runs/{run_id}/fieldglass/file/read", response_model=FgFileReadOut)
async def fieldglass_file_read(run_id: uuid.UUID, filled: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """A filled upload file of this run's target back as the records the dry run, the approval and the upload take.
    Blank cells are left out of the records. Reads the file only."""
    from api.routes.migration import _read_workbook
    data = await _read_workbook(filled)
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_read_work, str(tenant.id), run_id, data)


def _upload_work(tenant_id: str, run_id: uuid.UUID, body: FgRecords, starter: Optional[str] = None) -> dict:
    """Queue the upload of the approved records (api/routes/loads.py enqueue): the worker checks the connectors,
    runs the dry run again and sends one file per connector in load order behind every live-write check
    (destinations.Fieldglass.send, workers/tasks/run_destination_load.py)."""
    from api.routes import loads
    from sap.fieldglass import records_hash
    return loads.enqueue(tenant_id, run_id, _dest(), body.records, records_hash(body.records), {}, starter)


@router.post("/migration/runs/{run_id}/fieldglass/upload", response_model=FgUploadOut,
             response_model_exclude_none=True, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/fieldglass/load"))])
@refused_as_http
async def fieldglass_upload(run_id: uuid.UUID, body: FgRecords, request: Request, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant),
                            _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                            _step_up: None = Depends(require_step_up)) -> dict:
    """Queue the upload of the records to the run's Fieldglass target, one file per connector (answers ``queued``
    and the job id). Every guard of the module docstring applies, at the request and again at the send; the approval
    names these exact records. Deprecated: POST /api/v1/runs/{run_id}/load/fieldglass/load."""
    from api.services import live_write_gate as gate
    from sap.fieldglass import records_hash
    _size(body.records)
    await _set_rls(db, tenant.id)
    if await gate.admit(db, tenant.id, "fieldglass_upload", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    a = await _load_approval(db, tenant, run_id)
    me = str(current_user_id(request) or "") or None
    sha = records_hash(body.records)
    refused = gate.check_workbook_approval(a.workbook.model_dump() if a.workbook else None, sha, me)
    if refused:
        raise gate.LiveWriteRefused(refused[0], refused[1], "approval")
    out = await run_in_threadpool(_upload_work, str(tenant.id), run_id, body, me)
    await _audit(db, tenant, request, "fieldglass_upload", run_id, 200,
                 {"by": me, "records_sha256": sha, "status": out["status"], "job_id": out.get("job_id")})
    await db.commit()
    return out


@router.get("/migration/runs/{run_id}/fieldglass/uploads", response_model=FgUploadsOut, deprecated=True,
            dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/fieldglass/records"))])
async def fieldglass_uploads(run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The upload files the run sent, newest first: object, records, status, HTTP code, message (the
    fieldglass_uploads view of load_records, one row per file). Deprecated: GET
    /api/v1/runs/{run_id}/load/fieldglass/records (per record)."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(
        "SELECT object, status, records, http_code, message, file_sha256, uploaded_at FROM fieldglass_uploads "
        f"WHERE run_id = :r AND tenant_id = :t ORDER BY uploaded_at DESC LIMIT {RECORD_CAP}"),
        {"r": run_id, "t": str(tenant.id)})).mappings().all()
    return {"uploads": [dict(r) for r in rows]}


@router.post("/migration/runs/{run_id}/fieldglass/reconcile", response_model=StagingReconcileOut, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/fieldglass/reconcile"))])
@refused_as_http
async def fieldglass_reconcile(run_id: uuid.UUID, body: FgRecords, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After an upload: read the approved records of the upload back through each object's download connector and
    compare per record. The records sent are only a cross-check against the stored approved payload. Reads only;
    kept per destination. Deprecated: POST /api/v1/runs/{run_id}/load/fieldglass/reconcile."""
    from api.routes import loads
    _size(body.records)
    return await loads.reconcile(db, tenant, request, run_id, _dest(), body.records or None)
