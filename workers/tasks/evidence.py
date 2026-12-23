"""Evidence pack tasks (docs/phase2/W4-programme-spec.md section 10). Lane D builds the bodies; until then each task
returns ``{"status": "disabled"}``."""
from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.evidence.build_pack", soft_time_limit=1800, time_limit=2100)
def build_pack(self, tenant_id: str, export_id: str, edition: str, reconciliation_id: str | None = None) -> dict:
    return {"status": "disabled"}  # lane D


@celery_app.task(bind=True, name="workers.tasks.evidence.verify_nightly", soft_time_limit=1800, time_limit=2100)
def verify_nightly(self) -> dict:
    return {"status": "disabled"}  # lane D: verify packs of the last 30 days and a rotating tenth of older ones
