"""Process evidence tasks (docs/phase2/W3-process-spec.md section 14).

``build_evidence`` runs after the chain's own extraction: it folds the extraction's coverage into the run, then runs
``process_evidence.STAGES`` in order, each in a savepoint with its own DuckDB connection. A failed stage is recorded and
the rest still run. The system lock taken by ``process_evidence.start`` is released in a ``finally``.
"""
from __future__ import annotations

import importlib
import json
import logging
import time
from typing import Callable

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.worker.process_evidence")

# a table that is not read for a reason of the tenant's own (licence, the system lacks it) does not make a run partial
INFORMATIONAL = ("ok", "not_licensed", "not_in_dictionary")


def _disabled() -> bool:
    from api.config import settings
    return not settings.process_evidence


def resolve_stage(ref: str) -> Callable:
    mod, fn = ref.split(":")
    return getattr(importlib.import_module(mod), fn)


def fold_coverage(modules: list[str], system_type: str, dictionary, entries: list[dict]) -> dict[str, dict]:
    """Per-table coverage of a run: the planner's gaps first (not licensed, not in the dictionary, fields missing),
    then what the extraction says it read. Status is ok, partial, not_read, not_in_dictionary or not_licensed."""
    from api.services.process_evidence import ERR_NOT_READ
    from sap.extraction_plan import EVIDENCE_COMPAT_VIEWS, evidence_gaps

    out: dict[str, dict] = {t: {"status": g["status"], "reason": g["reason"], "rows": 0}
                            for t, g in evidence_gaps(modules, dictionary, system_type).items()}
    for e in entries:
        t = e.get("table")
        if not t or t in ("CDHDR:delta",) or e.get("purpose") == "delta":
            continue
        base = out.get(t, {})
        if base.get("status") in ("not_licensed", "not_in_dictionary"):
            continue
        ev = e.get("evidence") or {}
        status = e.get("status")
        if ev.get("status") == "not_read" or status in ("failed", "not_read"):
            reason = ev.get("reason") or (ERR_NOT_READ + (" On S/4HANA this table is a compatibility view; the system "
                                                         "refused the read, so no open amount is shown."
                                                         if t in EVIDENCE_COMPAT_VIEWS and system_type == "s4hana_onprem"
                                                         else ""))
            out[t] = {"status": "not_read", "reason": reason, "rows": 0}
        elif status == "not_in_system":
            out[t] = {"status": "not_in_dictionary", "reason": "The system does not hold this table.", "rows": 0}
        elif status == "live":
            partial = ev.get("status") == "partial" or e.get("complete") is False or e.get("columns_dropped") \
                or e.get("truncated") or base.get("status") == "partial"
            out[t] = {"status": "partial" if partial else "ok", "rows": int(e.get("rows") or 0),
                      **({"reason": ev["reason"]} if ev.get("reason") else
                         {"reason": base["reason"]} if base.get("reason") else {}),
                      **({"from": e["window"]} if e.get("window") else {})}
    return out


def run_stages(session: Session, run: dict, stages) -> dict[str, dict]:
    """Each stage in a savepoint with one DuckDB connection of its own; a failure is recorded, never raised."""
    from api.services import columnar
    from api.services.process_evidence import ERR_STAGE

    out: dict[str, dict] = {}
    for name, ref in stages:
        t0 = time.monotonic()
        try:
            fn = resolve_stage(ref)
            with columnar.connect() as con, session.begin_nested():
                res = fn(con, session, run) or {}
            skipped = res.get("skipped")
            rows = int(res.get("rows", sum(v for v in res.values() if isinstance(v, int) and not isinstance(v, bool))))
            out[name] = ({"status": "skipped", "reason": str(skipped)} if skipped else {"status": "ok", "rows": rows})
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:  # noqa: BLE001 - one stage failing must not stop the rest
            logger.exception("process evidence stage %s failed (%s)", name, type(e).__name__)
            out[name] = {"status": "failed", "error": ERR_STAGE}
        out[name]["seconds"] = round(time.monotonic() - t0, 2)
    return out


def final_status(coverage: dict[str, dict], stages: dict[str, dict]) -> str:
    bad = any(c.get("status") not in INFORMATIONAL for c in coverage.values()) \
        or any(s.get("status") == "failed" for s in stages.values())
    return "partial" if bad else "done"


def _fail(session: Session, tenant_id: str, run_id: str, error: str) -> None:
    session.execute(text("UPDATE process_evidence_runs SET status = 'failed', error = :e, finished_at = now() "
                         "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"),
                    {"e": error, "t": tenant_id, "r": run_id})
    session.commit()


@celery_app.task(name="workers.tasks.process_evidence.build_evidence", bind=True, soft_time_limit=7200, time_limit=7500)
def build_evidence(self, tenant_id: str, system_id: str, run_id: str, version_id: str, token: str) -> dict:
    from api.services import jobs, process_evidence as pe
    from api.services.source_design import dictionary_for
    from workers.tasks.run_process_discovery import release_lock

    if _disabled():
        release_lock(tenant_id, system_id, token)
        return {"status": "disabled"}
    engine = get_sync_engine()
    job_id = f"pe-{run_id}"
    try:
        with tenant_session(engine, tenant_id) as session:
            run = pe.get_run(session, tenant_id, run_id)
            if run is None:
                return {"status": "missing"}
            row = session.execute(text(
                "SELECT metadata FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:v AS uuid) "
                "AND metadata->>'purpose' = :p"), {"t": tenant_id, "v": version_id, "p": pe.PURPOSE}).fetchone()
            if row is None:
                _fail(session, tenant_id, run_id, pe.ERR_EXTRACTION)
                jobs.finish_job(tenant_id, job_id, "failed", error=pe.ERR_EXTRACTION)
                return {"status": "failed"}
            meta = row[0] if isinstance(row[0], dict) else json.loads(row[0] or "{}")
            session.execute(text("UPDATE process_evidence_runs SET status = 'building' "
                                 "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"),
                            {"t": tenant_id, "r": run_id})
            session.commit()
            jobs.update_job(tenant_id, job_id, stage="building", message="Building aggregates")
            system_type = pe._system_type(session, tenant_id, system_id) or "ecc"
            cov = fold_coverage(list(meta.get("modules") or []), system_type, dictionary_for(session, system_id),
                                list(meta.get("coverage") or []))
            sha = session.execute(text(
                "SELECT manifest_sha256 FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
                "AND version_id = CAST(:v AS uuid)"), {"t": tenant_id, "v": version_id}).scalar()
            session.execute(text("UPDATE process_evidence_runs SET coverage = CAST(:c AS jsonb), manifest_sha256 = :h "
                                 "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"),
                            {"c": json.dumps(cov), "h": sha, "t": tenant_id, "r": run_id})
            session.commit()
            run = {**run, "coverage": cov, "manifest_sha256": sha, "system_type": system_type, "status": "building"}
            stages = run_stages(session, run, pe.STAGES)
            status = final_status(cov, stages)
            session.execute(text(
                "UPDATE process_evidence_runs SET status = :s, stages = CAST(:g AS jsonb), finished_at = now() "
                "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid)"),
                {"s": status, "g": json.dumps(stages), "t": tenant_id, "r": run_id})
            session.commit()
            jobs.finish_job(tenant_id, job_id, result={"run_id": run_id, "status": status}, message="Evidence built")
            return {"status": status, "run_id": run_id, "stages": stages}
    except SoftTimeLimitExceeded:
        with tenant_session(engine, tenant_id) as session:
            _fail(session, tenant_id, run_id, "Timed out.")
        jobs.finish_job(tenant_id, job_id, "failed", error="Timed out.")
        return {"status": "failed", "error": "timeout"}
    except Exception:
        logger.exception("process evidence build %s failed", run_id)
        with tenant_session(engine, tenant_id) as session:
            _fail(session, tenant_id, run_id, "The build failed; see the worker log.")
        jobs.finish_job(tenant_id, job_id, "failed", error="The build failed; see the worker log.")
        raise
    finally:
        release_lock(tenant_id, system_id, token)


def stop_reason(session: Session, tenant_id: str, system_id: str) -> str:
    """Why a run stopped: the system's own health when it cannot be reached, else the generic message."""
    from api.services.process_evidence import ERR_STOPPED

    row = session.execute(text(
        "SELECT health_status, health_message FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
        "AND id = CAST(:s AS uuid)"), {"t": tenant_id, "s": system_id}).fetchone()
    if row and row[0] in ("unreachable", "auth_failed"):
        what = "refused the logon" if row[0] == "auth_failed" else "could not be reached"
        return f"The SAP system {what}: {(row[1] or '').strip()[:300]}".rstrip(": ")
    return ERR_STOPPED


@celery_app.task(name="workers.tasks.process_evidence.abort", bind=True, soft_time_limit=300, time_limit=360)
def abort(self, tenant_id: str, system_id: str, run_id: str, token: str) -> dict:
    """The chain's error callback: fail a run that is still waiting, free the lock."""
    from api.services import jobs
    from workers.tasks.run_process_discovery import release_lock

    if _disabled():
        release_lock(tenant_id, system_id, token)
        return {"status": "disabled"}
    try:
        with tenant_session(get_sync_engine(), tenant_id) as session:
            error = stop_reason(session, tenant_id, system_id)
            n = session.execute(text(
                "UPDATE process_evidence_runs SET status = 'failed', error = :e, finished_at = now() "
                "WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:r AS uuid) "
                "AND status IN ('queued', 'extracting', 'building')"),
                {"e": error, "t": tenant_id, "r": run_id}).rowcount
            session.commit()
        if n:
            jobs.finish_job(tenant_id, f"pe-{run_id}", "failed", error=error)
    finally:
        release_lock(tenant_id, system_id, token)
    return {"status": "aborted", "run_id": run_id}


@celery_app.task(name="workers.tasks.process_evidence.schedule_tick", bind=True, soft_time_limit=600, time_limit=720)
def schedule_tick(self) -> dict:
    """Beat, Sunday 02:00 UTC: a run for each ABAP system of a tenant set to ``weekly`` whose lock is free."""
    if _disabled():
        return {"status": "disabled"}
    from celery import chain

    from api.services import automation_settings, process_evidence as pe
    from api.services.process_discovery.dispatch import take_lock  # noqa: F401  (start takes the lock itself)

    engine = get_sync_engine()
    with Session(engine) as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    started = skipped = 0
    for tid in tenants:
        try:
            with tenant_session(engine, tid) as session:
                if automation_settings.load_sync(session, tid)["process_evidence"]["schedule"] != "weekly":
                    continue
                systems = [str(r[0]) for r in session.execute(text(
                    "SELECT id FROM sap_systems WHERE tenant_id = CAST(:t AS uuid) "
                    "AND system_type IN ('ecc', 's4hana_onprem')"), {"t": tid}).fetchall()]
                for sid in systems:
                    try:
                        pe.start(session, tid, sid, None, chain=chain)
                        started += 1
                    except pe.EvidenceError as e:  # busy, unavailable: the slot is skipped, next week tries again
                        skipped += 1
                        logger.info("process evidence schedule skipped %s: %s", sid, e.message)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:  # noqa: BLE001
            logger.error("process evidence schedule failed for tenant %s: %s", tid, type(e).__name__)
    return {"started": started, "skipped": skipped}


@celery_app.task(name="workers.tasks.process_evidence.prune_evidence", bind=True, soft_time_limit=1800, time_limit=2100)
def prune_evidence(self) -> dict:
    """Beat, daily 03:30 UTC: keep MERIDIAN_EVIDENCE_KEEP evidence snapshots per system."""
    if _disabled():
        return {"status": "disabled"}
    from api.config import settings
    from api.services import process_evidence as pe

    engine = get_sync_engine()
    purged = 0
    with Session(engine) as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    for tid in tenants:
        try:
            with tenant_session(engine, tid) as session:
                systems = [str(r[0]) for r in session.execute(text(
                    "SELECT DISTINCT system_id FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid)"),
                    {"t": tid}).fetchall()]
                for sid in systems:
                    purged += pe.prune(session, tid, sid, settings.evidence_keep)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:  # noqa: BLE001
            logger.error("process evidence prune failed for tenant %s: %s", tid, type(e).__name__)
    return {"purged": purged}
