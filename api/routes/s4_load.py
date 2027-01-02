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

The Migration Cockpit of S/4HANA Cloud (Migrate Your Data, slice P2.4) has no route here: its staging tables live in
the customer's own remote SAP HANA database, filled by the customer, and its file templates go through the
Cockpit template routes (api/routes/staging_load.py, api/services/migration/cockpit_templates.py).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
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

router = APIRouter(prefix="/api/v1/migration", tags=["migration"], dependencies=[Depends(licensed_module())])
MAX_RECORDS = 50_000  # per call; ponytail: the load runs in the request, a worker task when loads outgrow it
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


def _context(s: Any, tenant_id: str, run_id: uuid.UUID) -> tuple[Any, dict, dict, list[dict], dict, dict]:
    """(run, target row, merged catalogue, rules, value lists, service paths) of the run's S/4HANA Cloud target."""
    from api.routes.staging_load import _run, _system
    from api.services import s4_service_documents as s4docs
    from api.services import sf_target_rules_store as store
    from sap.s4_catalogue import merge
    from sap.s4_load import merged_values, service_paths
    run = _run(s, tenant_id, run_id)
    target = _system(s, run.dest_system_id)
    if not is_s4_cloud(target.get("system_type")):
        raise HTTPException(status_code=422, detail="The run's target is not an S/4HANA Cloud or SAP BTP system.")
    p = {"t": tenant_id, "s": str(run.dest_system_id)}
    docs = [d for d in s4docs.documents(s.execute(s4docs.SELECT_SQL, p).fetchall()) if d["edmx"]]
    if not docs:
        raise HTTPException(status_code=409, detail="The target has no service document yet: add or refresh them.")
    rules = store.load(s, tenant_id, str(run.dest_system_id))["rules"]
    if not rules:
        raise HTTPException(status_code=409, detail="The target has no target rules yet: generate them first.")
    values = merged_values([tuple(r) for r in s.execute(s4docs.VALUES_SQL, p).fetchall()])
    return run, target, merge(docs), rules, values, service_paths(docs)


def _dry(cat: dict, rules: list[dict], values: dict, records: dict) -> dict:
    from sap.s4_load import dry_run, records_hash
    out = dry_run(cat, rules, records, values)
    out["records"] = {s: dict(list(v.items())[:RECORD_CAP]) for s, v in out["records"].items()}
    out["records_sha256"] = records_hash(records)
    return out


def _dry_work(tenant_id: str, run_id: uuid.UUID, records: dict) -> dict:
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        _, _, cat, rules, values, _ = _context(s, tenant_id, run_id)
        return _dry(cat, rules, values, records)


def _store(s: Any, tenant_id: str, run_id: uuid.UUID, rows: list[dict]) -> None:
    if rows:
        s.execute(text("""
            INSERT INTO s4_load_records (tenant_id, run_id, entity_set, record_key, operation, status, http_code,
                                         message, target_key)
            VALUES (:t, :r, :e, :k, :o, :st, :c, :m, :tk)
            ON CONFLICT (run_id, entity_set, record_key) DO UPDATE
               SET operation = EXCLUDED.operation, status = EXCLUDED.status, http_code = EXCLUDED.http_code,
                   message = EXCLUDED.message, target_key = EXCLUDED.target_key, updated_at = now()"""),
            [{"t": tenant_id, "r": run_id, "e": r["set"], "k": r["key"], "o": r["op"], "st": r["status"],
              "c": r["http_code"], "m": (r["message"] or "")[:2000], "tk": r["target_key"]} for r in rows])


def _load_work(tenant_id: str, run_id: uuid.UUID, body: S4LoadIn, starter: Optional[str] = None) -> dict:
    """The dry run again, then the load through the live-write gate (api/services/live_write_gate.py: the switch,
    the sandbox, PRD and check_safety, the approval of these records on this target, the run's lock, auth_preflight)."""
    from api.routes.staging_load import _system
    from api.services import live_write_gate as gate
    from sap import s4_load
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, target, cat, rules, values, paths = _context(s, tenant_id, run_id)
        source = _system(s, run.source_system_id)
        why = gate.target_refusal(source, target, write=True)
        if why:
            raise gate.LiveWriteRefused(409, why, "target")
        dry = _dry(cat, rules, values, body.records)
        if not dry["ok"]:
            return {"status": "refused", "reason": "The dry run found errors: nothing was sent.", "dry_run": dry}
        sha = s4_load.records_hash(body.records)
        try:
            with gate.opened(s, "s4_load", tenant_id, target_id=run.dest_system_id, subject=str(run_id),
                             source=source, approval=gate.load_approval(s, tenant_id, run_id, sha), starter=starter,
                             content_sha256=sha) as conn:
                got = s4_load.load(conn, cat, paths, body.records, body.changeset_size, fmt=body.batch_format)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        _store(s, tenant_id, run_id, got["records"])
        s.commit()
        return {"status": "completed", "sets": got["sets"], "records": got["records"][:RECORD_CAP],
                "records_truncated": len(got["records"]) > RECORD_CAP, "test_run": s4_load.NO_TEST_RUN}


@router.post("/runs/{run_id}/s4-load", response_model=S4DryRunOut)
async def s4_load_dry_run(run_id: uuid.UUID, body: S4Records, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """Dry run of an OData load into the run's S/4HANA Cloud target. Writes nothing to the target; keeps the
    records' sha256 and counts on the run for the four-eyes approval."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_dry_work, str(tenant.id), run_id, body.records)
    prev = (await db.execute(text("SELECT staging_filled FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                             {"r": run_id, "t": str(tenant.id)})).scalar()
    me = current_user_id(request)
    sha = out["records_sha256"]
    sets = out["sets"]
    rec = {"sha256": sha, "name": "OData records: " + ", ".join(f"{k} {v['records']}" for k, v in sets.items())[:180],
           "by": str(me) if me else None,
           "at": prev["at"] if prev and prev.get("sha256") == sha else datetime.now(timezone.utc).isoformat(),
           "tables": {k: v["records"] for k, v in sets.items()}, "ok": out["ok"],
           "checks_failed": sum(1 for v in sets.values() if v.get("error") or v.get("unknown_properties")),
           "target_errors": sum(v.get("errors", 0) for v in sets.values()),
           "target_warnings": sum(v.get("warnings", 0) for v in sets.values())}
    await db.execute(text("UPDATE migration_runs SET staging_filled = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                     {"j": json.dumps(rec), "r": run_id, "t": str(tenant.id)})
    await _audit(db, tenant, request, "s4_load_check", run_id, 200,
                 {k: rec[k] for k in ("sha256", "ok", "checks_failed", "target_errors", "tables")})
    await db.commit()
    return out


@router.post("/runs/{run_id}/s4-load/load", response_model=S4LoadOut, response_model_exclude_none=True)
@refused_as_http
async def s4_load_live(run_id: uuid.UUID, body: S4LoadIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant),
                       _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                       _step_up: None = Depends(require_step_up)) -> dict:
    """Send the records to the run's S/4HANA Cloud target. Every guard of the module docstring applies; the
    approval names these exact records."""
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
                 {"by": me, "records_sha256": sha, "status": out["status"], "sets": out.get("sets"),
                  "changeset_size": body.changeset_size, "batch_format": body.batch_format})
    await db.commit()
    return out


@router.get("/runs/{run_id}/s4-load/records", response_model=S4RecordsOut)
async def s4_load_records(run_id: uuid.UUID, status: Optional[str] = Query(None, max_length=20),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The run's OData load, per record: set, key, operation, status, HTTP code, message."""
    await _set_rls(db, tenant.id)
    p = {"r": run_id, "t": str(tenant.id), "st": status}
    counts = (await db.execute(text("SELECT status, count(*) FROM s4_load_records WHERE run_id = :r AND tenant_id = :t "
                                    "GROUP BY status"), p)).fetchall()
    rows = (await db.execute(text(
        "SELECT entity_set, record_key, operation, status, http_code, message, target_key, updated_at "
        "FROM s4_load_records WHERE run_id = :r AND tenant_id = :t AND (CAST(:st AS text) IS NULL OR status = :st) "
        f"ORDER BY entity_set, record_key LIMIT {RECORD_CAP}"), p)).mappings().all()
    return {"counts": {r[0]: r[1] for r in counts}, "records": [dict(r) for r in rows]}


def _reconcile_work(tenant_id: str, run_id: uuid.UUID, records: dict, by: Optional[str]) -> dict:
    from api.routes.sap_load_reconcile import _public
    from api.routes.staging_load import _system
    from api.services.golden_writeback import connect_system
    from api.services.migration.staging_load import target_refusal
    from sap import s4_load
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, target, cat, _, _, paths = _context(s, tenant_id, run_id)
        why = target_refusal(_system(s, run.source_system_id), target, write=False)
        if why:
            raise HTTPException(status_code=409, detail=why)
        loaded = {(r[0], r[1]): {"op": r[2], "status": r[3], "target_key": r[4]} for r in s.execute(text(
            "SELECT entity_set, record_key, operation, status, target_key FROM s4_load_records "
            "WHERE run_id = :r AND tenant_id = :t"), {"r": run_id, "t": tenant_id}).fetchall()}
        conn = None
        try:
            conn = connect_system(s, tenant_id, str(run.dest_system_id))
            res = s4_load.reconcile(conn, cat, paths, records, loaded)
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        finally:
            if conn is not None:
                conn.close()
        out = {**_public(res), "source": "odata", "by": by, "at": datetime.now(timezone.utc).isoformat()}
        s.execute(text("UPDATE migration_runs SET staging_reconcile = CAST(:j AS jsonb) WHERE id = :r AND tenant_id = :t"),
                  {"j": json.dumps(out, default=str), "r": run_id, "t": tenant_id})
        s.commit()
        return out


@router.post("/runs/{run_id}/s4-load/reconcile", response_model=StagingReconcileOut)
async def s4_load_reconcile(run_id: uuid.UUID, body: S4Records, request: Request, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant),
                            _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """After an OData load: read each record back by the key the target holds it under and compare what was sent
    (send the same records). Reads only; kept on the run (GET /runs/{id}/staging/reconcile shows it again)."""
    _size(body.records)
    await _set_rls(db, tenant.id)
    me = current_user_id(request)
    out = await run_in_threadpool(_reconcile_work, str(tenant.id), run_id, body.records, str(me) if me else None)
    await _audit(db, tenant, request, "s4_load_reconcile", run_id, 200,
                 {k: out["summary"].get(k) for k in ("records", "found", "missing")})
    await db.commit()
    return out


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
