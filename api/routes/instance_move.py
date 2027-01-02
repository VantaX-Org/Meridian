"""Move to new instance: plan, pre-flight, load, reconcile and delta between two systems.

The work runs in workers/tasks/run_instance_move.py. These routes only store requests and read results.
Every run is a dry run unless the caller sends dry_run=false; a live start is checked here (migration target
flag, source differs from target) and audited before it is queued.
"""
from __future__ import annotations

import datetime
import json
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services.branded_xlsx import ColumnSpec, csv_response
from api.services.migration import instance_move as im
from api.services.migration import move_policy as mpol
from api.services.migration import reconcile as rc
from api.services.rate_limiter import rate_limit
from api.services.rbac import current_user_id, require_permission, require_scope, scope_from_path, write_audit
from api.services.step_up import require_step_up
from api.server_error import refused_as_http

router = APIRouter(prefix="/api/v1/migration/move", tags=["migration"], dependencies=[Depends(licensed_module())])
_SYSTEM_COLS = "id, name, system_type, host, client, sysnr, base_url, company_id, migration_target"


class SampleBody(BaseModel):
    """Pilot: person data for ``per_cell`` users per (country, pay-grade band, status) cell plus their managers."""
    per_cell: int = Field(default=im.PILOT_PER_CELL, ge=1)
    closure_cap: int = Field(default=im.PILOT_CLOSURE_CAP, ge=0)
    # EmpJob.emplStatus codes counted as active; None: the project's policy active_status
    active_status: Optional[list[str]] = Field(default=None, min_length=1)


class PackRef(BaseModel):
    """A mapping pack (api/services/migration/mapping_packs.py) by id; no version: the latest saved, else shipped."""
    pack: str = Field(min_length=1, max_length=100)
    version: Optional[int] = Field(default=None, ge=1)


class PlanBody(BaseModel):
    source_system_id: uuid.UUID
    target_system_id: uuid.UUID
    modules: list[str] = Field(min_length=1)
    mode: Literal["cleansed", "as_is"] = "cleansed"
    id_map_upload_id: Optional[uuid.UUID] = None
    # A move always carries every record ever held; "full" is the only value and the default.
    history: Literal["full"] = "full"
    sample: Optional[SampleBody] = None  # None: full move
    # the move project whose policy (move_policies) the plan copies when it is made
    project: str = Field(default=mpol.DEFAULT_PROJECT, min_length=1, max_length=100)
    # countries whose person records are out of scope (latest EmpJob.countryOfCompany); never loaded.
    # None: the project's policy exclude_countries
    exclude_countries: Optional[list[str]] = None
    # entities whose first-pass upsert sends purgeType=full; every other upsert sends incremental. A full purge
    # deletes each key's records the call does not carry; the plan lists that as a warning per entity.
    full_purge: list[str] = Field(default_factory=list)
    # a mapping pack for a source of another shape (SAP HCM, a file, a renamed SF tenant); None: identity SF-to-SF
    mapping_pack: Optional[PackRef] = None


class RunBody(BaseModel):
    dry_run: bool = True
    waves: Optional[list[int]] = None


class DeltaBody(BaseModel):
    since: datetime.datetime
    dry_run: bool = True


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text(f"SET app.tenant_id = '{tenant.id}'"))


async def _one(db: AsyncSession, sql: str, **p) -> dict:
    row = (await db.execute(text(sql), p)).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Not found")
    return dict(row)


async def _system(db: AsyncSession, sid) -> dict:
    row = (await db.execute(text(f"SELECT {_SYSTEM_COLS} FROM sap_systems WHERE id = :s"), {"s": str(sid)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="System not found")
    return dict(row)


async def _source(db: AsyncSession, plan: dict) -> dict:
    """The plan's source system, or {} for a move from a profiled file or database (it has none)."""
    return await _system(db, plan["source_system_id"]) if plan.get("source_system_id") else {}


def _source_label(plan: dict) -> Optional[str]:
    return str(plan["source_system_id"]) if plan.get("source_system_id") else None


def _plan_out(row: dict) -> dict:
    plan = row.get("plan") or {}
    body = im.public_plan(plan) if plan.get("waves") else {"waves": [], "unplaced": plan.get("unplaced", [])}
    out = {"id": str(row["id"]), "source": _source_label(row), "target": str(row["target_system_id"]),
           "modules": list(row["modules"]), "mode": row["mode"], "waves": body["waves"], "unplaced": body["unplaced"],
           "status": plan.get("status") or ("ready" if plan else "building")}
    out["sample"] = row.get("sample")
    out["exclude_countries"] = row.get("exclude_countries")
    out["full_purge"] = row.get("full_purge") or []
    out["project"] = row.get("project")
    out["policy"] = row.get("policy")
    if row.get("source_profile"):  # read settings and column names of a profiled source, no values
        sp = row["source_profile"]
        out["source_profile"] = json.loads(sp) if isinstance(sp, str) else sp
    for k in ("reason", "config", "scope", "target_config", "warnings", "mapping"):
        if plan.get(k):
            out[k] = plan[k]
    pre = row.get("preflight") or {}
    if pre.get("cleansing"):
        out["cleansing"] = pre["cleansing"]
    if pre:
        out["preflight"] = {"status": pre.get("status"), "issues": pre.get("issues", [])}
    if row.get("import_files"):  # the Admin Center import files (L13): status and per-file counts, no values
        out["import_files"] = {k: v for k, v in row["import_files"].items() if k != "object"}
    return out


@router.post("/plans", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def create_plan(body: PlanBody, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    src, tgt = await _system(db, body.source_system_id), await _system(db, body.target_system_id)
    if im.same_system(src, tgt):
        raise HTTPException(status_code=422, detail="Source and target are the same system.")
    policy = await _policy(db, tenant, body.project)
    if body.exclude_countries is None:
        body.exclude_countries = list(policy["exclude_countries"])
    if body.sample and body.sample.active_status is None:
        if not policy["active_status"]:
            raise HTTPException(status_code=422, detail="A pilot needs the status codes that count as active: set "
                                                        "them in the project's policy first.")
        body.sample.active_status = list(policy["active_status"])
    pid = str(uuid.uuid4())
    await db.execute(text("""INSERT INTO move_plans (id, tenant_id, source_system_id, target_system_id, modules, mode,
                                                     id_map_upload_id, created_by, sample, exclude_countries, full_purge,
                                                     mapping_pack, project, policy)
                             VALUES (:id, :t, :s, :g, :m, :mode, :idm, :u, CAST(:smp AS jsonb), CAST(:exc AS jsonb),
                                     CAST(:fp AS jsonb), :mp, :proj, CAST(:pol AS jsonb))"""),
                     {"id": pid, "t": str(tenant.id), "s": str(body.source_system_id), "g": str(body.target_system_id),
                      "m": body.modules, "mode": body.mode,
                      "idm": str(body.id_map_upload_id) if body.id_map_upload_id else None,
                      "u": current_user_id(request),
                      "smp": body.sample.model_dump_json() if body.sample else None,
                      "exc": json.dumps(body.exclude_countries), "fp": json.dumps(body.full_purge),
                      "mp": body.mapping_pack.model_dump_json() if body.mapping_pack else None,
                      "proj": body.project, "pol": json.dumps(policy)})
    await db.commit()
    await _queue_plan(db, tenant, body, pid)
    return _plan_out(await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=pid))


async def _queue_plan(db: AsyncSession, tenant: Tenant, body: PlanBody, pid: str) -> None:
    """Build the plan from a full-history download of the source; download it first when none covers the objects."""
    from api.services.migration import mapping_packs as mp
    from workers.tasks.run_instance_move import FULL_HISTORY_SQL, plan_move

    modules = body.modules
    if body.mapping_pack:  # the pack's source modules are what the source must download (hcm for SAP HCM)
        row = (await db.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": body.mapping_pack.pack,
                                                    "v": body.mapping_pack.version})).first()
        try:
            modules = mp.download_modules(mp.pick(row, body.mapping_pack.pack)[0], body.modules)
        except mp.PackError:
            raise HTTPException(status_code=422, detail="No such mapping pack.") from None
    have = (await db.execute(text(FULL_HISTORY_SQL), {"sid": str(body.source_system_id),
                                                      "mods": json.dumps(modules)})).scalar()
    if have:
        plan_move.delay(str(tenant.id), pid)
        return
    from celery import chain
    from api.services import jobs
    from workers.tasks.run_extraction import run_extraction

    jobs.ensure_no_extraction(str(tenant.id), str(body.source_system_id))
    vid = str(uuid.uuid4())
    jobs.start_job(str(tenant.id), f"dl-{vid}", "extraction", ", ".join(modules), status="queued",
                   system_id=str(body.source_system_id), modules=modules, version_id=vid)
    chain(run_extraction.si(str(tenant.id), str(body.source_system_id), modules, True, "both", None, False,
                            "Full history for move", vid, history="full"),
          plan_move.si(str(tenant.id), pid)).delay()


class ProfiledPlanBody(BaseModel):
    """A move from a source that is not a registered SAP system: a file (CSV, TSV, a workbook, a SQLite database)
    sent with this body, or the tables of a registered read-only database connection, read under ``profiles``
    (api/services/migration/source_profiles.py) and mapped by ``mapping_pack``."""
    target_system_id: uuid.UUID
    modules: list[str] = Field(min_length=1)
    mapping_pack: PackRef
    profiles: list[dict[str, Any]] = Field(min_length=1, max_length=50, description="One profile per source table")
    connection_id: Optional[uuid.UUID] = Field(default=None, description="A registered database connection; none: "
                                                                          "the file sent with the request")
    mode: Literal["cleansed", "as_is"] = "as_is"
    project: str = Field(default=mpol.DEFAULT_PROJECT, min_length=1, max_length=100)
    exclude_countries: Optional[list[str]] = None
    full_purge: list[str] = Field(default_factory=list)


@router.post("/plans/profiled", dependencies=[Depends(rate_limit("upload", limit=30, window_s=60)),
                                              Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def create_profiled_plan(request: Request, spec: str = Form(..., description="ProfiledPlanBody as JSON"),
                               file: Optional[UploadFile] = File(None), db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant)) -> dict:
    """A move plan whose source is a profiled file or database instead of a SAP system's full-history download.
    The file is kept with the plan (move_plan_sources) so plan, pre-flight, load and reconcile read the same bytes;
    a database is read through its connection (read-only session) each time. The plan is built at once; there is
    nothing to download."""
    import hashlib

    from pydantic import ValidationError

    from api.routes.migration import _read_workbook
    from api.services.migration import mapping_packs as mp
    from api.services.migration import source_profiles as sp
    from workers.tasks.run_instance_move import plan_move

    try:
        body = ProfiledPlanBody.model_validate_json(spec)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=f"The plan spec is not valid: {e}") from None
    if (file is None) == (body.connection_id is None):
        raise HTTPException(status_code=422, detail="Send either a file or a database connection, not both or none.")
    await _rls(db, tenant)
    if body.connection_id is not None:  # reading a database connection is a systems action, as its dry run is
        await require_scope(request, db, tenant, "manage_systems", scope_from_path(request))
    await _system(db, body.target_system_id)
    row = (await db.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": body.mapping_pack.pack,
                                                "v": body.mapping_pack.version})).first()
    try:
        mp.pick(row, body.mapping_pack.pack)
    except mp.PackError:
        raise HTTPException(status_code=422, detail="No such mapping pack.") from None
    data, kind, name = b"", "connection", None
    if file is not None:
        data, name = await _read_workbook(file), (file.filename or "")[:255]
        kind = "sqlite" if sp.is_sqlite(data) else "file"
    policy = await _policy(db, tenant, body.project)
    if body.exclude_countries is None:
        body.exclude_countries = list(policy["exclude_countries"])
    pid, sha = str(uuid.uuid4()), hashlib.sha256(data).hexdigest() if data else None
    profile = {"kind": kind, "profiles": body.profiles, "file_name": name, "sha256": sha,
               "connection_id": str(body.connection_id) if body.connection_id else None}
    await db.execute(text("""INSERT INTO move_plans (id, tenant_id, source_system_id, target_system_id, modules, mode,
                                                     created_by, exclude_countries, full_purge, mapping_pack, project,
                                                     policy, source_profile)
                             VALUES (:id, :t, NULL, :g, :m, :mode, :u, CAST(:exc AS jsonb), CAST(:fp AS jsonb), :mp,
                                     :proj, CAST(:pol AS jsonb), :sp)"""),
                     {"id": pid, "t": str(tenant.id), "g": str(body.target_system_id), "m": body.modules,
                      "mode": body.mode, "u": current_user_id(request), "exc": json.dumps(body.exclude_countries),
                      "fp": json.dumps(body.full_purge), "mp": body.mapping_pack.model_dump_json(),
                      "proj": body.project, "pol": json.dumps(policy), "sp": json.dumps(profile)})
    if data:
        await db.execute(text("INSERT INTO move_plan_sources (plan_id, tenant_id, file_name, sha256, data, uploaded_by) "
                              "VALUES (:p, :t, :f, :h, :d, :u)"),
                         {"p": pid, "t": str(tenant.id), "f": name, "h": sha, "d": data, "u": current_user_id(request)})
    await write_audit(db, tenant.id, request, "instance_move_profiled_plan", "move_plan", pid, None,
                      {"kind": kind, "sha256": sha, "tables": len(body.profiles), "pack": body.mapping_pack.pack})
    await db.commit()
    plan_move.delay(str(tenant.id), pid)
    return _plan_out(await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=pid))


class PolicyBody(BaseModel):
    """A move project's policy (api/services/migration/move_policy.py). Every field is the project's decision."""
    exclude_countries: list[str] = Field(default_factory=list, description="countries whose people never load")
    active_status: list[str] = Field(default_factory=list, description="EmpJob.emplStatus codes a pilot counts active")
    decisions: list[Literal["D1", "D2", "D3", "D5"]] = Field(default_factory=list, description="move defaults applied")
    not_in_source: list[str] = Field(default_factory=list, description="entities the source has no set for (D7)")
    source_wins_stages: list[str] = Field(default_factory=list,
                                          description="stages whose source values replace target values (D8)")
    jpb_labels: dict[str, str] = Field(default_factory=lambda: dict(mpol.DEFAULTS["jpb_labels"]),
                                       description="label property per Job Profile Builder entity")
    first_record: dict[str, list[str]] = Field(default_factory=dict,
                                               description="picklist id to the values a first record may hold")
    move_security: bool = Field(False, description="move permission groups and role assignments (security data); "
                                                   "off by default")
    learning_licensed: bool = Field(False, description="the customer licenses SAP SuccessFactors Learning")


class PolicyOut(BaseModel):
    project: str
    policy: dict
    stored: bool
    updated_by: Optional[str] = None
    updated_at: Optional[datetime.datetime] = None
    stages: list[str] = Field(description="the stage labels source_wins_stages may name")


def _policy_out(project: str, row) -> dict:
    return {"project": project, "policy": mpol.resolve(row[1] if row else None), "stored": row is not None,
            "updated_by": row[2] if row else None, "updated_at": row[3] if row else None,
            "stages": [label for label, _, _ in im.SF_MOVE_STAGES]}


async def _policy(db: AsyncSession, tenant: Tenant, project: str) -> dict:
    row = (await db.execute(text(mpol.SELECT_SQL), {"t": str(tenant.id), "p": project})).first()
    return mpol.resolve(row[1] if row else None)


@router.get("/policies", response_model=list[PolicyOut],
            dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_policies(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[dict]:
    """Every stored project policy of the tenant."""
    await _rls(db, tenant)
    return [_policy_out(r[0], r) for r in (await db.execute(text(mpol.LIST_SQL), {"t": str(tenant.id)})).fetchall()]


@router.get("/policies/{project}", response_model=PolicyOut,
            dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_policy(project: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The project's policy in force; a project with none stored gets the SAP standard defaults."""
    await _rls(db, tenant)
    return _policy_out(project, (await db.execute(text(mpol.SELECT_SQL), {"t": str(tenant.id), "p": project})).first())


@router.put("/policies/{project}", response_model=PolicyOut,
            dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def put_policy(project: str, body: PolicyBody, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)) -> dict:
    """Store the project's policy. Plans already made keep the policy they copied; new plans take this one."""
    if not 0 < len(project) <= 100:
        raise HTTPException(status_code=422, detail="A project name has 1 to 100 characters.")
    stages = {label for label, _, _ in im.SF_MOVE_STAGES}
    bad = sorted(set(body.source_wins_stages) - stages)
    if bad:
        raise HTTPException(status_code=422, detail=f"Unknown stage(s): {', '.join(bad)}")
    await _rls(db, tenant)
    before = await _policy(db, tenant, project)
    after = body.model_dump()
    await db.execute(text(mpol.UPSERT_SQL), {"t": str(tenant.id), "p": project, "b": json.dumps(after),
                                             "u": current_user_id(request)})
    await write_audit(db, tenant.id, request, "move_policy.save", "move_policy", project, before, after)
    await db.commit()
    return _policy_out(project, (await db.execute(text(mpol.SELECT_SQL), {"t": str(tenant.id), "p": project})).first())


@router.get("/plans", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_plans(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[dict]:
    await _rls(db, tenant)
    rows = (await db.execute(text("SELECT * FROM move_plans ORDER BY created_at DESC LIMIT 200"))).mappings().all()
    return [_plan_out(dict(r)) for r in rows]


@router.get("/plans/{plan_id}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_plan(plan_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return _plan_out(await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(plan_id)))


@router.post("/plans/{plan_id}/preflight", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def preflight(plan_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Queues the pre-flight and returns the issues of the last one (empty until it has run once)."""
    await _rls(db, tenant)
    row = await _one(db, "SELECT preflight FROM move_plans WHERE id = :i", i=str(plan_id))
    from workers.tasks.run_instance_move import preflight_move
    pre = row.get("preflight") or {}
    # Marked queued first so GET /plans/{id} can be polled until the worker writes completed or failed.
    await db.execute(text("UPDATE move_plans SET preflight = CAST(:p AS jsonb) WHERE id = :i"),
                     {"p": json.dumps({**pre, "status": "queued"}, default=str), "i": str(plan_id)})
    await db.commit()
    preflight_move.delay(str(tenant.id), str(plan_id))
    return {"issues": pre.get("issues", []), "status": "queued", "previous": pre.get("status"),
            "cleansing": pre.get("cleansing"), "config": pre.get("config")}


class ApprovalBody(BaseModel):
    decision: Literal["approved", "rejected"]
    comment: Optional[str] = Field(default=None, max_length=2000)


async def _current_approval(db, tenant, plan: dict, h: Optional[str] = None) -> Optional[dict]:
    """The decision bound to ``h``: the plan's current hash (a live load) or an undo's hash (an undo run)."""
    row = (await db.execute(text("SELECT decision, decided_by, decided_at, comment FROM move_plan_approvals "
                                 "WHERE plan_id = :p AND preflight_hash = :h AND tenant_id = :t"),
                            {"p": str(plan["id"]), "h": h or im.plan_hash(plan), "t": str(tenant.id)})).mappings().first()
    return dict(row) if row else None


async def _bound(db, tenant, plan: dict) -> str:
    """The plan's target as it is now, as the approval binds it (api/services/live_write_gate.py), as JSON."""
    from api.services.live_write_gate import bound_targets_async
    return json.dumps(await bound_targets_async(db, str(tenant.id), [plan.get("target_system_id")]))


@refused_as_http
async def _require_live_gates(db, request, tenant, plan: dict, approval_hash: Optional[str] = None) -> None:
    """A live run writes to the target: it needs the `apply` permission, the live write-back flag, a non-sandbox
    tenant and a second user's approval of this plan's current pre-flight (same gates as the staging load), and a
    step-up of the person within five minutes (api/services/step_up.py)."""
    from api.services import live_write_gate as gate

    await require_step_up(request)

    await require_scope(request, db, tenant, "apply", scope_from_path(request))
    if await gate.admit(db, tenant.id, "instance_move", str(plan["id"])):
        await db.commit()  # keep the skip held_back recorded
        raise gate.LiveWriteRefused(409, gate.SANDBOX, "sandbox")
    refused = gate.check_live_approval(await _current_approval(db, tenant, plan, approval_hash),
                                       current_user_id(request))
    if refused:
        raise gate.LiveWriteRefused(refused[0], refused[1], "approval")


@router.get("/plans/{plan_id}/live-approval", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_live_approval(plan_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)) -> dict:
    """The decision on this plan's current pre-flight, if any (a new pre-flight needs a new decision)."""
    await _rls(db, tenant)
    plan = await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(plan_id))
    a = await _current_approval(db, tenant, plan)
    ids = [str(x) for x in (plan.get("created_by"), a and a["decided_by"]) if x]
    names = {str(r["id"]): r["label"] for r in (await db.execute(
        text("SELECT id, coalesce(name, email) AS label FROM users WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": ids})).mappings()} if ids else {}
    creator = plan.get("created_by")
    return {"plan_id": str(plan_id), "preflight_hash": im.plan_hash(plan), "decision": a and a["decision"],
            "decided_by": a and str(a["decided_by"]), "decided_by_label": a and names.get(str(a["decided_by"])),
            "decided_at": a and a["decided_at"], "comment": a and a["comment"],
            "prepared_by": str(creator) if creator else None, "prepared_by_label": names.get(str(creator)) if creator else None}


@router.post("/plans/{plan_id}/live-approval", dependencies=[Depends(require_permission("approve", scope=scope_from_path))])
async def decide_live_approval(plan_id: uuid.UUID, body: ApprovalBody, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Four-eyes decision on a live move of this plan as pre-flighted now. The user who prepared the plan can
    never decide it; one decision per plan and pre-flight. An approval needs a step-up within five minutes."""
    from sqlalchemy.exc import IntegrityError

    from api.routes.migration import check_load_decision

    if body.decision == "approved":
        await require_step_up(request)
    await _rls(db, tenant)
    plan = await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(plan_id))
    me = current_user_id(request)
    existing = await _current_approval(db, tenant, plan)
    creator = plan.get("created_by")
    refused = check_load_decision(str(creator) if creator else None, str(me) if me else None, existing is not None,
                                  body.decision, body.comment)
    if refused:
        raise HTTPException(status_code=refused[0], detail=refused[1])
    h = im.plan_hash(plan)
    bound = await _bound(db, tenant, plan)
    try:
        await db.execute(text("INSERT INTO move_plan_approvals (tenant_id, plan_id, preflight_hash, decision, "
                              "decided_by, comment, bound_targets) VALUES (:t, :p, :h, :d, :u, :c, CAST(:b AS jsonb))"),
                         {"t": str(tenant.id), "p": str(plan_id), "h": h, "d": body.decision, "u": me,
                          "c": (body.comment or "").strip() or None, "b": bound})
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This load already has a decision.")
    await write_audit(db, tenant.id, request, f"instance_move_live_{body.decision}", "move_plan", str(plan_id), None,
                      {"preflight_hash": h, "decided_by": str(me), "prepared_by": str(creator),
                       "comment": (body.comment or "").strip() or None})
    await db.commit()
    return {"plan_id": str(plan_id), "preflight_hash": h, "decision": body.decision, "decided_by": str(me)}


async def _start(db, request, tenant, plan_id, kind: str, dry_run: bool, waves=None, since=None, report=None,
                 approval_hash: Optional[str] = None) -> dict:
    plan = await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(plan_id))
    src, tgt = await _source(db, plan), await _system(db, plan["target_system_id"])
    why = im.check_safety(src, tgt, dry_run)
    if why:
        raise HTTPException(status_code=409, detail=why)
    if not dry_run:
        await _require_live_gates(db, request, tenant, plan, approval_hash)
    rid = str(uuid.uuid4())
    import json
    await db.execute(text("""INSERT INTO move_runs (id, tenant_id, plan_id, kind, dry_run, waves, since, report,
                                                    requested_by)
                             VALUES (:id, :t, :p, :k, :d, :w, :since, CAST(:rep AS jsonb), :u)"""),
                     {"id": rid, "t": str(tenant.id), "p": str(plan_id), "k": kind, "d": dry_run, "w": waves,
                      "since": since, "rep": json.dumps(report or {}), "u": current_user_id(request)})
    if not dry_run:
        await write_audit(db, tenant.id, request, f"instance_move_{kind}", "move_run", rid, None,
                          {"plan_id": str(plan_id), "source": _source_label(plan),
                           "target": str(plan["target_system_id"]), "waves": waves, "since": str(since) if since else None})
    await db.commit()
    from workers.tasks.run_instance_move import run_move
    run_move.delay(str(tenant.id), rid)
    return {"id": rid, "status": "queued", "dry_run": dry_run, "kind": kind}


@router.post("/plans/{plan_id}/runs", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def start_run(plan_id: uuid.UUID, body: RunBody, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return await _start(db, request, tenant, plan_id, "load", body.dry_run, body.waves)


@router.post("/plans/{plan_id}/delta", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def start_delta(plan_id: uuid.UUID, body: DeltaBody, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return await _start(db, request, tenant, plan_id, "delta", body.dry_run, since=body.since)


def _run_out(row: dict) -> dict:
    rep = row.get("report") or {}
    return {"id": str(row["id"]), "plan_id": str(row["plan_id"]), "kind": row["kind"], "status": row["status"],
            "reason": row.get("reason"), "dry_run": row["dry_run"], "waves": rep.get("waves", []),
            "checkpoint": row.get("checkpoint"), "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"), "cleansing": row.get("cleansing"),
            "dry_run_checks": rep.get("dry_run_checks")}


@router.get("/runs/{run_id}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    row = await _one(db, "SELECT * FROM move_runs WHERE id = :i", i=str(run_id))
    cp = (await db.execute(text("SELECT wave, entity, pass, batch, created_at FROM move_checkpoints WHERE run_id = :i "
                                "ORDER BY created_at DESC, id DESC LIMIT 1"), {"i": str(run_id)})).mappings().first()
    row["checkpoint"] = dict(cp) if cp else None
    out = _run_out(row)
    if row["status"] == "running" and not out["waves"]:
        counts = (await db.execute(text("""SELECT entity, count(*) AS sent, count(*) FILTER (WHERE status IN ('ok', 'checked',
            'exported')) AS ok, count(*) FILTER (WHERE status = 'failed') AS failed FROM move_record_status
            WHERE run_id = :i GROUP BY entity ORDER BY entity"""), {"i": str(run_id)})).mappings().all()
        out["progress"] = [{**dict(c), "error_rate": round(c["failed"] / c["sent"], 4) if c["sent"] else 0.0} for c in counts]
    return out


async def _run_for_write(db, run_id) -> dict:
    return await _one(db, "SELECT * FROM move_runs WHERE id = :i", i=str(run_id))


@router.post("/runs/{run_id}/stop", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def stop_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The loader checks for 'stopping' before each batch and ends after the batch in flight."""
    await _rls(db, tenant)
    await _run_for_write(db, run_id)
    await db.execute(text("UPDATE move_runs SET status = CASE WHEN status = 'queued' THEN 'stopped' ELSE 'stopping' END "
                          "WHERE id = :i AND status IN ('queued', 'running')"), {"i": str(run_id)})
    await db.commit()
    return {"id": str(run_id), "status": (await _run_for_write(db, run_id))["status"]}


@router.post("/runs/{run_id}/resume", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def resume_run(run_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)) -> dict:
    """Re-queues a stopped or failed run; batches with a checkpoint are skipped."""
    await _rls(db, tenant)
    run = await _run_for_write(db, run_id)
    if run["status"] not in ("stopped", "failed"):
        raise HTTPException(status_code=409, detail=f"Only a stopped or failed run can resume; this one is {run['status']}.")
    plan = await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(run["plan_id"]))
    why = im.check_safety(await _source(db, plan), await _system(db, plan["target_system_id"]), run["dry_run"])
    if why:
        raise HTTPException(status_code=409, detail=why)
    if not run["dry_run"]:
        await _require_live_gates(db, request, tenant, plan)
    await db.execute(text("UPDATE move_runs SET status = 'stopped', reason = NULL, finished_at = NULL WHERE id = :i"),
                     {"i": str(run_id)})
    if not run["dry_run"]:
        await write_audit(db, tenant.id, request, "instance_move_resume", "move_run", str(run_id), None,
                          {"plan_id": str(run["plan_id"])})
    await db.commit()
    from workers.tasks.run_instance_move import run_move
    run_move.delay(str(tenant.id), str(run_id))
    return {"id": str(run_id), "status": "queued"}


@router.post("/runs/{run_id}/retry-failed", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def retry_failed(run_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)) -> dict:
    """A new run (kind retry) that sends only the records that failed in this one."""
    await _rls(db, tenant)
    run = await _run_for_write(db, run_id)
    n = (await db.execute(text("SELECT count(*) FROM move_record_status WHERE run_id = :i AND status = 'failed'"),
                          {"i": str(run_id)})).scalar() or 0
    if not n:
        raise HTTPException(status_code=409, detail="This run has no failed records.")
    out = await _start(db, request, tenant, run["plan_id"], "retry", run["dry_run"], run.get("waves"),
                       report={"retry_of": str(run_id)})
    return {**out, "records": n}


class RunErrorsOut(BaseModel):
    errors: list[dict]
    total: int


class CleansingLogOut(BaseModel):
    log: list[dict]
    unfixable: list = []


_ERROR_COLS = [ColumnSpec("entity", "Entity"), ColumnSpec("pass", "Pass", "int"), ColumnSpec("record_key", "Record"),
               ColumnSpec("status", "Status"), ColumnSpec("http_code", "HTTP code", "int"),
               ColumnSpec("message", "Message")]


@router.get("/runs/{run_id}/errors", response_model=RunErrorsOut, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def run_errors(run_id: uuid.UUID, entity: Optional[str] = None, format: Literal["json", "csv"] = "json",
                     findings: bool = False, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Failed records with SF's (or, in a dry run, the checks') message per record. ``findings`` adds the records
    that passed with a warning and the ones no check ran on."""
    await _rls(db, tenant)
    await _run_for_write(db, run_id)
    rows = [dict(r) for r in (await db.execute(text(
        "SELECT entity, pass, record_key, status, http_code, message FROM move_record_status WHERE run_id = :i "
        "AND (status = 'failed' OR (CAST(:f AS boolean) AND (status = 'not_checked' OR COALESCE(message, '') <> '')))"
        " AND (CAST(:e AS text) IS NULL OR entity = :e) ORDER BY entity, pass, record_key"),
        {"i": str(run_id), "e": entity, "f": findings})).mappings().all()]
    if format == "csv":
        return csv_response(rows, _ERROR_COLS, "move-errors", str(run_id)[:8])
    return {"errors": rows, "total": len(rows)}


_LOG_COLS = [ColumnSpec("record_key", "Record"), ColumnSpec("field", "Field"), ColumnSpec("old_value", "Old value"),
             ColumnSpec("new_value", "New value"), ColumnSpec("rule_id", "Rule"), ColumnSpec("source", "Source")]


@router.get("/runs/{run_id}/cleansing-log", response_model=CleansingLogOut, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def cleansing_log(run_id: uuid.UUID, format: Literal["json", "csv"] = "csv",
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    run = await _run_for_write(db, run_id)
    rows = [dict(r) for r in (await db.execute(text(
        "SELECT record_key, field, old_value, new_value, rule_id, source FROM move_cleansing_log WHERE run_id = :i "
        "ORDER BY id"), {"i": str(run_id)})).mappings().all()]
    if format == "csv":
        return csv_response(rows, _LOG_COLS, "move-cleansing-log", str(run_id)[:8])
    return {"log": rows, "unfixable": (run.get("cleansing") or {}).get("unfixable", [])}


@router.post("/plans/{plan_id}/reconcile", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def reconcile(plan_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> dict:
    """Queue a reconciliation: GETs of the target only (api/services/migration/reconcile.py)."""
    await _rls(db, tenant)
    await _one(db, "SELECT id FROM move_plans WHERE id = :i", i=str(plan_id))
    rid = str(uuid.uuid4())
    await db.execute(text("INSERT INTO move_reconciliations (id, tenant_id, plan_id, requested_by) "
                          "VALUES (:id, :t, :p, :u)"),
                     {"id": rid, "t": str(tenant.id), "p": str(plan_id), "u": current_user_id(request)})
    await db.commit()
    from workers.tasks.run_instance_move import reconcile_move
    reconcile_move.delay(str(tenant.id), rid)
    return {"id": rid}


@router.get("/reconciliations/{recon_id}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_reconciliation(recon_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    row = await _one(db, "SELECT * FROM move_reconciliations WHERE id = :i", i=str(recon_id))
    res = row.get("result") or {}
    undo = res.get("undo")
    return {"id": str(row["id"]), "plan_id": str(row["plan_id"]), "status": row["status"],
            "entities": res.get("entities", []), "dqs": res.get("dqs"), "reason": res.get("reason"),
            "undo": [rc.undo_counts(p) for p in undo["entities"]] if undo else None}


_RECORD_COLS = [ColumnSpec("entity", "Entity"), ColumnSpec("record_key", "Record"), ColumnSpec("sf_key", "Target key"),
                ColumnSpec("sent_status", "Load status"), ColumnSpec("http_code", "HTTP code", "int"),
                ColumnSpec("message", "SuccessFactors message"), ColumnSpec("found", "Found in target"),
                ColumnSpec("diff_fields", "Fields that differ")]


class ReconRecordsOut(BaseModel):
    records: list[dict]
    total: int


@router.get("/reconciliations/{recon_id}/records", response_model=ReconRecordsOut,
            dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def recon_records(recon_id: uuid.UUID, entity: Optional[str] = None, problems: bool = False,
                        format: Literal["json", "csv"] = "json", db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)):
    """The per-record report: what was sent, SuccessFactors' answer, whether the re-read found it and which fields
    differ. ``problems`` keeps the records that failed, were not found or differ."""
    await _rls(db, tenant)
    await _one(db, "SELECT id FROM move_reconciliations WHERE id = :i", i=str(recon_id))
    rows = [dict(r) for r in (await db.execute(text(
        "SELECT entity, record_key, sf_key, sent_status, http_code, message, found, diff_fields FROM move_recon_records "
        "WHERE recon_id = :i AND (CAST(:e AS text) IS NULL OR entity = :e) AND (NOT CAST(:p AS boolean) OR NOT found "
        "OR sent_status = 'failed' OR cardinality(diff_fields) > 0) ORDER BY entity, record_key"),
        {"i": str(recon_id), "e": entity, "p": problems})).mappings().all()]
    if format == "csv":
        return csv_response([{**r, "found": "yes" if r["found"] else "no", "diff_fields": ", ".join(r["diff_fields"] or [])}
                             for r in rows], _RECORD_COLS, "move-reconciliation", str(recon_id)[:8])
    return {"records": rows, "total": len(rows)}


async def _recon_undo(db, recon_id) -> tuple[dict, dict, str]:
    """(reconciliation, its plan, the approval hash of its undo plan); 409 when it has none."""
    row = await _one(db, "SELECT * FROM move_reconciliations WHERE id = :i", i=str(recon_id))
    undo = (row.get("result") or {}).get("undo")
    if row["status"] != "completed" or not undo:
        raise HTTPException(status_code=409, detail="This reconciliation has no undo plan.")
    plan = await _one(db, "SELECT * FROM move_plans WHERE id = :i", i=str(row["plan_id"]))
    return row, plan, rc.undo_approval_hash(str(recon_id), undo["hash"])


@router.get("/reconciliations/{recon_id}/undo-approval", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_undo_approval(recon_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)) -> dict:
    """The four-eyes decision on this reconciliation's undo plan; the reconciliation's requester prepared it."""
    await _rls(db, tenant)
    row, plan, h = await _recon_undo(db, recon_id)
    a = await _current_approval(db, tenant, plan, h)
    ids = [str(x) for x in (row.get("requested_by"), a and a["decided_by"]) if x]
    names = {str(r["id"]): r["label"] for r in (await db.execute(
        text("SELECT id, coalesce(name, email) AS label FROM users WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": ids})).mappings()} if ids else {}
    by = row.get("requested_by")
    return {"plan_id": str(recon_id), "preflight_hash": h, "decision": a and a["decision"],
            "decided_by": a and str(a["decided_by"]), "decided_by_label": a and names.get(str(a["decided_by"])),
            "decided_at": a and a["decided_at"], "comment": a and a["comment"],
            "prepared_by": str(by) if by else None, "prepared_by_label": names.get(str(by)) if by else None}


@router.post("/reconciliations/{recon_id}/undo-approval", dependencies=[Depends(require_permission("approve", scope=scope_from_path))])
async def decide_undo_approval(recon_id: uuid.UUID, body: ApprovalBody, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Four-eyes decision on undoing a load as this reconciliation planned it. Its requester can never decide it. An
    approval needs a step-up within five minutes."""
    from sqlalchemy.exc import IntegrityError

    from api.routes.migration import check_load_decision

    if body.decision == "approved":
        await require_step_up(request)
    await _rls(db, tenant)
    row, plan, h = await _recon_undo(db, recon_id)
    me = current_user_id(request)
    existing = await _current_approval(db, tenant, plan, h)
    by = row.get("requested_by")
    refused = check_load_decision(str(by) if by else None, str(me) if me else None, existing is not None,
                                  body.decision, body.comment)
    if refused:
        raise HTTPException(status_code=refused[0], detail=refused[1])
    bound = await _bound(db, tenant, plan)
    try:
        await db.execute(text("INSERT INTO move_plan_approvals (tenant_id, plan_id, preflight_hash, decision, "
                              "decided_by, comment, bound_targets) VALUES (:t, :p, :h, :d, :u, :c, CAST(:b AS jsonb))"),
                         {"t": str(tenant.id), "p": str(plan["id"]), "h": h, "d": body.decision, "u": me,
                          "c": (body.comment or "").strip() or None, "b": bound})
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This undo already has a decision.")
    await write_audit(db, tenant.id, request, f"instance_move_undo_{body.decision}", "move_reconciliation",
                      str(recon_id), None, {"approval_hash": h, "decided_by": str(me), "prepared_by": str(by)})
    await db.commit()
    return {"plan_id": str(recon_id), "preflight_hash": h, "decision": body.decision, "decided_by": str(me)}


class UndoBody(BaseModel):
    dry_run: bool = True


@router.post("/reconciliations/{recon_id}/undo", dependencies=[Depends(require_permission("trigger_sync", scope=scope_from_path))])
async def start_undo(recon_id: uuid.UUID, body: UndoBody, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)) -> dict:
    """A new run (kind undo) that restores the before-image and deletes the keys the load added, as this
    reconciliation's undo plan says. Live only behind the same gates as a load, with the undo's own approval."""
    await _rls(db, tenant)
    row, plan, h = await _recon_undo(db, recon_id)
    return await _start(db, request, tenant, plan["id"], "undo", body.dry_run, report={"undo_of": str(recon_id)},
                        approval_hash=h)


# ── data-collection templates back (slice L7) ────────────────────────────────


def _destination_rules(tenant_id: str, system_id: str) -> tuple[dict, dict | None, str, list[dict]]:
    """(catalogue, live values or None, metadata hash, target rules) of the plan's destination from its catalogue
    cache (the pre-flight and the template download fill it): nothing is read from the destination here."""
    from api.services import sf_target_rules_store as store
    from sap.sf_target_rules import generate
    from sap.successfactors import catalogue
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        row = s.execute(store.CACHE_SQL, {"t": tenant_id, "s": system_id}).first()
        if not row or not row[0]:
            raise HTTPException(status_code=409, detail="The destination's $metadata has not been read yet. "
                                "Run the pre-flight or download the template first.")
        params = store.load(s, tenant_id, system_id)["params"] or {}
    cat = catalogue(row[0])
    return cat, store.values_of(row[2], row[1]), row[1], generate(cat, params)["rules"]


def _check_template(tenant_id: str, plan: dict, data: bytes, filename: str, zip_data: Optional[bytes] = None,
                    put=None) -> dict:
    """A filled data-collection template read and checked for ``plan`` (blocking; run in a thread)."""
    from api.services import sf_roundtrip as rt
    from api.services.migration import sf_templates as st

    try:
        parsed = rt.read_upload(data, filename)
    except rt.RoundTripError as e:
        raise HTTPException(status_code=422, detail=str(e))
    marker = parsed["marker"]
    if marker.get("layout") != st.KIND or not marker.get("map"):
        raise HTTPException(status_code=422, detail="This is not a data-collection template from Meridian. Download "
                            "the template for this move and fill that one.")
    if marker.get("destination_system_id") and marker["destination_system_id"] != str(plan["target_system_id"]):
        raise HTTPException(status_code=422, detail="This template was made for another destination system.")
    want = json.loads(plan["mapping_pack"]) if isinstance(plan["mapping_pack"], str) else plan["mapping_pack"]
    got = json.loads(marker["pack"]) if marker.get("pack") else {}
    if got and got.get("id") != want.get("pack"):
        raise HTTPException(status_code=422, detail=f"This template was made with the mapping pack {got.get('id')}, "
                            f"the move uses {want.get('pack')}.")
    cat, values, h, rules = _destination_rules(tenant_id, str(plan["target_system_id"]))
    files = (zip_data, put, f"move-files/{tenant_id}/{plan['id']}/") if put is not None else None
    try:
        res = st.read_back(parsed["sheets"], marker["map"], cat, values, rules, files)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    res["notes"] = ([] if not marker.get("metadata_hash") or marker["metadata_hash"] == h else
                    ["The template was made from an earlier $metadata of the destination; it was checked against "
                     "the current one."]) + ([] if values else ["The destination's live values were not read: picklist "
                                                                 "and code checks did not run."])
    return res


def _summary(res: dict) -> dict:
    """The check result without values: counts and cell positions."""
    verdict = "fail" if res["refused"] else "warn" if res["warnings"] else "pass"
    return {"verdict": verdict, "sets": res["sets"], "skipped": res["skipped"], "ignored": res["ignored"],
            "rows": sum(len(r["rows"]) for r in res["records"].values()), "converted": res["converted"],
            "files": res.get("files", 0),
            "rules": res["rules"], "notes": res["notes"], "refused_total": len(res["refused"]),
            "refused": res["refused"][:200], "warnings_total": len(res["warnings"]), "warnings": res["warnings"][:200]}


@router.post("/plans/{plan_id}/templates", dependencies=[Depends(rate_limit("upload", limit=30, window_s=60)),
                                                         Depends(require_permission("upload", scope=scope_from_path))])
async def upload_template(plan_id: uuid.UUID, request: Request, file: UploadFile = File(...),
                          files: Optional[UploadFile] = File(None, description="A zip of the files the template's "
                                                                             "file columns name"),
                          check_only: bool = Form(False), skip_flagged: bool = Form(False),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """A filled data-collection template (GET /migration/templates/{module}/collection) back into this move.

    Every cell is checked: Excel errors and formulas are refused, then the destination's target rules run on the
    rows (from its cached catalogue and live values; nothing is sent to the destination). A cell that fails a hard
    rule is refused with its sheet, row and column, and is never merged. A file with refused cells is refused
    whole unless ``skip_flagged``: then the rest is kept. ``check_only`` stores nothing. What is kept merges into
    the plan at its mapping stage under the pack's merge policy (new keys become new records; conflicts are listed
    in the plan); the plan is built again, which voids an earlier live approval.

    ``files``: a zip sent with the workbook. A cell of a file column (an upsertable Edm.Binary, such as
    Attachment.fileContent) names a path in it; the file goes to storage (sf_files.zip_files) and the record keeps
    its reference, read back only when its batch is sent. A path the zip lacks is refused with its cell. Files are
    stored only once the upload is accepted, never on ``check_only``."""
    import hashlib

    from starlette.concurrency import run_in_threadpool

    from api.services import sf_roundtrip as rt
    from workers.tasks.run_instance_move import plan_move

    await _rls(db, tenant)
    plan = await _one(db, "SELECT id, target_system_id, mapping_pack FROM move_plans WHERE id = :i", i=str(plan_id))
    if not plan.get("mapping_pack"):
        raise HTTPException(status_code=422, detail="This move has no mapping pack. Template values merge at the "
                            "mapping stage: create the plan with a pack (sf_to_sf for another SF tenant).")
    data = await file.read(rt.MAX_UPLOAD_BYTES + 1)
    zip_data = await files.read(rt.MAX_UPLOAD_BYTES + 1) if files is not None else None
    if zip_data is not None and len(zip_data) > rt.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="The zip of files is too large.")
    pending: dict[str, bytes] = {}  # stored only once the upload is accepted
    res = await run_in_threadpool(_check_template, str(tenant.id), plan, data, file.filename or "", zip_data,
                                  pending.__setitem__)
    out = _summary(res)
    if check_only:
        return out
    if res["refused"] and not skip_flagged:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_values", "detail": str(rt.InvalidValues(res["refused"])),
            "rows": res["refused"][:50], "total": len(res["refused"])})
    if not res["records"]:
        raise HTTPException(status_code=422, detail={"error": "no_rows", "detail": "The file holds no row that can "
                            "be merged.", "fix": "Fill rows from row 3 of an entity sheet and upload again."})
    if pending:
        from api.config import settings
        from api.services.storage import upload_file
        for name, blob in pending.items():
            await run_in_threadpool(upload_file, settings.minio_bucket_uploads, name, blob)
    uid, sha = str(uuid.uuid4()), hashlib.sha256(data).hexdigest()
    report = {k: v for k, v in out.items() if k not in ("refused", "warnings")}
    await db.execute(text("INSERT INTO sf_template_uploads (id, tenant_id, plan_id, file_name, sha256, uploaded_by, "
                          "records, report) VALUES (:id, :t, :p, :f, :h, :u, :r, :rep)"),
                     {"id": uid, "t": str(tenant.id), "p": str(plan_id), "f": (file.filename or "")[:255], "h": sha,
                      "u": current_user_id(request), "r": json.dumps(res["records"]), "rep": json.dumps(report)})
    await write_audit(db, tenant.id, request, "instance_move_template_upload", "move_plan", str(plan_id), None,
                      {"upload_id": uid, "sha256": sha, "rows": out["rows"], "refused": out["refused_total"],
                       "warnings": out["warnings_total"]})
    await db.commit()
    plan_move.delay(str(tenant.id), str(plan_id))  # the merged set is the plan's: build it again
    return {**out, "id": uid, "sha256": sha}


@router.get("/plans/{plan_id}/templates", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_templates(plan_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> list[dict]:
    """The templates accepted for this plan, oldest first (a later file's cell wins): who, when, hash, counts."""
    await _rls(db, tenant)
    rows = (await db.execute(text("SELECT id, file_name, sha256, uploaded_by, uploaded_at, report FROM "
                                  "sf_template_uploads WHERE plan_id = :p ORDER BY uploaded_at, id"),
                             {"p": str(plan_id)})).mappings().all()
    return [{**{k: r[k] for k in ("file_name", "sha256", "uploaded_by", "uploaded_at")}, "id": str(r["id"]),
             "report": json.loads(r["report"]) if isinstance(r["report"], str) else r["report"]} for r in rows]


@router.delete("/plans/{plan_id}/templates/{upload_id}",
               dependencies=[Depends(require_permission("upload", scope=scope_from_path))])
async def withdraw_template(plan_id: uuid.UUID, upload_id: uuid.UUID, request: Request,
                            db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Take an accepted template out of the move; the plan is built again without it."""
    from workers.tasks.run_instance_move import plan_move

    await _rls(db, tenant)
    gone = (await db.execute(text("DELETE FROM sf_template_uploads WHERE id = :i AND plan_id = :p RETURNING id"),
                             {"i": str(upload_id), "p": str(plan_id)})).first()
    if gone is None:
        raise HTTPException(status_code=404, detail="Not found")
    await write_audit(db, tenant.id, request, "instance_move_template_withdraw", "move_plan", str(plan_id), None,
                      {"upload_id": str(upload_id)})
    await db.commit()
    plan_move.delay(str(tenant.id), str(plan_id))
    return {"id": str(upload_id), "withdrawn": True}


# ── SF import files, the Admin Center route (slice L13) ─────────────────────

IMPORT_DATE_FORMATS = {"yyyy-mm-dd": "%Y-%m-%d", "mm/dd/yyyy": "%m/%d/%Y", "dd/mm/yyyy": "%d/%m/%Y"}


class ImportFilesBody(BaseModel):
    """Kept target templates (the tenant's own downloaded import templates) whose headers win, and the date format
    of the files."""
    rebase_template_ids: list[str] = Field(default_factory=list, max_length=50)
    date_format: Literal["yyyy-mm-dd", "mm/dd/yyyy", "dd/mm/yyyy"] = "yyyy-mm-dd"


@router.post("/plans/{plan_id}/import-files",
             dependencies=[Depends(require_permission("export", scope=scope_from_path))])
async def queue_import_files(plan_id: uuid.UUID, body: ImportFilesBody, request: Request,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Queue the plan's SuccessFactors import CSVs: one file per load step, the rows the OData route sends, the
    purge type per file on the cover. Nothing is sent to the destination; the customer runs Validate Import File
    Data in Admin Center, then imports. Poll GET /plans/{id} for ``import_files.status``."""
    from workers.tasks.run_instance_move import import_files_move

    await _rls(db, tenant)
    row = await _one(db, "SELECT import_files FROM move_plans WHERE id = :i", i=str(plan_id))
    await db.execute(text("UPDATE move_plans SET import_files = CAST(:p AS jsonb) WHERE id = :i"),
                     {"p": json.dumps({"status": "queued", "previous": (row.get("import_files") or {}).get("status")}),
                      "i": str(plan_id)})
    await write_audit(db, tenant.id, request, "instance_move_import_files", "move_plan", str(plan_id), None,
                      {"rebase_template_ids": body.rebase_template_ids, "date_format": body.date_format})
    await db.commit()
    import_files_move.delay(str(tenant.id), str(plan_id), body.rebase_template_ids,
                            IMPORT_DATE_FORMATS[body.date_format])
    return {"status": "queued"}


@router.get("/plans/{plan_id}/import-files", dependencies=[Depends(require_permission("export", scope=scope_from_path))])
async def download_import_files(plan_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant)):
    """The zip of the plan's last finished import files (00_cover.csv first names the purge type per file)."""
    from fastapi.responses import Response
    from starlette.concurrency import run_in_threadpool

    from api.config import settings
    from api.services.storage import download_file

    await _rls(db, tenant)
    row = await _one(db, "SELECT import_files FROM move_plans WHERE id = :i", i=str(plan_id))
    done = row.get("import_files") or {}
    if done.get("status") != "completed" or not done.get("object"):
        raise HTTPException(status_code=409, detail="No import files yet. Generate them first.")
    data = await run_in_threadpool(download_file, settings.minio_bucket_uploads, done["object"])
    await write_audit(db, tenant.id, request, "instance_move_import_files_download", "move_plan", str(plan_id), None,
                      {"sha256": done.get("sha256"), "files": done.get("count")})
    await db.commit()
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename=sf_import_{plan_id}.zip",
                             "X-Meridian-Files": str(done.get("count", 0)), "X-Meridian-Sha256": done.get("sha256", "")})
