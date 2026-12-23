"""Cutover simulation tasks (docs/phase2/W4-programme-spec.md section 10). Lane C builds the bodies; until then each
task returns ``{"status": "disabled"}``."""
from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.cutover.capture_stage", soft_time_limit=600, time_limit=720)
def capture_stage(self, tenant_id: str, wave_id: str, stage: str) -> dict:
    return {"status": "disabled"}  # lane C


@celery_app.task(bind=True, name="workers.tasks.cutover.nightly", soft_time_limit=1800, time_limit=2100)
def nightly(self) -> dict:
    return {"status": "disabled"}  # lane C: capture the current stage of each wave that has steps, store a simulation
