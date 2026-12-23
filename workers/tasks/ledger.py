"""Ledger tasks: back-fill from existing decisions, and the nightly anchor.

Spine stub (docs/phase2/W1-foundation-spec.md section 11): the task is registered and returns disabled;
lane B fills the body.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.ledger.backfill_ledger", bind=True, soft_time_limit=3600, time_limit=3900)
def backfill_ledger(self, tenant_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane B fills the body


@celery_app.task(name="workers.tasks.ledger.anchor_nightly", bind=True, soft_time_limit=600, time_limit=720)
def anchor_nightly(self) -> dict:
    return {"status": "disabled"}  # spine stub: lane B fills the body
