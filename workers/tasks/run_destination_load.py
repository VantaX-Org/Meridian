"""Run one queued load of the load contract (api/services/migration/destinations.py) in the worker, never in the HTTP
request: POST /api/v1/runs/{run_id}/load/{destination}/load records a queued job (load_jobs) and sends this task.

The task claims the job (queued to running, once: a redelivered or retried task finds it running or finished and
sends nothing), reads the approved payload by its sha256 (load_payloads), and calls the destination's load, which
passes every live-write check again at send time through api/services/live_write_gate.py ``opened``, the run's
advisory lock among them. The Migration Cockpit staging load (hana_sql, function_module) runs here the same way:
its payload is the filled workbook's bytes or the rows' document its dry run kept (load_ledger.raw). The outcome
goes on the job, the per-record ledger (load_records), the audit log and the job registry (api/services/jobs.py),
whose SSE stream the screens already follow.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

from workers.celery_app import celery_app

logger = logging.getLogger("meridian.workers.destination_load")

TASK = "workers.tasks.run_destination_load.run_destination_load"
FINAL = ("completed", "stopped", "refused", "skipped")


def _audit(s: Any, tenant_id: str, job: dict, action: str, after: dict) -> None:
    s.execute(text(
        "INSERT INTO audit_log (tenant_id, actor_user_id, action, entity_type, entity_id, method, path, status_code, "
        "after_json) VALUES (CAST(:t AS uuid), CAST(:u AS uuid), :a, 'migration_run', :r, 'TASK', :p, 200, "
        "CAST(:j AS jsonb))"),
        {"t": tenant_id, "u": job["started_by"], "a": action, "r": job["run_id"], "p": TASK,
         "j": json.dumps(after, default=str)})


def execute(tenant_id: str, job_id: str) -> dict:
    """The task body, callable without Celery (tests): returns the job's final {status, ...}."""
    from api.services import jobs as registry
    from api.services.live_write_gate import LiveWriteRefused
    from api.services.migration import destinations as dst
    from api.services.migration import load_ledger as ledger
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        job = ledger.claim_job(s, tenant_id, job_id)
        s.commit()
        if job is None:
            logger.info("load job %s is not queued; nothing sent", job_id)
            return {"status": "skipped", "reason": "the job is not queued (already run or running)"}
        registry.update_job(tenant_id, job_id, stage="send", message="Sending")
        dest = dst.get(job["destination"])
        out: Optional[dict] = None
        err: Optional[str] = None
        err_status: Optional[int] = None
        try:
            out = dest.load_job(s, tenant_id, job)
            status = out["status"]
        except LiveWriteRefused as e:
            s.rollback()
            status, err, err_status = "refused", e.detail, e.status
        except SoftTimeLimitExceeded:
            s.rollback()
            status, err, err_status = "failed", ("The load ran out of time; records without an answer are in doubt: "
                                                 "reconcile before loading again."), 504
        except Exception:  # noqa: BLE001 - recorded on the job; the trace stays in the worker log, never the caller
            s.rollback()
            logger.exception("load job %s failed", job_id)
            status, err, err_status = "failed", "The load failed in the worker; see the worker log.", 500
        ledger.finish_job(s, tenant_id, job_id, status if status in FINAL else "failed", out, err, err_status)
        _audit(s, tenant_id, job, dest.audit_action or f"{dest.name}_load",
               {"by": job["started_by"], "records_sha256": job["records_sha256"], "job_id": job_id, "status": status,
                "error": err, "sets": (out or {}).get("sets"),
                "uploads": [{k: u.get(k) for k in ("object", "status", "http_code", "records")}
                            for u in (out or {}).get("uploads", [])] or None,
                "results": [{k: r.get(k) for k in ("table", "status", "rows", "reason")}
                            for r in (out or {}).get("results", [])] or None, **(job["options"] or {})})
        s.commit()
    registry.finish_job(tenant_id, job_id, "failed" if status in ("failed", "refused") else "completed",
                        error=err, result={"status": status, "run_id": job["run_id"], "destination": dest.name})
    return {"status": status, "error": err, "error_status": err_status}


@celery_app.task(bind=True, name=TASK, soft_time_limit=3300, time_limit=3600, acks_late=True,
                 reject_on_worker_lost=False)
def run_destination_load(self: Any, tenant_id: str, job_id: str) -> dict:
    """One load job; idempotent by its claim (claim_job). Not re-run when its worker is lost: a send may have reached
    the destination, so the job fails after its time limit and the records without an answer are reconciled."""
    return execute(tenant_id, job_id)
