"""Blast radius tasks (docs/phase2/W3-process-spec.md section 14).

Spine stub: the tasks are registered and return disabled; lane C fills the bodies.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.blast.assess", bind=True, soft_time_limit=600, time_limit=720)
def assess(self, tenant_id: str, subject_kind: str, subject_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane C fills the body


@celery_app.task(name="workers.tasks.blast.expire_merge_requests", bind=True, soft_time_limit=300, time_limit=360)
def expire_merge_requests(self) -> dict:
    return {"status": "disabled"}  # spine stub: lane C fills the body
