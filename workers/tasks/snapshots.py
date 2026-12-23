"""Snapshot tasks: verify one snapshot, and the nightly seal, compact and verify.

Spine stub (docs/phase2/W1-foundation-spec.md section 11): the task is registered and returns disabled;
lane A fills the body.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.snapshots.verify_snapshot", bind=True, soft_time_limit=3600, time_limit=3900)
def verify_snapshot(self, tenant_id: str, version_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body


@celery_app.task(name="workers.tasks.snapshots.nightly", bind=True, soft_time_limit=14400, time_limit=15000)
def nightly(self) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body
