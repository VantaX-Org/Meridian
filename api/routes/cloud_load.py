"""Load a migration run's records into its SAP Ariba or SAP Concur target (slice P4, docs/load/gaps.md R12 and R13; the
layouts, endpoints and their SAP sources are in sap/ariba_load.py and sap/concur_load.py). The run's target
system type picks the destination.

POST /api/v1/migration/runs/{run_id}/cloud-load              dry run (the default and the only mode without a write):
                                                             the target's stored layout rules (POST /systems/{id}/
                                                             target-rules) on the records, Ariba's import order, the
                                                             Concur route check (UPS and the 305/350 file never for
                                                             one user). Nothing is sent. Keeps the records' sha256 and
                                                             counts on the run (migration_runs.staging_filled): what a
                                                             second user approves.
POST /api/v1/migration/runs/{run_id}/cloud-load/load         the API load, behind every guard of the S/4 OData load
                                                             (api/routes/s4_load.py): MERIDIAN_LIVE_WRITEBACK_ENABLED,
                                                             no sandbox, a second user's approval of exactly these
                                                             records, a target that is not PRD, differs from the source
                                                             and is flagged as a migration target (check_safety),
                                                             auth_preflight, and the dry run passing again. Ariba: the
                                                             qualification and preferred rows through the Supplier Data
                                                             API; Concur: UPS v4 users and List Item Bulk v4 items, the
                                                             users claimed for the UPS route first.
GET  /api/v1/migration/runs/{run_id}/cloud-load/records      the per-record status of the run's load.
POST /api/v1/migration/runs/{run_id}/cloud-load/reconcile    read each loaded record back and compare; a pending Concur
                                                             provision request is polled. Kept on the run.
POST /api/v1/migration/runs/{run_id}/cloud-load/files        the import files, after a passing dry run: Ariba's CSVs
                                                             numbered in import order (zip); Concur's 305/350 employee
                                                             file, its users claimed for the file route. No call.
POST /api/v1/migration/runs/{run_id}/cloud-load/template     the data-collection template of the layouts. No call.
POST /api/v1/migration/runs/{run_id}/cloud-load/template/read
                                                             a filled template as the records. No call.

The dry-run, load, records and reconcile routes are deprecated aliases of the load contract's route family
(api/routes/loads.py, /api/v1/runs/{run_id}/load/{ariba|concur}/...), answering a Deprecation header; their work is
the destination's (api/services/migration/destinations.py Ariba, Concur). The load is queued and runs in the worker;
per-record status is in load_records (cloud_load_records is its view for one release).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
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
MAX_RECORDS = 50_000  # per call; the load itself runs in the worker (workers/tasks/run_destination_load.py)
RECORD_CAP = 500
TYPES = ("ariba", "concur")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _module(system_type: str) -> Any:
    from sap import ariba_load, concur_load
    return ariba_load if system_type == "ariba" else concur_load


class CloudRecords(BaseModel):
    records: dict[str, list[dict[str, Any]]] = Field(description="layout object to rows, column names as SAP "
                                                                 "documents them (GET .../cloud-load/template)")


class CloudFilesIn(CloudRecords):
    entity_code: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9]{1,40}$",
                                       description="Concur: the entity code the employee file is named after")


class CloudDryRunOut(BaseModel):
    """sap.cloud_layouts.dry_run plus the destination's own checks: Ariba's import order, Concur's route check."""
    model_config = ConfigDict(extra="allow")
    system_type: str
    sets: dict[str, dict[str, Any]]
    records: dict[str, dict[str, list[dict[str, Any]]]]
    not_run: Any
    ok: bool
    records_sha256: str
    order: list[dict[str, Any]] = []
    warnings: list[str] = []
    route_conflicts: list[str] = []


class CloudLoadRecordOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    set: str
    key: str
    op: Optional[str] = None
    status: str
    http_code: Optional[int] = None
    message: str = ""
    target_key: Optional[str] = None


class CloudLoadOut(BaseModel):
    """The load: completed with counts and records, refused with the dry run, or skipped in a sandbox."""
    status: str
    reason: Optional[str] = None
    sets: Optional[dict[str, dict[str, int]]] = None
    records: list[CloudLoadRecordOut] = []
    records_truncated: bool = False
    dry_run: Optional[CloudDryRunOut] = None
    job_id: Optional[str] = Field(default=None, description="the queued load (GET /runs/{id}/load/{dest}/jobs/{job})")


class CloudStoredRecordOut(BaseModel):
    object: str
    record_key: str
    operation: Optional[str] = None
    status: str
    http_code: Optional[int] = None
    message: Optional[str] = None
    target_key: Optional[str] = None
    provision_id: Optional[str] = None
    updated_at: Optional[datetime] = None


class CloudRecordsOut(BaseModel):
    counts: dict[str, int]
    records: list[CloudStoredRecordOut]


class CloudCellOut(BaseModel):
    sheet: str
    row: int
    field: str
    reason: str


class CloudTemplateReadOut(BaseModel):
    records: dict[str, list[dict[str, Any]]]
    refused: list[CloudCellOut]
    skipped: dict[str, str]
    ignored: dict[str, list[str]]
    records_sha256: str


def _size(records: dict[str, list]) -> None:
    if sum(len(v) for v in records.values()) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call.")


NOT_CLOUD = "The run's target is not an SAP Ariba or SAP Concur system."


def _dest(tenant_id: str, run_id: uuid.UUID) -> Any:
    """The run's destination in the load-contract registry (Ariba or Concur, by its target's type)."""
    from api.routes import loads
    return loads.resolve(tenant_id, run_id, TYPES, NOT_CLOUD)


def _api_records(st: str, records: dict) -> dict:
    """The records that load through an SAP API (destinations._CloudLayouts.api_records); 422 when none does."""
    from api.services.migration import destinations as dst
    try:
        return dict(dst.get(st).api_records(records))  # type: ignore[attr-defined]
    except dst.LoadRefused as e:
        raise HTTPException(status_code=e.status, detail=e.detail) from None


def _load_work(tenant_id: str, run_id: uuid.UUID, records: dict, starter: Optional[str] = None) -> dict:
    """Queue the load of the approved records (api/routes/loads.py enqueue): the worker runs the dry run again, the
    Concur route claim and the send behind every live-write check (workers/tasks/run_destination_load.py)."""
    from api.routes import loads
    from sap.cloud_layouts import records_hash
    d = _dest(tenant_id, run_id)
    _api_records(d.name, records)  # refuse file-only records at once, not in the worker
    return loads.enqueue(tenant_id, run_id, d, records, records_hash(records), {}, starter)


@router.post("/migration/runs/{run_id}/cloud-load", response_model=CloudDryRunOut, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/{ariba|concur}/dry-run"))])
@refused_as_http
async def cloud_load_dry_run(run_id: uuid.UUID, body: CloudRecords, request: Request,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of a load into the run's Ariba or Concur target. Writes nothing to the target; keeps the records
    (by their sha256) and counts on the run for the four-eyes approval. Deprecated: POST
    /api/v1/runs/{run_id}/load/{ariba|concur}/dry-run."""
    from api.routes import loads
    _size(body.records)
    d = await run_in_threadpool(_dest, str(tenant.id), run_id)
    return await loads.dry_run(db, tenant, request, run_id, d, body.records)


@router.post("/migration/runs/{run_id}/cloud-load/load", response_model=CloudLoadOut, response_model_exclude_none=True,
             deprecated=True, dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/{ariba|concur}/load"))])
@refused_as_http
async def cloud_load_live(run_id: uuid.UUID, body: CloudRecords, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                          _step_up: None = Depends(require_step_up)) -> dict:
    """Queue the load of the API records into the run's Ariba or Concur target (answers ``queued`` and the job id;
    the worker sends them). Every guard of the module docstring applies, at the request and again at the send; the
    approval names these exact records. Deprecated: POST /api/v1/runs/{run_id}/load/{ariba|concur}/load."""
    from api.services import live_write_gate as gate
    from sap.cloud_layouts import records_hash
    _size(body.records)
    await _set_rls(db, tenant.id)
    if await gate.admit(db, tenant.id, "cloud_load", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    a = await _load_approval(db, tenant, run_id)
    me = str(current_user_id(request) or "") or None
    sha = records_hash(body.records)
    refused = gate.check_workbook_approval(a.workbook.model_dump() if a.workbook else None, sha, me)
    if refused:
        raise gate.LiveWriteRefused(refused[0], refused[1], "approval")
    out = await run_in_threadpool(_load_work, str(tenant.id), run_id, body.records, me)
    await _audit(db, tenant, request, "cloud_load", run_id, 200,
                 {"by": me, "records_sha256": sha, "status": out["status"], "job_id": out.get("job_id")})
    await db.commit()
    return out


@router.get("/migration/runs/{run_id}/cloud-load/records", response_model=CloudRecordsOut, deprecated=True,
            dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/{ariba|concur}/records"))])
async def cloud_load_records(run_id: uuid.UUID, status: Optional[str] = Query(None, max_length=20),
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The run's Ariba or Concur load, per record: object, key, operation, status, HTTP code, message (the
    cloud_load_records view of load_records). Deprecated: GET /api/v1/runs/{run_id}/load/{ariba|concur}/records."""
    await _set_rls(db, tenant.id)
    p = {"r": run_id, "t": str(tenant.id), "st": status}
    counts = (await db.execute(text("SELECT status, count(*) FROM cloud_load_records WHERE run_id = :r AND "
                                    "tenant_id = :t GROUP BY status"), p)).fetchall()
    rows = (await db.execute(text(
        "SELECT object, record_key, operation, status, http_code, message, target_key, provision_id, updated_at "
        "FROM cloud_load_records WHERE run_id = :r AND tenant_id = :t AND (CAST(:st AS text) IS NULL OR status = :st) "
        f"ORDER BY object, record_key LIMIT {RECORD_CAP}"), p)).mappings().all()
    return {"counts": {r[0]: r[1] for r in counts}, "records": [dict(r) for r in rows]}


@router.post("/migration/runs/{run_id}/cloud-load/reconcile", response_model=StagingReconcileOut, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/{ariba|concur}/reconcile"))])
@refused_as_http
async def cloud_load_reconcile(run_id: uuid.UUID, body: CloudRecords, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After a load: read the approved records of the load back and compare; a pending Concur provision request is
    polled. The records sent are only a cross-check against the stored approved payload. Reads only; kept per
    destination. Deprecated: POST /api/v1/runs/{run_id}/load/{ariba|concur}/reconcile."""
    from api.routes import loads
    _size(body.records)
    d = await run_in_threadpool(_dest, str(tenant.id), run_id)
    return await loads.reconcile(db, tenant, request, run_id, d, body.records or None)


def _files_work(tenant_id: str, run_id: uuid.UUID, body: CloudFilesIn) -> tuple[str, bytes, str, dict]:
    """(file name, bytes, media type, summary) of the run's import files, after a passing dry run."""
    from workers.db import get_sync_engine, tenant_session
    d = _dest(tenant_id, run_id)
    with tenant_session(get_sync_engine(), tenant_id) as s:
        if not d.dry_run(s, tenant_id, run_id, body.records)["ok"]:
            raise HTTPException(status_code=422, detail="The dry run found errors: fix them before writing the files.")
        return d.files(s, tenant_id, run_id, body.records, body.entity_code)  # type: ignore[no-any-return]


@router.post("/migration/runs/{run_id}/cloud-load/files", response_class=Response)
@refused_as_http
async def cloud_load_files(run_id: uuid.UUID, body: CloudFilesIn, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant),
                           _role: str = Depends(require_permission("export", scope=scope_from_path))) -> Response:
    """The import files of the records, after a passing dry run. Ariba: a zip of CSVs numbered in SAP's import
    order with IMPORT_ORDER.json. Concur: the 305/350 employee file; its users are claimed for the file route.
    Sends nothing to any system."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    name, data, media, summary = await run_in_threadpool(_files_work, str(tenant.id), run_id, body)
    await _audit(db, tenant, request, "cloud_load_files", run_id, 200, {"file": name, **summary})
    await db.commit()
    return Response(data, media_type=media, headers={"Content-Disposition": f"attachment; filename={name}"})


def _target_type(tenant_id: str, run_id: uuid.UUID) -> str:
    from api.routes.staging_load import _run, _system
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        st = _system(s, _run(s, tenant_id, run_id).dest_system_id).get("system_type")
    if st not in TYPES:
        raise HTTPException(status_code=422, detail="The run's target is not an SAP Ariba or SAP Concur system.")
    return str(st)


def _template_work(tenant_id: str, run_id: uuid.UUID, objects: list[str]) -> tuple[bytes, dict, str]:
    from api.services.migration import cloud_templates as ct
    st = _target_type(tenant_id, run_id)
    layouts = _module(st).LAYOUTS
    if unknown := [o for o in objects if o not in layouts]:
        raise HTTPException(status_code=422, detail=f"Not layouts of this destination: {', '.join(unknown[:10])}.")
    data, summary = ct.build(layouts, objects or list(layouts), st, {"version_id": str(run_id)})
    return data, summary, st


@router.post("/migration/runs/{run_id}/cloud-load/template", response_class=Response)
async def cloud_load_template(run_id: uuid.UUID, request: Request,
                              objects: Optional[str] = Form(None, max_length=2_000,
                                                            description="layouts, comma-separated; none: all"),
                              db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                              _role: str = Depends(require_permission("export", scope=scope_from_path))) -> Response:
    """The data-collection template of the destination's documented layouts: one sheet per import or API layout,
    with what SAP says of each column and dropdowns of its documented values. Writes nothing to any system."""
    wanted = [x.strip() for x in (objects or "").split(",") if x.strip()]
    await _set_rls(db, tenant.id)
    data, summary, st = await run_in_threadpool(_template_work, str(tenant.id), run_id, wanted)
    await _audit(db, tenant, request, "cloud_load_template", run_id, 200, {"sheets": summary["sheets"]})
    await db.commit()
    return Response(data, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename={st}_collection_{run_id}.xlsx"})


def _read_work(tenant_id: str, run_id: uuid.UUID, data: bytes, name: str) -> dict:
    from api.services import sf_roundtrip as rt
    from api.services.migration import cloud_templates as ct
    from sap.cloud_layouts import records_hash
    st = _target_type(tenant_id, run_id)
    try:
        got = ct.read_back(data, name, _module(st).LAYOUTS, st)
    except rt.RoundTripError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if str(got["marker"].get("version_id") or "") != str(run_id):
        raise HTTPException(status_code=422, detail="This template was made for another run. Download the template of "
                                                    "this run and fill that one.")
    _size(got["records"])
    return {**{k: got[k] for k in ("records", "refused", "skipped", "ignored")},
            "records_sha256": records_hash(got["records"])}


@router.post("/migration/runs/{run_id}/cloud-load/template/read", response_model=CloudTemplateReadOut)
async def cloud_load_template_read(run_id: uuid.UUID, filled: UploadFile = File(...),
                                   db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                                   _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """A filled template of this run as the records the dry run, the approval and the load take; an Excel error is
    refused with its cell. Reads the file only."""
    from api.routes.migration import _read_workbook
    data = await _read_workbook(filled)
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_read_work, str(tenant.id), run_id, data, filled.filename or "filled.xlsx")
