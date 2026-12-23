"""Readiness forecast tasks (docs/phase2/W4-programme-spec.md section 10). Lane B builds the bodies; until then each
task returns ``{"status": "disabled"}``."""
from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.readiness_forecast.snapshot_wave", soft_time_limit=1200,
                 time_limit=1500)
def snapshot_wave(self, tenant_id: str, wave_id: str) -> dict:
    return {"status": "disabled"}  # lane B


@celery_app.task(bind=True, name="workers.tasks.readiness_forecast.nightly", soft_time_limit=7200, time_limit=7800)
def nightly(self) -> dict:
    return {"status": "disabled"}  # lane B: every tenant, every wave not signed off; prune after 400 days
