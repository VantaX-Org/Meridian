"""Shadow load endpoints (docs/phase2/W4-programme-spec.md section 9.1).

Predicted load errors per record, ingested real load logs, the comparison of the two with a match rate, and what the
comparison taught (message maps, learned rules). The router is registered by the spine. Every route carries
``require_permission`` (tests/test_all_routes_guarded.py). Reads never touch Parquet except the records page.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.config import settings
from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path

router = APIRouter(prefix="/api/v1", tags=["shadow-load"], dependencies=[Depends(licensed_module())])

LOG_TYPES = ("csv", "tsv", "txt", "xlsx")
MB = 1024 * 1024


class NotEvaluatedOut(BaseModel):
    predictor: str
    reason: str
    table: Optional[str] = None


class LearnedCounts(BaseModel):
    message_maps: int = 0
    rules_added: int = 0
    rules_withdrawn: int = 0


class Match(BaseModel):
    id: str
    stage: Optional[str] = None
    scope_records: int
    tp: int
    fp: int
    fn: int
    tn: int
    match_rate: Optional[float] = None
    precision: Optional[float] = None
    recall: Optional[float] = None
    successes: str
    by_predictor: list[dict] = []
    by_message: list[dict] = []
    unpredicted: list[dict] = []
    unresolved_keys: int = 0
    held_back_predicted: int = 0
    learned: LearnedCounts = LearnedCounts()
    created_at: str


class ShadowRunOut(BaseModel):
    run_id: str
    config_basis: str
    records: int
    predicted_fail: int
    predicted_provisional: int
    not_evaluated: list[NotEvaluatedOut]
    match: Optional[Match] = None
    created_at: str


class GroupOut(BaseModel):
    module: str
    predictor: str
    family: Optional[str] = None
    words: str
    target_table: str
    target_field: str
    field_text: Optional[str] = None
    org_unit: str
    severity: str
    basis: str
    provisional: bool
    records: int
    expected_message: Optional[dict] = None  # {class, number, text, support} or null
    measured_precision: Optional[float] = None
    open_documents: Optional[int] = None  # open documents behind the sample records, when Wave 3 evidence exists
    samples: list[str] = []


class GroupsOut(BaseModel):
    items: list[GroupOut]


class RecordOut(BaseModel):
    record_key: str
    source_table: str
    target_table: str
    target_field: str
    org_unit: str
    severity: str
    basis: str


class RecordsOut(BaseModel):
    items: list[RecordOut]
    next: Optional[str] = None


class LoadLogOut(BaseModel):
    id: str
    export_id: Optional[str] = None
    stage: Optional[str] = None
    source: str
    filename: Optional[str] = None
    target_table: Optional[str] = None
    lines: int
    records: int
    failed_records: int
    unresolved_keys: int
    status: str
    error_detail: Optional[str] = None
    created_by_label: Optional[str] = None
    created_at: str


class LoadLogsOut(BaseModel):
    items: list[LoadLogOut]


class LogAccepted(BaseModel):
    id: str
    job_id: Optional[str] = None


class PreviewOut(BaseModel):
    headers: list[str]
    sample_rows: list[dict]
    suggested_map: dict
    remembered: bool


class CompareIn(BaseModel):
    export_id: Optional[uuid.UUID] = None


class JobOut(BaseModel):
    job_id: Optional[str] = None


class MatchesOut(BaseModel):
    items: list[Match]


class PredictorOut(BaseModel):
    id: str
    family: str
    words: str
    severity: str
    scope: str
    predicted: int
    confirmed: int
    precision: Optional[float] = None
    provisional: bool


class PredictorsOut(BaseModel):
    items: list[PredictorOut]


class LearnedOut(BaseModel):
    id: str
    target_table: str
    target_field: str
    field_text: Optional[str] = None
    value: Optional[str] = None
    msg_class: str
    msg_no: str
    msg_text: Optional[str] = None
    support: int
    contradicted: int
    status: str
    updated_at: str


class LearnedListOut(BaseModel):
    items: list[LearnedOut]


class DismissIn(BaseModel):
    note: Optional[str] = None


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant.id)})


def _on() -> None:
    if not settings.shadow_load:
        raise HTTPException(status_code=404, detail="Shadow load is off on this server.")


def _iso(v: Any) -> str:
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def _match(r: Any) -> dict:
    return {"id": str(r.id), "stage": r.stage, "scope_records": r.scope_records, "tp": r.tp, "fp": r.fp, "fn": r.fn,
            "tn": r.tn, "match_rate": float(r.match_rate) if r.match_rate is not None else None,
            "precision": float(r.precision) if r.precision is not None else None,
            "recall": float(r.recall) if r.recall is not None else None, "successes": r.successes,
            "by_predictor": r.by_predictor or [], "by_message": r.by_message or [], "unpredicted": r.unpredicted or [],
            "unresolved_keys": r.unresolved_keys, "held_back_predicted": r.held_back_predicted,
            "learned": r.learned or {}, "created_at": _iso(r.created_at)}


_MATCH_COLS = ("id, stage, scope_records, tp, fp, fn, tn, match_rate, precision, recall, successes, by_predictor, "
               "by_message, unpredicted, unresolved_keys, held_back_predicted, learned, created_at")


async def _run_exists(db: AsyncSession, tenant: Tenant, run_id: uuid.UUID) -> None:
    if (await db.execute(text("SELECT 1 FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                         {"r": run_id, "t": str(tenant.id)})).first() is None:
        raise HTTPException(status_code=404, detail="Run not found.")


@router.get("/migration/runs/{run_id}/shadow", response_model=ShadowRunOut)
async def get_shadow(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("view", scope=scope_from_path))):
    """The run's shadow load: how many records the target is predicted to reject, what could not be judged, and the
    newest comparison with a real load (the match rate) when there is one."""
    _on()
    await _rls(db, tenant)
    r = (await db.execute(text(
        "SELECT run_id, config_basis, records, predicted_fail, predicted_provisional, not_evaluated, created_at "
        "FROM load_shadow_runs WHERE run_id = :r AND tenant_id = :t"), {"r": run_id, "t": str(tenant.id)})).first()
    if r is None:
        raise HTTPException(status_code=404, detail="This run has no shadow load.")
    m = (await db.execute(text(f"SELECT {_MATCH_COLS} FROM load_shadow_matches WHERE run_id = :r AND tenant_id = :t "
                               "ORDER BY created_at DESC LIMIT 1"), {"r": run_id, "t": str(tenant.id)})).first()
    return {"run_id": str(r.run_id), "config_basis": r.config_basis, "records": r.records,
            "predicted_fail": r.predicted_fail, "predicted_provisional": r.predicted_provisional,
            "not_evaluated": r.not_evaluated or [], "match": _match(m) if m else None, "created_at": _iso(r.created_at)}


def _scope_modules(request: Request) -> Optional[list[str]]:
    objects = getattr(request.state, "object_scope", None)
    return sorted(objects) if objects is not None else None


@router.get("/migration/runs/{run_id}/shadow/groups", response_model=GroupsOut)
async def shadow_groups(request: Request, run_id: uuid.UUID, module: Optional[str] = None,
                        predictor: Optional[str] = None, org_unit: Optional[str] = None,
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                        _role: str = Depends(require_permission("view", scope=scope_from_path))):
    """The error list, grouped by predictor, target field and organisational unit, worst first. Reads Postgres only."""
    from api.services.migration import shadow_load

    _on()
    await _rls(db, tenant)
    await _run_exists(db, tenant, run_id)
    mods = _scope_modules(request)

    def work(s):
        gs = shadow_load.groups(s, str(tenant.id), str(run_id), module=module, predictor=predictor, org_unit=org_unit,
                                modules=mods)
        sys_id = s.execute(text("SELECT dest_system_id::text FROM migration_runs WHERE id = CAST(:r AS uuid)"),
                           {"r": str(run_id)}).scalar()
        samples = [{"module": g["module"], "record_key": k} for g in gs for k in g["samples"]]
        return shadow_load.rank(gs, shadow_load.blast_counts(s, str(tenant.id), sys_id, samples) or None)

    return {"items": await db.run_sync(work)}


@router.get("/migration/runs/{run_id}/shadow/records", response_model=RecordsOut)
async def shadow_records(request: Request, run_id: uuid.UUID, predictor: str = Query(..., min_length=1, max_length=60),
                         target_field: Optional[str] = Query(None, max_length=200), after: Optional[str] = None,
                         limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant),
                         _role: str = Depends(require_permission("view", scope=scope_from_path))):
    """The predicted records of one predictor, from the Parquet, a page at a time. An assigned-object user sees their
    objects' records only."""
    from api.services.migration import shadow_load

    _on()
    await _rls(db, tenant)
    if (await db.execute(text("SELECT 1 FROM load_shadow_runs WHERE run_id = :r AND tenant_id = :t"),
                         {"r": run_id, "t": str(tenant.id)})).first() is None:
        raise HTTPException(status_code=404, detail="This run has no shadow load.")
    mods = _scope_modules(request)
    rows = await db.run_sync(lambda s: shadow_load.records(
        s, str(tenant.id), str(run_id), predictor=predictor, target_field=target_field, limit=limit, after=after,
        modules=mods))
    return {"items": rows, "next": rows[-1]["cursor"] if len(rows) == limit else None}


def _header_ext(name: Optional[str]) -> str:
    ext = (name or "").rsplit(".", 1)[-1].lower()
    if ext not in LOG_TYPES:
        raise HTTPException(status_code=400, detail="Only .csv, .tsv, .txt and .xlsx load logs are supported.")
    return ext


async def _read_upload(file: UploadFile) -> tuple[bytes, str]:
    """The upload as bytes after the type, size and magic byte checks (as every upload)."""
    from api.routes.upload import _validate_magic_bytes

    ext = _header_ext(file.filename)
    limit = settings.load_log_max_mb * MB
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"The log is over the {settings.load_log_max_mb} MB limit.")
    try:
        _validate_magic_bytes(data, "csv" if ext in ("tsv", "txt") else ext)
        from api.services import zip_guard

        try:  # pandas opens any zip as xlsx: guard every zip, refuse a .xlsx that is none
            zip_guard.check(data) if ext == "xlsx" else zip_guard.check_if_zip(data)
        except zip_guard.ZipRejected as e:
            if e.status == 413:
                raise HTTPException(status_code=413, detail=str(e)[:300]) from e
            raise HTTPException(status_code=400, detail=str(e)[:300]) from e
    except HTTPException as e:
        if e.status_code == 413:
            raise
        raise HTTPException(status_code=400, detail="The file is not a valid load log of the type its name says.") from e
    return data, ext


@router.post("/migration/load-logs/preview", response_model=PreviewOut)
async def preview_log(file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant), _role: str = Depends(require_permission("export"))):
    """Headers, five sample rows (personal columns masked) and a suggested column map. A remembered map for the same
    header set wins. Nothing is stored."""
    from api.services.migration import shadow_load

    _on()
    await _rls(db, tenant)
    data, _ext = await _read_upload(file)
    try:
        out = await run_in_threadpool(shadow_load.preview, data, file.filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    hk = shadow_load.header_key(out["headers"])
    mem = await db.run_sync(lambda s: shadow_load.remembered_map(s, str(tenant.id), hk))
    return {**out, "suggested_map": mem or out["suggested_map"], "remembered": mem is not None}


@router.post("/migration/runs/{run_id}/load-logs", response_model=LogAccepted, status_code=202)
async def upload_log(request: Request, run_id: uuid.UUID, file: UploadFile = File(...),
                     column_map: Optional[str] = Form(None), export_id: Optional[uuid.UUID] = Form(None),
                     target_table: Optional[str] = Form(None), db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("export", scope=scope_from_path))):
    """Store a real load log of the run for comparison. The column map names which columns hold the key (in the order
    of the target table's key), the message type, class, number and text; it is remembered for the next file with
    the same headers. Parsing and the comparison run as a job."""
    from api.services import storage
    from api.services.migration import shadow_load, shadow_store

    _on()
    await _rls(db, tenant)
    await _run_exists(db, tenant, run_id)
    if export_id is None:
        has = (await db.execute(text("SELECT 1 FROM migration_export_files WHERE run_id = :r LIMIT 1"),
                                {"r": run_id})).first()
        if has is None:
            raise HTTPException(status_code=409, detail="The run has no export: export the load file first.")
    else:
        if (await db.execute(text("SELECT 1 FROM migration_export_files WHERE id = :e AND run_id = :r"),
                             {"e": export_id, "r": run_id})).first() is None:
            raise HTTPException(status_code=409, detail="That export does not belong to this run.")
    data, _ext = await _read_upload(file)
    try:
        headers = (await run_in_threadpool(shadow_load.preview, data, file.filename, 1))["headers"]
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    hk = shadow_load.header_key(headers)
    try:
        cmap = json.loads(column_map) if column_map else None
    except ValueError as e:
        raise HTTPException(status_code=400, detail="column_map is not valid JSON.") from e
    if cmap is None:
        cmap = await db.run_sync(lambda s: shadow_load.remembered_map(s, str(tenant.id), hk))
    if not isinstance(cmap, dict) or not cmap.get("key") or not (cmap.get("msg_type") or cmap.get("msg_text")):
        raise HTTPException(status_code=400, detail="Map the key column(s) and a message type or message text column.")
    cols = [c for f in ("msg_type", "msg_class", "msg_no", "msg_text", "target_table", "time") for c in [cmap.get(f)]
            if c] + list(cmap["key"])
    if any(c not in headers for c in cols):
        raise HTTPException(status_code=400, detail="A mapped column is not in the file.")
    uid = current_user_id(request)
    log_id = await db.run_sync(lambda s: shadow_load.create_log(
        s, str(tenant.id), str(run_id), source="upload", export_id=str(export_id) if export_id else None,
        filename=file.filename, column_map=cmap, hkey=hk, target_table=(target_table or "").upper() or None,
        created_by=str(uid) if uid else None, label=current_user_label()))
    await db.commit()
    await run_in_threadpool(storage.upload_file, settings.minio_bucket_uploads,
                            f"{shadow_store.run_prefix(tenant.id, run_id)}uploads/{log_id}", data,
                            "application/octet-stream", False)
    job = None
    try:
        from workers.celery_app import celery_app

        job = celery_app.send_task("workers.tasks.shadow_load.ingest_log", args=[str(tenant.id), log_id]).id
    except Exception as e:  # noqa: BLE001 - the log stays queued; a retry of the upload sends it again
        raise HTTPException(status_code=503, detail="The log was stored but its job could not be queued.") from e
    return {"id": log_id, "job_id": job}


_LOG_COLS = ("id, export_id, stage, source, filename, target_table, lines, records, failed_records, unresolved_keys, "
             "status, error_detail, created_by_label, created_at")


@router.get("/migration/runs/{run_id}/load-logs", response_model=LoadLogsOut)
async def list_logs(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                    _role: str = Depends(require_permission("view", scope=scope_from_path))):
    _on()
    await _rls(db, tenant)
    await _run_exists(db, tenant, run_id)
    rows = (await db.execute(text(f"SELECT {_LOG_COLS} FROM load_logs WHERE run_id = :r AND tenant_id = :t "
                                  "ORDER BY created_at DESC"), {"r": run_id, "t": str(tenant.id)})).fetchall()
    return {"items": [{**{k: getattr(r, k) for k in ("stage", "source", "filename", "target_table", "lines", "records",
                                                     "failed_records", "unresolved_keys", "status", "error_detail",
                                                     "created_by_label")},
                       "id": str(r.id), "export_id": str(r.export_id) if r.export_id else None,
                       "created_at": _iso(r.created_at)} for r in rows]}


@router.delete("/migration/load-logs/{log_id}", status_code=204)
async def delete_log(request: Request, log_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant), _role: str = Depends(require_permission("export"))):
    """Remove a log and its Parquet; audited."""
    _on()
    await _rls(db, tenant)
    row = (await db.execute(text("SELECT run_id, object_key FROM load_logs WHERE id = :i AND tenant_id = :t"),
                            {"i": log_id, "t": str(tenant.id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Log not found.")
    if row.object_key:
        try:
            await run_in_threadpool(_remove_object, row.object_key)
        except Exception as e:  # noqa: BLE001 - keep the row so the delete can be retried
            raise HTTPException(status_code=502, detail="The stored copy of the log could not be removed. Try again shortly.") from e
    await db.execute(text("DELETE FROM load_logs WHERE id = :i AND tenant_id = :t"), {"i": log_id, "t": str(tenant.id)})
    from api.routes.migration import _audit

    await _audit(db, tenant, request, "shadow.log_deleted", row.run_id, 204, {"log_id": str(log_id)})
    await db.commit()


def _remove_object(key: str) -> None:
    import pyarrow.fs as pafs

    from api.services import columnar

    fs = columnar.filesystem()
    path = f"{settings.minio_bucket_uploads}/{key}"
    if fs.get_file_info(path).type != pafs.FileType.NotFound:
        fs.delete_file(path)


@router.post("/migration/runs/{run_id}/shadow/compare", response_model=JobOut, status_code=202)
async def compare(run_id: uuid.UUID, body: CompareIn, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant),
                  _role: str = Depends(require_permission("analyse", scope=scope_from_path))):
    """Compare the predicted load with the ingested logs and the finished reconciliation, and learn from it. 409 when
    there is neither a parsed log nor a reconciliation log."""
    _on()
    await _rls(db, tenant)
    await _run_exists(db, tenant, run_id)
    if (await db.execute(text("SELECT 1 FROM load_logs WHERE run_id = :r AND tenant_id = :t AND status IN "
                              "('parsed', 'compared') LIMIT 1"), {"r": run_id, "t": str(tenant.id)})).first() is None:
        raise HTTPException(status_code=409, detail="There is no load log and no finished reconciliation to compare with.")
    from workers.celery_app import celery_app

    job = celery_app.send_task("workers.tasks.shadow_load.compare_run",
                               args=[str(tenant.id), str(run_id), str(body.export_id) if body.export_id else None])
    return {"job_id": job.id}


@router.get("/migration/runs/{run_id}/shadow/matches", response_model=MatchesOut)
async def list_matches(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                       _role: str = Depends(require_permission("view", scope=scope_from_path))):
    _on()
    await _rls(db, tenant)
    await _run_exists(db, tenant, run_id)
    rows = (await db.execute(text(f"SELECT {_MATCH_COLS} FROM load_shadow_matches WHERE run_id = :r AND tenant_id = :t "
                                  "ORDER BY created_at DESC"), {"r": run_id, "t": str(tenant.id)})).fetchall()
    return {"items": [_match(r) for r in rows]}


@router.get("/migration/shadow/predictors", response_model=PredictorsOut,
            dependencies=[Depends(require_permission("view"))])
async def list_predictors(target_system_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    """Every predictor with its measured precision, so the rule that hides a weak one is visible."""
    from api.services.migration import shadow_predictors as sp

    _on()
    await _rls(db, tenant)
    stats = {r.predictor: (r.predicted, r.confirmed) for r in (await db.execute(text(
        "SELECT predictor, predicted, confirmed FROM load_predictor_stats WHERE tenant_id = :t "
        "AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid)"),
        {"t": str(tenant.id), "s": str(target_system_id) if target_system_id else None})).fetchall()}
    items = []
    for p in sp.catalogue().values():
        pred, conf = stats.get(p.id, (0, 0))
        prec = round(conf / pred, 4) if pred else None
        items.append({"id": p.id, "family": p.family, "words": p.words, "severity": p.severity, "scope": p.scope,
                      "predicted": pred, "confirmed": conf, "precision": prec,
                      "provisional": bool(pred >= 50 and prec is not None and prec < settings.shadow_precision_floor)})
    return {"items": items}


@router.get("/migration/shadow/learned", response_model=LearnedListOut,
            dependencies=[Depends(require_permission("view"))])
async def list_learned(target_system_id: Optional[uuid.UUID] = None,
                       status: Optional[str] = Query(None, pattern="^(active|withdrawn|dismissed)$"),
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """What the target rejected in earlier loads. ``value`` is null for a personal field."""
    from sap.ddic import get_dictionary

    _on()
    await _rls(db, tenant)
    rows = (await db.execute(text(
        "SELECT id, target_table, target_field, value_shown, msg_class, msg_no, msg_text, support, contradicted, "
        "status, updated_at FROM load_learned_rules WHERE tenant_id = :t "
        "AND (CAST(:s AS uuid) IS NULL OR target_system_id = CAST(:s AS uuid)) "
        "AND (CAST(:st AS text) IS NULL OR status = :st) ORDER BY support DESC, updated_at DESC LIMIT 500"),
        {"t": str(tenant.id), "s": str(target_system_id) if target_system_id else None, "st": status})).fetchall()
    d = get_dictionary("s4hana")
    items = []
    for r in rows:
        f = d.field(r.target_table, r.target_field)
        items.append({"id": str(r.id), "target_table": r.target_table, "target_field": r.target_field,
                      "field_text": f.description if f else None, "value": r.value_shown, "msg_class": r.msg_class,
                      "msg_no": r.msg_no, "msg_text": r.msg_text, "support": r.support,
                      "contradicted": r.contradicted, "status": r.status, "updated_at": _iso(r.updated_at)})
    return {"items": items}


@router.post("/migration/shadow/learned/{rule_id}/dismiss", response_model=LearnedOut)
async def dismiss_learned(request: Request, rule_id: uuid.UUID, body: DismissIn, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant),
                          _role: str = Depends(require_permission("manage_rules"))):
    """A steward dismisses a rule (for example after the configuration was transported). Audited."""
    from api.services.rbac import write_audit

    _on()
    await _rls(db, tenant)
    r = (await db.execute(text(
        "UPDATE load_learned_rules SET status = 'dismissed', updated_at = now() WHERE id = :i AND tenant_id = :t "
        "RETURNING id, target_table, target_field, value_shown, msg_class, msg_no, msg_text, support, contradicted, "
        "status, updated_at"), {"i": rule_id, "t": str(tenant.id)})).first()
    if r is None:
        raise HTTPException(status_code=404, detail="Rule not found.")
    await write_audit(db, tenant.id, request, "shadow.rule_dismissed", "load_learned_rule", str(rule_id), None,
                      {"note": (body.note or "")[:500], "target": f"{r.target_table}.{r.target_field}"})
    await db.commit()
    return {"id": str(r.id), "target_table": r.target_table, "target_field": r.target_field, "field_text": None,
            "value": r.value_shown, "msg_class": r.msg_class, "msg_no": r.msg_no, "msg_text": r.msg_text,
            "support": r.support, "contradicted": r.contradicted, "status": r.status, "updated_at": _iso(r.updated_at)}
