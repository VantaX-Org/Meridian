"""One route family for every destination of the load contract (api/services/migration/destinations.py):

GET  /api/v1/runs/{run_id}/load                                the run's target, its destinations and the state of
                                                               each of the ten stages on each (implemented here,
                                                               delegated with the code that does it, or not applicable
                                                               with the reason)
POST /api/v1/runs/{run_id}/load/{destination}/dry-run          the target rules on the records; nothing is sent. Keeps
                                                               the records (content-addressed by their sha256) and the
                                                               counts on the run: what a second user approves
POST /api/v1/runs/{run_id}/load/{destination}/load             queue the load of the approved records (202, a job):
                                                               the worker sends them behind every live-write check
GET  /api/v1/runs/{run_id}/load/{destination}/jobs/{job_id}    the job: queued, running, then its result
GET  /api/v1/runs/{run_id}/load/{destination}/records          the per-record ledger of the run's load
POST /api/v1/runs/{run_id}/load/{destination}/reconcile        read the approved records back from the target and
                                                               compare; kept per destination
GET  /api/v1/runs/{run_id}/load/{destination}/reconciliations  the destination's reconciliations of the run
POST /api/v1/runs/{run_id}/load/{destination}/undo             the undo stage: where it runs, or why there is none

A stage the destination delegates (the SuccessFactors move, the staging dry run and reconcile, the BAPI load, the EWM
file) answers 409 with the route that runs it; a stage that does not apply answers 422 with the reason. The per-destination routes
(api/routes/s4_load.py, cloud_load.py, fieldglass_load.py) are kept as deprecated aliases of this family; their
handlers call the same functions below.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal, Optional

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import _audit, _load_approval, _set_rls
from api.routes.staging_load import StagingReconcileOut
from api.server_error import refused_as_http
from api.services.migration import destinations as dst
from api.services.rbac import current_user_id, require_permission, scope_from_path
from api.services.step_up import require_step_up

router = APIRouter(prefix="/api/v1/runs", tags=["load"], dependencies=[Depends(licensed_module())])

DestinationName = Literal["successfactors", "staging", "bapi", "ewm_file", "s4hana_cloud", "btp", "ariba", "concur",
                          "fieldglass"]
SHA = r"^[0-9a-f]{64}$"
Records = dict[str, list[dict[str, Any]]]


# ── models ──────────────────────────────────────────────────────────────────────────────────────────────────────


class StageOut(BaseModel):
    status: Literal["implemented", "delegated", "not_applicable"]
    ref: Optional[str] = Field(default=None, description="the code that implements the stage")
    note: Optional[str] = None
    reason: Optional[str] = Field(default=None, description="why the stage does not apply")


class DestinationOut(BaseModel):
    name: str
    label: str
    system_types: list[str]
    ledger: str
    stages: dict[str, StageOut]


class LoadContractOut(BaseModel):
    run_id: uuid.UUID
    system_type: Optional[str] = None
    destination: Optional[str] = Field(default=None, description="the destination the run's records load into here")
    destinations: list[DestinationOut]


class LoadRecordsIn(BaseModel):
    records: Records = Field(description="object (entity set, layout or connector) to target-shaped records")


class LoadIn(BaseModel):
    records: Optional[Records] = Field(default=None, description="the approved records; or name them by sha256")
    records_sha256: Optional[str] = Field(default=None, pattern=SHA,
                                          description="the approved payload the dry run stored")
    changeset_size: int = Field(default=1, ge=1, le=100, description="OData: records per atomic change set")
    batch_format: Literal["multipart", "json"] = Field(default="multipart", description="OData V4 batch format")
    # the Migration Cockpit staging load (destination ``staging``): its payload is named by records_sha256 only
    path: Literal["hana_sql", "function_module"] = Field(default="hana_sql", description="staging: the live path")
    migration_object: Optional[str] = Field(default=None, max_length=120, description="staging: the Cockpit object")
    pack: Optional[str] = Field(default=None, max_length=120, description="staging: the move slice's mapping pack")
    move_object: Optional[str] = Field(default=None, max_length=120, description="staging: the pack's object")


class ReconcileIn(BaseModel):
    records: Optional[Records] = Field(default=None, description="optional cross-check: refused unless they are the "
                                                                 "approved records of the last load")


class LoadDryRunOut(BaseModel):
    """The destination's dry run: counts per set, findings per record (capped), the rules that could not run, and
    the sha256 a second user approves."""
    model_config = ConfigDict(extra="allow")
    sets: dict[str, dict[str, Any]]
    records: dict[str, dict[str, list[dict[str, Any]]]]
    not_run: Any
    ok: bool
    records_sha256: str
    test_run: Optional[str] = None
    system_type: Optional[str] = None
    order: list[Any] = []
    warnings: list[str] = []
    route_conflicts: list[str] = []
    stale: Optional[str] = None


class LoadJobOut(BaseModel):
    job_id: str
    run_id: str
    destination: str
    status: str = Field(description="queued, running, completed, stopped, refused, skipped or failed")
    records_sha256: Optional[str] = None
    options: dict[str, Any] = {}
    result: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    error_status: Optional[int] = None
    started_by: Optional[str] = None
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class LoadRecordOut(BaseModel):
    destination: str
    object: str
    record_key: str
    operation: Optional[str] = None
    status: str
    http_code: Optional[int] = None
    message: Optional[str] = None
    target_key: Optional[str] = None
    provision_id: Optional[str] = None
    payload_sha256: Optional[str] = None
    file_sha256: Optional[str] = None
    updated_at: Optional[datetime] = None


class LoadFileOut(BaseModel):
    """One upload file of a file-based destination (Fieldglass), its records counted."""
    object: str
    status: str
    records: int
    http_code: Optional[int] = None
    message: Optional[str] = None
    file_sha256: Optional[str] = None
    uploaded_at: Optional[datetime] = None


class LoadRecordsOut(BaseModel):
    counts: dict[str, int]
    records: list[LoadRecordOut]
    files: Optional[list[LoadFileOut]] = Field(default=None, description="a file-based destination: each file sent, "
                                                                           "newest first")


class ReconciliationsOut(BaseModel):
    results: list[StagingReconcileOut]


# ── the functions every route of the family and its aliases call ───────────────────────────────────────────────


def _session(tenant_id: str) -> Any:
    from workers.db import get_sync_engine, tenant_session
    return tenant_session(get_sync_engine(), tenant_id)


def _dest_for_run(s: Any, tenant_id: str, run_id: Any, dest: dst.Destination) -> Any:
    run = dst.run_row(s, tenant_id, run_id)
    st = dst.system_row(s, run.dest_system_id).get("system_type")
    if st not in dest.system_types:
        raise dst.LoadRefused(422, f"The run's target is not an {dest.label} system.")
    return run


def _stage(dest: dst.Destination, stage: str) -> None:
    """Refuse a stage this family does not run for the destination: 409 naming where it runs, 422 with why not."""
    v = dest.stage(stage)
    if isinstance(v, dst.NotApplicable):
        raise dst.LoadRefused(422, f"{dest.label}: {v.reason}")
    if isinstance(v, dst.Delegated):
        raise dst.LoadRefused(409, f"{dest.label}: the {stage.replace('_', ' ')} stage runs elsewhere: {v.note} "
                                   f"({v.ref}).")


def resolve(tenant_id: str, run_id: Any, names: tuple[str, ...], refusal: str) -> dst.Destination:
    """The destination among ``names`` that the run's target system type selects (a registry lookup); 422
    ``refusal`` when none does. For the deprecated per-destination routes, which serve several destinations."""
    with _session(tenant_id) as s:
        run = dst.run_row(s, tenant_id, run_id)
        st = dst.system_row(s, run.dest_system_id).get("system_type")
    d = dst.run_destination(st)
    if d is None or d.name not in names:
        raise dst.LoadRefused(422, refusal)
    return d


async def dry_run(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, dest: dst.Destination,
                  records: Records) -> dict:
    _stage(dest, "dry_run")
    await _set_rls(db, tenant.id)
    me = current_user_id(request)

    def work() -> tuple[dict, dict]:
        with _session(str(tenant.id)) as s:
            return dest.check_dry_run(s, str(tenant.id), run_id, records, str(me) if me else None)
    out, rec = await run_in_threadpool(work)
    await _audit(db, tenant, request, f"{dest.audit_action}_check" if dest.name != "fieldglass" else "fieldglass_check",
                 run_id, 200, {k: rec[k] for k in ("sha256", "ok", "checks_failed", "target_errors", "tables")})
    await db.commit()
    return out


def enqueue(tenant_id: str, run_id: Any, dest: dst.Destination, records: Optional[Records], sha: str, options: dict,
            starter: Optional[str]) -> dict:
    """Record the load job and hand it to the worker. The records, when sent, must hash to ``sha`` (the approved
    payload) and are kept under it when the dry run did not keep them; the worker reads them from there."""
    from api.services.migration import load_ledger as ledger
    with _session(tenant_id) as s:
        _dest_for_run(s, tenant_id, run_id, dest)
        if records is not None:
            dst._need_records(records)
            if dest.hash(records) != sha:
                raise dst.LoadRefused(409, "The records sent are not the approved records.")
            if not ledger.stored(s, tenant_id, sha):
                ledger.put_payload(s, tenant_id, run_id, dest.name, records, sha, starter)
        elif not ledger.stored(s, tenant_id, sha):
            raise dst.LoadRefused(409, "No stored records have this sha256: run the dry run on the records first.")
        return queue(s, tenant_id, run_id, dest, sha, options, starter)


def queue(s: Any, tenant_id: str, run_id: Any, dest: dst.Destination, sha: str, options: dict,
          starter: Optional[str]) -> dict:
    """The queued job of an approved payload Meridian holds under ``sha``: recorded (one active job per run and
    destination), committed, registered for the screens' SSE stream, then sent to the worker."""
    from api.services import jobs as registry
    from api.services.migration import load_ledger as ledger
    from workers.celery_app import celery_app
    try:
        job = ledger.enqueue_job(s, tenant_id, run_id, dest.name, sha, options, starter)
    except ledger.JobBusy:
        raise dst.LoadRefused(409, "Another load of this run into this destination is queued or running; "
                                   "nothing was sent. Wait for it to finish.") from None
    s.commit()
    registry.start_job(tenant_id, job["job_id"], "load", f"Load into {dest.label}", status="queued",
                       run_id=str(run_id), destination=dest.name, started_by=starter)
    celery_app.send_task("workers.tasks.run_destination_load.run_destination_load", args=[tenant_id, job["job_id"]])
    return {"status": "queued", "job_id": job["job_id"], "records_sha256": sha}


async def start_load(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, dest: dst.Destination,
                     sha: str, work: Callable[..., dict], work_arg: Any, *,
                     approval: Callable[[AsyncSession, Tenant, uuid.UUID], Awaitable[Any]],
                     user: Callable[[Request], Any], audit: Callable[..., Awaitable[None]],
                     audit_extra: Optional[dict] = None) -> dict:
    """The request-time gate of a load (the server flag and the sandbox, then four eyes on exactly these records),
    then ``work`` (``enqueue``) in a thread. The collaborators are passed in so the deprecated aliases keep their
    own module names."""
    from api.services import live_write_gate as gate
    _stage(dest, "load")
    assert dest.gate_kind
    if await gate.admit(db, tenant.id, dest.gate_kind, str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    a = await approval(db, tenant, run_id)
    me = str(user(request) or "") or None
    refused = gate.check_workbook_approval(a.workbook.model_dump() if a.workbook else None, sha, me)
    if refused:
        raise gate.LiveWriteRefused(refused[0], refused[1], "approval")
    out = await run_in_threadpool(work, str(tenant.id), run_id, work_arg, me)
    await audit(db, tenant, request, dest.audit_action, run_id, 200,
                {"by": me, "records_sha256": sha, "status": out["status"], "job_id": out.get("job_id"),
                 "sets": out.get("sets"), **(audit_extra or {})})
    await db.commit()
    return out


async def reconcile(db: AsyncSession, tenant: Tenant, request: Request, run_id: uuid.UUID, dest: dst.Destination,
                    sent: Optional[Records]) -> dict:
    _stage(dest, "reconcile")
    await _set_rls(db, tenant.id)
    me = current_user_id(request)

    def work() -> dict:
        with _session(str(tenant.id)) as s:
            _dest_for_run(s, str(tenant.id), run_id, dest)
            return dest.reconcile(s, str(tenant.id), run_id, sent, str(me) if me else None)  # type: ignore[operator]
    out = await run_in_threadpool(work)
    await _audit(db, tenant, request, f"{dest.audit_action}_reconcile" if dest.name != "fieldglass"
                 else "fieldglass_reconcile", run_id, 200,
                 {**{k: out["summary"].get(k) for k in ("records", "found", "missing")}, "destination": dest.name,
                  "records_sha256": out.get("records_sha256")})
    await db.commit()
    return out


async def ledger_records(db: AsyncSession, tenant: Tenant, run_id: uuid.UUID, dest: dst.Destination,
                         status: Optional[str]) -> dict:
    from api.services.migration import load_ledger as ledger
    await _set_rls(db, tenant.id)

    def read(s: Any) -> dict:
        out = ledger.records(s, str(tenant.id), run_id, dest.name, status)
        if dest.name == "fieldglass":
            out["files"] = ledger.files(s, str(tenant.id), run_id, dest.name)
        return out
    return await db.run_sync(read)


def deprecated(successor: str) -> Callable[[Response], None]:
    """A dependency for a deprecated alias: the Deprecation header and a Link to the route that replaces it."""
    def mark(response: Response) -> None:
        response.headers["Deprecation"] = "true"
        response.headers["Link"] = f'<{successor}>; rel="successor-version"'
    return mark


# ── routes ──────────────────────────────────────────────────────────────────────────────────────────────────────


@router.get("/{run_id}/load", response_model=LoadContractOut)
async def load_contract(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                        _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The run's target and, for each destination that writes to it, the ten stages of the load contract."""
    from sqlalchemy import text
    await _set_rls(db, tenant.id)
    row = (await db.execute(text(
        "SELECT st.system_type FROM migration_runs r LEFT JOIN sap_systems st ON st.id = r.dest_system_id "
        "WHERE r.id = :r AND r.tenant_id = :t"), {"r": run_id, "t": str(tenant.id)})).first()
    if row is None:
        raise dst.LoadRefused(404, "Run not found.")
    d = dst.run_destination(row[0])
    return {"run_id": run_id, "system_type": row[0], "destination": d.name if d else None,
            "destinations": [{"name": x.name, "label": x.label, "system_types": list(x.system_types),
                              "ledger": x.ledger, "stages": x.contract()} for x in dst.for_system(row[0])]}


@router.post("/{run_id}/load/{destination}/dry-run", response_model=LoadDryRunOut, response_model_exclude_none=True)
@refused_as_http
async def load_dry_run(run_id: uuid.UUID, destination: DestinationName, body: LoadRecordsIn, request: Request,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                       _role: str = Depends(require_permission("export", scope=scope_from_path))) -> dict:
    """The target rules on the records. Sends nothing; keeps the records and their sha256 for the approval."""
    return await dry_run(db, tenant, request, run_id, dst.get(destination), body.records)


@router.post("/{run_id}/load/{destination}/load", response_model=LoadJobOut, status_code=202)
@refused_as_http
async def load_start(run_id: uuid.UUID, destination: DestinationName, body: LoadIn, request: Request,
                     db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _role: str = Depends(require_permission("apply", scope=scope_from_path)),
                     _step_up: None = Depends(require_step_up)) -> dict:
    """Queue the load of the approved records; the worker sends them. Refused at once when live writes are off, the
    tenant is a sandbox (answered ``skipped``), no second user approved exactly these records, or the person has not
    confirmed it is them within five minutes (step-up)."""
    dest = dst.get(destination)
    if body.records is None and body.records_sha256 is None:
        raise dst.LoadRefused(422, "Send the approved records or their records_sha256.")
    sha = dest.hash(body.records) if body.records is not None else str(body.records_sha256)
    if body.records is not None and body.records_sha256 and body.records_sha256 != sha:
        raise dst.LoadRefused(409, "The records do not hash to records_sha256.")
    await _set_rls(db, tenant.id)
    if isinstance(dest, dst.CockpitStaging):  # its payload is the dry run's rows or workbook, named by sha256
        from api.routes import staging_load as stl
        if body.records is not None:
            raise dst.LoadRefused(422, "A staging load names the approved rows or workbook by records_sha256 (the "
                                       "dry run's rows_sha256, or the workbook's sha256).")
        out = await stl.start(db, tenant, request, run_id, sha, body.path, body.migration_object, {}, body.pack,
                              body.move_object)
    else:
        options = {"changeset_size": body.changeset_size, "batch_format": body.batch_format} \
            if isinstance(dest, dst.S4HanaCloud) else {}

        def work(t: str, rid: Any, recs: Optional[Records], starter: Optional[str]) -> dict:
            return enqueue(t, rid, dest, recs, sha, options, starter)
        out = await start_load(db, tenant, request, run_id, dest, sha, work, body.records, approval=_load_approval,
                               user=current_user_id, audit=_audit, audit_extra=options)
    if out["status"] == "skipped":
        return {"job_id": "", "run_id": str(run_id), "destination": destination, "status": "skipped",
                "records_sha256": sha, "error": "sandbox"}
    return await run_in_threadpool(_job_or_404, str(tenant.id), run_id, dest, out["job_id"])


def _job_or_404(tenant_id: str, run_id: Any, dest: dst.Destination, job_id: str) -> dict:
    from api.services.migration import load_ledger as ledger
    try:
        uuid.UUID(job_id)
    except ValueError:
        raise dst.LoadRefused(404, "No such load job.") from None
    with _session(tenant_id) as s:
        got = ledger.job(s, tenant_id, run_id, dest.name, job_id)
    if got is None:
        raise dst.LoadRefused(404, "No such load job.")
    return got


@router.get("/{run_id}/load/{destination}/jobs/{job_id}", response_model=LoadJobOut)
@refused_as_http
async def load_job(run_id: uuid.UUID, destination: DestinationName, job_id: str, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant),
                   _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """A load job: queued, running, or finished with the load's result (or the refusal and its HTTP status)."""
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_job_or_404, str(tenant.id), run_id, dst.get(destination), job_id)


@router.get("/{run_id}/load/{destination}/records", response_model=LoadRecordsOut)
@refused_as_http
async def load_records(run_id: uuid.UUID, destination: DestinationName, status: Optional[str] = None,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                       _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The per-record ledger of the run's load into the destination (for SuccessFactors, ``run_id`` is the move
    run): object, key, operation, status, HTTP code, message, the destination's key, the approved payload."""
    if status is not None and len(status) > 20:
        raise dst.LoadRefused(422, "status: at most 20 characters.")
    return await ledger_records(db, tenant, run_id, dst.get(destination), status)


@router.post("/{run_id}/load/{destination}/reconcile", response_model=StagingReconcileOut)
@refused_as_http
async def load_reconcile(run_id: uuid.UUID, destination: DestinationName, body: ReconcileIn, request: Request,
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                         _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """Read the approved records of the run's last load back from the target and compare. Reads only."""
    return await reconcile(db, tenant, request, run_id, dst.get(destination), body.records)


@router.get("/{run_id}/load/{destination}/reconciliations", response_model=ReconciliationsOut)
@refused_as_http
async def load_reconciliations(run_id: uuid.UUID, destination: DestinationName, db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant),
                               _role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The destination's reconciliations of the run, newest first (each one kept, not one overwritten slot)."""
    from api.services.migration import load_ledger as ledger
    await _set_rls(db, tenant.id)
    return {"results": await db.run_sync(lambda s: ledger.reconciliations(s, str(tenant.id), run_id, destination))}


@router.post("/{run_id}/load/{destination}/undo", response_model=StageOut)
@refused_as_http
async def load_undo(run_id: uuid.UUID, destination: DestinationName, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant),
                    _role: str = Depends(require_permission("apply", scope=scope_from_path))) -> dict:
    """The undo stage of the destination: 409 with the route that plans it, or 422 with why there is none. No
    destination runs an undo through this family: every undo is planned and approved on its own."""
    _stage(dst.get(destination), "undo")
    raise dst.LoadRefused(409, "No undo runs here.")  # pragma: no cover - every destination delegates or refuses
