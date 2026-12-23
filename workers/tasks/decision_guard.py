"""Source edit guard task.

Spine stub (docs/phase2/W1-foundation-spec.md section 11): the task is registered and returns disabled;
lane C fills the body.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.decision_guard.run_source_guard", bind=True, soft_time_limit=1800, time_limit=2100)
def run_source_guard(self, tenant_id: str, version_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane C fills the body
