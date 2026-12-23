"""Normalisation tasks: learn the word list from steward decisions, count a word's impact.
Spine stub: every task returns {"status": "disabled"} until lane C fills it (docs/phase2/W2-semantic-spec.md
section 12). All are idempotent, use workers.db.get_sync_engine() and set the tenant before any query.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.normalisation.learn", bind=True, soft_time_limit=900, time_limit=1020)
def learn(self, tenant_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(name="workers.tasks.normalisation.nightly", bind=True, soft_time_limit=3600, time_limit=3900)
def nightly(self) -> dict:
    return {"status": "disabled"}


@celery_app.task(name="workers.tasks.normalisation.term_impact", bind=True, soft_time_limit=600, time_limit=720)
def term_impact(self, tenant_id: str, term_id: str) -> dict:
    return {"status": "disabled"}

