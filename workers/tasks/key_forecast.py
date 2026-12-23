"""Key forecast tasks: run a forecast, build the mapping files (docs/phase2/W2-semantic-spec.md section 12).
Both are idempotent, use workers.db.get_sync_engine(), set the tenant before any query and return {"status": "disabled"}
at once when MERIDIAN_KEY_FORECAST is off. ``run_forecast`` takes one of the run_checks slots (the same advisory locks) as
a replay does, so a forecast and an analysis never share the worker's memory; with every slot taken it retries and has
loaded nothing.
"""
import logging

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.key_forecast")


@celery_app.task(name="workers.tasks.key_forecast.run_forecast", bind=True, soft_time_limit=1800, time_limit=2100,
                 max_retries=None)
def run_forecast(self, tenant_id: str, run_id: str) -> dict:
    from api.config import settings

    if not settings.key_forecast:
        return {"status": "disabled"}
    from api.services import key_forecast, replay
    from workers.tasks.run_checks import _SLOT_WAIT_S

    engine = get_sync_engine()
    with replay.checks_slot(engine) as slot:
        if slot is None:
            logger.info("key forecast %s waits for a free checks slot", run_id)
            raise self.retry(countdown=_SLOT_WAIT_S, max_retries=None)
        try:
            with tenant_session(engine, tenant_id) as session:
                return key_forecast.execute(session, str(tenant_id), str(run_id))
        except SoftTimeLimitExceeded:  # the hard limit follows and runs no handler: say so now
            with tenant_session(engine, tenant_id) as session:
                session.execute(text("UPDATE key_forecast_runs SET status = 'failed', error = :e, finished_at = now() "
                                     "WHERE id = CAST(:i AS uuid)"), {"e": "The forecast ran out of time.", "i": str(run_id)})
                session.commit()
            raise


@celery_app.task(name="workers.tasks.key_forecast.materialise", bind=True, soft_time_limit=900, time_limit=1020)
def materialise(self, tenant_id: str, scenario_id: str) -> dict:
    from api.config import settings

    if not settings.key_forecast:
        return {"status": "disabled"}
    from api.services import key_forecast

    with tenant_session(get_sync_engine(), tenant_id) as session:
        out = key_forecast.materialise(session, str(tenant_id), str(scenario_id))
    return {"status": "done", **out}
