"""Shadow load tasks (docs/phase2/W4-programme-spec.md section 10). Lane A builds the bodies; until then each task
returns ``{"status": "disabled"}``. Cross-lane calls use ``celery_app.send_task``, never an import."""
from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.shadow_load.ingest_log", soft_time_limit=1800, time_limit=2100)
def ingest_log(self, tenant_id: str, log_id: str) -> dict:
    return {"status": "disabled"}  # lane A: parse the log, then send compare_run


@celery_app.task(bind=True, name="workers.tasks.shadow_load.compare_run", soft_time_limit=1800, time_limit=2100)
def compare_run(self, tenant_id: str, run_id: str, export_id: str | None = None) -> dict:
    return {"status": "disabled"}  # lane A: compare, then learn when MERIDIAN_SHADOW_LEARN is on
