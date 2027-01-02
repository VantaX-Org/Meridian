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
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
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

router = APIRouter(prefix="/api/v1", tags=["migration"], dependencies=[Depends(licensed_module())])
MAX_RECORDS = 50_000  # per call; ponytail: the load runs in the request, a worker task when loads outgrow it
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


def _claims(s: Any, tenant_id: str, system_id: str) -> dict[str, str]:
    return {r[0]: r[1] for r in s.execute(text(
        "SELECT user_key, route FROM concur_user_routes WHERE tenant_id = :t AND system_id = :s"),
        {"t": tenant_id, "s": system_id}).fetchall()}


def _claim(s: Any, tenant_id: str, system_id: str, run_id: uuid.UUID, keys: set[str], route: str) -> None:
    if keys:
        s.execute(text("INSERT INTO concur_user_routes (tenant_id, system_id, user_key, route, run_id) "
                       "VALUES (:t, :s, :k, :r, :run) ON CONFLICT (tenant_id, system_id, user_key) DO NOTHING"),
                  [{"t": tenant_id, "s": system_id, "k": k, "r": route, "run": run_id} for k in sorted(keys)])


def _context(s: Any, tenant_id: str, run_id: uuid.UUID) -> tuple[Any, dict, str, list[dict]]:
    """(run, target row, system type, stored rules) of the run's Ariba or Concur target."""
    from api.routes.staging_load import _run, _system
    from api.services import sf_target_rules_store as store
    run = _run(s, tenant_id, run_id)
    target = _system(s, run.dest_system_id)
    st = target.get("system_type")
    if st not in TYPES:
        raise HTTPException(status_code=422, detail="The run's target is not an SAP Ariba or SAP Concur system.")
    rules = store.load(s, tenant_id, str(run.dest_system_id))["rules"]
    if not rules:
        raise HTTPException(status_code=409, detail="The target has no target rules yet: generate them first.")
    return run, target, st, rules


def _dry(s: Any, tenant_id: str, run: Any, st: str, rules: list[dict], records: dict) -> dict:
    from sap.cloud_layouts import records_hash
    m = _module(st)
    if st == "ariba":
        from sap.cloud_layouts import dry_run
        out = dry_run(m.LAYOUTS, rules, records)
        plan = m.plan(records)
        out.update(order=plan["steps"], warnings=plan["warnings"], route_conflicts=[])
    else:
        out = m.dry_run(rules, records, _claims(s, tenant_id, str(run.dest_system_id)))
        out["order"] = []
    out["records"] = {o: dict(list(v.items())[:RECORD_CAP]) for o, v in out["records"].items()}
    out["records_sha256"] = records_hash(records)
    out["system_type"] = st
    return out


def _dry_work(tenant_id: str, run_id: uuid.UUID, records: dict) -> dict:
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, _, st, rules = _context(s, tenant_id, run_id)
        return _dry(s, tenant_id, run, st, rules, records)


def _store(s: Any, tenant_id: str, run_id: uuid.UUID, rows: list[dict]) -> None:
    if rows:
        s.execute(text("""
            INSERT INTO cloud_load_records (tenant_id, run_id, object, record_key, operation, status, http_code,
                                            message, target_key, provision_id)
            VALUES (:t, :r, :o, :k, :op, :st, :c, :m, :tk, :p)
            ON CONFLICT (run_id, object, record_key) DO UPDATE
               SET operation = EXCLUDED.operation, status = EXCLUDED.status, http_code = EXCLUDED.http_code,
                   message = EXCLUDED.message, target_key = EXCLUDED.target_key,
                   provision_id = EXCLUDED.provision_id, updated_at = now()"""),
            [{"t": tenant_id, "r": run_id, "o": r["set"], "k": r["key"], "op": r.get("op"), "st": r["status"],
              "c": r.get("http_code"), "m": (r.get("message") or "")[:2000], "tk": r.get("target_key"),
              "p": r.get("provision_id")} for r in rows])


def _api_records(st: str, records: dict) -> dict:
    m = _module(st)
    got = {o: v for o, v in records.items() if o in m.API_OBJECTS and v}
    if not got:
        raise HTTPException(status_code=422, detail=(
            "No record here loads through an SAP API: Ariba's Suppliers and contacts, and Concur's employee file, "
            "go by file import (POST .../cloud-load/files)."))
    return got


def _load_work(tenant_id: str, run_id: uuid.UUID, records: dict, starter: Optional[str] = None) -> dict:
    """The dry run again, the Concur route claim, then the load through the live-write gate
    (api/services/live_write_gate.py: the switch, the sandbox, PRD and check_safety, the approval of these records on
    this target, the run's lock, auth_preflight)."""
    from api.routes.staging_load import _system
    from api.services import live_write_gate as gate
    from sap.base import SAPConnectorError
    from sap.cloud_layouts import records_hash
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, target, st, rules = _context(s, tenant_id, run_id)
        source = _system(s, run.source_system_id)
        why = gate.target_refusal(source, target, write=True)
        if why:
            raise gate.LiveWriteRefused(409, why, "target")
        dry = _dry(s, tenant_id, run, st, rules, records)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        api = _api_records(st, records)
        m = _module(st)
        sha = records_hash(records)
        approval = gate.load_approval(s, tenant_id, run_id, sha)
        # every guard before the claim: a refused load claims no user for the UPS route
        gate.check(s, "cloud_load", tenant_id, target_id=run.dest_system_id, subject=str(run_id), source=source,
                   approval=approval, starter=starter, content_sha256=sha)
        if st == "concur":
            _claim(s, tenant_id, str(run.dest_system_id), run_id, m.user_keys(api)["ups"], "ups")
            s.commit()  # the claim stands before anything is sent
        try:
            with gate.opened(s, "cloud_load", tenant_id, target_id=run.dest_system_id, subject=str(run_id),
                             source=source, approval=approval, starter=starter, content_sha256=sha) as conn:
                got = m.load(conn, api)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        _store(s, tenant_id, run_id, got["records"])
        s.commit()
        return {"status": "completed", "sets": got["sets"], "records": got["records"][:RECORD_CAP],
                "records_truncated": len(got["records"]) > RECORD_CAP}


@router.post("/migration/runs/{run_id}/cloud-load", response_model=CloudDryRunOut)
async def cloud_load_dry_run(run_id: uuid.UUID, body: CloudRecords, request: Request,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of a load into the run's Ariba or Concur target. Writes nothing to the target; keeps the records'
    sha256 and counts on the run for the four-eyes approval."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_dry_work, str(tenant.id), run_id, body.records)
    prev = (await db.execute(text("SELECT staging_filled FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                             {"r": run_id, "t": str(tenant.id)})).scalar()
    me = current_user_id(request)
    sha, sets = out["records_sha256"], out["sets"]
    rec = {"sha256": sha, "name": f"{out['system_type']} records: " + ", ".join(
        f"{k} {v['records']}" for k, v in sets.items())[:170], "by": str(me) if me else None,
        "at": prev["at"] if prev and prev.get("sha256") == sha else datetime.now(timezone.utc).isoformat(),
        "tables": {k: v["records"] for k, v in sets.items()}, "ok": out["ok"],
        "checks_failed": sum(1 for v in sets.values() if v.get("error") or v.get("unknown_columns"))
        + len(out["route_conflicts"]),
        "target_errors": sum(v.get("errors", 0) for v in sets.values()),
        "target_warnings": sum(v.get("warnings", 0) for v in sets.values())}
    await db.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                     {"j": json.dumps(rec), "r": run_id, "t": str(tenant.id)})
    await _audit(db, tenant, request, "cloud_load_check", run_id, 200,
                 {k: rec[k] for k in ("sha256", "ok", "checks_failed", "target_errors", "tables")})
    await db.commit()
    return out


@router.post("/migration/runs/{run_id}/cloud-load/load", response_model=CloudLoadOut, response_model_exclude_none=True)
@refused_as_http
async def cloud_load_live(run_id: uuid.UUID, body: CloudRecords, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                          _step_up: None = Depends(require_step_up)) -> dict:
    """Send the API records to the run's Ariba or Concur target. Every guard of the module docstring applies; the
    approval names these exact records."""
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
                 {"by": me, "records_sha256": sha, "status": out["status"], "sets": out.get("sets")})
    await db.commit()
    return out


@router.get("/migration/runs/{run_id}/cloud-load/records", response_model=CloudRecordsOut)
async def cloud_load_records(run_id: uuid.UUID, status: Optional[str] = Query(None, max_length=20),
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The run's Ariba or Concur load, per record: object, key, operation, status, HTTP code, message."""
    await _set_rls(db, tenant.id)
    p = {"r": run_id, "t": str(tenant.id), "st": status}
    counts = (await db.execute(text("SELECT status, count(*) FROM cloud_load_records WHERE run_id = :r AND "
                                    "tenant_id = :t GROUP BY status"), p)).fetchall()
    rows = (await db.execute(text(
        "SELECT object, record_key, operation, status, http_code, message, target_key, provision_id, updated_at "
        "FROM cloud_load_records WHERE run_id = :r AND tenant_id = :t AND (CAST(:st AS text) IS NULL OR status = :st) "
        f"ORDER BY object, record_key LIMIT {RECORD_CAP}"), p)).mappings().all()
    return {"counts": {r[0]: r[1] for r in counts}, "records": [dict(r) for r in rows]}


def _reconcile_work(tenant_id: str, run_id: uuid.UUID, records: dict, by: Optional[str]) -> dict:
    from api.routes.sap_load_reconcile import _public
    from api.routes.staging_load import _system
    from api.services.golden_writeback import connect_system
    from api.services.migration.staging_load import target_refusal
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, target, st, _ = _context(s, tenant_id, run_id)
        why = target_refusal(_system(s, run.source_system_id), target, write=False)
        if why:
            raise HTTPException(status_code=409, detail=why)
        loaded = {(r[0], r[1]): {"op": r[2], "status": r[3], "target_key": r[4], "provision_id": r[5]}
                  for r in s.execute(text(
                      "SELECT object, record_key, operation, status, target_key, provision_id FROM cloud_load_records "
                      "WHERE run_id = :r AND tenant_id = :t"), {"r": run_id, "t": tenant_id}).fetchall()}
        conn = None
        try:
            conn = connect_system(s, tenant_id, str(run.dest_system_id))
            res = _module(st).reconcile(conn, records, loaded)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        finally:
            if conn is not None:
                conn.close()
        _store(s, tenant_id, run_id, res.get("updates") or [])
        out = {**_public(res), "source": f"{st}_api", "by": by, "at": datetime.now(timezone.utc).isoformat()}
        s.execute(text("UPDATE migration_runs SET staging_reconcile = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                  {"j": json.dumps(out, default=str), "r": run_id, "t": tenant_id})
        s.commit()
        return out


@router.post("/migration/runs/{run_id}/cloud-load/reconcile", response_model=StagingReconcileOut)
async def cloud_load_reconcile(run_id: uuid.UUID, body: CloudRecords, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After a load: read each record back and compare what was sent (send the same records). Reads only; kept on
    the run (GET /runs/{id}/staging/reconcile shows it again)."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    me = current_user_id(request)
    out = await run_in_threadpool(_reconcile_work, str(tenant.id), run_id, body.records, str(me) if me else None)
    await _audit(db, tenant, request, "cloud_load_reconcile", run_id, 200,
                 {k: out["summary"].get(k) for k in ("records", "found", "missing")})
    await db.commit()
    return out


def _files_work(tenant_id: str, run_id: uuid.UUID, body: CloudFilesIn) -> tuple[str, bytes, str, dict]:
    """(file name, bytes, media type, summary) of the run's import files, after a passing dry run."""
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, _, st, rules = _context(s, tenant_id, run_id)
        dry = _dry(s, tenant_id, run, st, rules, body.records)
        if not dry["ok"]:
            raise HTTPException(status_code=422, detail="The dry run found errors: fix them before writing the files.")
        m = _module(st)
        if st == "ariba":
            data, plan = m.package(body.records)
            return f"ariba_imports_{run_id}.zip", data, "application/zip", {"steps": len(plan["steps"])}
        if not body.entity_code:
            raise HTTPException(status_code=422, detail="Give the Concur entity code the employee file is named after.")
        if not body.records.get("Employee305") and not body.records.get("Travel350"):
            raise HTTPException(status_code=422, detail="No 305 or 350 record to write.")
        _claim(s, tenant_id, str(run.dest_system_id), run_id, m.user_keys(body.records)["flat_file"], "flat_file")
        s.commit()
        name, data = m.employee_file(body.records, body.entity_code)
        return name, data, "text/csv", {"employees": len(body.records.get("Employee305") or [])}


@router.post("/migration/runs/{run_id}/cloud-load/files", response_class=Response)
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
