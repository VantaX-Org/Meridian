"""Process evidence snapshot: one kept extraction of change documents, documents and open items per system.

docs/phase2/W3-process-spec.md section 5. A run is one ``process_evidence_runs`` row, one sealed Wave 1 snapshot
(``analysis_versions.metadata.purpose = 'process_evidence'``, never analysable as a data quality run) and the
aggregate rows the build stages write. The extraction is the ordinary run_extraction task with an evidence store
hook (``store.py``); the build is ``workers.tasks.process_evidence.build_evidence``.

All functions here take a sync SQLAlchemy session (routes call them through ``AsyncSession.run_sync``).
"""
from __future__ import annotations

import logging
import uuid
from datetime import date, datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import text

logger = logging.getLogger("meridian.process_evidence")

EVIDENCE_MODULE = "process_evidence"
PURPOSE = "process_evidence"
SYSTEM_TYPES = ("ecc", "s4hana_onprem")

# (stage name, "module:function"). Each function is ``build(con, session, run: dict) -> dict`` and deletes its own rows
# of the run first (spec section 5.5, 14). Order matters: field_usage reads field_actions, dormant reads open_documents.
STAGES: tuple[tuple[str, str], ...] = (
    ("field_actions", "api.services.process_discovery.field_actions:build"),
    ("field_usage", "api.services.field_usage:build"),
    ("open_documents", "api.services.blast:build"),
    ("fix_after_create", "api.services.fix_mining:build_patterns"),
    ("dormant", "api.services.pruning:build"),
    ("value_behaviour", "api.services.value_behaviour:build"),
)

# Fixed sentences: exception text can carry SQL and bound values, so it is logged, never stored.
ERR_EXTRACTION = "The extraction produced no data."
ERR_STOPPED = "Run stopped before it finished."
ERR_DISPATCH = "Could not queue the evidence job."
ERR_STAGE = "This stage failed; see the worker log."
ERR_NOT_READ = "The table could not be read from the system."

RUN_COLS = ("id::text AS id, tenant_id::text AS tenant_id, system_id::text AS system_id, version_id::text AS version_id, "
            "status, changedoc_from, doc_from, evidence_date, values_mode, coverage, stages, manifest_sha256, error, "
            "requested_by::text AS requested_by, requested_by_label, created_at, started_at, finished_at")


class EvidenceError(Exception):
    """A refusal the route turns into a 4xx or 5xx. ``status`` is the HTTP code."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message, self.status = message, status


class EvidenceDisabled(EvidenceError):
    def __init__(self) -> None:
        super().__init__("Process evidence is switched off (MERIDIAN_PROCESS_EVIDENCE).", 503)


class EvidenceBusy(EvidenceError):
    def __init__(self) -> None:
        super().__init__("A run or extraction is already active for this system.", 409)


class EvidenceUnavailable(EvidenceError):
    def __init__(self, message: str = "Job queue unavailable") -> None:
        super().__init__(message, 503)


class UnsupportedSystem(EvidenceError):
    def __init__(self) -> None:
        super().__init__("Process evidence is read from an ECC or S/4HANA on premise system.", 422)


def _run(row) -> dict:
    d = dict(row._mapping if hasattr(row, "_mapping") else row)
    for k in ("coverage", "stages"):
        if isinstance(d.get(k), str):
            import json
            d[k] = json.loads(d[k])
    return d


def get_run(session, tenant_id: str, run_id: str) -> dict | None:
    row = session.execute(text(f"SELECT {RUN_COLS} FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
                               "AND id = CAST(:r AS uuid)"), {"t": str(tenant_id), "r": str(run_id)}).fetchone()
    return _run(row) if row else None


def list_runs(session, tenant_id: str, system_id: str, limit: int = 50) -> list[dict]:
    rows = session.execute(text(
        f"SELECT {RUN_COLS} FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = CAST(:s AS uuid) ORDER BY created_at DESC, id LIMIT :n"),
        {"t": str(tenant_id), "s": str(system_id), "n": limit}).fetchall()
    return [_run(r) for r in rows]


def current(session, tenant_id: str, system_id: str) -> dict | None:
    """The newest run of the system with status done or partial."""
    row = session.execute(text(
        f"SELECT {RUN_COLS} FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = CAST(:s AS uuid) AND status IN ('done', 'partial') "
        "ORDER BY finished_at DESC NULLS LAST, id LIMIT 1"), {"t": str(tenant_id), "s": str(system_id)}).fetchone()
    return _run(row) if row else None


def coverage(session, tenant_id: str, run_id: str) -> dict[str, dict]:
    run = get_run(session, tenant_id, run_id)
    return dict((run or {}).get("coverage") or {})


def age_days(run: dict | None, today: date | None = None) -> int | None:
    d = (run or {}).get("evidence_date")
    if d is None:
        return None
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return ((today or date.today()) - d).days


def is_stale(run: dict | None, max_age_days: int) -> bool:
    """No run, or evidence older than ``max_age_days``: every answer that needs it says unknown."""
    age = age_days(run)
    return age is None or age > max_age_days


def views(con, session, run: dict, tables: list[str]) -> dict[str, str]:
    """table -> DuckDB view over the snapshot; a table that was not read is absent."""
    from api.services import columnar

    cov = run.get("coverage") or {}
    out: dict[str, str] = {}
    for t in tables:
        if (cov.get(t) or {}).get("status") in ("not_read", "not_licensed", "not_in_dictionary"):
            continue
        try:
            out[t] = columnar.table_view(con, session, str(run["tenant_id"]), str(run["version_id"]), t,
                                         view=f"ev_{t.lower()}")
        except LookupError:
            continue
    return out


_MASTER_SQL = text("""
SELECT v.id::text FROM analysis_versions v
  JOIN snapshot_manifests m ON m.tenant_id = v.tenant_id AND m.version_id = v.id
  JOIN snapshot_objects o ON o.manifest_id = m.id AND o.kind = 'table' AND o.table_name = :tbl
 WHERE v.tenant_id = CAST(:t AS uuid) AND v.metadata->>'system_id' = :s
   AND COALESCE(v.metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
   AND NOT EXISTS (SELECT 1 FROM snapshot_events e WHERE e.manifest_id = m.id AND e.event = 'purged')
 ORDER BY v.run_at DESC NULLS LAST, v.id LIMIT 1""")


def master_view(con, session, tenant_id: str, system_id: str, table: str,
                columns: list[str]) -> tuple[str, str] | None:
    """The newest sealed data quality snapshot holding the table: (view, version_id)."""
    from api.services import columnar

    row = session.execute(_MASTER_SQL, {"t": str(tenant_id), "s": str(system_id), "tbl": table}).fetchone()
    if row is None:
        return None
    try:
        return columnar.table_view(con, session, str(tenant_id), row[0], table, columns=columns,
                                   view=f"mdq_{table.lower()}"), row[0]
    except LookupError:
        return None


_MANDT = 3
_TABKEY_MAX = 70


def tabkey_split(table: str, tabkey: str, dictionary) -> dict[str, str] | None:
    """CDPOS.TABKEY split by DDIC key lengths (client first, then the keys in order); None when they do not add up:
    a key field the dictionary does not know, keys longer than the 70 characters of TABKEY, or a TABKEY longer than
    its keys. SAP drops trailing blanks of the last field, so a shorter TABKEY is padded."""
    t = dictionary.table(table) if dictionary is not None else None
    if t is None or not t.keys:
        return None
    lengths = []
    for k in t.keys:
        f = t.fields.get(k)
        if f is None or not f.length:
            return None
        lengths.append(int(f.length))
    total = sum(lengths)
    if _MANDT + total > _TABKEY_MAX or len(tabkey.rstrip()) > _MANDT + total:
        return None
    body = tabkey.ljust(_MANDT + total)[_MANDT:]
    out, pos = {}, 0
    for k, n in zip(t.keys, lengths):
        out[k] = body[pos:pos + n].rstrip()
        pos += n
    return out


def prune(session, tenant_id: str, system_id: str, keep: int) -> int:
    """Purge older evidence versions (purge.purge_version) and their runs; returns how many versions went. The newest
    ``keep`` runs with status done or partial stay. A failed run older than three days goes too."""
    from api.services.purge import Actor, VersionNotFound, purge_version

    p = {"t": str(tenant_id), "s": str(system_id)}
    rows = session.execute(text(
        "SELECT id::text, version_id::text, status FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = CAST(:s AS uuid) ORDER BY created_at DESC, id"), p).fetchall()
    kept, doomed = 0, []
    for rid, vid, status in rows:
        if status in ("done", "partial"):
            kept += 1
            if kept > max(int(keep), 0):
                doomed.append((rid, vid))
        elif status == "failed":
            old = session.execute(text("SELECT created_at < now() - interval '3 days' FROM process_evidence_runs "
                                       "WHERE id = CAST(:r AS uuid)"), {"r": rid}).scalar()
            if old:
                doomed.append((rid, vid))
    actor = Actor(method="TASK", path="workers.tasks.process_evidence.prune_evidence")
    purged = 0
    for rid, vid in doomed:
        try:
            if vid:
                r = purge_version(session, str(tenant_id), vid, dry_run=False, actor=actor, force=True,
                                  source="nightly")
                if r.get("blocked_reason"):  # a legal hold: keep the run row, count nothing
                    continue
                purged += 1
        except VersionNotFound:
            pass
        session.execute(text("DELETE FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id = CAST(:r AS uuid)"), {"t": str(tenant_id), "r": rid})
        session.commit()
    return purged


def _system_type(session, tenant_id: str, system_id: str) -> str | None:
    return session.execute(text("SELECT system_type FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
                                "AND id = CAST(:s AS uuid)"), {"t": str(tenant_id), "s": str(system_id)}).scalar()


def _licensed_for_start(licensed: Optional[Iterable[str]]) -> Optional[list[str]]:
    """The module list to plan with: None (everything) under the development bypass or a ``*`` licence."""
    if licensed is not None:
        held = list(licensed)
        return None if "*" in held else held
    from api.middleware.licence import licensed_modules_of
    from sap.extraction_plan import EVIDENCE_CLASS_HOME, EVIDENCE_FAMILIES

    every = {h for h, _ in EVIDENCE_FAMILIES.values() if h} | {m for ms in EVIDENCE_CLASS_HOME.values() for m in ms}
    return licensed_modules_of(sorted(every))


def start(session, tenant_id: str, system_id: str, actor, *, chain, licensed: Optional[Iterable[str]] = None) -> dict:
    """Run row, system lock, extraction then build. Returns {run_id, job_id}.

    Raises EvidenceDisabled, UnsupportedSystem (422), EvidenceBusy (409) or EvidenceUnavailable (503). The lock is the
    process discovery one, so a run never overlaps a discovery or another extraction of the same system."""
    from api.config import settings
    from api.services import jobs
    from api.services.process_discovery.dispatch import take_lock
    from api.services.task_progress import _redis_client
    from sap.extraction_plan import evidence_module_names, evidence_windows_from
    from workers.tasks.process_evidence import build_evidence, abort
    from workers.tasks.run_extraction import run_extraction
    from workers.tasks.run_process_discovery import release_lock

    if not settings.process_evidence:
        raise EvidenceDisabled()
    tid, sid = str(tenant_id), str(system_id)
    if _system_type(session, tid, sid) not in SYSTEM_TYPES:
        raise UnsupportedSystem()
    client = _redis_client()
    if client is None:
        raise EvidenceUnavailable()
    token = take_lock(client, tid, sid)
    if token is None:
        raise EvidenceBusy()
    run_id, version_id = str(uuid.uuid4()), str(uuid.uuid4())
    job_id = f"pe-{run_id}"
    win = evidence_windows_from()
    try:
        session.execute(text(
            "INSERT INTO process_evidence_runs (id, tenant_id, system_id, version_id, status, changedoc_from, doc_from, "
            "evidence_date, values_mode, requested_by, requested_by_label) VALUES (CAST(:id AS uuid), "
            "CAST(:t AS uuid), CAST(:s AS uuid), CAST(:v AS uuid), 'queued', :cf, :df, :ed, :vm, CAST(:u AS uuid), :lbl)"),
            {"id": run_id, "t": tid, "s": sid, "v": version_id, "cf": date.fromisoformat(win["changedoc_from"]),
             "df": date.fromisoformat(win["doc_from"]), "ed": date.today(), "vm": settings.evidence_values,
             "u": getattr(actor, "user_id", None), "lbl": getattr(actor, "email", None) or "schedule"})
        session.commit()
    except BaseException:
        session.rollback()
        release_lock(tid, sid, token)
        raise
    modules = evidence_module_names(_licensed_for_start(licensed))
    try:
        jobs.start_job(tid, job_id, "process_evidence", "Process evidence", system_id=sid, run_ids=[run_id],
                       version_id=version_id)
        jobs.update_job(tid, job_id, stage="extraction", percent=0, message="Extracting change documents and documents")
        chain(run_extraction.si(tid, sid, modules, include_config=False, sync_type="data", scope=None, analyse=False,
                                label="Process evidence", version_id=version_id, purpose=PURPOSE),
              build_evidence.si(tid, sid, run_id, version_id, token)).apply_async(
            link_error=abort.si(tid, sid, run_id, token))
        session.execute(text("UPDATE process_evidence_runs SET status = 'extracting', started_at = now() "
                             "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"), {"t": tid, "r": run_id})
        session.commit()
    except Exception:  # broker down: free the lock and fail the run so the screen is not stuck
        logger.exception("process evidence dispatch failed for %s", run_id)
        release_lock(tid, sid, token)
        session.rollback()
        session.execute(text("UPDATE process_evidence_runs SET status = 'failed', error = :e, finished_at = now() "
                             "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"),
                        {"e": ERR_DISPATCH, "t": tid, "r": run_id})
        session.commit()
        raise EvidenceUnavailable() from None
    return {"run_id": run_id, "job_id": job_id}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
