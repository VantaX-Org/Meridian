"""Shadow load tasks (docs/phase2/W4-programme-spec.md section 10). Cross-lane calls use ``celery_app.send_task``,
never an import."""
import logging

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.workers.shadow_load")


@celery_app.task(bind=True, name="workers.tasks.shadow_load.ingest_log", soft_time_limit=1800, time_limit=2100)
def ingest_log(self, tenant_id: str, log_id: str) -> dict:
    """Parse an uploaded load log, then compare the run with it."""
    from api.config import settings

    if not settings.shadow_load:
        return {"status": "disabled"}
    from api.services import storage
    from api.services.migration import shadow_load, shadow_store

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run_id = s.execute(text("SELECT run_id::text FROM load_logs WHERE id = CAST(:i AS uuid)"),
                           {"i": log_id}).scalar()
        if run_id is None:
            return {"status": "missing"}
        # the upload sits under the run's shadow prefix, so a run delete, purge or erasure reaches it too
        key = f"{shadow_store.run_prefix(tenant_id, run_id)}uploads/{log_id}"
        try:
            out = shadow_load.ingest_log(s, tenant_id, log_id, storage.download_file(settings.minio_bucket_uploads, key))
            s.commit()
        except SoftTimeLimitExceeded:
            s.rollback()
            s.execute(text("UPDATE load_logs SET status = 'failed', error_detail = 'time limit reached' "
                           "WHERE id = CAST(:i AS uuid)"), {"i": log_id})
            s.commit()
            return {"status": "failed", "error": "time limit reached"}
        finally:
            try:  # the uploaded copy is not kept: the parsed Parquet holds only keys and messages
                storage.delete_file(settings.minio_bucket_uploads, key)
            except Exception:  # noqa: BLE001
                logger.warning("uploaded log %s not removed", log_id)
    if out.get("status") == "parsed":
        celery_app.send_task("workers.tasks.shadow_load.compare_run", args=[tenant_id, run_id])
    return out


@celery_app.task(bind=True, name="workers.tasks.shadow_load.compare_run", soft_time_limit=1800, time_limit=2100)
def compare_run(self, tenant_id: str, run_id: str, export_id: str | None = None) -> dict:
    """Compare predicted with actual, learn from it when MERIDIAN_SHADOW_LEARN is on, then tell the readiness forecast
    and the cutover capture by name."""
    from api.config import settings

    if not settings.shadow_load:
        return {"status": "disabled"}
    from api.services.migration import shadow_load

    with tenant_session(get_sync_engine(), tenant_id) as s:
        try:
            out = shadow_load.compare(s, tenant_id, run_id, export_id)
            s.commit()
            if settings.shadow_learn:
                out["learned"] = shadow_load.learn(s, tenant_id, out["match_id"])
                s.commit()
            row = s.execute(text(
                "SELECT wave_id::text, stage FROM migration_runs WHERE id = CAST(:r AS uuid)"), {"r": run_id}).first()
        except SoftTimeLimitExceeded:
            s.rollback()
            return {"status": "failed", "error": "time limit reached"}
        except (LookupError, ValueError) as e:  # nothing to compare: the sentence is the answer
            s.rollback()
            return {"status": "skipped", "reason": str(e)}
    if row and row[0]:
        if settings.readiness_forecast:
            celery_app.send_task("workers.tasks.readiness_forecast.snapshot_wave", args=[tenant_id, row[0]])
        if settings.cutover_sim and row[1]:
            celery_app.send_task("workers.tasks.cutover.capture_stage", args=[tenant_id, row[0], row[1]])
    return {"status": "compared", **{k: out[k] for k in ("match_id", "scope_records", "match_rate", "successes")},
            "learned": out.get("learned")}
