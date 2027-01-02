"""Load a migration run's target-shaped records into its S/4HANA Cloud Public Edition target through the released
OData APIs (slice P2.3; the mechanisms and their SAP and OASIS sources are in sap/s4_load.py).

POST /api/v1/migration/runs/{run_id}/s4-load            dry run (the default and the only mode without a write):
                                                        the target's stored rules (sap/s4_target_rules.py) with its
                                                        value lists on the records, and what each set takes. SAP
                                                        documents no test-run mode for these APIs [R10]; nothing is
                                                        sent. Keeps the records' sha256 and the counts on the run
                                                        (migration_runs.staging_filled): what a second user approves.
POST /api/v1/migration/runs/{run_id}/s4-load/load       the load, behind every guard: MERIDIAN_LIVE_WRITEBACK_ENABLED,
                                                        a non-sandbox tenant, a second user's approval of exactly these
                                                        records (POST /runs/{id}/load-approval with workbook_sha256 =
                                                        the dry run's records_sha256, check_workbook_approval), a
                                                        target that is not PRD, differs from the source and is flagged
                                                        as a migration target (check_safety), auth_preflight, and the
                                                        dry run passing again. Per-record status in s4_load_records.
GET  /api/v1/migration/runs/{run_id}/s4-load/records    the per-record status of the run's load.
POST /api/v1/migration/runs/{run_id}/s4-load/reconcile  read each loaded record back by key and compare (slice P1.5's
                                                        report shape), kept on the run (migration_runs.staging_reconcile).
POST /api/v1/migration/runs/{run_id}/s4-load/template   the data-collection template of the target's loadable sets
                                                        (slice P2.5, api/services/migration/s4_templates.py), prefilled
                                                        through a mapping pack. Reads stored documents; no call.
POST /api/v1/migration/runs/{run_id}/s4-load/template/read
                                                        a filled template back as {set: [payload]}, the records the
                                                        dry run, the approval and the load take. No call.

The Migration Cockpit of S/4HANA Cloud (Migrate Your Data, slice P2.4) has no route here: its file templates and its
remote SAP HANA Cloud staging schema (connected by SAP_COM_0678) go through the staging routes
(api/routes/staging_load.py: paths cockpit_file and hana_sql; api/services/migration/staging_hana.py).

The dry-run, load, records and reconcile routes are deprecated aliases of the load contract's route family
(api/routes/loads.py, /api/v1/runs/{run_id}/load/{s4hana_cloud|btp}/...): they answer a Deprecation header, and
their work is the destination's (api/services/migration/destinations.py S4HanaCloud, Btp). The load is queued and
runs in the worker; per-record status is in load_records (s4_load_records is its view for one release).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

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
from sap.s4_target_rules import is_s4_cloud
from api.server_error import refused_as_http
from api.routes.loads import deprecated

router = APIRouter(prefix="/api/v1/migration", tags=["migration"], dependencies=[Depends(licensed_module())])
MAX_RECORDS = 50_000  # per call; the load itself runs in the worker (workers/tasks/run_destination_load.py)
RECORD_CAP = 500


class S4Records(BaseModel):
    records: dict[str, list[dict[str, Any]]] = Field(description="entity set to target-shaped payloads, property "
                                                                 "names as the set's $metadata names them")


class S4LoadIn(S4Records):
    changeset_size: int = Field(default=1, ge=1, le=100, description="records per atomic change set")
    batch_format: Literal["multipart", "json"] = Field(
        default="multipart", description="V4 only: multipart/mixed (SAP's documented form) or the OData 4.01 JSON "
                                         "batch; a V2 service is always multipart")


class S4DryRunOut(BaseModel):
    """sap.s4_load.dry_run: per set its counts, per record its findings (capped), the rules that could not run."""
    model_config = ConfigDict(extra="allow")
    sets: dict[str, dict[str, Any]]
    records: dict[str, dict[str, list[dict[str, Any]]]]
    not_run: Any
    ok: bool
    test_run: str
    records_sha256: str


class S4LoadRecordOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    set: str
    key: str
    op: Optional[str] = None
    status: str
    http_code: Optional[int] = None
    message: str = ""
    target_key: Optional[str] = None


class S4LoadOut(BaseModel):
    """The load: completed with counts and records, refused with the dry run, or skipped in a sandbox."""
    status: str
    reason: Optional[str] = None
    sets: Optional[dict[str, dict[str, int]]] = None
    records: list[S4LoadRecordOut] = []
    records_truncated: bool = False
    test_run: Optional[str] = None
    dry_run: Optional[S4DryRunOut] = None
    job_id: Optional[str] = Field(default=None, description="the queued load (GET /runs/{id}/load/{dest}/jobs/{job})")


class S4StoredRecordOut(BaseModel):
    entity_set: str
    record_key: str
    operation: Optional[str] = None
    status: str
    http_code: Optional[int] = None
    message: Optional[str] = None
    target_key: Optional[str] = None
    updated_at: Optional[datetime] = None


class S4RecordsOut(BaseModel):
    counts: dict[str, int]
    records: list[S4StoredRecordOut]


class S4TemplateIn(BaseModel):
    sets: list[str] = Field(default_factory=list, max_length=500,
                            description="entity sets to collect; none: every set the target loads")
    pack: Optional[str] = Field(default=None, max_length=120, description="mapping pack that prefills the rows")


class S4CellOut(BaseModel):
    sheet: str
    row: int
    field: str
    reason: str


class S4TemplateReadOut(BaseModel):
    """A filled collection template as the loader's records, with what was refused, skipped and ignored."""
    records: dict[str, list[dict[str, Any]]]
    sets: dict[str, dict[str, Any]]
    refused: list[S4CellOut]
    skipped: dict[str, str]
    ignored: dict[str, list[str]]
    records_sha256: str


def _size(records: dict[str, list]) -> None:
    if sum(len(v) for v in records.values()) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call.")


ODATA = ("s4hana_cloud", "btp")
NOT_ODATA = "The run's target is not an S/4HANA Cloud or SAP BTP system."


def _dest(tenant_id: str, run_id: uuid.UUID) -> Any:
    """The run's OData destination in the load-contract registry (S/4HANA Cloud or BTP, by its target's type)."""
    from api.routes import loads
    return loads.resolve(tenant_id, run_id, ODATA, NOT_ODATA)


def _load_work(tenant_id: str, run_id: uuid.UUID, body: S4LoadIn, starter: Optional[str] = None) -> dict:
    """Queue the load of the approved records (api/routes/loads.py enqueue): the worker sends them behind every
    live-write check (workers/tasks/run_destination_load.py)."""
    from api.routes import loads
    from sap.s4_load import records_hash
    d = _dest(tenant_id, run_id)
    return loads.enqueue(tenant_id, run_id, d, body.records, records_hash(body.records),
                         {"changeset_size": body.changeset_size, "batch_format": body.batch_format}, starter)


@router.post("/runs/{run_id}/s4-load", response_model=S4DryRunOut, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/s4hana_cloud/dry-run"))])
@refused_as_http
async def s4_load_dry_run(run_id: uuid.UUID, body: S4Records, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of an OData load into the run's S/4HANA Cloud target. Writes nothing to the target; keeps the
    records (by their sha256) and counts on the run for the four-eyes approval. Deprecated: POST
    /api/v1/runs/{run_id}/load/{s4hana_cloud|btp}/dry-run."""
    from api.routes import loads
    _size(body.records)
    d = await run_in_threadpool(_dest, str(tenant.id), run_id)
    return await loads.dry_run(db, tenant, request, run_id, d, body.records)


@router.post("/runs/{run_id}/s4-load/load", response_model=S4LoadOut, response_model_exclude_none=True,
             deprecated=True, dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/s4hana_cloud/load"))])
@refused_as_http
async def s4_load_live(run_id: uuid.UUID, body: S4LoadIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant),
                       _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                       _step_up: None = Depends(require_step_up)) -> dict:
    """Queue the load of the records into the run's S/4HANA Cloud target (answers ``queued`` and the job id; the
    worker sends them). Every guard of the module docstring applies, at the request and again at the send; the
    approval names these exact records. Deprecated: POST /api/v1/runs/{run_id}/load/{s4hana_cloud|btp}/load."""
    from api.services import live_write_gate as gate
    from sap.s4_load import records_hash
    _size(body.records)
    await _set_rls(db, tenant.id)
    if await gate.admit(db, tenant.id, "s4_load", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    a = await _load_approval(db, tenant, run_id)
    me = str(current_user_id(request) or "") or None
    sha = records_hash(body.records)
    refused = gate.check_workbook_approval(a.workbook.model_dump() if a.workbook else None, sha, me)
    if refused:
        raise gate.LiveWriteRefused(refused[0], refused[1], "approval")
    out = await run_in_threadpool(_load_work, str(tenant.id), run_id, body, me)
    await _audit(db, tenant, request, "s4_load", run_id, 200,
                 {"by": me, "records_sha256": sha, "status": out["status"], "job_id": out.get("job_id"),
                  "changeset_size": body.changeset_size, "batch_format": body.batch_format})
    await db.commit()
    return out


@router.get("/runs/{run_id}/s4-load/records", response_model=S4RecordsOut, deprecated=True,
            dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/s4hana_cloud/records"))])
async def s4_load_records(run_id: uuid.UUID, status: Optional[str] = Query(None, max_length=20),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The run's OData load, per record: set, key, operation, status, HTTP code, message (the s4_load_records view
    of load_records). Deprecated: GET /api/v1/runs/{run_id}/load/{s4hana_cloud|btp}/records."""
    await _set_rls(db, tenant.id)
    p = {"r": run_id, "t": str(tenant.id), "st": status}
    counts = (await db.execute(text("SELECT status, count(*) FROM s4_load_records WHERE run_id = :r AND tenant_id = :t "
                                    "GROUP BY status"), p)).fetchall()
    rows = (await db.execute(text(
        "SELECT entity_set, record_key, operation, status, http_code, message, target_key, updated_at "
        "FROM s4_load_records WHERE run_id = :r AND tenant_id = :t AND (CAST(:st AS text) IS NULL OR status = :st) "
        f"ORDER BY entity_set, record_key LIMIT {RECORD_CAP}"), p)).mappings().all()
    return {"counts": {r[0]: r[1] for r in counts}, "records": [dict(r) for r in rows]}


@router.post("/runs/{run_id}/s4-load/reconcile", response_model=StagingReconcileOut, deprecated=True,
             dependencies=[Depends(deprecated("/api/v1/runs/{run_id}/load/s4hana_cloud/reconcile"))])
@refused_as_http
async def s4_load_reconcile(run_id: uuid.UUID, body: S4Records, request: Request, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant),
                            _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After an OData load: read the approved records of the load back by the key the target holds each under and
    compare. The records sent are only a cross-check against the stored approved payload. Reads only; kept per
    destination. Deprecated: POST /api/v1/runs/{run_id}/load/{s4hana_cloud|btp}/reconcile."""
    from api.routes import loads
    _size(body.records)
    d = await run_in_threadpool(_dest, str(tenant.id), run_id)
    return await loads.reconcile(db, tenant, request, run_id, d, body.records or None)


# ── collection template (slice P2.5) ─────────────────────────────────────────

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _documents(s: Any, tenant_id: str, run_id: uuid.UUID) -> tuple[Any, list[dict], dict]:
    """(run, stored documents with a $metadata, value lists) of the run's S/4HANA Cloud target; no rules needed."""
    from api.routes.staging_load import _run, _system
    from api.services import s4_service_documents as s4docs
    from sap.s4_load import merged_values
    run = _run(s, tenant_id, run_id)
    if not is_s4_cloud(_system(s, run.dest_system_id).get("system_type")):
        raise HTTPException(status_code=422, detail="The run's target is not an S/4HANA Cloud or SAP BTP system.")
    p = {"t": tenant_id, "s": str(run.dest_system_id)}
    docs = [d for d in s4docs.documents(s.execute(s4docs.SELECT_SQL, p).fetchall()) if d["edmx"]]
    if not docs:
        raise HTTPException(status_code=409, detail="The target has no service document yet: add or refresh them.")
    return run, docs, merged_values([tuple(r) for r in s.execute(s4docs.VALUES_SQL, p).fetchall()])


def _template_work(tenant_id: str, run_id: uuid.UUID, body: S4TemplateIn) -> tuple[bytes, dict]:
    """s4_templates.build over the target's stored documents and value lists; prefilled from the run's cleaned
    tables through the chosen mapping pack (a pack whose target map names the target's sets)."""
    from api.routes.staging_load import _pack
    from api.services import s4_service_documents as s4docs
    from api.services.migration import mapping_packs as mp
    from api.services.migration import s4_templates as st
    from api.services.migration.export import load_run_tables
    from sap.s4_catalogue import merge
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, docs, values = _documents(s, tenant_id, run_id)
        cat = merge(docs)
        pack = _pack(s, tenant_id, body.pack) if body.pack else None
        tables = load_run_tables(s, run)[0] if pack else {}
    if unknown := [x for x in body.sets if x not in cat["sets"]]:
        raise HTTPException(status_code=422, detail=f"Not sets of the target's documents: {', '.join(unknown[:10])}.")
    loadable = st.loadable_sets(cat)
    sets = [x for x in body.sets if x in loadable] if body.sets else loadable
    if not sets:
        raise HTTPException(status_code=409, detail="No set of the target's documents takes inserts or updates.")
    prefill: dict[str, list[dict]] = {}
    if pack:
        prefill, _ = st.prefill_rows(pack, {t: tables[t] for t in mp.source_tables(pack) if t in tables}, cat)
    marker = st.marker_of(pack, version_id=str(run_id), destination_system_id=str(run.dest_system_id),
                          catalogue_hash=s4docs.catalogue_hash(docs))
    return st.build(cat, values, sets, prefill=prefill, marker=marker)


@router.post("/runs/{run_id}/s4-load/template", response_class=Response)
async def s4_load_template(run_id: uuid.UUID, request: Request,
                           sets: Optional[str] = Form(None, max_length=20_000,
                                                      description="entity sets, comma-separated; none: every set "
                                                                  "the target loads"),
                           pack: Optional[str] = Form(None, max_length=120),
                           db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                           _role: str = Depends(require_permission("export", scope=scope_from_path))) -> Response:
    """The data-collection template of the run's S/4HANA Cloud target: one sheet per loadable set, from its stored
    service documents, with help, dropdowns from its value lists and enums, and rows a mapping pack prefills.
    Writes nothing to any system."""
    body = S4TemplateIn(sets=[x.strip() for x in (sets or "").split(",") if x.strip()], pack=pack or None)
    await _set_rls(db, tenant.id)
    content, summary = await run_in_threadpool(_template_work, str(tenant.id), run_id, body)
    await _audit(db, tenant, request, "s4_load_template", run_id, 200,
                 {"sets": summary["sheets"], "pack": body.pack, "prefilled_rows": summary["prefilled_rows"]})
    await db.commit()
    return Response(content, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename=s4_collection_{run_id}.xlsx",
                             "X-Meridian-Prefilled-Rows": str(summary["prefilled_rows"]),
                             "X-Meridian-Required-Blank": str(summary["required_blank"])})


def _read_work(tenant_id: str, run_id: uuid.UUID, data: bytes, name: str) -> dict:
    from api.services import sf_roundtrip as rt
    from api.services.migration import s4_templates as st
    from sap.s4_load import records_hash
    from workers.db import get_sync_engine, tenant_session
    from sap.s4_catalogue import merge
    with tenant_session(get_sync_engine(), tenant_id) as s:
        cat = merge(_documents(s, tenant_id, run_id)[1])
    try:
        got = st.read_back(data, name, cat)
    except rt.RoundTripError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if str(got["marker"].get("version_id") or "") != str(run_id):
        raise HTTPException(status_code=422, detail="This template was made for another run. Download the template of "
                                                    "this run and fill that one.")
    _size(got["records"])
    return {**{k: got[k] for k in ("records", "sets", "refused", "skipped", "ignored")},
            "records_sha256": records_hash(got["records"])}


@router.post("/runs/{run_id}/s4-load/template/read", response_model=S4TemplateReadOut)
async def s4_load_template_read(run_id: uuid.UUID, filled: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant),
                                _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """A filled collection template of this run as the records the dry run, the approval and the load take
    ({set: [payload]}); an Excel error or formula is refused with its cell. Reads the file only."""
    from api.routes.migration import _read_workbook
    data = await _read_workbook(filled)
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_read_work, str(tenant.id), run_id, data, filled.filename or "filled.xlsx")
