"""Celery task: extract a system's data for the selected modules, then run checks.

One analysis version per extraction (all modules together, so versions are
comparable run-to-run). Data is stored as a per-table parquet bundle
``staging/<tenant>/<version>/<TABLE>.parquet`` with ``TABLE.FIELD`` columns —
the exact shape the check engine evaluates at record grain. Per-table
coverage (rows, window, truncation, failures) is stored on the version.
"""

import dataclasses
import functools
import io
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import uuid
from typing import TYPE_CHECKING, Callable, Optional

from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import jobs
from workers.celery_app import CONFIG_WAIT_RETRIES, CONFIG_WAIT_SECONDS, EXTRACT_TIME_LIMIT, celery_app
from workers.db import get_sync_engine, tenant_session

if TYPE_CHECKING:
    import pandas as pd

logger = logging.getLogger("meridian.workers.extraction")


@functools.lru_cache(maxsize=2)
def _redis_client(factory, url):
    """One client per broker url (progress() runs per page); keyed on the factory so a patched one gets its own."""
    return factory(url)


def progress_key(system_id) -> str:
    """Redis key of the running download's progress (GET /systems/{id}/versions)."""
    return f"extract:{system_id}"


# Entry dates of documents a live system creates every day. Master-data dates are
# left out: a quiet vendor master is normal, a quiet general ledger is not.
_ACTIVITY_DATES = ("BKPF.CPUDT", "RBKP.CPUDT", "CDHDR.UDATE", "EKKO.AEDAT", "VBAK.ERDAT")


def latest_activity(frames: dict) -> str | None:
    """Latest document entry date in the extracted data (YYYY-MM-DD), None if none was read."""
    import pandas as pd
    latest = None
    for col in _ACTIVITY_DATES:
        df = frames.get(col.split(".")[0])
        if df is None or col not in df.columns:
            continue
        d = pd.to_datetime(df[col], format="%Y%m%d", errors="coerce").max()
        if pd.notna(d) and (latest is None or d > latest):
            latest = d
    return latest.date().isoformat() if latest is not None else None


def write_chunks(tenant_id: str, chunks) -> bytes:
    """One table that arrives as an iterator of frames (an SF entity set, page by page) as parquet bytes,
    one row group a chunk, so only one chunk is ever decoded in memory. Every row of every chunk is
    written; columns are the union of all chunks (a column missing from a chunk is null there), all
    arrow strings, so checks.frames.ParquetTable and pd.read_parquet read it like any stored table."""
    import tempfile

    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    from api.services import suppression  # erased record keys never come back (D-27)

    with tempfile.TemporaryDirectory() as tmp:
        parts: list[str] = []
        cols: dict[str, None] = {}
        for df in chunks:
            df, dropped = suppression.filter_frame(tenant_id, df)
            suppression.record_dropped(tenant_id, dropped)
            parts.append(os.path.join(tmp, f"{len(parts)}.parquet"))
            df.astype("string[pyarrow]").to_parquet(parts[-1], index=False)
            cols.update(dict.fromkeys(df.columns))
        buf = io.BytesIO()
        if not parts:
            pd.DataFrame().to_parquet(buf, index=False)
            return buf.getvalue()
        schema = pa.Schema.from_pandas(pd.DataFrame({c: pd.Series([], dtype="string[pyarrow]") for c in cols}),
                                       preserve_index=False)
        with pq.ParquetWriter(buf, schema) as writer:
            for part in parts:
                t = pq.read_table(part)
                writer.write_table(pa.table([t.column(c) if c in t.column_names else pa.nulls(len(t), pa.string())
                                             for c in cols], schema=schema))
        return buf.getvalue()


def delta_set_bytes(key_fields: list[str], keys: "pd.DataFrame") -> bytes:
    """A delta set (docs/phase2/W1-foundation-spec.md 4.2) as parquet: one column per DDIC key field (bare name, parsed
    back from ``record_key``), then ``record_key``, ``op``, ``hash_before``, ``hash_after``. All strings."""
    import pandas as pd

    out = pd.DataFrame(index=keys.index)
    if key_fields:
        parts = keys["record_key"].str.split("|", n=len(key_fields) - 1, expand=True)
        for i, f in enumerate(key_fields):
            col = parts[i] if i in parts.columns else pd.Series("", index=keys.index)
            out[f] = col.where(~col.str.startswith(f"{f}=", na=False), col.str.slice(len(f) + 1)).fillna("")
    for c in ("record_key", "op", "hash_before", "hash_after"):
        out[c] = keys[c]
    buf = io.BytesIO()
    out.astype("string[pyarrow]").to_parquet(buf, index=False)
    return buf.getvalue()


def store_side_object(tenant_id: str, version_id: str, kind: str, table: str, data: bytes):
    """Store one object of the snapshot next to the version (``staging/<tenant>/_delta/<version>/``), with erased
    record keys dropped first so the sealed digest is that of the stored bytes. Returns its SealedObject."""
    from api.config import settings
    from api.services import snapshot_store, suppression
    from api.services.storage import upload_file
    from workers.dataset import parquet_name

    key = f"{snapshot_store.delta_prefix(tenant_id, version_id)}{parquet_name(table)}"
    data, dropped, _ = suppression.filter_parquet(key, data)
    suppression.record_dropped(tenant_id, dropped)
    upload_file(settings.minio_bucket_uploads, key, data, suppress=False)
    return snapshot_store.describe(table, kind, key, data)


def changedocs_bytes(frames: list) -> Optional[bytes]:
    """The change documents (or their CDPOS positions) a delta read as one parquet (plain field names), None when it read none."""
    import pandas as pd

    docs = [f for f in frames if f is not None and len(f)]
    if not docs:
        return None
    buf = io.BytesIO()
    pd.concat(docs, ignore_index=True).drop_duplicates().astype("string[pyarrow]").to_parquet(buf, index=False)
    return buf.getvalue()


DELTA_FULL_DAYS = int(os.getenv("MERIDIAN_DELTA_FULL_DAYS", "7"))


def delta_baseline(session, tenant_id: str, system_id: str, modules: list[str],
                   scope: Optional[dict[str, object]] = None) -> Optional[dict[str, object]]:
    """The latest stored version of the same system, objects and scope (id plus metadata) a
    delta can build on. A scoped manual baseline must never be picked for an unscoped (or
    differently scoped) extraction — the stored tables wouldn't cover the right rows."""
    row = session.execute(text("""
        SELECT id::text, metadata FROM analysis_versions
         WHERE tenant_id = :tid AND metadata->>'system_id' = :sid
           AND metadata->'modules' = CAST(:mods AS jsonb)
           AND metadata->'scope' = CAST(:scope AS jsonb)
           AND metadata->>'dataset_path' IS NOT NULL AND status <> 'failed'
           AND COALESCE((metadata->>'extraction_complete')::boolean, true)
         ORDER BY run_at DESC LIMIT 1
    """), {"tid": tenant_id, "sid": system_id, "mods": json.dumps(modules),
           "scope": json.dumps(scope or {})}).fetchone()
    return {**(row[1] or {}), "id": row[0]} if row else None


def delta_plan(baseline: Optional[dict[str, object]], now: datetime, full_days: int) -> Optional[tuple[str, str]]:
    """(since YYYYMMDD, full_at) when a delta may run, else None (read in full). A delta needs a
    baseline whose last full read is at most ``full_days`` old. The periodic full read catches
    records archived or deleted without a change document from tables SAP cannot count."""
    from sap.change_documents import since_date

    started = baseline.get("started_at") if baseline else None
    if not baseline or not isinstance(started, str):
        return None
    d = baseline.get("delta")
    prior = d if isinstance(d, dict) else {}
    full_at = str(prior.get("full_at") or started)
    if now - datetime.fromisoformat(full_at) > timedelta(days=full_days):
        return None
    return since_date(started), full_at


# a delta holds the baseline's columns, a copy of them, and the merged frame at once
BASELINE_MEMORY_FACTOR = 3


def baseline_loader(prefix: str) -> Callable[[str, Optional[list[str]]], "Optional[pd.DataFrame]"]:
    """``load(table, columns)``: those columns of the baseline bundle's table (plain field names, arrow strings, blanks
    for nulls), or None to read the table in full: the bundle has no such table or not all those columns, or the worker
    has not the memory to hold them. Only the asked columns are decoded; ``columns`` None is every column of the
    table (an SF raw set, whose properties vary by tenant)."""
    import pandas as pd

    from api.config import settings
    from api.services.storage import download_file
    from checks.frames import ParquetTable
    from sap.rfc import ExtractionMemoryError, require_memory
    from workers.dataset import parquet_name

    def load(table: str, columns: Optional[list[str]]) -> Optional[pd.DataFrame]:
        try:
            data = download_file(settings.minio_bucket_uploads, f"{prefix}{parquet_name(table)}")
        except Exception as e:  # ponytail: any storage miss reads the table in full; narrow once storage errors are typed
            logger.warning(f"Delta baseline {prefix}{parquet_name(table)}: {e}")
            return None
        stored = ParquetTable(data)
        wanted = [f"{table}.{c}" for c in columns] if columns is not None else \
            [c for c in stored.columns if c.startswith(f"{table}.")]
        if (columns is None and not wanted) or not set(wanted) <= set(stored.columns):
            return None
        try:
            require_memory(BASELINE_MEMORY_FACTOR * sum(stored.nbytes(c) for c in wanted), f"the delta baseline of {table}")
        except ExtractionMemoryError as e:
            logger.warning("%s; read in full instead", e)
            return None
        df = stored[wanted]
        del stored, data
        for c in df.columns:
            df[c] = df[c].astype("string[pyarrow]").fillna("")
        return df.rename(columns=lambda c: c.split(".", 1)[-1])

    return load


def wait_for_config(task: Task, session: Session, system_id: str) -> str:
    """'loaded' when the system has a completed config load; retry while a fresh load runs; else 'baseline'."""
    from api.services.config_pairing import config_basis

    basis = config_basis(session, system_id)
    if basis == "loading" and task.request.retries < CONFIG_WAIT_RETRIES:
        raise task.retry(countdown=CONFIG_WAIT_SECONDS, max_retries=CONFIG_WAIT_RETRIES)
    return "loaded" if basis == "loaded" else "baseline"


def _acquire_version_lock(version_id: str) -> bool:
    """One extraction per version, across worker restarts.

    ``run_extraction`` is declared ``acks_late=True, reject_on_worker_lost=True`` so that a crash
    does not silently lose a finished read. The cost is that the broker REQUEUES a task whose
    worker died, and a restart - every deploy - therefore re-runs an extraction that may already
    be hours in. Two concurrent extractions of the same version then compete: they double the SAP
    reads and, worse, each opens its own RFC sessions. Repeated logons against a strict SAP user
    lock it ("too many failed attempts"), which is exactly what happened on a pilot customer's sandbox.

    A Redis key per version makes the redelivered copy exit immediately instead. The TTL is the
    extraction limit, so a genuinely dead run frees the lock without operator action.
    """
    try:
        import redis  # type: ignore

        from workers.celery_app import celery_app
        url = celery_app.conf.broker_url
        if not url:
            return True
        client = _redis_client(redis.from_url, url)
        return bool(client.set(f"extract-lock:{version_id}", "1", nx=True, ex=EXTRACT_TIME_LIMIT))
    except Exception:
        return True  # never block an extraction because the lock backend is unavailable


# The system lock is refreshed on every progress update and expires an hour after the last one, so
# a dead run cannot block a retry for the whole extraction limit. A static TTL that long would mean
# a failed attempt locked the system out until tomorrow.
SYSTEM_LOCK_TTL = 3600


def _touch_system_lock(system_id: str) -> None:
    """Extend the system lock while the extraction is alive."""
    try:
        import redis  # type: ignore

        from workers.celery_app import celery_app
        url = celery_app.conf.broker_url
        if not url:
            return
        _redis_client(redis.from_url, url).expire(f"extract-lock:system:{system_id}", SYSTEM_LOCK_TTL)
    except Exception as e:  # a failed refresh must be visible: the lock lapses SYSTEM_LOCK_TTL after the last good one
        logger.warning("system lock for %s not refreshed: %s", system_id, e)


class JobCancelled(Exception):
    """The job was cancelled while the extraction was reading."""


def _raise_if_cancelled(tenant_id: str, job_id: str) -> None:
    """The cancel route frees the system lock, so a run the revoke missed must stop at its next progress report;
    reading on would put a second set of RFC sessions on the system once another download takes the lock."""
    if (jobs.get_job(tenant_id, job_id) or {}).get("status") == jobs.CANCELLED:
        raise JobCancelled(job_id)


def _acquire_system_lock(system_id: str, owner: str = "1") -> Optional[bool]:
    """One extraction per SYSTEM at a time, not merely per version.

    A version lock stops a redelivered copy of the same run, but every dispatch gets a fresh
    version_id - so two runs of the same object, or of two objects on one system, could overlap
    freely. With worker concurrency 4 and up to 4 RFC sessions per extraction (MERIDIAN_RFC_PARALLEL),
    that is up to 16 simultaneous sessions for one SAP user against a typical limit of 6. SAP
    refuses the surplus logons, and refused logons are how an account ends up locked - with no OOM
    and no retry anywhere in the picture, which is exactly the lock that could not be explained.

    Returns False when another extraction already holds this system. ``owner`` (the version id) is stored as the
    value so a release on behalf of one version never frees a system another version holds.
    Returns None when Redis cannot be reached: the lock fails closed, because without it nothing stops two runs
    logging on to one SAP system at once. With no broker configured at all (dev and tests) it is True.
    """
    try:
        import redis  # type: ignore

        from workers.celery_app import celery_app
        url = celery_app.conf.broker_url
        if not url:
            return True
        client = _redis_client(redis.from_url, url)
        return bool(client.set(f"extract-lock:system:{system_id}", owner, nx=True, ex=SYSTEM_LOCK_TTL))
    except Exception:
        logger.exception("system lock for %s could not be taken; refusing the extraction", system_id)
        return None


def _release_system_lock(system_id: Optional[str], version_id: Optional[str] = None) -> None:
    """Free the system (and the version) when the extraction ends, however it ends, so the next download need not
    wait out the TTL. Also called by the cancel route and the orphan reaper (workers/scheduler.py).

    The version lock goes too: a config-wait ``Retry`` leaves through here, and a version lock left behind made the
    retried copy exit as ``duplicate_ignored`` with its job stuck queued. A late redelivery of a finished run is
    stopped by the job-status check in ``run_extraction`` instead. With a ``version_id`` the system lock goes only
    when that version holds it, so cancelling a queued download never frees a system another run is reading."""
    try:
        import redis  # type: ignore

        from workers.celery_app import celery_app
        url = celery_app.conf.broker_url
        if not url:
            return
        client = _redis_client(redis.from_url, url)
        sys_key = f"extract-lock:system:{system_id}"
        # ponytail: get-then-delete, not atomic; the window is one round trip and a lost race only frees a lock
        # whose owner is already ending
        owned = system_id and (not version_id or client.get(sys_key) in (version_id.encode(), version_id))
        keys = ([sys_key] if owned else []) + ([f"extract-lock:{version_id}"] if version_id else [])
        if keys:
            client.delete(*keys)
    except Exception:
        pass


def discard_extraction(tenant_id: str, system_id: Optional[str], version_id: str) -> None:
    """Free the locks of a download that will not finish, and delete its parquet (cancel route, orphan reaper).
    Call only when no analysis_versions row exists for ``version_id``: once registered, the prefix is the version's
    dataset."""
    _release_system_lock(system_id, version_id)
    delete_staging(tenant_id, version_id)


def delete_staging(tenant_id: str, version_id: str) -> None:
    """Delete the staged parquet of a download that was never registered as a version."""
    try:
        from api.config import settings
        from api.services.storage import delete_prefix
        delete_prefix(settings.minio_bucket_uploads, f"staging/{tenant_id}/{version_id}/")
    except Exception as e:  # ponytail: a missed delete leaves orphan parquet for purge.py; retry if storage is flaky
        logger.warning("staged files of %s not deleted: %s", version_id, e)


SILENT_ZERO = ("SAP counts rows in this table but returned none: the user is most likely not authorised "
               "to read it (S_TABU_NAM / S_TABU_DIS)")


def mark_silent_zeros(coverage: list[dict]) -> int:
    """Mark tables read with 0 rows while SAP counts rows in them as not read.

    Some table readers return an empty result instead of an error when the user lacks table authorisation,
    so an empty table would otherwise look like an empty source. Returns how many were marked."""
    n = 0
    for c in coverage:
        if c.get("status") == "live" and not c.get("rows") and (c.get("source_rows") or 0) > 0 \
                and not c.get("window") and not c.get("delta"):
            c.update(status="not_read", complete=False, detail=SILENT_ZERO,
                     evidence={"status": "not_read", "reason": SILENT_ZERO})
            n += 1
    return n


def refused_reason(coverage: list[dict]) -> str | None:
    """One sentence naming how many data tables SAP refused and its first message; None when none was refused."""
    data = [c for c in coverage if c.get("purpose", "data") == "data" and c.get("table") != "CDHDR:delta"]
    failed = [c for c in data if c.get("status") in ("failed", "not_read")]
    if not failed:
        return None
    detail = str(failed[0].get("detail") or "").strip()[:200]
    return f"SAP refused {len(failed)} of {len(data)} tables" + (f": {detail}" if detail else "")


@celery_app.task(
    bind=True,
    name="workers.tasks.run_extraction.run_extraction",
    soft_time_limit=EXTRACT_TIME_LIMIT,
    time_limit=EXTRACT_TIME_LIMIT + 60,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_extraction(self, tenant_id, system_id, modules, include_config=True, sync_type="both",
                   scope=None, analyse=True, label=None, version_id=None, delta=False, purpose=None,
                   extract_target=None, history=None):
    """Download ``modules`` (business objects) from ``system_id`` into a new version.

    The version is stored as ``extracted`` with its objects, scope and per-object
    record counts; analysis runs now when ``analyse`` else on request
    (POST /api/v1/versions/{id}/analyse). Every download is a new version.
    Progress is reported to the job registry as job ``dl-<version_id>``
    (api/services/jobs.py); the caller may pre-register it as queued.
    ``delta`` re-reads only what SAP's change documents say changed since the previous version.
    ``purpose`` marks a download made for something other than data quality (process discovery): it is recorded on
    the version and the DQ side effects (module map, table profiles) are skipped.
    ``extract_target`` (api/services/extract_target.py) names the target system and templates; each template is
    filled from the stored run, and a failed fill is recorded on the job and never fails the extraction.
    ``history="full"`` downloads every record ever held, for loading into a new system
    (ConnectivityManager.extract); such a version is not analysed, since history rows repeat a business key.
    """
    if history:
        analyse = False
    if version_id:
        prior = jobs.get_job(tenant_id, f"dl-{version_id}")
        if prior and prior.get("status") not in jobs.ACTIVE:
            # Cancelled while queued, or a late redelivery of a run that already finished: nothing to do.
            return {"version_id": str(version_id), "status": prior.get("status")}
    if purpose is None and not history:
        # One SuccessFactors read already pulls every entity set, so a download of some SF objects
        # extracts and scores all of them: a subset left the other modules with no canonical tables
        # and no score (run 484e1f41 scored employee_central only). The licence trims the list below.
        from sap.extraction_plan import MODULES_BY_SYSTEM
        sf = MODULES_BY_SYSTEM["successfactors"]
        if any(m in sf for m in modules):
            modules = list(dict.fromkeys([*sf, *modules]))
    if purpose is None:  # a process-discovery download is licence-checked by its L1 before it is queued
        from api.middleware.licence import licensed_modules_of
        held = licensed_modules_of(modules)
        if not held:
            logger.warning("extraction of %s refused: the licence covers none of these modules", modules)
            if version_id:
                jobs.finish_job(tenant_id, f"dl-{version_id}", "failed",
                                error="The licence does not cover the requested objects")
            return {"version_id": str(version_id), "status": "not_licensed"}
        modules = held
    if version_id and not _acquire_version_lock(str(version_id)):
        logger.warning(
            "extraction for version %s is already running (redelivered after a restart); "
            "exiting rather than starting a second read of the same system", version_id)
        return {"version_id": str(version_id), "status": "duplicate_ignored"}
    held_system = _acquire_system_lock(str(system_id), str(version_id or "1"))
    if not held_system:
        logger.warning(
            "an extraction is already running against system %s; not starting a second one. "
            "Concurrent extractions multiply RFC sessions for one SAP user and SAP refuses the "
            "surplus logons, which locks the account.", system_id)
        if version_id:
            _release_system_lock(None, str(version_id))  # the version only; the system belongs to the other run
            jobs.finish_job(tenant_id, f"dl-{version_id}", "failed",
                            error="Another download is running on this system" if held_system is False
                            else "The download lock service (Redis) is unavailable; try again shortly")
        return {"version_id": str(version_id), "status": "system_busy" if held_system is False else "lock_unavailable"}

    try:
        return _extract(self, tenant_id, system_id, modules, include_config, sync_type, scope, analyse, label,
                        version_id, delta, purpose, extract_target, history)
    finally:
        _release_system_lock(str(system_id), str(version_id) if version_id else None)


def _extract(self, tenant_id, system_id, modules, include_config, sync_type, scope, analyse, label, version_id, delta,
             purpose, extract_target=None, history=None):
    """The extraction, with every SAP call it makes counted per interface (sap/interface_register.py) and stored
    against the run when it ends, however it ends: refusals and failures are evidence too."""
    from sap.interface_register import recording

    version_id = version_id or str(uuid.uuid4())
    with recording() as ledger:
        try:
            return _extract_run(self, tenant_id, system_id, modules, include_config, sync_type, scope, analyse, label,
                                version_id, delta, purpose, extract_target, history)
        finally:
            store_interface_calls(tenant_id, system_id, "extraction", version_id, ledger.rows())


def store_interface_calls(tenant_id: str, system_id, run_kind: str, run_id: str, rows: list[dict]) -> None:
    """Write a run's SAP interface calls (api/services/interface_ledger.py). Never fails the run it describes."""
    if not rows:
        return
    from api.services import interface_ledger

    try:
        with tenant_session(get_sync_engine(), tenant_id) as s:
            interface_ledger.store(s, tenant_id, str(system_id) if system_id else None, run_kind, run_id, rows)
            s.commit()
    except Exception as e:  # noqa: BLE001 - the ledger is evidence; losing it must not lose the extraction
        logger.warning("could not store the SAP interface calls of %s %s: %s", run_kind, run_id, e)


def _extract_run(self, tenant_id, system_id, modules, include_config, sync_type, scope, analyse, label, version_id,
                 delta, purpose, extract_target=None, history=None):
    """The extraction proper, run while the system lock is held."""
    from api.services.task_progress import publish_progress

    engine = get_sync_engine()
    if sync_type != "config":
        with tenant_session(engine, tenant_id) as s:
            config_basis = wait_for_config(self, s, system_id)  # raises Retry outside the task's try block
    else:
        config_basis = "loaded"
    version_id = version_id or str(uuid.uuid4())
    job_id = f"dl-{version_id}"
    prior_job = jobs.get_job(tenant_id, job_id)
    if prior_job is None:
        jobs.start_job(tenant_id, job_id, "extraction", label or ", ".join(modules), system_id=system_id,
                       modules=modules, version_id=version_id)
    # A resumed run (POST /connectivity/extract/{system}/resume/{job}) carries the tables an earlier run staged.
    # A job without one (every run before this change) reads everything, as before.
    checkpoint: dict[str, dict] = dict((prior_job or {}).get("checkpoint") or {})
    jobs.update_job(tenant_id, job_id, stage="connect", message="Connecting to the system")
    # the system page's download bar reads this per-system key; the Runs tab reads the job
    started = {"job_id": job_id, "label": label, "objects": modules,
               "started_at": datetime.now(timezone.utc).isoformat()}

    def progress(p: dict, ttl: int = EXTRACT_TIME_LIMIT + 60) -> None:
        _touch_system_lock(str(system_id))
        publish_progress(progress_key(system_id), {**started, "status": "running", **{k: v for k, v in p.items() if k != "tables"}}, ttl)

    progress({"step": "connecting", "percent": 0})
    try:
        with tenant_session(engine, tenant_id) as session:
            from api.services.connectivity_manager import ConnectivityManager

            manager = ConnectivityManager(session, tenant_id)
            if sync_type == "config":
                result = manager.sync_config(system_id, modules)
                jobs.finish_job(tenant_id, job_id, result=result)
                return result

            def _progress(p: dict) -> None:
                _raise_if_cancelled(tenant_id, job_id)
                progress({"step": "reading", **p})
                tables = p.get("tables") or []
                jobs.update_job(tenant_id, job_id, stage="read", tables=tables,
                                rows_done=sum(t["rows"] for t in tables), rows_total=sum(t["expected"] or 0 for t in tables),
                                message=f"Reading {p['table']}" if p.get("table") else "Reading tables")

            from api.config import settings
            from api.services.source_design import dictionary_for
            from api.services import snapshot_store
            from api.services.storage import upload_file
            from workers.dataset import parquet_name

            prefix = f"staging/{tenant_id}/{version_id}/"
            from api.services import delta_extraction
            baseline = delta_baseline(session, tenant_id, system_id, modules, scope) if delta else None
            # the previous extraction left row hashes: compare every table with it, read dated tables by change date
            compare = bool(baseline) and delta_extraction.hashes_exist(session, tenant_id, baseline["id"])
            hash_scope = delta_extraction.scope_key(scope)  # record_hashes are kept per system and scope
            changes: list = []
            stored_rows: dict[str, int] = {}
            activity: list[str] = []
            profiles: list[tuple[str, dict, list[dict]]] = []
            dictionary = dictionary_for(session, system_id)

            sealed: list = []  # SealedObject of everything this extraction stored (snapshot manifest)

            # process evidence (docs/phase2/W3-process-spec.md 5.3): derived key columns, value masking and the CDPOS
            # row cap, applied before the suppression filter and the upload; no other extraction is touched
            evidence = None
            if purpose == "process_evidence":
                from api.services.process_evidence.store import EvidenceStore
                evidence = EvidenceStore(tenant_id, dictionary)

            def _seal_table(table: str, data: bytes) -> None:
                """Digest the exact bytes just uploaded; nothing is read back."""
                if settings.snapshot_manifest:
                    sealed.append(snapshot_store.describe(table, "table", f"{prefix}{parquet_name(table)}", data))

            def store(table: str, df, entry: dict) -> None:
                """One data table, straight to the bundle: the frame is dropped once uploaded."""
                if evidence is not None:
                    df = evidence.prepare(table, df, entry)
                    if df is None:  # refused: not stored, the coverage entry says why
                        return
                if not hasattr(df, "memory_usage"):  # the pages of one SF set, never held whole
                    return _store_pages(table, df, entry)
                # Refuse a write that would risk an OOM kill: SIGKILL cannot be caught, so the
                # SAP sessions would be left dangling and SAP would lock the user.
                #
                # Only the ADDITIONAL allocation counts here. The frame is already resident, so
                # MemAvailable excludes it - checking the whole frame against current availability
                # can only ever fail for a large table, and did: MARC's read completed with all
                # 18,333,093 rows, then "needs about 17.1 GB and only 14.7 GB is available" refused
                # it, when 17.1 + 14.7 was simply the box's total. The write itself converts one
                # column at a time, so what it actually needs is a few columns' worth of headroom.
                from sap.rfc import require_memory
                from api.services import suppression  # erased record keys never come back (D-27)
                df, _dropped = suppression.filter_frame(tenant_id, df)
                suppression.record_dropped(tenant_id, _dropped)
                _frame = int(df.memory_usage(deep=True).sum())
                _per_col = _frame // max(len(df.columns), 1)
                require_memory(_per_col * 4, f"storing {table}")

                buf = io.BytesIO()
                # arrow-backed strings, converted ONE COLUMN AT A TIME.
                #
                # `df.astype("string[pyarrow]")` builds a second copy of the whole frame before
                # writing. For MARC that is the difference between a ~18 GB peak and ~36 GB, and
                # 36 GB is an OOM kill on a 30 GB box: the read itself succeeded (all 18,333,093
                # rows) and the worker was killed by the kernel during the write, which is exactly
                # how the material_master baseline kept dying at the very end.
                for _col in df.columns:
                    if df[_col].dtype != "string[pyarrow]":
                        df[_col] = df[_col].astype("string[pyarrow]")
                df.to_parquet(buf, index=False)
                # Upload failure fails the extraction — never report success
                # for data the checks cannot read.
                data = buf.getvalue()
                upload_file(settings.minio_bucket_uploads, f"{prefix}{parquet_name(table)}", data, suppress=False)
                _seal_table(table, data)
                del buf, data
                _after_store(table, df, entry)

            def _store_pages(table: str, pages, entry: dict) -> None:
                """A table that arrives as an iterator of frames, written one row group a frame."""
                from checks.frames import ParquetTable
                data = write_chunks(tenant_id, pages)
                if evidence is not None and evidence.refused(table):
                    return
                upload_file(settings.minio_bucket_uploads, f"{prefix}{parquet_name(table)}", data, suppress=False)
                _seal_table(table, data)
                _after_store(table, ParquetTable(data), entry)

            def _after_store(table: str, df, entry: dict) -> None:
                # ponytail: delta row_hashes decodes the key columns of the whole table (capped by HASH_ROW_LIMIT)
                # a resumed set's hashes are already this version's: its change counts come from the checkpoint
                counted = (checkpoint.get(table) or {}).get("change") if entry.get("resumed") else None
                stored_rows[table] = len(df)
                # the checkpoint a resume skips by: the parquet is uploaded, so the table need not be read again
                checkpoint[table] = {"rows": len(df), "path": f"{prefix}{parquet_name(table)}",
                                     "entry": {k: v for k, v in entry.items() if k != "resumed"}}
                jobs.update_job(tenant_id, job_id, checkpoint=checkpoint)
                if (d := latest_activity({table: df})) is not None:
                    activity.append(d)
                if not purpose:
                    profiles.append(_profile(session, tenant_id, system_id, version_id, modules, table, df, entry,
                                             dictionary))
                jobs.update_job(tenant_id, job_id, stage="read", rows_done=sum(stored_rows.values()),
                                message=f"Stored {table}")
                if delta and not purpose and counted:
                    changes.append(delta_extraction.TableChange(**counted))
                    checkpoint[table]["change"] = counted
                elif delta and not purpose:  # the per-table change log; hashes kept for the next delta
                    t_dict = dictionary.table(table) if dictionary is not None else None
                    key_cols = [f"{table}.{k}" for k in (getattr(t_dict, "keys", None) or []) if f"{table}.{k}" in df.columns]
                    obj = next((m for m in entry.get("modules", ()) if m in modules), modules[0])
                    change, keys = delta_extraction.track_table(session, tenant_id, version_id, obj, table, df,
                                                                key_cols, entry, compare, str(system_id), hash_scope)
                    changes.append(change)
                    if keys is not None and len(keys) and settings.snapshot_manifest:
                        sealed.append(store_side_object(tenant_id, version_id, "delta", table,
                                                        delta_set_bytes([c.split(".")[-1] for c in key_cols], keys)))
                    elif (keys is None and change.rows_total > delta_extraction.HASH_ROW_LIMIT and key_cols and baseline
                          and settings.snapshot_manifest):
                        # a table too large for the hash comparison: compared in DuckDB against the baseline's sealed
                        # copy, and its delta set built now because the manifest cannot take an object after the seal
                        # (docs/phase2/W5-scale-aletheia-spec.md section 7.1)
                        res = _columnar_delta(session, tenant_id, version_id, baseline["id"], table,
                                              [c.split(".")[-1] for c in key_cols], f"{prefix}{parquet_name(table)}")
                        if res.get("inserted") is not None:
                            change.inserted, change.updated, change.deleted = res["inserted"], res["updated"], res["deleted"]
                            change.unchanged = max(res["rows"] - res["inserted"] - res["updated"], 0)
                            change.method = "columnar"
                            sealed.append(res["object"])
                    session.commit()
                    checkpoint[table]["change"] = dataclasses.asdict(change)
                    jobs.update_job(tenant_id, job_id, checkpoint=checkpoint)
                    jobs.update_job(tenant_id, job_id, stage="read", rows_done=sum(stored_rows.values()),
                                    rows_read=sum(c.rows_read for c in changes),
                                    rows_changed=sum(c.changed or 0 for c in changes),
                                    message=f"Stored {table}: {change.rows_read:,} read"
                                            + (f", {change.changed:,} changed" if change.changed is not None else ""))

            from api.services.connectivity_manager import DeltaRequest

            dplan = delta_plan(baseline, datetime.now(timezone.utc), DELTA_FULL_DAYS) if delta else None
            request = DeltaRequest(dplan[0], baseline_loader(str(baseline["dataset_path"])), by_change_date=compare,
                                   watermarks=delta_extraction.sf_watermarks(baseline.get("coverage"))) \
                if dplan and baseline else None
            # an ABAP delta records per-table changes as it reads, so it is never resumed part-way; an SF delta resumes
            # by set: a stored set's checkpoint keeps its watermark and its change counts
            from sap.extraction_plan import MODULES_BY_SYSTEM
            sf = set(modules) <= set(MODULES_BY_SYSTEM["successfactors"])  # SF modules belong to no other system
            skip = {} if delta and not sf else staged_tables(checkpoint, settings.minio_bucket_uploads)
            if skip:
                logger.info("extraction %s resumes: %d tables already staged", version_id, len(skip))
                jobs.update_job(tenant_id, job_id, message=f"Resuming: {len(skip)} tables already stored")
            frames, coverage = manager.extract(system_id, modules, scope=scope, progress=_progress, sink=store,
                                               delta=request, **({"history": history} if history else {}),
                                               **({"skip": skip} if skip else {}))
            if silent := mark_silent_zeros(coverage):
                logger.warning("extraction %s: %d tables returned 0 rows although SAP counts rows", version_id, silent)
            # tables staged by the earlier run: profile and count them from their parquet, as if just read
            from api.services.storage import download_file
            from checks.frames import ParquetTable
            for c in coverage:
                if c.get("resumed"):
                    data = download_file(settings.minio_bucket_uploads, checkpoint[c["table"]]["path"])
                    _seal_table(c["table"], data)  # hashed from the bytes read back, as the profile is
                    _after_store(c["table"], ParquetTable(data), c)
                    del data
            if request is not None and settings.snapshot_manifest and (cd := changedocs_bytes(request.changedocs)):
                sealed.append(store_side_object(tenant_id, version_id, "changedocs", "CDHDR", cd))
                if cp := changedocs_bytes(request.cdpos):
                    sealed.append(store_side_object(tenant_id, version_id, "changedocs", "CDPOS", cp))
            fell_back = request is None or any(c["table"] == "CDHDR:delta" and c["status"] == "delta_fallback"
                                               for c in coverage)
            delta_meta = {"full_at": started["started_at"]} if fell_back else \
                {"baseline_version_id": baseline["id"], "since": dplan[0], "full_at": dplan[1]}
            if request is not None and request.cdpos_state.get("partial"):
                delta_meta["cdpos_partial"] = True  # read by the source edit guard
            progress({"step": "saving", "percent": 99})
            jobs.update_job(tenant_id, job_id, stage="store", message="Storing data")
            # refresh the live configuration the value rules compare against
            from workers.tasks.run_discovery import _store_config
            for c in coverage:
                if c.get("purpose") == "config" and c["table"] in frames:
                    df = frames[c["table"]]
                    _store_config(session, tenant_id, system_id, "*", c["table"],
                                  df.rename(columns=lambda x: x.split(".", 1)[-1]).to_dict(orient="records"))
            # non-ABAP connectors return their data tables in frames: store them the same way
            for c in coverage:
                if c["status"] == "live" and c.get("purpose", "data") == "data" and c["table"] in frames \
                        and c["table"] not in stored_rows:
                    store(c["table"], frames.pop(c["table"]), c)
            if not stored_rows and scope_is_empty(coverage):
                if not purpose:
                    _mark_modules(session, tenant_id, system_id, modules, "empty", 0)
                progress({"status": "complete", "percent": 100, "rows": 0}, 300)
                jobs.finish_job(tenant_id, job_id, result={"coverage": coverage, "empty": True},
                                message="0 rows in scope", rows_done=0)
                logger.info(f"Extraction from {system_id}: 0 rows in scope: {coverage}")
                return {"status": "empty", "coverage": coverage}
            refused = refused_reason(coverage)
            if not stored_rows or (refused and not any(stored_rows.values())):
                # nothing read, or only empty tables while the rest were refused: a failure, not "0 rows in scope"
                error = refused or "No data table could be read"
                if not purpose:
                    _mark_modules(session, tenant_id, system_id, modules, "failed", 0)
                progress({"status": "failed", "error": error}, 3600)
                jobs.finish_job(tenant_id, job_id, "failed", error=error, result={"coverage": coverage})
                logger.error(f"Extraction from {system_id} produced no data tables: {coverage}")
                return {"status": "failed", "coverage": coverage}
            jobs.update_job(tenant_id, job_id, stage="register", message="Registering version")

            from checks.frames import _graph
            anchors = _graph()[1]
            object_rows = {m: stored_rows[anchors[m]] for m in modules if anchors.get(m) in stored_rows}
            total_rows = int(sum(stored_rows.values()))
            # Number this run within its lineage and point at the run it repeats, so two runs of the
            # same objects are distinguishable in the picker ("run 2", "re-run of run 1") instead of
            # only by their timestamps (migration 093).
            session.execute(
                text("""
                    INSERT INTO analysis_versions
                        (id, tenant_id, status, label, metadata, run_number, parent_version_id, extract_target)
                    SELECT :vid, :tid, :st, :label, CAST(:meta AS jsonb),
                           COALESCE((SELECT max(run_number) FROM analysis_versions
                                      WHERE tenant_id = CAST(:tid AS uuid)
                                        AND COALESCE(metadata->>'system_id', 'upload')
                                            = COALESCE(:sysid, 'upload')), 0) + 1,
                           (SELECT id FROM analysis_versions
                             WHERE tenant_id = CAST(:tid AS uuid)
                               AND COALESCE(metadata->>'system_id', 'upload')
                                   = COALESCE(:sysid, 'upload')
                               AND COALESCE(metadata->'modules', '[]'::jsonb)
                                   = CAST(:mods AS jsonb)
                             ORDER BY run_at DESC, id DESC LIMIT 1),
                           CAST(:xt AS jsonb)
                """),
                {"vid": version_id, "tid": tenant_id, "st": "pending" if analyse else "extracted",
                 "label": label, "sysid": system_id, "mods": json.dumps(modules),
                 "xt": json.dumps(extract_target) if extract_target else None,
                 "meta": json.dumps({
                    "modules": modules, "source": "extraction", "trigger": "manual", "system_id": system_id,
                    "config_basis": config_basis,
                    "scope": scope or {}, **({"purpose": purpose} if purpose else {}),
                    **({"history": history} if history else {}),
                    "started_at": started["started_at"],
                    "downloaded_at": datetime.now(timezone.utc).isoformat(),
                    "latest_activity": max(activity) if activity else None,
                    # SAP system-local time vs UTC; None = unknown (checks treat it as 0)
                    "sap_utc_offset_seconds": getattr(manager, "sap_utc_offset_seconds", None),
                    "dataset_path": prefix, "object_rows": object_rows,
                    "coverage": coverage, "row_count": total_rows,
                    # SF: count and SF status of every entity set, read before the data (sap/sf_preflight.py)
                    **({"sf_preflight": manager.sf_preflight} if getattr(manager, "sf_preflight", None) else {}),
                    # SF: calls per API budget, seconds waited for room and 429s of this run (sap/successfactors.py)
                    **({"sf_rate_budget": manager.sf_rate_usage}
                       if isinstance(getattr(manager, "sf_rate_usage", None), dict) else {}),
                    "delta": delta_meta,
                    # every data table read completely (row count reconciled, no truncation, no paging drift)
                    "extraction_complete": all(c.get("complete", True) for c in coverage if c["status"] == "live")
                                           and not any(c["status"] == "failed" for c in coverage),
                    # tables capped at MERIDIAN_EXTRACT_MAX_ROWS or with a capped slice: checks ran on part of them
                    "truncated_tables": truncated_tables(coverage),
                })},
            )
            session.commit()

            if settings.snapshot_manifest:
                _seal(session, tenant_id, version_id, system_id, sealed, fell_back, baseline, jobs, job_id)
            if delta and not purpose and not fell_back:
                _send_source_guard(tenant_id, version_id)
                _send_record_contracts(tenant_id, version_id)

            if changes:  # the version row exists now
                delta_extraction.record_changes(session, tenant_id, version_id, changes)
                session.commit()
            failed = {c["table"] for c in coverage if c["status"] == "failed" or c.get("complete") is False}
            if not purpose:
                _mark_modules(session, tenant_id, system_id, modules, "partial" if failed else "success", total_rows)
                jobs.update_job(tenant_id, job_id, stage="register", message="Recording table profiles")
                _store_profiles(session, tenant_id, system_id, version_id, profiles)
            if extract_target:
                jobs.update_job(tenant_id, job_id, stage="register", message="Filling the assigned templates")
                from api.services.extract_target import autofill
                try:
                    extract_target = autofill(session, tenant_id, version_id, extract_target,
                                              delta=not fell_back)
                except Exception as e:  # noqa: BLE001 - never fail a stored extraction over a fill
                    logger.warning("auto-fill of %s failed: %s", version_id, e)
                jobs.update_job(tenant_id, job_id, extract_target=extract_target)

        progress({"status": "complete", "percent": 100, "version_id": version_id}, 300)
        if analyse:
            from workers.tasks.run_checks import run_checks
            jobs.start_job(tenant_id, version_id, "analysis", label or ", ".join(modules), status="queued",
                           progress_key=version_id, system_id=system_id, version_id=version_id,
                           started_by=(jobs.get_job(tenant_id, job_id) or {}).get("started_by"))
            run_checks.delay(version_id, tenant_id, prefix)
        jobs.finish_job(tenant_id, job_id, result={"version_id": version_id, "coverage": coverage,
                                                   "analysis": "queued" if analyse else "on_request"},
                        message=("Download complete: 0 rows in scope" if not total_rows else "Download complete")
                                + (" — analysis queued" if analyse else ""))
        logger.info(f"Extraction {version_id}: {len(stored_rows)} tables, analysis {'enqueued' if analyse else 'on request'}")
        return {"status": "success", "version_id": version_id, "coverage": coverage}

    except JobCancelled:
        logger.warning("extraction %s cancelled; stopped reading", version_id)
        progress({"status": jobs.CANCELLED}, 3600)
        return {"version_id": version_id, "status": jobs.CANCELLED}
    except SoftTimeLimitExceeded:
        logger.error("Extraction task timed out")
        progress({"status": "failed", "error": f"Timed out after {EXTRACT_TIME_LIMIT // 60} minutes"}, 3600)
        _mark_failed(engine, tenant_id, system_id, modules, purpose)
        jobs.finish_job(tenant_id, job_id, "failed", error="Timed out")
        return {"status": "failed", "error": "timeout"}
    except Exception as e:
        progress({"status": "failed", "error": str(e)[:300]}, 3600)
        _mark_failed(engine, tenant_id, system_id, modules, purpose)
        jobs.finish_job(tenant_id, job_id, "failed", error=str(e) or e.__class__.__name__)
        raise


def _seal(session, tenant_id, version_id, system_id, sealed: list, fell_back: bool, baseline, jobs_, job_id) -> None:
    """Seal the manifest of the version just registered. A failure leaves the version usable: it is logged, noted on
    the job, and the nightly back-fill (workers/tasks/snapshots.nightly) seals it from its stored objects."""
    from api.services import snapshot_store

    try:
        snapshot_store.seal(session, tenant_id, version_id, sealed, system_id=system_id,
                            extraction_mode="full" if fell_back or not baseline else "delta",
                            baseline_version_id=None if fell_back or not baseline else baseline["id"])
    except Exception as e:  # noqa: BLE001 - the data is stored and the checks can run; sealing is retried nightly
        session.rollback()
        logger.error("snapshot manifest of %s not sealed (the nightly back-fill retries): %s", version_id, e,
                     exc_info=True)
        jobs_.update_job(tenant_id, job_id, message="Stored, but the snapshot manifest could not be sealed; "
                                                    "it is retried tonight")


def _send_source_guard(tenant_id, version_id) -> None:
    """Hand the delta to lane C's source edit guard by task name, never by import. Best effort."""
    try:
        celery_app.send_task("workers.tasks.decision_guard.run_source_guard", args=[str(tenant_id), str(version_id)])
    except Exception as e:  # noqa: BLE001 - a broker hiccup must not fail a stored extraction
        logger.warning("source guard of %s not queued: %s", version_id, e)


def _columnar_delta(session, tenant_id, version_id, baseline_id, table, key_fields, object_key) -> dict:
    """``delta_extraction.diff_columnar``; a failure leaves the table not compared and costs the extraction nothing."""
    from api.services import delta_extraction

    try:
        return delta_extraction.diff_columnar(session, tenant_id, version_id, baseline_id, table, key_fields,
                                              new_object_key=object_key)
    except Exception as e:  # noqa: BLE001 - the table is then reported as not compared, never as unchanged
        session.rollback()
        logger.warning("columnar delta of %s in %s failed: %s", table, version_id, e)
        return {"inserted": None, "object": None, "reason": str(e)[:200]}


def _send_record_contracts(tenant_id, version_id) -> None:
    """Hand the delta to the record contract evaluation by task name, never by import. Best effort."""
    try:
        celery_app.send_task("workers.tasks.record_contracts.evaluate", args=[str(tenant_id), str(version_id)])
    except Exception as e:  # noqa: BLE001 - a broker hiccup must not fail a stored extraction
        logger.warning("record contracts of %s not queued: %s", version_id, e)


def _mark_failed(engine, tenant_id, system_id, modules, purpose) -> None:
    """Record a failed run on the module map, keeping the stored row counts. Best effort."""
    if purpose:
        return
    try:
        with Session(engine) as session:
            session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
            _mark_modules(session, tenant_id, system_id, modules, "failed", None)
    except Exception as e:  # noqa: BLE001 - never mask the original failure
        logger.warning("module map not marked failed for %s: %s", system_id, e)


def staged_tables(checkpoint: dict[str, dict], bucket: str) -> dict[str, dict]:
    """The checkpoint entries whose parquet is still in storage, as ``{TABLE: coverage entry}``.

    A missing or empty object (purged after the resume window, or never finished) is read again."""
    from api.services.storage import object_size

    out: dict[str, dict] = {}
    for table, cp in (checkpoint or {}).items():
        path, entry = cp.get("path"), cp.get("entry")
        if not path or not isinstance(entry, dict):
            continue
        try:
            size = object_size(bucket, path)
        except Exception as e:  # noqa: BLE001 - storage unreadable: read the table again rather than trust it
            logger.warning("checkpoint of %s not verified, reading it again: %s", table, e)
            continue
        if size:
            out[table] = entry
    return out


def scope_is_empty(coverage: list[dict]) -> bool:
    """Every data table was read and returned 0 rows: the scope is empty, which is complete, not a failed read."""
    data = [c for c in coverage if c.get("purpose", "data") == "data"]
    return bool(data) and all(c["status"] == "live" and not c.get("rows") for c in data)


def truncated_tables(coverage: list[dict]) -> list[str]:
    """Tables capped at MERIDIAN_EXTRACT_MAX_ROWS, or with a capped slice: the checks ran on part of them."""
    return [c["table"] for c in coverage if c["status"] == "live" and (c.get("truncated") or c.get("truncated_slices"))]


def _mark_modules(session, tenant_id, system_id, modules, status, rows: Optional[int]) -> None:
    """``rows=None`` keeps the stored count (a failed run read nothing it can vouch for)."""
    for module in modules:
        session.execute(
            text("""
                INSERT INTO system_module_map (id, tenant_id, system_id, module, last_synced_at,
                                               last_sync_status, row_count, config_synced)
                VALUES (gen_random_uuid(), :tid, :sid, :mod, now(), :st, COALESCE(CAST(:cnt AS integer), 0), true)
                ON CONFLICT (tenant_id, system_id, module)
                DO UPDATE SET last_synced_at = now(), last_sync_status = :st,
                              row_count = COALESCE(CAST(:cnt AS integer), system_module_map.row_count)
            """),
            {"tid": tenant_id, "sid": system_id, "mod": module, "st": status, "cnt": rows},
        )
    session.commit()


_FINDING_SQL = text("""
    INSERT INTO findings (id, version_id, tenant_id, module, check_id, severity, dimension,
                          affected_count, total_count, pass_rate, details, finding_type)
    VALUES (gen_random_uuid(), :vid, :tid, :module, :check_id, :severity, :dimension,
            :affected, :total, NULL, CAST(:details AS jsonb), 'anomaly')
    ON CONFLICT (version_id, check_id, tenant_id) DO UPDATE SET
        module = EXCLUDED.module, severity = EXCLUDED.severity, dimension = EXCLUDED.dimension,
        affected_count = EXCLUDED.affected_count, total_count = EXCLUDED.total_count,
        details = EXCLUDED.details, finding_type = 'anomaly'
""")


def _profile(session, tenant_id, system_id, version_id, modules, table, df, entry, dictionary) -> tuple[str, dict, list[dict]]:
    """Profile one data table while its frame is still in memory (checks/anomaly.py)
    and compute its deviations from the system's previous extractions. Returns the
    profile and the finding rows; nothing is written here because table_profiles
    references the version row, which does not exist until every table is stored.
    Best effort: a failure here never fails the download."""
    from checks import anomaly

    try:
        profile = {**anomaly.profile_table(df, table, dictionary),
                   "window": entry.get("window"), "truncated": bool(entry.get("truncated"))}
        history = session.execute(text("""
            SELECT profile FROM table_profiles
             WHERE tenant_id = :tid AND system_id = :sid AND table_name = :t AND version_id <> :vid
             ORDER BY created_at DESC LIMIT :n
        """), {"tid": tenant_id, "sid": system_id, "t": table, "vid": version_id,
               "n": anomaly.HISTORY}).scalars().all()[::-1]
        module = next((m for m in entry.get("modules", ()) if m in modules), modules[0])
        rows = [{"vid": version_id, "tid": tenant_id, "module": module, "check_id": anomaly.check_id(a),
                 "severity": a["severity"], "dimension": a["dimension"], "affected": a["affected"],
                 "total": a["total"], "details": json.dumps({k: a[k] for k in (
                     "message", "metric", "table", "field", "expected", "observed", "samples")})}
                for a in anomaly.detect(table, profile, history, df, dictionary)]
        return table, profile, rows
    except Exception as e:
        logger.warning(f"Extraction {version_id}: profiling {table} failed: {e}", exc_info=True)
        return table, {"rows": int(len(df)), "columns": {}}, []


def _store_profiles(session, tenant_id, system_id, version_id, profiles) -> None:
    """Store each table's profile as the next runs' baseline and its deviations as
    findings of type 'anomaly'. Best effort: a failure here never fails the download."""
    try:
        found = 0
        for table, profile, rows in profiles:
            session.execute(text("""
                INSERT INTO table_profiles (tenant_id, version_id, system_id, table_name, row_count, profile)
                VALUES (:tid, :vid, :sid, :t, :rows, CAST(:p AS jsonb))
                ON CONFLICT (version_id, table_name) DO UPDATE SET row_count = EXCLUDED.row_count,
                                                                   profile = EXCLUDED.profile
            """), {"tid": tenant_id, "vid": version_id, "sid": system_id, "t": table,
                   "rows": profile["rows"], "p": json.dumps(profile)})
            if rows:
                session.execute(_FINDING_SQL, rows)
            found += len(rows)
            session.commit()  # per table: a later failure keeps what is done
        logger.info(f"Extraction {version_id}: {len(profiles)} tables profiled, {found} anomalies")
    except Exception as e:
        session.rollback()
        logger.warning(f"Extraction {version_id}: anomaly detection failed: {e}", exc_info=True)
