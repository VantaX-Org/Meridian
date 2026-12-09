"""Tenant job registry: every long-running task the UI can watch, in one shape.

Downloads, config syncs, analyses (checks + AI insights) and uploads register
here so the frontend has one list ("what is running, what just finished") and
one live stream, instead of a poll per task type. Redis holds the state —
``job:{tenant}:{id}`` with a per-tenant index — and every write is also
published on ``events:{tenant}:jobs`` for the SSE route. Postgres stays the
record of what the job produced (analysis_versions, config_snapshots); the
registry is progress only, so every failure here is logged and swallowed.
A job that finishes (or is cancelled) is also copied to Postgres ``job_history``
(migration 193), so ``GET /jobs`` and ``GET /jobs/{id}`` still show it after the
7-day Redis TTL and the 200-per-tenant index cap.

Shape of a job::

    {id, kind, status, label, system_id, version_id,
     stage, stages: [{id, label, status}],          # status queued|running|done|failed|skipped
     percent, rows_done, rows_total, message,
     tables: [{table, status, rows, expected, ...}],  # extraction: one row per SAP table
     error, result, started_at, updated_at, finished_at,
     retry: {via, body}}                              # extraction: its start request, for POST /jobs/{id}/retry

``kind`` is one of extraction, config_sync, analysis, upload, simulation. ``status`` is
queued, running, completed, failed, cancelled. A job also carries ``task_ids`` (the Celery task ids its start
route recorded, for POST /jobs/{id}/cancel) and, once cancelled, ``cancelled_by``, ``cancelled_by_label`` and
``cancelled_at``. A cancelled job stays cancelled: later progress writes from a worker that has not stopped yet
are dropped.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from api.services.task_progress import _redis_client

logger = logging.getLogger("meridian.jobs")

JOB_TTL_SECONDS = 7 * 24 * 3600
INDEX_KEEP = 200          # most recent jobs kept per tenant
HISTORY_KEEP_DAYS = 90    # finished jobs kept in Postgres (job_history) once Redis has let them go
STALE_SECONDS = 1800      # a queued or running job with no progress write for this long counts as stale
ACTIVE = ("queued", "running")
CANCELLED = "cancelled"

STAGES: dict[str, list[tuple[str, str]]] = {
    "extraction": [("connect", "Connecting"), ("read", "Reading tables"), ("store", "Storing data"),
                   ("register", "Registering version"), ("analyse", "Analysis")],
    "config_sync": [("connect", "Connecting"), ("read", "Reading configuration"), ("store", "Storing snapshots")],
    "config_load": [("connect", "Connecting"), ("read", "Reading configuration"), ("store", "Storing snapshot"),
                    ("derive", "Deriving flows")],
    "analysis": [("load", "Loading data"), ("checks", "Running checks"), ("insights", "AI insights"),
                 ("report", "Building report")],
    "upload": [("parse", "Parsing file"), ("checks", "Running checks"), ("insights", "AI insights"),
               ("report", "Building report")],
    "simulation": [("load", "Loading data"), ("before", "Checks as is"), ("patch", "Applying fixes"),
                   ("after", "Checks after fixes"), ("score", "Scoring")],
    "process_discovery": [("extraction", "Extracting"), ("building", "Building event log"), ("mining", "Mining"),
                          ("generating", "Generating model")],
    "export": [("read", "Reading data"), ("write", "Building file"), ("store", "Storing file")],
}

# Entity-prefix list each job kind changes (spec section 9.1). The job tray
# invalidates only these React Query key prefixes when the job completes.
# "config_sync"/"config_load"/"simulation" have no Wave 1a consumer yet, so
# they touch nothing rather than guessing.
# An analysis also writes a new version and its aggregates: the System page
# (system-versions, system-agg), Runs (versions-list) and Home's aggregates
# (findings-aggregate, home-top-findings) read those (frontend/lib/query-keys.ts).
_ANALYSIS_TOUCHES = ["object", "rule", "records", "run", "shell-counts", "system-versions", "system-agg",
                     "findings-aggregate", "home-top-findings", "versions-list"]
TOUCHES: dict[str, list[str]] = {
    "analysis": list(_ANALYSIS_TOUCHES),
    "upload": list(_ANALYSIS_TOUCHES),
    "extraction": ["systems", "run", "system-versions"],
    "simulation": ["records", "batch", "shell-counts"],
    "config_sync": ["systems", "run"],
    "config_load": ["systems", "run"],
    "process_discovery": ["process", "run"],
    # The Reports screen refetches its own history when an export finishes (its keys sit under "v2").
    "export": [],
}

# analysis progress (task_progress step numbers) → analysis job stage
_STEP_STAGE = {1: "load", 2: "load", 3: "checks", 4: "insights", 5: "report", 6: "report"}


def _key(tenant_id: str, job_id: str) -> str:
    return f"job:{tenant_id}:{job_id}"


def _index(tenant_id: str) -> str:
    return f"jobs:{tenant_id}"


def _owner_key(progress_key: str) -> str:
    return f"job_owner:{progress_key}"


def _now() -> float:
    return time.time()


def _stages(kind: str, current: Optional[str], failed: bool = False) -> list[dict]:
    out, seen = [], current is None
    for sid, label in STAGES.get(kind, []):
        if sid == current:
            out.append({"id": sid, "label": label, "status": "failed" if failed else "running"})
            seen = True
        else:
            out.append({"id": sid, "label": label, "status": "queued" if seen else "done"})
    return out


def _save(client, tenant_id: str, job: dict) -> None:
    job["updated_at"] = _now()
    job.setdefault("touches", TOUCHES.get(job.get("kind", ""), []))
    raw = json.dumps(job)
    pipe = client.pipeline()
    pipe.setex(_key(tenant_id, job["id"]), JOB_TTL_SECONDS, raw)
    pipe.zadd(_index(tenant_id), {job["id"]: job["updated_at"]})
    pipe.zremrangebyrank(_index(tenant_id), 0, -INDEX_KEEP - 1)
    pipe.expire(_index(tenant_id), JOB_TTL_SECONDS)
    pipe.publish(f"events:{tenant_id}:jobs", json.dumps({"event": "job", **job}))
    pipe.execute()


def start_job(tenant_id: str, job_id: str, kind: str, label: str, *, status: str = "running",
              progress_key: Optional[str] = None, **context: Any) -> None:
    """Register a job. ``progress_key`` lets ``update_task_progress`` (keyed by
    version_id) drive this job without knowing the tenant."""
    client = _redis_client()
    if client is None:
        return
    try:
        job = {"id": job_id, "kind": kind, "status": status, "label": label, "stage": None,
               "stages": _stages(kind, None) if status == "running" else
               [{"id": s, "label": lbl, "status": "queued"} for s, lbl in STAGES.get(kind, [])],
               "percent": 0, "rows_done": 0, "rows_total": 0, "message": "Queued" if status == "queued" else "",
               "tables": [], "error": None, "result": None,
               "started_at": _now(), "finished_at": None, **context}
        if progress_key:
            client.setex(_owner_key(progress_key), JOB_TTL_SECONDS, json.dumps([tenant_id, job_id]))
        _save(client, tenant_id, job)
    except Exception as exc:
        logger.warning("start_job %s failed: %s", job_id, exc)


def _heartbeat(job: dict) -> dict:
    """Throughput, ETA and worker memory for a running job; stale-job detection and the UI read these.

    rss_mb is the peak resident size of the writing process (stdlib resource; bytes on macOS, KiB on Linux)."""
    import resource
    import sys

    out: dict[str, Any] = {"heartbeat_at": _now()}
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    out["rss_mb"] = round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024))
    done, total = job.get("rows_done") or 0, job.get("rows_total") or 0
    elapsed = _now() - (job.get("started_at") or _now())
    if done > 0 and elapsed >= 1:
        rate = done / elapsed * 60
        out["rows_per_min"] = round(rate)
        if total > done:
            out["eta_seconds"] = round((total - done) / rate * 60)
    return out


def update_job(tenant_id: str, job_id: str, *, stage: Optional[str] = None, percent: Optional[int] = None,
               rows_done: Optional[int] = None, rows_total: Optional[int] = None, message: Optional[str] = None,
               tables: Optional[list[dict]] = None, **fields: Any) -> None:
    client = _redis_client()
    if client is None:
        return
    try:
        job = get_job(tenant_id, job_id)
        if job is None or job.get("status") == CANCELLED:
            return
        job["status"] = "running"
        if stage is not None:
            job["stage"] = stage
            job["stages"] = _stages(job["kind"], stage)
        if tables is not None:
            job["tables"] = tables
        if rows_done is not None:
            job["rows_done"] = int(rows_done)
        if rows_total is not None:
            job["rows_total"] = int(rows_total)
        if message is not None:
            job["message"] = message
        job["percent"] = int(percent) if percent is not None else stage_percent(job)
        job.update(fields)
        job.update(_heartbeat(job))
        _save(client, tenant_id, job)
    except Exception as exc:
        logger.warning("update_job %s failed: %s", job_id, exc)


def finish_job(tenant_id: str, job_id: str, status: str = "completed", *, error: Optional[str] = None,
               result: Optional[dict] = None, message: Optional[str] = None,
               rows_done: Optional[int] = None, rows_total: Optional[int] = None) -> None:
    client = _redis_client()
    if client is None:
        return
    try:
        job = get_job(tenant_id, job_id)
        if job is None or job.get("status") == CANCELLED:
            return
        failed = status == "failed"
        was_active = job.get("status") in ACTIVE
        job.update({"status": status, "error": (error or None) and str(error)[:500], "result": result,
                    "finished_at": _now(), "percent": job["percent"] if failed else 100,
                    "message": message or ("Failed" if failed else "Complete")})
        # The final progress payload carries the run's row count; without it every finished job read Rows 0.
        if rows_done is not None:
            job["rows_done"] = int(rows_done)
        if rows_total is not None:
            job["rows_total"] = int(rows_total)
        if failed:
            job["stages"] = _stages(job["kind"], job.get("stage"), failed=True)
        else:
            job["stages"] = [{**s, "status": "done" if s["status"] != "skipped" else s["status"]} for s in job["stages"]]
        _save(client, tenant_id, job)
    except Exception as exc:
        logger.warning("finish_job %s failed: %s", job_id, exc)
        return
    _persist(tenant_id, job)
    if was_active and status in ("completed", "failed") and job["kind"] in ("extraction", "analysis"):
        from api.services import app_links
        from api.services.notifications import notify_run_finished
        vid = job.get("version_id")
        notify_run_finished(tenant_id, job.get("started_by"), job["kind"].capitalize(), job.get("label") or job_id,
                            failed, app_links.run(str(vid)) if vid else app_links.job(job_id), job.get("error"))


def set_task_ids(tenant_id: str, job_id: str, task_ids: list[str]) -> None:
    """Record the Celery task ids behind a job, so it can be cancelled. Changes nothing else (not the status)."""
    client = _redis_client()
    if client is None:
        return
    try:
        job = get_job(tenant_id, job_id)
        if job is None or job.get("status") == CANCELLED:
            return
        job["task_ids"] = sorted({*job.get("task_ids", []), *[str(t) for t in task_ids if t]})
        _save(client, tenant_id, job)
    except Exception as exc:
        logger.warning("set_task_ids %s failed: %s", job_id, exc)


def mark_cancelled(tenant_id: str, job_id: str, *, by: Optional[str], by_label: Optional[str]) -> Optional[dict]:
    """Mark a queued or running job cancelled (who, when) and publish it on the jobs stream. Returns the saved job,
    or None when the registry is unreachable or the job is gone."""
    client = _redis_client()
    if client is None:
        return None
    try:
        job = get_job(tenant_id, job_id)
        if job is None:
            return None
        if job.get("status") not in ACTIVE:
            return job  # finished between the caller's check and now; never overwrite a final status
        now = _now()
        job.update({"status": CANCELLED, "finished_at": now, "message": "Cancelled",
                    "cancelled_by": by, "cancelled_by_label": by_label,
                    "cancelled_at": datetime.fromtimestamp(now, tz=timezone.utc).isoformat()})
        job["stages"] = [{**s, "status": "done" if s["status"] == "done" else "skipped"} for s in job.get("stages", [])]
        _save(client, tenant_id, job)
    except Exception as exc:
        logger.warning("mark_cancelled %s failed: %s", job_id, exc)
        return None
    _persist(tenant_id, job)
    return job


def _db_session(tenant_id: str):  # type: ignore[no-untyped-def]
    from workers.db import get_sync_engine, tenant_session
    return tenant_session(get_sync_engine(), tenant_id)


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _persist(tenant_id: str, job: dict) -> None:
    """Copy a finished job to Postgres (job_history), so its history outlives the Redis TTL and index cap.
    Upserts by job id (a retried job finishes again) and prunes the tenant's rows past HISTORY_KEEP_DAYS.
    Logged and swallowed like every registry write."""
    if not _is_uuid(tenant_id):
        return
    from sqlalchemy import text
    try:
        with _db_session(tenant_id) as session, session.begin():
            session.execute(text(
                "INSERT INTO job_history (tenant_id, job_id, kind, status, job, finished_at) "
                "VALUES (CAST(:tid AS uuid), :job_id, :kind, :status, CAST(:job AS jsonb), to_timestamp(:finished)) "
                "ON CONFLICT (tenant_id, job_id) DO UPDATE SET kind = EXCLUDED.kind, status = EXCLUDED.status, "
                "job = EXCLUDED.job, finished_at = EXCLUDED.finished_at, updated_at = now()"),
                {"tid": tenant_id, "job_id": job["id"], "kind": job.get("kind") or "", "status": job["status"],
                 "job": json.dumps(job), "finished": job.get("finished_at") or _now()})
            session.execute(text(
                "DELETE FROM job_history WHERE tenant_id = CAST(:tid AS uuid) "
                "AND finished_at < now() - make_interval(days => :days)"),
                {"tid": tenant_id, "days": HISTORY_KEEP_DAYS})
    except Exception as exc:
        logger.warning("job history write %s failed: %s", job.get("id"), exc)


def history(tenant_id: str, *, limit: int = 50, job_id: Optional[str] = None) -> list[dict]:
    """Finished jobs from Postgres, most recently finished first (one job when ``job_id`` is given).
    Empty when the database cannot say."""
    if not _is_uuid(tenant_id):
        return []
    from sqlalchemy import text
    try:
        with _db_session(tenant_id) as session, session.begin():
            rows = session.execute(text(
                "SELECT job FROM job_history WHERE tenant_id = CAST(:tid AS uuid) "
                "AND (CAST(:job_id AS text) IS NULL OR job_id = :job_id) "
                "ORDER BY finished_at DESC LIMIT :limit"),
                {"tid": tenant_id, "job_id": job_id, "limit": limit}).all()
        return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]
    except Exception as exc:
        logger.warning("job history read failed: %s", exc)
        return []


def get_job_or_history(tenant_id: str, job_id: str) -> Optional[dict]:
    """The live registry entry, else the job's finished record in Postgres (after Redis let it go)."""
    job = get_job(tenant_id, job_id)
    if job is not None:
        return job
    found = history(tenant_id, limit=1, job_id=job_id)
    return found[0] if found else None


def stale_job_count(max_age: float = STALE_SECONDS) -> int:
    """Queued or running jobs, across tenants, whose last progress write is older than ``max_age`` seconds.
    Raises when Redis is unreachable, so a caller can tell "none" from "cannot say"."""
    client = _redis_client()
    if client is None:
        raise RuntimeError("job registry unavailable")
    cutoff, stale = _now() - max_age, 0
    for index in client.scan_iter(match="jobs:*", count=500):
        index = index.decode() if isinstance(index, bytes) else index
        tenant_id = index.split(":", 1)[1]
        ids = client.zrangebyscore(index, "-inf", cutoff)
        if not ids:
            continue
        raws = client.mget([_key(tenant_id, i.decode() if isinstance(i, bytes) else i) for i in ids])
        stale += sum(1 for r in raws if r and json.loads(r).get("status") in ACTIVE)
    return stale


def stage_percent(job: dict) -> int:
    """Stage boundaries split 0–100 evenly; rows interpolate inside the current stage."""
    stages = STAGES.get(job["kind"], [])
    ids = [s for s, _ in stages]
    if not stages or job.get("stage") not in ids:
        return int(job.get("percent") or 0)
    width = 100 / len(stages)
    base = ids.index(job["stage"]) * width
    within = min(1.0, job["rows_done"] / job["rows_total"]) if job.get("rows_total") else 0.0
    return min(99, int(base + within * width))


def get_job(tenant_id: str, job_id: str) -> Optional[dict]:
    client = _redis_client()
    if client is None:
        return None
    try:
        raw = client.get(_key(tenant_id, job_id))
        return json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("get_job %s failed: %s", job_id, exc)
        return None


def list_jobs(tenant_id: str, *, active_only: bool = False, limit: int = 50, strict: bool = False,
              include_history: bool = False) -> list[dict]:
    """Most recently updated first. With ``strict`` an unreadable registry raises rather than reading as empty,
    for callers that must not take "cannot tell" for "nothing is running". With ``include_history`` (and not
    ``active_only``) a list shorter than ``limit`` is topped up from Postgres job_history, so jobs older than the
    Redis TTL or index cap still show; the Redis copy of a job wins over its history row."""
    client = _redis_client()
    jobs: list[dict] = []
    if client is None:
        if strict:
            raise RuntimeError("job registry unavailable")
    else:
        try:
            ids = client.zrevrange(_index(tenant_id), 0, INDEX_KEEP - 1)
            raws = client.mget([_key(tenant_id, i.decode() if isinstance(i, bytes) else i) for i in ids]) if ids else []
            jobs = [json.loads(r) for r in raws if r]
            if active_only:
                jobs = [j for j in jobs if j["status"] in ACTIVE]
        except Exception as exc:
            logger.warning("list_jobs failed: %s", exc)
            if strict:
                raise
    if include_history and not active_only and len(jobs) < limit:
        seen = {j["id"] for j in jobs}
        jobs += [j for j in history(tenant_id, limit=limit) if j.get("id") not in seen]
        jobs.sort(key=lambda j: j.get("updated_at") or 0, reverse=True)
    return jobs[:limit]


def ensure_no_extraction(tenant_id: str, system_id: str) -> None:
    """Refuse a new download while one is queued or running on the same system (409). The worker would only exit
    ``system_busy`` and fail the new job. An unreadable registry lets the request through: the worker's system lock
    still holds the line."""
    from fastapi import HTTPException

    active = list_jobs(tenant_id, active_only=True, limit=INDEX_KEEP)
    if any(j.get("kind") == "extraction" and str(j.get("system_id")) == str(system_id) for j in active):
        raise HTTPException(status_code=409, detail="A download is already running on this system.")


def mirror_progress(progress_key: str, payload: dict) -> None:
    """Reflect an ``update_task_progress`` write onto the job registered for it."""
    client = _redis_client()
    if client is None:
        return
    try:
        raw = client.get(_owner_key(progress_key))
        if not raw:
            return
        tenant_id, job_id = json.loads(raw)
        status = payload.get("status")
        if status == "completed":
            finish_job(tenant_id, job_id, "completed", message=payload.get("current_step") or None,
                       rows_done=payload.get("rows_processed"), rows_total=payload.get("total_rows"))
        elif status == "failed":
            finish_job(tenant_id, job_id, "failed", error=payload.get("error") or payload.get("current_step"),
                       rows_done=payload.get("rows_processed"), rows_total=payload.get("total_rows"))
        else:
            job = get_job(tenant_id, job_id)
            if job is None or job.get("status") == CANCELLED:
                return
            if status == "queued":
                job["status"] = "queued"
                job["message"] = payload.get("current_step") or "Queued"
                _save(client, tenant_id, job)
                return
            update_job(tenant_id, job_id, stage=_STEP_STAGE.get(int(payload.get("step_number") or 0)),
                       percent=payload.get("percent_complete"), rows_done=payload.get("rows_processed"),
                       rows_total=payload.get("total_rows"), message=payload.get("current_step"))
    except Exception as exc:
        logger.warning("mirror_progress %s failed: %s", progress_key, exc)
