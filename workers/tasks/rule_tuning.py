"""Rule tuning tasks: measure precision, evaluate demotions, plan the review queue.
Spine stub: every task returns {"status": "disabled"} until lane A fills it (docs/phase2/W2-semantic-spec.md
section 12). All are idempotent, use workers.db.get_sync_engine() and set the tenant before any query.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.rule_tuning.tune", bind=True, soft_time_limit=600, time_limit=720)
def tune(self, tenant_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(name="workers.tasks.rule_tuning.nightly", bind=True, soft_time_limit=3600, time_limit=3900)
def nightly(self) -> dict:
    return {"status": "disabled"}

