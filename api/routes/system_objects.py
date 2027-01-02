"""Business objects of a connected system → downloads as versions → trends per object.

  GET  /systems/{id}/objects     what can be downloaded, its tables and scope filters
  POST /systems/{id}/downloads   download chosen objects into a NEW version
                                 (analysed now, or later via POST /versions/{id}/analyse)
  GET  /systems/{id}/versions    this system's versions: objects, scope, records, status
  GET  /systems/{id}/trends      per object across versions: DQS, failing records,
                                 issues opened/resolved — with comparability flags
"""

import json
import uuid
from functools import lru_cache
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.services import jobs
from api.services.rbac import current_user_id, require_permission, write_audit

router = APIRouter(prefix="/api/v1/systems", tags=["system-objects"])

# statuses that carry a finished analysis
_ANALYSED = ("complete", "agents_enqueued", "agents_running", "agents_complete", "agents_failed",
             "ai_enriching", "ai_enriched")
VOLUME_SHIFT = 0.2  # >20 % change in an object's record count flags the trend point


class DownloadBody(BaseModel):
    objects: list[str] = Field(min_length=1)
    scope: dict = {}
    label: Optional[str] = Field(default=None, max_length=120)
    analyse: bool = False
    # Read nothing: answer the tables, their last known row counts and a duration estimate (role capability audit).
    dry_run: bool = False
    # Re-read only what SAP's change documents say changed since the last download of the same objects and scope.
    delta: bool = False
    # Optional target: a target system and/or a target template per module (module -> template id). Omitted system
    # defaults to the source's paired target; an omitted template to the module's newest one, if any.
    target_system_id: Optional[str] = None
    target_template_ids: Optional[dict[str, str]] = None


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


async def _system_type(db: AsyncSession, system_id: uuid.UUID) -> str:
    st = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"), {"s": system_id})).scalar()
    if st is None:
        raise HTTPException(status_code=404, detail="System not found")
    return st


def _catalogue(system_id: str, system_type: str, tenant_id: str) -> list[dict]:
    from sqlalchemy.orm import Session

    from api.services.source_design import latest_snapshot_id
    from workers.db import get_sync_engine

    with Session(get_sync_engine()) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tenant_id})
        snap = latest_snapshot_id(s, system_id)
    return [dict(o) for o in _catalogue_for(system_id, system_type, tenant_id, str(snap) if snap else None)]


_CATALOGUE_KEY = "object_catalogue"
_REBUILD_LOCK = __import__("threading").Lock()
_REBUILDING: set = set()


def get_sync_engine_for_background():
    """The sync engine, imported here so this module does not need workers at import time."""
    from workers.db import get_sync_engine

    return get_sync_engine()


@lru_cache(maxsize=1)
def _catalogue_fingerprint() -> str:
    """What the catalogue depends on besides the snapshot: the app version, the rule pack and
    dictionaries (YAML under checks/ and sap/dictionaries/) and the planning code. A stored
    catalogue built with other inputs (an update shipped new rules or tables) is rebuilt.
    """
    import hashlib
    from pathlib import Path

    import checks.frames
    import checks.runner
    import sap.extraction_plan
    from api.services.version import APP_VERSION

    root = Path(__file__).resolve().parents[2]
    h = hashlib.sha256(APP_VERSION.encode())
    files = sorted({*(root / "checks").rglob("*.yaml"), *(root / "sap" / "dictionaries").rglob("*.yaml"),
                    *(Path(m.__file__) for m in (sap.extraction_plan, checks.runner, checks.frames))})
    for f in files:
        try:
            h.update(str(f.relative_to(root)).encode() + b"\0" + f.read_bytes())
        except (OSError, ValueError):
            continue
    return h.hexdigest()[:16]


def _stored_catalogue(session, tenant_id: str, snapshot: Optional[str],
                      *, allow_stale: bool = False) -> Optional[tuple]:
    """The catalogue saved against this discovery snapshot, if built from the current inputs.

    ``allow_stale`` returns the last catalogue even when the inputs changed. The fingerprint covers
    APP_VERSION, so every update invalidates it - and rebuilding takes minutes, which meant the
    Objects screen timed out after each deploy until somebody warmed it. Serving the previous
    catalogue while the new one is built in the background keeps the screen usable; only the very
    first request on a fresh snapshot has nothing to serve.
    """
    if not snapshot:
        return None
    row = session.execute(text(
        "SELECT system_info -> :k FROM ddic_snapshots WHERE id = CAST(:s AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"k": _CATALOGUE_KEY, "s": snapshot, "t": tenant_id}).scalar()
    if not isinstance(row, dict):
        return None  # a bare list is the pre-fingerprint format: not usable
    objects = tuple(row.get("objects") or ())
    if row.get("fingerprint") != _catalogue_fingerprint():
        return objects if (allow_stale and objects) else None
    return objects or None


def _store_catalogue(session, tenant_id: str, snapshot: Optional[str], payload: tuple) -> None:
    if not snapshot:
        return
    session.execute(text(
        "UPDATE ddic_snapshots SET system_info = COALESCE(system_info, '{}'::jsonb) "
        "|| jsonb_build_object(:k, CAST(:p AS jsonb)) WHERE id = CAST(:s AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"k": _CATALOGUE_KEY, "s": snapshot, "t": tenant_id,
         "p": json.dumps({"fingerprint": _catalogue_fingerprint(), "objects": list(payload)})})
    session.commit()


def _rebuild_in_background(system_id: str, system_type: str, tenant_id: str,
                           snapshot: Optional[str]) -> None:
    """Rebuild the catalogue without blocking the caller (one at a time per process)."""
    import threading

    with _REBUILD_LOCK:
        if _REBUILDING:
            return
        _REBUILDING.add(snapshot)

    def work() -> None:
        from sqlalchemy.orm import Session

        try:
            _catalogue_for.cache_clear()
            with Session(get_sync_engine_for_background()) as s:
                s.execute(text("SET app.tenant_id = :t"), {"t": tenant_id})
                from api.services.source_design import dictionary_for
                from sap.extraction_plan import MODULES_BY_SYSTEM, SCOPE_FIELDS, _windows, plan_modules

                dictionary = dictionary_for(s, system_id, system_type)
                windows = _windows()
                out = []
                for m in MODULES_BY_SYSTEM.get(system_type, []):
                    plans = plan_modules([m], dictionary)
                    data = sorted(t for t, p in plans.items() if p.purpose == "data")
                    out.append({
                        "object": m,
                        "tables": data,
                        "config_tables": sorted(t for t, p in plans.items() if p.purpose == "config"),
                        "scope_filters": [k for k, f in SCOPE_FIELDS.items()
                                          if any(dictionary.field(t, f) is not None for t in data)],
                        "date_window": sorted(t for t in data if (windows.get(t) or {}).get("where")),
                    })
                _store_catalogue(s, tenant_id, snapshot, tuple(out))
        except Exception:  # never let the warm-up break a request
            import logging
            logging.getLogger("meridian.system_objects").exception(
                "catalogue rebuild failed for %s", system_id)
        finally:
            with _REBUILD_LOCK:
                _REBUILDING.discard(snapshot)

    threading.Thread(target=work, name=f"catalogue-{system_id[:8]}", daemon=True).start()


@lru_cache(maxsize=64)
def _catalogue_for(system_id: str, system_type: str, tenant_id: str, snapshot: Optional[str]) -> tuple:
    """Every object with the tables it reads.

    Planning all 29 modules is minutes - material_master alone is ~17 s here, and the endpoint used
    to exceed any client timeout, so the screen rendered empty and objects looked like they had no
    tables. The result depends only on the system's discovery snapshot, so it is built once and
    stored against that snapshot in ddic_snapshots.system_info; later requests read it back.
    """
    from sqlalchemy.orm import Session

    from api.services.source_design import dictionary_for
    from sap.extraction_plan import MODULES_BY_SYSTEM, SCOPE_FIELDS, _windows, plan_modules
    from workers.db import get_sync_engine

    with Session(get_sync_engine()) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tenant_id})
        cached = _stored_catalogue(s, tenant_id, snapshot)
        if cached:
            return cached
        # Stale but usable: answer now and rebuild off the request path.
        stale = _stored_catalogue(s, tenant_id, snapshot, allow_stale=True)
        dictionary = dictionary_for(s, system_id, system_type)
    if stale:
        _rebuild_in_background(system_id, system_type, tenant_id, snapshot)
        return stale
    windows = _windows()
    out = []
    for m in MODULES_BY_SYSTEM.get(system_type, []):
        plans = plan_modules([m], dictionary)
        data = sorted(t for t, p in plans.items() if p.purpose == "data")
        out.append({
            "object": m,
            "tables": data,
            "config_tables": sorted(t for t, p in plans.items() if p.purpose == "config"),
            "scope_filters": [k for k, f in SCOPE_FIELDS.items()
                              if any(dictionary.field(t, f) is not None for t in data)],
            "date_window": sorted(t for t in data if (windows.get(t) or {}).get("where")),
        })
    built = tuple(out)
    with Session(get_sync_engine()) as s:
        s.execute(text("SET app.tenant_id = :t"), {"t": tenant_id})
        _store_catalogue(s, tenant_id, snapshot, built)
    return built


class ObjectsOut(BaseModel):
    system_type: str
    objects: list[dict[str, Any]]


class VersionCoverage(BaseModel):
    read: int
    issues: list[dict[str, Any]]


class SystemVersion(BaseModel):
    id: str
    run_at: str
    label: Optional[str] = None
    status: Optional[str] = None
    objects: Any = None
    scope: Any = None
    records: Any = None
    analysed_at: Any = None
    rule_set: Any = None
    baseline: bool
    extraction_complete: Any = None
    coverage: VersionCoverage
    outliers: dict[str, dict[str, Any]]
    analysable: bool
    dqs: dict[str, Any]
    field_status: list[dict[str, Any]]


class SystemVersionsOut(BaseModel):
    versions: list[SystemVersion]
    download: Optional[dict[str, Any]] = None


class TrendPoint(BaseModel):
    version_id: str
    run_at: str
    label: Optional[str] = None
    baseline: bool
    dqs: Optional[float] = None
    dimensions: dict[str, Any]
    records: Any = None
    failing_records: int
    failing_checks: int
    issues_opened: int
    issues_resolved: int
    scope: Any = None
    rule_set: Any = None
    incomplete: bool
    dqs_delta: Optional[float] = None
    failing_records_delta: Optional[int] = None
    comparable: bool
    flags: list[str]


class TrendBaseline(BaseModel):
    version_id: str
    pinned: bool
    dqs_delta: float
    failing_records_delta: int


class TrendSummary(BaseModel):
    object: str
    points: int
    dqs: Optional[float] = None
    dqs_delta: Optional[float] = None
    failing_records: int
    failing_records_delta: Optional[int] = None
    comparable: bool
    flags: list[str]
    vs_baseline: Optional[TrendBaseline] = None


class TrendsOut(BaseModel):
    summary: list[TrendSummary]
    series: dict[str, list[TrendPoint]]


class ReferenceDeleteOut(BaseModel):
    kind: str
    system_id: str
    status: str
    records: int


@router.get("/{system_id}/objects", response_model=ObjectsOut, dependencies=[Depends(require_permission("view"))])
async def list_objects(system_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    st = await _system_type(db, system_id)
    objects = await run_in_threadpool(_catalogue, str(system_id), st, str(tenant.id))
    last = {r.module: r for r in (await db.execute(text("""
        SELECT DISTINCT ON (m.module) m.module, v.id, v.run_at, v.status,
               (v.metadata->'object_rows'->>m.module)::int AS records
          FROM analysis_versions v, jsonb_array_elements_text(v.metadata->'modules') AS m(module)
         WHERE v.metadata->>'system_id' = :sid
         ORDER BY m.module, v.run_at DESC
    """), {"sid": str(system_id)})).fetchall()}
    from sap.extraction_registry import preview_sources
    preview: dict[str, list[dict]] = {}
    for p in preview_sources(st):
        preview.setdefault(p["module"], []).append({"source": p["source"], "reason": p["reason"]})
    # same entitlement test as enforce_licensed_modules: None (no licence state) or "*" entitles all
    lic = getattr(request.state, "licensed_modules", None)
    for o in objects:
        o["licensed"] = lic is None or "*" in lic or o["object"] in lic
        # registry sources whose names are not yet verified against SAP (Preview badge)
        o["preview_sources"] = preview.get(o["object"], [])
        r = last.get(o["object"])
        o["last_download"] = None if not r else {"version_id": str(r.id), "at": r.run_at.isoformat(),
                                                 "status": r.status, "records": r.records}
    return {"system_type": st, "objects": objects}


@router.post("/{system_id}/downloads", status_code=202, dependencies=[Depends(require_permission("trigger_sync"))])
async def start_download(system_id: uuid.UUID, body: DownloadBody, request: Request,
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Download the chosen objects into a new version. Every download is a new version."""
    from api.middleware.licence import enforce_licensed_modules
    from sap.extraction_plan import MODULES_BY_SYSTEM, normalise_scope
    from workers.tasks.run_extraction import run_extraction

    await _rls(db, tenant)
    st = await _system_type(db, system_id)
    unknown = sorted(set(body.objects) - set(MODULES_BY_SYSTEM.get(st, [])))
    if unknown:
        raise HTTPException(status_code=400, detail=f"Not available for a {st} system: {', '.join(unknown)}")
    try:
        scope = normalise_scope(body.scope)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    enforce_licensed_modules(request, body.objects)
    if body.dry_run:
        return await _dry_run(db, tenant, system_id, st, body.objects, scope)
    jobs.ensure_no_extraction(str(tenant.id), str(system_id))
    from api.services.extract_target import resolve_target

    target = await resolve_target(db, str(tenant.id), str(system_id), body.objects, body.target_system_id,
                                  body.target_template_ids)
    version_id = str(uuid.uuid4())
    jobs.start_job(str(tenant.id), f"dl-{version_id}", "extraction", body.label or ", ".join(body.objects),
                   status="queued", system_id=str(system_id), modules=body.objects, version_id=version_id,
                   extract_target=target, retry={"via": "downloads", "body": body.model_dump(mode="json")},
                   started_by=current_user_id(request))
    task = run_extraction.delay(str(tenant.id), str(system_id), body.objects, True, "both",
                                scope, body.analyse, body.label, version_id, **({"delta": True} if body.delta else {}),
                                **({"extract_target": target} if target else {}))
    jobs.set_task_ids(str(tenant.id), f"dl-{version_id}", [getattr(task, "id", None)])
    return {"job_id": f"dl-{version_id}", "version_id": version_id, "status": "queued", "objects": body.objects,
            "scope": scope, "analyse": body.analyse, "delta": body.delta, "extract_target": target}


class SplitScopeBody(BaseModel):
    # False answers the smaller scopes only; True also starts one analysed download per scope.
    start: bool = False


class SplitScopeOut(BaseModel):
    split_by: str
    scopes: list[dict[str, Any]]
    tables: list[str]
    downloads: Optional[list[dict[str, Any]]] = None


@router.post("/{system_id}/versions/{version_id}/split-scope", response_model=SplitScopeOut,
             response_model_exclude_none=True, dependencies=[Depends(require_permission("trigger_sync"))])
async def split_capped_scope(system_id: uuid.UUID, version_id: uuid.UUID, body: SplitScopeBody, request: Request,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """A run whose read hit the row cap scored only part of its tables. Split its scope into smaller scopes,
    one download each, so every capped table can be read under the cap."""
    from sap.ddic import dictionary_for_system
    from sap.extraction_plan import split_scope
    from workers.tasks.run_extraction import truncated_tables

    await _rls(db, tenant)
    st = await _system_type(db, system_id)
    row = (await db.execute(text("SELECT label, metadata FROM analysis_versions "
                                 "WHERE id = :v AND metadata->>'system_id' = :s"),
                            {"v": version_id, "s": str(system_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found")
    meta = row.metadata or {}
    coverage = meta.get("coverage") or []
    capped_names = set(truncated_tables(coverage))
    capped = [c for c in coverage if c.get("table") in capped_names]
    try:
        key, scopes = split_scope(meta.get("scope") or {}, capped, dictionary_for_system(st))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    out: dict[str, Any] = {"split_by": key, "scopes": scopes, "tables": [c.get("table") for c in capped]}
    if body.start:
        objects, label = meta.get("modules") or [], row.label or "Split scope"
        out["downloads"] = [await start_download(system_id, DownloadBody(
            objects=objects, scope=s, analyse=True, label=f"{label} ({i + 1} of {len(scopes)})"[:120]),
            request, db, tenant) for i, s in enumerate(scopes)]
    return out


async def _delta_state(db: AsyncSession, tenant: Tenant, system_id: uuid.UUID, objects: list[str],
                       scope: dict) -> dict:
    """Whether a delta download is possible now, and why not when it is not."""
    from datetime import datetime, timezone

    from workers.tasks.run_extraction import DELTA_FULL_DAYS, delta_baseline, delta_plan

    base = await db.run_sync(lambda s: delta_baseline(s, str(tenant.id), str(system_id), objects, scope))
    if not base:
        return {"available": False, "reason": "No earlier download of these objects with this scope to build on."}
    plan = delta_plan(base, datetime.now(timezone.utc), DELTA_FULL_DAYS)
    if plan is None:
        return {"available": False,
                "reason": f"The last full read is older than {DELTA_FULL_DAYS} days, so the next download reads in full."}
    # since: when the baseline download started (changes from then on are read); full_at: its last full read
    return {"available": True, "reason": "Only records that SAP's change documents name since the last download are "
                                         "read; tables without change documents are read in full.",
            "since": base.get("started_at"), "full_at": plan[1], "baseline_version_id": base.get("id")}


async def _dry_run(db: AsyncSession, tenant: Tenant, system_id: uuid.UUID, st: str, objects: list[str],
                   scope: dict) -> dict:
    """What a download of ``objects`` would read: tables, last known row counts, an estimate. Nothing is queued."""
    from api.services import extraction_dry_run as dr

    catalogue = await run_in_threadpool(_catalogue, str(system_id), st, str(tenant.id))
    counts = {r[0]: int(r[1]) for r in (await db.execute(text("""
        SELECT DISTINCT ON (table_name) table_name, row_count FROM table_profiles
         WHERE tenant_id = :t AND system_id = :s ORDER BY table_name, created_at DESC"""),
        {"t": str(tenant.id), "s": str(system_id)})).fetchall()}
    rate = dr.throughput(jobs.list_jobs(str(tenant.id), limit=50), str(system_id))
    return {"dry_run": True, "objects": objects, "scope": scope, **dr.plan(catalogue, objects, counts, rate),
            "delta": await _delta_state(db, tenant, system_id, objects, scope)}


@router.get("/{system_id}/versions", response_model=SystemVersionsOut, dependencies=[Depends(require_permission("view"))])
async def system_versions(system_id: uuid.UUID, limit: int = Query(50, le=200),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    rows = (await db.execute(text("""
        SELECT id, run_at, label, status, metadata, dqs_summary FROM analysis_versions
         WHERE metadata->>'system_id' = :sid AND COALESCE(metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
         ORDER BY run_at DESC LIMIT :limit
    """), {"sid": str(system_id), "limit": limit})).fetchall()
    out = []
    for r in rows:
        meta, dqs = r.metadata or {}, r.dqs_summary or {}
        out.append({
            "id": str(r.id), "run_at": r.run_at.isoformat(), "label": r.label, "status": r.status,
            "objects": meta.get("modules", []), "scope": meta.get("scope", {}),
            "records": meta.get("object_rows") or meta.get("module_rows") or {},
            "analysed_at": meta.get("analysed_at"), "rule_set": meta.get("rule_set"),
            "baseline": meta.get("baseline") is True,
            "extraction_complete": meta.get("extraction_complete"),
            # per-table read status; anything not read completely is listed with its reason
            "coverage": {"read": sum(1 for c in meta.get("coverage") or [] if c.get("status") == "live"),
                         "issues": [{"table": c.get("table"), "status": c.get("status"), "rows": c.get("rows"),
                                     "source_rows": c.get("source_rows"), "detail": c.get("detail"),
                                     "truncated": bool(c.get("truncated") or c.get("truncated_slices"))}
                                    for c in meta.get("coverage") or []
                                    if c.get("status") != "live" or c.get("complete") is False]},
            "outliers": {k: {"label": v.get("label"), "outliers": v.get("outliers", 0), "checked": v.get("checked", 0)}
                         for k, v in (meta.get("outliers") or {}).items()},
            "analysable": bool(meta.get("dataset_path")) and r.status not in ("pending", "running"),
            "dqs": {m: (d or {}).get("composite_score") for m, d in dqs.items()},
            # rules generated from the system's field-status customizing, per segment
            "field_status": [{"segment": f.get("segment"), "definition": f.get("definition"),
                              "reason": f.get("reason"), "rules": f.get("rules", 0)}
                             for f in meta.get("field_status") or [] if isinstance(f, dict)],
        })
    from api.services.task_progress import get_task_progress
    from workers.tasks.run_extraction import progress_key
    # the download in flight (or just finished/failed) — drives the progress bar
    return {"versions": out, "download": get_task_progress(progress_key(system_id))}


@router.get("/{system_id}/trends", response_model=TrendsOut, response_model_exclude_unset=True, dependencies=[Depends(require_permission("view"))])
async def trends(system_id: uuid.UUID, object: Optional[str] = None, all_series: bool = False,
                 db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Each analysed version is a point. A point is `comparable` with the one
    before it only when scope, rule set and (±20 %) record volume are unchanged.
    ``all_series`` returns every object's points (the object × version heatmap)."""
    await _rls(db, tenant)
    versions = (await db.execute(text(f"""
        SELECT id, run_at, label, metadata, dqs_summary FROM analysis_versions
         WHERE metadata->>'system_id' = :sid AND status IN {_ANALYSED} AND dqs_summary IS NOT NULL
           AND COALESCE(metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
         ORDER BY run_at
    """), {"sid": str(system_id)})).fetchall()
    ids = [v.id for v in versions]
    stats: dict[tuple[str, str], dict] = {}
    if ids:
        for q, key in (
            ("SELECT version_id, module, COUNT(DISTINCT record_key) FROM finding_records "
             "WHERE version_id = ANY(:ids) GROUP BY 1, 2", "failing_records"),
            ("SELECT version_id, module, COUNT(*) FILTER (WHERE affected_count > 0) FROM findings "
             "WHERE version_id = ANY(:ids) GROUP BY 1, 2", "failing_checks"),
            ("SELECT first_seen_version, module, COUNT(*) FROM record_issues "
             "WHERE first_seen_version = ANY(:ids) GROUP BY 1, 2", "issues_opened"),
            ("SELECT resolved_version, module, COUNT(*) FROM record_issues "
             "WHERE resolved_version = ANY(:ids) AND resolution = 'verified_fixed' GROUP BY 1, 2", "issues_resolved"),
        ):
            for vid, mod, n in (await db.execute(text(q), {"ids": ids})).fetchall():
                stats.setdefault((str(vid), mod), {})[key] = n

    series: dict[str, list[dict]] = {}
    for v in versions:
        meta, dqs = v.metadata or {}, v.dqs_summary or {}
        rows = meta.get("object_rows") or meta.get("module_rows") or {}
        for m, d in dqs.items():
            if object and m != object:
                continue
            s = stats.get((str(v.id), m), {})
            pts = series.setdefault(m, [])
            point = {
                "version_id": str(v.id), "run_at": v.run_at.isoformat(), "label": v.label,
                "baseline": meta.get("baseline") is True,
                "dqs": (d or {}).get("composite_score"), "dimensions": (d or {}).get("dimension_scores") or {},
                "records": rows.get(m), "failing_records": s.get("failing_records", 0),
                "failing_checks": s.get("failing_checks", 0), "issues_opened": s.get("issues_opened", 0),
                "issues_resolved": s.get("issues_resolved", 0),
                "scope": meta.get("scope", {}), "rule_set": meta.get("rule_set"),
            }
            flags = []
            point["incomplete"] = meta.get("extraction_complete") is False
            if point["incomplete"] or (pts and pts[-1].get("incomplete")):
                flags.append("incomplete_extract")
            if pts:
                prev = pts[-1]
                if prev["scope"] != point["scope"]:
                    flags.append("scope_changed")
                if prev["rule_set"] and point["rule_set"] and prev["rule_set"] != point["rule_set"]:
                    flags.append("rules_changed")
                if prev["records"] and point["records"] is not None and \
                        abs(point["records"] - prev["records"]) / prev["records"] > VOLUME_SHIFT:
                    flags.append("volume_shift")
                if prev["dqs"] is not None and point["dqs"] is not None:
                    point["dqs_delta"] = round(point["dqs"] - prev["dqs"], 2)
                point["failing_records_delta"] = point["failing_records"] - prev["failing_records"]
            point["comparable"] = not flags
            point["flags"] = flags
            pts.append(point)

    summary = []
    for m, pts in sorted(series.items()):
        last, base = pts[-1], next((p for p in reversed(pts[:-1]) if p["baseline"]), pts[0] if len(pts) > 1 else None)
        summary.append({
            "object": m, "points": len(pts), "dqs": last["dqs"], "dqs_delta": last.get("dqs_delta"),
            "failing_records": last["failing_records"], "failing_records_delta": last.get("failing_records_delta"),
            "comparable": last["comparable"], "flags": last["flags"],
            "vs_baseline": None if not base or base["dqs"] is None or last["dqs"] is None else {
                "version_id": base["version_id"], "pinned": base["baseline"],
                "dqs_delta": round(last["dqs"] - base["dqs"], 2),
                "failing_records_delta": last["failing_records"] - base["failing_records"]},
        })
    return {"summary": summary, "series": series if object or all_series else {}}


# ── Customer reference lists (licensed data that never comes from SAP) ─────────
_REF_COUNTRY = r"^[A-Z0-9]{2,3}$"
_REF_POSTCODE = r"^[A-Z0-9][A-Z0-9 \-]{0,9}$"
_REF_MAX_ROWS = 2_000_000
# A stored list is one jsonb value (Postgres caps one at 256 MB). Countries loaded one file at a time add up, so the
# merged list, not just the upload, is held under this size.
_REF_MAX_BYTES = 200 * 1024 * 1024
_REF_MAX_BYTES = 64 * 1024 * 1024
# accepted header names per column of the postal code CSV (ours, then SAP's KNA1/LFA1 and ADRC names)
_POSTAL_HEADER = ({"country", "land1"}, {"postcode", "postal_code", "pstlz", "post_code1"},
                  {"city", "locality", "ort01", "city1"}, {"region", "regio", "state"})


class ReferenceCountry(BaseModel):
    country: str
    records: int
    loaded_at: Optional[str] = None


class ReferenceSummary(BaseModel):
    kind: str
    records: int
    countries: list[str]
    loaded_at: Optional[str] = None
    by_country: list[ReferenceCountry] = []


async def _reference_body(request: Request, layout: str) -> str:
    raw = await request.body()
    if len(raw) > _REF_MAX_BYTES:  # never cut a file: half a list would condemn every address past the cut
        raise HTTPException(413, f"The file is larger than {_REF_MAX_BYTES // (1024 * 1024)} MB. Split it by country.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(400, f"The file must be UTF-8 text (CSV: {layout}).")


@router.post("/{system_id}/reference/postal-codes", response_model=ReferenceSummary,
             dependencies=[Depends(require_permission("manage_systems"))])
async def upload_postal_codes(system_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)):
    """Official postal codes as CSV (country,postcode[,city[,region]] — SAP country key, SAP region
    code; a header row is optional and, when present, must name those columns in that order).
    Every partner address in a listed country is then checked against the list (PX- rules);
    with city or region columns, the address's city and region must also be one the list gives for
    its postal code (PC- / PR- rules). A postal code may appear on several rows, one per city.
    An upload replaces the rows of the countries it contains and keeps every other country's."""
    import csv
    import io
    import re

    layout = "country,postcode[,city[,region]]"
    text_body = await _reference_body(request, layout)
    rows, bad = set(), 0
    for i, rec in enumerate(csv.reader(io.StringIO(text_body))):
        if len(rec) < 2:
            continue
        country, postcode = rec[0].strip().upper(), rec[1].strip().upper()
        if i == 0 and not re.fullmatch(_REF_COUNTRY, country):  # a header row: it must name the columns in order
            names = [c.strip().lower() for c in rec]
            if len(names) > len(_POSTAL_HEADER) or any(n not in ok for n, ok in zip(names, _POSTAL_HEADER)):
                raise HTTPException(400, f"The header must be {layout}; found: {','.join(names)[:120]}.")
            continue
        city = " ".join(rec[2].split())[:40] if len(rec) > 2 else ""
        region = rec[3].strip().upper()[:3] if len(rec) > 3 else ""
        if re.fullmatch(_REF_COUNTRY, country) and re.fullmatch(_REF_POSTCODE, postcode) \
                and not city.startswith(("=", "+", "-", "@")) and not region.startswith(("=", "+", "-", "@")):
            rows.add((country, postcode, city, region))  # free-text city/region: no formula injection
        else:
            bad += 1
        if len(rows) > _REF_MAX_ROWS:
            raise HTTPException(413, f"More than {_REF_MAX_ROWS:,} postal codes.")
    if not rows:
        raise HTTPException(400, f"No valid rows (expected CSV columns: {layout}).")
    if bad > len(rows):
        raise HTTPException(400, f"{bad} rows are not '{layout}' — check the file layout.")
    countries = sorted({r[0] for r in rows})
    return await _store_reference(
        db, tenant, system_id, "REF_POSTAL",
        [{"COUNTRY": c, "POSTCODE": p, "CITY": ci, "REGION": rg} for c, p, ci, rg in sorted(rows)],
        request=request, replace_countries=countries, bad_rows=bad)


_BIC_RE = r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$"


@router.post("/{system_id}/reference/bic", response_model=ReferenceSummary,
             dependencies=[Depends(require_permission("manage_systems"))])
async def upload_bic_directory(system_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant)):
    """The customer's licensed SWIFT BIC directory as CSV (first column: BIC; BIC8 is read as
    the head office, BIC8 + 'XXX'). Every bank's BIC in a covered country is then checked
    against it (BX-BNKA). An upload replaces the whole directory."""
    import csv
    import io
    import re

    text_body = await _reference_body(request, "first column: BIC")
    bics, bad = set(), 0
    for i, rec in enumerate(csv.reader(io.StringIO(text_body))):
        if not rec or not rec[0].strip():
            continue
        bic = rec[0].strip().upper()
        if i == 0 and bic in ("BIC", "SWIFT", "BIC11", "BICCODE"):
            continue  # header
        if re.fullmatch(_BIC_RE, bic):
            bics.add(bic + "XXX" if len(bic) == 8 else bic)
        else:
            bad += 1
        if len(bics) > _REF_MAX_ROWS:
            raise HTTPException(413, f"More than {_REF_MAX_ROWS:,} BICs.")
    if not bics:
        raise HTTPException(400, "No valid BICs (expected CSV, first column: BIC).")
    if bad > len(bics):
        raise HTTPException(400, f"{bad} rows are not a BIC — check the file layout.")
    return await _store_reference(db, tenant, system_id, "REF_BIC",
                                  [{"BIC": b, "COUNTRY": b[4:6]} for b in sorted(bics)], request=request, bad_rows=bad)


async def _store_reference(db: AsyncSession, tenant: Tenant, system_id: uuid.UUID, table: str,
                           data: list[dict], *, request: Request, replace_countries: Optional[list[str]] = None,
                           bad_rows: int = 0) -> ReferenceSummary:
    """Store an uploaded list and audit it. With ``replace_countries`` only those countries' rows are replaced and
    every other country's rows stay; without, the whole list is replaced. Each row carries its load time (LOADED)."""
    from datetime import datetime, timezone

    await _rls(db, tenant)
    exists = (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = :sid AND tenant_id = :tid"),
                               {"sid": str(system_id), "tid": str(tenant.id)})).scalar()
    if not exists:
        raise HTTPException(404, "System not found")
    loaded = datetime.now(timezone.utc).isoformat(timespec="seconds")
    data = [{**r, "LOADED": loaded} for r in data]
    payload = json.dumps(data)
    kept_rows, kept_bytes = (await db.execute(text(
        "SELECT count(*), coalesce(sum(octet_length(e::text)), 0) FROM config_snapshots c, "
        "jsonb_array_elements(c.config_data) e WHERE c.tenant_id = :tid AND c.system_id = :sid "
        "AND c.module = 'reference' AND c.config_table = :tbl "
        "AND (CAST(:all AS boolean) IS FALSE AND NOT (e->>'COUNTRY' = ANY(CAST(:keep_out AS text[]))))"),
        {"tid": str(tenant.id), "sid": str(system_id), "tbl": table, "all": not replace_countries,
         "keep_out": replace_countries or []})).one()
    if kept_rows + len(data) > _REF_MAX_ROWS or kept_bytes + len(payload) > _REF_MAX_BYTES:
        raise HTTPException(413, f"With the countries already loaded this list would hold {kept_rows + len(data):,} "
                                 f"rows ({(kept_bytes + len(payload)) // (1024 * 1024)} MB). The limit is "
                                 f"{_REF_MAX_ROWS:,} rows and {_REF_MAX_BYTES // (1024 * 1024)} MB: delete countries "
                                 "you no longer need, or load this list for a different system.")
    keep = ("(SELECT coalesce(jsonb_agg(e), '[]'::jsonb) FROM jsonb_array_elements(config_snapshots.config_data) e "
            "WHERE NOT (e->>'COUNTRY' = ANY(CAST(:keep_out AS text[])))) || " if replace_countries else "")
    before = (await db.execute(text(
        "SELECT record_count FROM config_snapshots WHERE tenant_id = :tid AND system_id = :sid "
        "AND module = 'reference' AND config_table = :tbl"),
        {"tid": str(tenant.id), "sid": str(system_id), "tbl": table})).scalar()
    total = (await db.execute(text(f"""
        INSERT INTO config_snapshots (id, tenant_id, system_id, module, config_table, config_data,
                                      record_count, source, synced_at)
        VALUES (gen_random_uuid(), :tid, :sid, 'reference', :tbl, CAST(:data AS jsonb), :cnt,
                'reference', now())
        ON CONFLICT (tenant_id, system_id, module, config_table)
        DO UPDATE SET config_data = {keep}EXCLUDED.config_data, source = 'reference', synced_at = now()
        RETURNING jsonb_array_length(config_data)
    """), {"tid": str(tenant.id), "sid": str(system_id), "tbl": table, "data": payload, "cnt": len(data),
           "keep_out": replace_countries or []})).scalar()
    await db.execute(text("UPDATE config_snapshots SET record_count = :n WHERE tenant_id = :tid AND system_id = :sid "
                          "AND module = 'reference' AND config_table = :tbl"),
                     {"n": total, "tid": str(tenant.id), "sid": str(system_id), "tbl": table})
    kind = _REFERENCE_KINDS.get(table, table)
    await write_audit(db, tenant.id, request, "reference_list.upload", "reference_list", f"{system_id}:{kind}",
                      None if before is None else {"records": before},
                      {"kind": kind, "system_id": str(system_id), "loaded": len(data), "rejected": bad_rows,
                       "records": total, "replaced_countries": replace_countries or "all"})
    summary = _summary_out((await db.execute(text(_SUMMARY_SQL.format(only="AND config_table = :tbl")),
                                             {"tid": str(tenant.id), "sid": str(system_id), "tbl": table})).fetchone())
    await db.commit()
    return summary


_REFERENCE_KINDS = {"REF_POSTAL": "postal-codes", "REF_BIC": "bic"}
_SUMMARY_SQL = """
    SELECT config_table, record_count, synced_at,
           (SELECT jsonb_agg(jsonb_build_object('country', c, 'records', n, 'loaded_at', l) ORDER BY c)
              FROM (SELECT e->>'COUNTRY' AS c, count(*) AS n, max(e->>'LOADED') AS l
                      FROM jsonb_array_elements(config_data) e GROUP BY 1) x) AS by_country
      FROM config_snapshots WHERE tenant_id = :tid AND system_id = :sid AND source = 'reference' {only}
     ORDER BY config_table
"""


def _summary_out(r: Any) -> ReferenceSummary:
    synced = r[2].isoformat(timespec="seconds") if r[2] else None
    per = [ReferenceCountry(country=x["country"], records=x["records"], loaded_at=x["loaded_at"])
           for x in (r[3] or []) if x.get("country")]
    return ReferenceSummary(kind=_REFERENCE_KINDS.get(r[0], r[0]), records=r[1] or 0,
                            countries=[x.country for x in per], loaded_at=synced, by_country=per)


@router.get("/{system_id}/reference", response_model=list[ReferenceSummary],
            dependencies=[Depends(require_permission("view"))])
async def reference_lists(system_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    """Each loaded reference list with its row count, load time, and per country the rows and when they were loaded."""
    await _rls(db, tenant)
    rows = (await db.execute(text(_SUMMARY_SQL.format(only="")), {"tid": str(tenant.id), "sid": str(system_id)})).fetchall()
    return [_summary_out(r) for r in rows]


_REFERENCE_TABLES = {"postal-codes": "REF_POSTAL", "bic": "REF_BIC", "REF_POSTAL": "REF_POSTAL", "REF_BIC": "REF_BIC"}


@router.delete("/{system_id}/reference/{name}", response_model=ReferenceDeleteOut, dependencies=[Depends(require_permission("manage_systems"))])
async def delete_reference_list(system_id: uuid.UUID, name: str, request: Request, db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant)):
    """Remove an uploaded reference list (``postal-codes`` or ``bic``, as GET lists them). 404 when the system has no such
    list; 409 while an enabled rule of the tenant (one a steward authored or mined) names it. The checks generated from
    the list (PX-, BX-BNKA) stop with it from the next analysis."""
    table = _REFERENCE_TABLES.get(name)
    if table is None:
        raise HTTPException(404, "Reference list not found")
    await _rls(db, tenant)
    row = (await db.execute(text(
        "SELECT id, record_count FROM config_snapshots WHERE tenant_id = :t AND system_id = :s "
        "AND source = 'reference' AND config_table = :tbl FOR UPDATE"),
        {"t": str(tenant.id), "s": str(system_id), "tbl": table})).fetchone()
    if row is None:
        raise HTTPException(404, "Reference list not found")
    kind = _REFERENCE_KINDS[table]
    users = [r[0] for r in (await db.execute(text(
        "SELECT name FROM rules WHERE tenant_id = :t AND enabled AND (conditions::text ILIKE :a OR conditions::text ILIKE :b) "
        "UNION SELECT rule_id FROM rule_versions WHERE tenant_id = :t AND state = 'active' "
        "AND (body::text ILIKE :a OR body::text ILIKE :b) ORDER BY 1 LIMIT 10"),
        {"t": str(tenant.id), "a": f"%{table}%", "b": f"%{kind}%"})).fetchall()]
    if users:
        raise HTTPException(409, f"Rules still use this list: {', '.join(users)}. Disable or change them first.")
    await db.execute(text("DELETE FROM config_snapshots WHERE id = :i AND tenant_id = :t"),
                     {"i": str(row[0]), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "reference_list.delete", "reference_list", f"{system_id}:{kind}",
                      {"kind": kind, "system_id": str(system_id), "records": row[1] or 0}, None)
    await db.commit()
    return {"kind": kind, "system_id": str(system_id), "status": "deleted", "records": row[1] or 0}
