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
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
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

router = APIRouter(prefix="/api/v1", tags=["migration"], dependencies=[Depends(licensed_module())])
FG = "fieldglass"
MAX_RECORDS = 50_000  # per call; ponytail: the upload runs in the request, a worker task when uploads outgrow it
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


def _context(s: Any, tenant_id: str, run_id: uuid.UUID) -> tuple[Any, dict, list[dict], Optional[str]]:
    """(run, catalogue, stored rules, why they are stale or None) of the run's Fieldglass target."""
    from api.routes.staging_load import _run, _system
    from api.services import sf_target_rules_store as store
    from sap import fieldglass as fg
    run = _run(s, tenant_id, run_id)
    if _system(s, run.dest_system_id).get("system_type") != FG:
        raise HTTPException(status_code=422, detail="The run's target is not an SAP Fieldglass system.")
    stored = _stored(s.execute(SELECT_SQL, {"t": tenant_id, "s": str(run.dest_system_id)}).fetchall())
    got = store.load(s, tenant_id, str(run.dest_system_id))
    if not got["rules"]:
        raise HTTPException(status_code=409, detail="The target has no target rules yet: generate them first.")
    stale = None if got["metadata_hash"] == fg.catalogue_hash(stored) else (
        "the rules were generated before the connector settings changed: generate them again")
    return run, fg.catalogue(stored), got["rules"], stale


def _dry(cat: dict, rules: list[dict], records: dict, stale: Optional[str]) -> dict:
    from sap import fieldglass as fg
    out = fg.dry_run(cat, rules, records)
    out["records"] = {s: dict(list(v.items())[:RECORD_CAP]) for s, v in out["records"].items()}
    out["records_sha256"] = fg.records_hash(records)
    out["order"] = fg.order(list(records))
    if stale:
        out["stale"], out["ok"] = stale, False
    return out


def _dry_work(tenant_id: str, run_id: uuid.UUID, records: dict) -> dict:
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        _, cat, rules, stale = _context(s, tenant_id, run_id)
        return _dry(cat, rules, records, stale)


@router.post("/migration/runs/{run_id}/fieldglass/dry-run", response_model=FgDryRunOut,
             response_model_exclude_none=True)
async def fieldglass_dry_run(run_id: uuid.UUID, body: FgRecords, request: Request, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of an upload into the run's Fieldglass target. Sends nothing; keeps the records' sha256 and counts on
    the run for the four-eyes approval."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_dry_work, str(tenant.id), run_id, body.records)
    me = current_user_id(request)
    sets = out["sets"]
    rec = {"sha256": out["records_sha256"],
           "name": "Fieldglass records: " + ", ".join(f"{k} {v['records']}" for k, v in sets.items())[:180],
           "by": str(me) if me else None, "at": datetime.now(timezone.utc).isoformat(),
           "tables": {k: v["records"] for k, v in sets.items()}, "ok": out["ok"],
           "checks_failed": sum(1 for v in sets.values() if v.get("error") or v.get("unknown_columns")),
           "target_errors": sum(v.get("errors", 0) for v in sets.values()),
           "target_warnings": sum(v.get("warnings", 0) for v in sets.values())}
    await db.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                     {"j": json.dumps(rec), "r": run_id, "t": str(tenant.id)})
    await _audit(db, tenant, request, "fieldglass_check", run_id, 200,
                 {k: rec[k] for k in ("sha256", "ok", "checks_failed", "target_errors", "tables")})
    await db.commit()
    return out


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


def _store(s: Any, tenant_id: str, run_id: uuid.UUID, rows: list[dict]) -> None:
    for r in rows:
        s.execute(text("""
            INSERT INTO fieldglass_uploads (tenant_id, run_id, object, file_sha256, records, status, http_code, message)
            VALUES (:t, :r, :o, :h, :n, :st, :c, :m)
            ON CONFLICT (run_id, object, file_sha256) DO UPDATE SET status = EXCLUDED.status,
                http_code = EXCLUDED.http_code, message = EXCLUDED.message, uploaded_at = now()"""),
            {"t": tenant_id, "r": run_id, "o": r["object"], "h": r["file_sha256"], "n": r["records"],
             "st": r["status"], "c": r["http_code"], "m": (r["message"] or "")[:2000]})


def _upload_work(tenant_id: str, run_id: uuid.UUID, body: FgRecords, starter: Optional[str] = None) -> dict:
    """The connectors, the dry run again, then one file per connector in load order through the live-write gate
    (api/services/live_write_gate.py: the switch, the sandbox, PRD and check_safety, the approval of these records on
    this target, the run's lock, auth_preflight). A file refused or without an answer stops the ones after it."""
    import hashlib

    from api.routes.staging_load import _system
    from api.services import live_write_gate as gate
    from sap import fieldglass as fg
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, cat, rules, stale = _context(s, tenant_id, run_id)
        source = _system(s, run.source_system_id)
        why = gate.target_refusal(source, _system(s, run.dest_system_id), write=True)
        if why:
            raise gate.LiveWriteRefused(409, why, "target")
        objs = fg.order(list(body.records))
        refused = [w for o in objs if (w := fg.upload_refusal(cat["sets"][o]))] if all(
            o in cat["sets"] for o in body.records) else ["an object is not a Fieldglass connector Meridian loads"]
        if refused:
            raise HTTPException(status_code=409, detail="; ".join(refused)[:500])
        dry = _dry(cat, rules, body.records, stale)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        sha = fg.records_hash(body.records)
        out: list[dict] = []
        try:
            with gate.opened(s, "fieldglass_upload", tenant_id, target_id=run.dest_system_id, subject=str(run_id),
                             source=source, approval=gate.load_approval(s, tenant_id, run_id, sha), starter=starter,
                             content_sha256=sha) as conn:
                for o in objs:
                    data = fg.write_file(cat["sets"][o], body.records[o])
                    got = fg.upload(conn, cat["sets"][o], data)
                    out.append({"object": o, "records": len(body.records[o]),
                                "file_sha256": hashlib.sha256(data).hexdigest(), **got})
                    if got["status"] != "received":
                        break  # a later connector may depend on this one ([LIB] predecessors)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        _store(s, tenant_id, run_id, out)
        s.commit()
        return {"status": "completed" if all(u["status"] == "received" for u in out) and len(out) == len(objs)
                else "stopped", "uploads": out}


@router.post("/migration/runs/{run_id}/fieldglass/upload", response_model=FgUploadOut,
             response_model_exclude_none=True)
@refused_as_http
async def fieldglass_upload(run_id: uuid.UUID, body: FgRecords, request: Request, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant),
                            _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                            _step_up: None = Depends(require_step_up)) -> dict:
    """Upload the records to the run's Fieldglass target, one file per connector. Every guard of the module
    docstring applies; the approval names these exact records."""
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
                 {"by": me, "records_sha256": sha, "status": out["status"],
                  "uploads": [{k: u[k] for k in ("object", "status", "http_code", "records")}
                              for u in out.get("uploads", [])]})
    await db.commit()
    return out


@router.get("/migration/runs/{run_id}/fieldglass/uploads", response_model=FgUploadsOut)
async def fieldglass_uploads(run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant),
                             _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The upload files the run sent, newest first: object, records, status, HTTP code, message."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(
        "SELECT object, status, records, http_code, message, file_sha256, uploaded_at FROM fieldglass_uploads "
        f"WHERE run_id = :r AND tenant_id = :t ORDER BY uploaded_at DESC LIMIT {RECORD_CAP}"),
        {"r": run_id, "t": str(tenant.id)})).mappings().all()
    return {"uploads": [dict(r) for r in rows]}


def _reconcile_work(tenant_id: str, run_id: uuid.UUID, records: dict, by: Optional[str]) -> dict:
    from api.routes.sap_load_reconcile import _public
    from api.routes.staging_load import _system
    from api.services.golden_writeback import connect_system
    from api.services.migration.staging_load import target_refusal
    from sap import fieldglass as fg
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, cat, _, _ = _context(s, tenant_id, run_id)
        why = target_refusal(_system(s, run.source_system_id), _system(s, run.dest_system_id), write=False)
        if why:
            raise HTTPException(status_code=409, detail=why)
        sent = {r[0]: r[1] for r in s.execute(text(
            "SELECT DISTINCT ON (object) object, status FROM fieldglass_uploads WHERE run_id = :r AND tenant_id = :t "
            "ORDER BY object, uploaded_at DESC"), {"r": run_id, "t": tenant_id}).fetchall()}
        conn = None
        try:
            conn = connect_system(s, tenant_id, str(run.dest_system_id))
            res = fg.reconcile(conn, cat, records, sent)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        finally:
            if conn is not None:
                conn.close()
        out = {**_public(res), "source": FG, "by": by, "at": datetime.now(timezone.utc).isoformat()}
        s.execute(text("UPDATE migration_runs SET staging_reconcile = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                  {"j": json.dumps(out, default=str), "r": run_id, "t": tenant_id})
        s.commit()
        return out


@router.post("/migration/runs/{run_id}/fieldglass/reconcile", response_model=StagingReconcileOut)
async def fieldglass_reconcile(run_id: uuid.UUID, body: FgRecords, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After an upload: read each object back through its download connector and compare per record (send the same
    records). Reads only; kept on the run."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    me = current_user_id(request)
    out = await run_in_threadpool(_reconcile_work, str(tenant.id), run_id, body.records, str(me) if me else None)
    await _audit(db, tenant, request, "fieldglass_reconcile", run_id, 200,
                 {k: out["summary"].get(k) for k in ("records", "found", "missing")})
    await db.commit()
    return out
