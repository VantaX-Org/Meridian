"""Key forecast tasks: run a forecast, build the mapping files.
Spine stub: every task returns {"status": "disabled"} until lane B fills it (docs/phase2/W2-semantic-spec.md
section 12). All are idempotent, use workers.db.get_sync_engine() and set the tenant before any query.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.key_forecast.run_forecast", bind=True, soft_time_limit=1800, time_limit=2100)
def run_forecast(self, tenant_id: str, run_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(name="workers.tasks.key_forecast.materialise", bind=True, soft_time_limit=900, time_limit=1020)
def materialise(self, tenant_id: str, scenario_id: str) -> dict:
    return {"status": "disabled"}

