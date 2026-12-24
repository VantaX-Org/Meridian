"""Report history (stored files) and scheduled reports — migration 089.

  GET    /api/v1/reports/history                  paged list, newest first, ``kind`` filter
  GET    /api/v1/reports/history/{id}/download    the stored file
  DELETE /api/v1/reports/history/{id}             the creator, or a reports admin
  POST   /api/v1/reports/history/{id}/rebuild     render the stored report again and compare (needs view_audit too)
  GET    /api/v1/reports/history/{id}/rebuilds    the rebuild checks of one file, newest first
  GET    /api/v1/reports/schedules                every schedule of the tenant
  GET    /api/v1/reports/schedules/options        report types, recipients, systems, the tenant time zone
  POST   /api/v1/reports/schedules                create
  PUT    /api/v1/reports/schedules/{id}           replace (the creator, or a reports admin)
  DELETE /api/v1/reports/schedules/{id}           the creator, or a reports admin
  POST   /api/v1/reports/schedules/{id}/run       run now (queued on the worker)

Every route needs the export permission (as every report download does); changing or deleting
someone else's file or schedule also needs reports admin (``manage_settings``). Every query sets
app.tenant_id and carries ``tenant_id``; row-level security is the second line, not the only one.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, time, timezone
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.config import settings
from api.deps import Tenant, get_db, get_tenant
from api.services import report_history as rh
from api.services import report_render
from api.services.branded_xlsx import content_disposition  # noqa: F401  (re-exported)
from api.services import rbac
from api.services.purge import Actor
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1/reports", tags=["report-library"],
                   dependencies=[Depends(require_permission("export"))])
logger = logging.getLogger("meridian.report_library")


async def _rls(db: AsyncSession, tenant: Tenant) -> str:
    tid = str(tenant.id)
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": tid})
    return tid


def _uid(request: Request) -> Optional[str]:
    uid = getattr(request.state, "local_user_id", None)
    try:
        return str(uuid.UUID(str(uid))) if uid else None
    except ValueError:
        return None


async def _actor(request: Request, db: AsyncSession, tid: str) -> Optional[str]:
    """The signed-in user's id when it is a user of this tenant (created_by is a users FK)."""
    uid = _uid(request)
    if not uid:
        return None
    found = (await db.execute(text("SELECT 1 FROM users WHERE id = CAST(:u AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                              {"u": uid, "t": tid})).scalar()
    return uid if found else None


async def _is_reports_admin(request: Request, tenant: Tenant, db: AsyncSession) -> bool:
    try:
        await require_permission("manage_settings")(request, tenant, db)
        return True
    except HTTPException:
        return False


async def _may_change(request: Request, tenant: Tenant, db: AsyncSession, owner: Any) -> bool:
    uid = _uid(request)
    if uid and owner is not None and str(owner) == uid:
        return True
    return await _is_reports_admin(request, tenant, db)


def _parse_id(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found.")


# ── history ──────────────────────────────────────────────────────────────────

class ReportFileOut(BaseModel):
    id: str
    kind: str
    name: str
    version_id: Optional[str]
    run_label: Optional[str]
    run_at: Optional[datetime]
    format: str
    file_name: str
    size_bytes: int
    source: str
    schedule_id: Optional[str]
    created_by: Optional[str]
    created_by_label: Optional[str]
    created_at: datetime
    can_delete: bool
    rebuildable: bool = False
    sha256: Optional[str] = None


class ReportFilePage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[ReportFileOut]


@router.get("/history", response_model=ReportFilePage)
async def list_history(request: Request, kind: Optional[str] = Query(None, max_length=40),
                       limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> ReportFilePage:
    """Stored report files, newest first. ``kind`` narrows to one report type."""
    tid = await _rls(db, tenant)
    where, p = "f.tenant_id = CAST(:t AS uuid)", {"t": tid, "limit": limit, "offset": offset}
    if kind:
        where += " AND f.kind = :kind"
        p["kind"] = kind
    total = (await db.execute(text(f"SELECT count(*) FROM report_files f WHERE {where}"), p)).scalar() or 0
    rows = (await db.execute(text(f"""
        SELECT f.id, f.kind, f.name, f.version_id, av.label AS run_label, av.run_at, f.format, f.file_name,
               f.size_bytes, f.source, f.schedule_id, f.created_by,
               COALESCE(u.name, f.created_by_email) AS created_by_label, f.created_at, f.sha256, f.render_at,
               f.render_inputs - 'keys' AS render_inputs
          FROM report_files f
          LEFT JOIN analysis_versions av ON av.id = f.version_id AND av.tenant_id = f.tenant_id
          LEFT JOIN users u ON u.id = f.created_by AND u.tenant_id = f.tenant_id
         WHERE {where}
         ORDER BY f.created_at DESC, f.id DESC LIMIT :limit OFFSET :offset
    """), p)).mappings().all()
    admin = await _is_reports_admin(request, tenant, db) if rows else False
    uid = _uid(request)
    items = [ReportFileOut(
        **{k: (str(r[k]) if r[k] is not None and k in ("id", "version_id", "schedule_id", "created_by") else r[k])
           for k in r.keys() if k not in ("render_at", "render_inputs")},
        rebuildable=bool(settings.report_rebuild and report_render.rebuildable(
            {**r, "version_id": r["version_id"]})),
        can_delete=admin or (uid is not None and r["created_by"] is not None and str(r["created_by"]) == uid),
    ) for r in rows]
    return ReportFilePage(total=int(total), limit=limit, offset=offset, items=items)


@router.get("/history/{file_id}/download")
async def download_history(file_id: str, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> Response:
    from api.routes.reports import _audit_export

    tid = await _rls(db, tenant)
    fid = _parse_id(file_id, "Report")
    row = (await db.execute(text(
        "SELECT kind, version_id, params, file_name, content_type, storage_key, content FROM report_files "
        "WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"id": fid, "t": tid})).first()
    if not row:
        raise HTTPException(status_code=404, detail="Report not found.")
    try:
        data = await asyncio.to_thread(rh.read_report_file, row.storage_key, row.content)
    except Exception as e:
        logger.warning("stored report %s unreadable (%s)", fid, type(e).__name__)
        raise HTTPException(status_code=404, detail="The stored file is no longer available.")
    # The same report.export audit row as a direct download (api/routes/reports.py).
    await _audit_export(request, tenant, row.kind, row.version_id, (row.params or {}).get("module"))
    return Response(content=data, media_type=row.content_type,
                    headers={"Content-Disposition": content_disposition(row.file_name)})


@router.delete("/history/{file_id}", status_code=204)
async def delete_history(file_id: str, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> Response:
    tid = await _rls(db, tenant)
    fid = _parse_id(file_id, "Report")
    row = (await db.execute(text("SELECT created_by, storage_key FROM report_files "
                                 "WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                            {"id": fid, "t": tid})).first()
    if not row:
        raise HTTPException(status_code=404, detail="Report not found.")
    if not await _may_change(request, tenant, db, row.created_by):
        raise HTTPException(status_code=403, detail="Only the person who made this report or a reports admin can delete it.")
    await _rls(db, tenant)
    await db.execute(text("DELETE FROM report_files WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                     {"id": fid, "t": tid})
    await db.commit()
    await asyncio.to_thread(rh.remove_report_object, row.storage_key)
    return Response(status_code=204)


class RebuildIn(BaseModel):
    replay_id: Optional[str] = Field(None, max_length=64)


class RebuildGuarantee(BaseModel):
    byte_exact: bool
    reasons: list[str]


class RebuildOut(BaseModel):
    id: str
    file_id: str
    replay_id: Optional[str]
    status: Literal["match", "mismatch", "inputs_changed", "failed"]
    original_sha256: str
    sha256: Optional[str]
    inputs_changed: list[str]
    findings_match: Optional[bool]
    guarantee: RebuildGuarantee
    error: Optional[str]
    duration_s: Optional[float]
    requested_by_label: Optional[str]
    created_at: datetime


class RebuildList(BaseModel):
    items: list[RebuildOut]


_REBUILD_COLS = ("id::text AS id, file_id::text AS file_id, replay_id::text AS replay_id, status, original_sha256, "
                 "sha256, inputs_changed, findings_match, guarantee, error, duration_s, requested_by_label, created_at")


def _is_uuid(v: str) -> bool:
    try:
        uuid.UUID(v)
        return True
    except ValueError:
        return False


def _rebuild_enabled() -> None:
    if not settings.report_rebuild:
        raise HTTPException(status_code=404, detail="Not found.")


@router.post("/history/{file_id}/rebuild", response_model=RebuildOut,
             dependencies=[Depends(require_permission("view_audit"))])
async def rebuild_history(file_id: str, request: Request, body: Optional[RebuildIn] = None,
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> Any:
    """Render a stored report again under the clock it was made with and compare it with the stored file, link by
    link (docs/phase2/W6 section 2). The stored file is never changed; each check is recorded."""
    _rebuild_enabled()
    tid = str(tenant.id)
    fid = _parse_id(file_id, "Report")
    actor = Actor(user_id=current_user_id(), email=current_user_label(), method=request.method, path=request.url.path)
    replay_id = body.replay_id if body else None
    if replay_id and not _is_uuid(replay_id):
        return JSONResponse(status_code=409, content={"detail": "replay_not_usable", "reason": "not_a_replay_of_this_run"})

    def run() -> dict:
        # a sync session in a worker thread, as the download builders use: the replay digests read with a
        # server-side cursor, which an async session cannot, and WeasyPrint must not hold the event loop
        from workers.db import get_sync_engine, tenant_session

        with tenant_session(get_sync_engine(), tid) as session:
            out = report_render.rebuild(session, tid, fid, replay_id=replay_id, actor=actor)
            session.commit()
            return out

    try:
        out = await asyncio.to_thread(run)
    except LookupError:
        raise HTTPException(status_code=404, detail="Report not found.")
    except report_render.RebuildRefused as e:
        return JSONResponse(status_code=409, content={"detail": e.code, "reason": e.reason})
    request.state.audit_written = True
    return out


@router.get("/history/{file_id}/rebuilds", response_model=RebuildList)
async def list_rebuilds(file_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> Any:
    _rebuild_enabled()
    tid = await _rls(db, tenant)
    fid = _parse_id(file_id, "Report")
    if not (await db.execute(text("SELECT 1 FROM report_files WHERE id = CAST(:f AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                             {"f": fid, "t": tid})).scalar():
        raise HTTPException(status_code=404, detail="Report not found.")
    rows = (await db.execute(text(
        f"SELECT {_REBUILD_COLS} FROM report_rebuilds WHERE tenant_id = CAST(:t AS uuid) AND file_id = CAST(:f AS uuid) "
        "ORDER BY created_at DESC, id DESC LIMIT 20"), {"f": fid, "t": tid})).mappings().all()
    return {"items": [dict(r) for r in rows]}


# ── schedules ────────────────────────────────────────────────────────────────

class ScheduleParams(BaseModel):
    scope: str = Field("latest", max_length=64, description="'latest', 'upload' or a system id")
    module: Optional[str] = Field(None, max_length=64)
    # Export centre kinds (export_<dataset>) only.
    columns: list[str] = Field(default_factory=list, max_length=80)
    severity: list[Literal["critical", "high", "medium", "low"]] = Field(default_factory=list, max_length=4)
    run: Literal["latest", "all"] = "latest"
    split: Literal["none", "module", "severity", "run"] = "none"
    folder: bool = Field(False, description="Also write the file to the server export folder")


class ScheduleIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    kind: str = Field(..., max_length=40)
    format: Optional[Literal["pdf", "xlsx", "json", "csv"]] = None
    params: ScheduleParams = ScheduleParams()
    cadence: Literal["daily", "weekly", "monthly"]
    time_of_day: time = time(7, 0)
    weekday: Optional[int] = Field(None, ge=0, le=6)
    day_of_month: Optional[int] = Field(None, ge=1, le=31)
    timezone: Optional[str] = Field(None, max_length=64)
    recipient_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    recipient_channel_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    enabled: bool = True

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone")
        return v

    @field_validator("time_of_day")
    @classmethod
    def _minute(cls, v: time) -> time:
        return v.replace(second=0, microsecond=0, tzinfo=None)


class ScheduleOut(BaseModel):
    id: str
    name: str
    kind: str
    format: str
    params: dict
    cadence: str
    time_of_day: str
    weekday: Optional[int]
    day_of_month: Optional[int]
    timezone: str
    recipient_user_ids: list[str]
    recipient_channel_ids: list[str]
    enabled: bool
    last_run_at: Optional[datetime]
    last_status: Optional[str]
    next_run_at: Optional[datetime]
    created_by: Optional[str]
    created_at: datetime
    summary: str
    can_edit: bool


_SCHED_COLS = ("id, name, kind, format, params, cadence, time_of_day, weekday, day_of_month, timezone, "
               "recipient_user_ids, recipient_channel_ids, enabled, last_run_at, last_status, next_run_at, "
               "created_by, created_at")


def _sched_out(r: Any, can_edit: bool) -> ScheduleOut:
    return ScheduleOut(
        id=str(r["id"]), name=r["name"], kind=r["kind"], format=r["format"], params=dict(r["params"] or {}),
        cadence=r["cadence"], time_of_day=r["time_of_day"].strftime("%H:%M"), weekday=r["weekday"],
        day_of_month=r["day_of_month"], timezone=r["timezone"],
        recipient_user_ids=[str(u) for u in r["recipient_user_ids"] or []],
        recipient_channel_ids=[str(c) for c in r["recipient_channel_ids"] or []], enabled=r["enabled"],
        last_run_at=r["last_run_at"], last_status=r["last_status"], next_run_at=r["next_run_at"],
        created_by=str(r["created_by"]) if r["created_by"] else None, created_at=r["created_at"],
        summary=rh.describe_cadence(r["cadence"], r["time_of_day"], r["timezone"], r["weekday"], r["day_of_month"]),
        can_edit=can_edit,
    )


async def _validated(body: ScheduleIn, db: AsyncSession, tid: str) -> dict:
    """The row values for a schedule, or 422 with the reason."""
    t = rh.REPORT_TYPES.get(body.kind)
    if t is None or not t.schedulable:
        raise HTTPException(status_code=422, detail=f"This report cannot be scheduled: {body.kind}")
    export = body.kind.startswith("export_")
    if body.format and body.format != t.format and not export:
        raise HTTPException(status_code=422, detail=f"{t.name} is produced as {t.format.upper()} only.")
    module = body.params.module or None
    if t.needs_module and not module:
        raise HTTPException(status_code=422, detail="Choose an object: this report needs one.")
    if module:
        from api.services.pdf_reports import _modules

        if module not in _modules():
            raise HTTPException(status_code=422, detail=f"Unknown module: {module}")
    scope = body.params.scope or "latest"
    if scope not in ("latest", "upload"):
        try:
            sid = str(uuid.UUID(scope))
        except ValueError:
            raise HTTPException(status_code=422, detail="Scope is 'latest', 'upload' or a system id.")
        if not (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = CAST(:s AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                                 {"s": sid, "t": tid})).scalar():
            raise HTTPException(status_code=422, detail="System not found.")
        scope = sid
    users = sorted({str(u) for u in body.recipient_user_ids})
    channels = sorted({str(c) for c in body.recipient_channel_ids})
    if users:
        n = (await db.execute(text("SELECT count(*) FROM users WHERE tenant_id = CAST(:t AS uuid) AND is_active "
                                   "AND id = ANY(CAST(:ids AS uuid[]))"), {"t": tid, "ids": users})).scalar()
        if n != len(users):
            raise HTTPException(status_code=422, detail="One or more recipients are not active users.")
        # A report goes only to people allowed to download it (the worker checks again at send time).
        allowed = await db.run_sync(lambda s: rbac.active_users_holding_sync(s, tid, users, "export"))
        if len(allowed) != len(users):
            raise HTTPException(status_code=422, detail="One or more recipients do not have the export permission.")
    if channels:
        n = (await db.execute(text("SELECT count(*) FROM alert_channels WHERE tenant_id = CAST(:t AS uuid) "
                                   "AND id = ANY(CAST(:ids AS uuid[]))"), {"t": tid, "ids": channels})).scalar()
        if n != len(channels):
            raise HTTPException(status_code=422, detail="One or more alert channels were not found.")
    tz = body.timezone
    if not tz:
        tz = (await db.execute(text("SELECT timezone FROM triage_settings WHERE tenant_id = CAST(:t AS uuid)"),
                               {"t": tid})).scalar() or "UTC"
    weekday = (body.weekday if body.weekday is not None else 0) if body.cadence == "weekly" else None
    dom = (body.day_of_month or 1) if body.cadence == "monthly" else None
    params: dict[str, Any] = {"scope": scope}
    if module:
        params["module"] = module
    fmt = t.format
    if export:
        from api.services import export_centre

        raw = {**body.params.model_dump(), "format": body.format or "xlsx",
               "system": scope if scope != "latest" else None, "module": module}
        try:
            params = {**export_centre.clean_params(body.kind[len("export_"):], raw), "scope": scope}
        except export_centre.ExportError as e:
            raise HTTPException(status_code=422, detail=str(e))
        if body.params.folder:
            params["folder"] = True
        fmt = params["format"]
    nxt = rh.next_run_at(body.cadence, body.time_of_day, tz, rh.utcnow(), weekday=weekday, day_of_month=dom)
    return {"name": body.name.strip(), "kind": body.kind, "format": fmt, "params": params,
            "cadence": body.cadence, "time_of_day": body.time_of_day, "weekday": weekday, "day_of_month": dom,
            "timezone": tz, "users": users, "channels": channels, "enabled": body.enabled, "next": nxt}


async def _load(db: AsyncSession, tid: str, sid: str) -> Any:
    row = (await db.execute(text(f"SELECT {_SCHED_COLS} FROM report_schedules "
                                 "WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                            {"id": sid, "t": tid})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Schedule not found.")
    return row


@router.get("/schedules", response_model=list[ScheduleOut])
async def list_schedules(request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> list[ScheduleOut]:
    tid = await _rls(db, tenant)
    rows = (await db.execute(text(f"SELECT {_SCHED_COLS} FROM report_schedules WHERE tenant_id = CAST(:t AS uuid) "
                                  "ORDER BY created_at"), {"t": tid})).mappings().all()
    admin = await _is_reports_admin(request, tenant, db) if rows else False
    uid = _uid(request)
    return [_sched_out(r, admin or (uid is not None and r["created_by"] is not None and str(r["created_by"]) == uid))
            for r in rows]


class TypeOption(BaseModel):
    id: str
    name: str
    format: str
    needs_run: bool
    needs_module: bool


class Recipient(BaseModel):
    id: str
    label: str
    detail: Optional[str] = None


class ScheduleOptions(BaseModel):
    timezone: str
    types: list[TypeOption]
    users: list[Recipient]
    channels: list[Recipient]
    systems: list[Recipient]
    modules: list[str]


@router.get("/schedules/options", response_model=ScheduleOptions)
async def schedule_options(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> ScheduleOptions:
    """What a schedule can be: report types, active users and alert channels to send to, systems
    to scope to, objects, and the tenant's time zone (the default for a new schedule)."""
    from api.services.pdf_reports import _modules

    tid = await _rls(db, tenant)
    p = {"t": tid}
    tz = (await db.execute(text("SELECT timezone FROM triage_settings WHERE tenant_id = CAST(:t AS uuid)"), p)).scalar()
    users = (await db.execute(text("SELECT id, name, email FROM users WHERE tenant_id = CAST(:t AS uuid) AND is_active "
                                   "ORDER BY lower(name)"), p)).fetchall()
    channels = (await db.execute(text("SELECT id, kind, target FROM alert_channels WHERE tenant_id = CAST(:t AS uuid) "
                                      "AND enabled ORDER BY created_at"), p)).fetchall()
    systems = (await db.execute(text("SELECT id, name FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
                                     "ORDER BY lower(name)"), p)).fetchall()
    return ScheduleOptions(
        timezone=tz or "UTC",
        types=[TypeOption(id=k, name=v.name, format=v.format, needs_run=v.needs_run, needs_module=v.needs_module)
               for k, v in rh.REPORT_TYPES.items() if v.schedulable],
        users=[Recipient(id=str(u.id), label=u.name, detail=u.email) for u in users],
        channels=[Recipient(id=str(c.id), label=rh.channel_label(c.kind, c.target), detail=c.kind) for c in channels],
        systems=[Recipient(id=str(s.id), label=s.name) for s in systems],
        modules=sorted(_modules()),
    )


@router.post("/schedules", response_model=ScheduleOut, status_code=201)
async def create_schedule(body: ScheduleIn, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> ScheduleOut:
    tid = await _rls(db, tenant)
    v = await _validated(body, db, tid)
    actor = await _actor(request, db, tid)
    import json

    row = (await db.execute(text(f"""
        INSERT INTO report_schedules (tenant_id, name, kind, format, params, cadence, time_of_day, weekday,
                                      day_of_month, timezone, recipient_user_ids, recipient_channel_ids, enabled,
                                      next_run_at, created_by)
        VALUES (CAST(:t AS uuid), :name, :kind, :format, CAST(:params AS jsonb), :cadence, :tod, :weekday, :dom, :tz,
                CAST(:users AS uuid[]), CAST(:channels AS uuid[]), :enabled, :next, CAST(:by AS uuid))
        RETURNING {_SCHED_COLS}
    """), {"t": tid, "name": v["name"], "kind": v["kind"], "format": v["format"], "params": json.dumps(v["params"]),
           "cadence": v["cadence"], "tod": v["time_of_day"], "weekday": v["weekday"], "dom": v["day_of_month"],
           "tz": v["timezone"], "users": v["users"], "channels": v["channels"], "enabled": v["enabled"],
           "next": v["next"], "by": actor})).mappings().first()
    await db.commit()
    return _sched_out(row, True)


@router.put("/schedules/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(schedule_id: str, body: ScheduleIn, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> ScheduleOut:
    import json

    tid = await _rls(db, tenant)
    sid = _parse_id(schedule_id, "Schedule")
    cur = await _load(db, tid, sid)
    if not await _may_change(request, tenant, db, cur["created_by"]):
        raise HTTPException(status_code=403, detail="Only the person who made this schedule or a reports admin can change it.")
    await _rls(db, tenant)
    v = await _validated(body, db, tid)
    row = (await db.execute(text(f"""
        UPDATE report_schedules SET name = :name, kind = :kind, format = :format, params = CAST(:params AS jsonb),
               cadence = :cadence, time_of_day = :tod, weekday = :weekday, day_of_month = :dom, timezone = :tz,
               recipient_user_ids = CAST(:users AS uuid[]), recipient_channel_ids = CAST(:channels AS uuid[]),
               enabled = :enabled, next_run_at = :next, updated_at = now()
         WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)
        RETURNING {_SCHED_COLS}
    """), {"id": sid, "t": tid, "name": v["name"], "kind": v["kind"], "format": v["format"],
           "params": json.dumps(v["params"]), "cadence": v["cadence"], "tod": v["time_of_day"],
           "weekday": v["weekday"], "dom": v["day_of_month"], "tz": v["timezone"], "users": v["users"],
           "channels": v["channels"], "enabled": v["enabled"], "next": v["next"]})).mappings().first()
    await db.commit()
    return _sched_out(row, True)


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(schedule_id: str, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> Response:
    tid = await _rls(db, tenant)
    sid = _parse_id(schedule_id, "Schedule")
    cur = await _load(db, tid, sid)
    if not await _may_change(request, tenant, db, cur["created_by"]):
        raise HTTPException(status_code=403, detail="Only the person who made this schedule or a reports admin can delete it.")
    await _rls(db, tenant)
    await db.execute(text("DELETE FROM report_schedules WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                     {"id": sid, "t": tid})
    await db.commit()
    return Response(status_code=204)


def _enqueue_run(tenant_id: str, schedule_id: str, due_at: datetime) -> None:
    from workers.tasks.report_schedules import run_report_schedule

    run_report_schedule.delay(tenant_id, schedule_id, due_at.isoformat())


class RunQueued(BaseModel):
    queued: bool
    due_at: datetime


@router.post("/schedules/{schedule_id}/run", response_model=RunQueued, status_code=202)
async def run_schedule_now(schedule_id: str, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> RunQueued:
    """Generate and deliver the schedule's report now, on the worker. The run keeps its own slot
    (this request's time), so it never takes the place of the next scheduled run."""
    tid = await _rls(db, tenant)
    sid = _parse_id(schedule_id, "Schedule")
    cur = await _load(db, tid, sid)
    if not await _may_change(request, tenant, db, cur["created_by"]):
        raise HTTPException(status_code=403, detail="Only the person who made this schedule or a reports admin can run it.")
    due = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        _enqueue_run(tid, sid, due)
    except Exception as e:
        logger.error("run now not queued (%s)", type(e).__name__)
        raise HTTPException(status_code=503, detail="The report worker is not reachable. Try again shortly.")
    return RunQueued(queued=True, due_at=due)


# ── export centre ────────────────────────────────────────────────────────────

class ExportIn(BaseModel):
    dataset: str = Field(..., max_length=40)
    format: Literal["xlsx", "csv", "json", "pdf"] = "xlsx"
    columns: list[str] = Field(default_factory=list, max_length=80)
    system: Optional[str] = Field(None, max_length=64, description="A system id or 'upload'")
    module: Optional[str] = Field(None, max_length=64)
    run: str = Field("latest", max_length=64, description="'latest', 'all' or a run id")
    severity: list[Literal["critical", "high", "medium", "low"]] = Field(default_factory=list, max_length=4)
    split: Literal["none", "module", "severity", "run"] = "none"


class ExportQueued(BaseModel):
    job_id: str


@router.get("/exports/options")
async def export_options() -> dict:
    """The datasets the export centre can write, with their columns and which filters apply."""
    from api.services import export_centre

    return {"datasets": export_centre.options(), "formats": list(export_centre.FORMATS),
            "splits": list(export_centre.SPLITS), "severities": list(export_centre.SEVERITIES)}


def _enqueue_export(tid: str, job_id: str, dataset: str, params: dict, uid: Optional[str],
                    email: Optional[str]) -> None:
    from workers.tasks.export_centre import run_export

    run_export.delay(tid, job_id, dataset, params, uid, email)


@router.post("/exports", response_model=ExportQueued, status_code=202)
async def start_export(body: ExportIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)) -> ExportQueued:
    """Queue one export on the worker. Progress arrives on the jobs stream (kind ``export``); the
    finished file lands in the report history, where it can be downloaded again."""
    from api.routes.reports import _audit_export
    from api.services import export_centre
    from api.services.jobs import start_job

    tid = await _rls(db, tenant)
    if body.run not in ("latest", "all"):
        body.run = _parse_id(body.run, "Run")
    if body.system and body.system != "upload":
        body.system = _parse_id(body.system, "System")
    try:
        params = export_centre.clean_params(body.dataset, body.model_dump(exclude={"dataset"}))
    except export_centre.ExportError as e:
        raise HTTPException(status_code=422, detail=str(e))
    job_id = str(uuid.uuid4())
    name = export_centre.DATASETS[body.dataset].name
    await asyncio.to_thread(start_job, tid, job_id, "export", f"{name} export", status="queued", dataset=body.dataset)
    try:
        _enqueue_export(tid, job_id, body.dataset, params, await _actor(request, db, tid),
                        getattr(request.state, "local_user_email", None))
    except Exception as e:
        logger.error("export not queued (%s)", type(e).__name__)
        raise HTTPException(status_code=503, detail="The report worker is not reachable. Try again shortly.")
    await _audit_export(request, tenant, f"export_{body.dataset}", None, body.module)
    return ExportQueued(job_id=job_id)
