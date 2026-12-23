"""Replay tasks: record the original run's digests, and run a replay (docs/phase2/W1-foundation-spec.md section 11).

``record_original`` is sent by name at the end of an analysis. ``run_replay`` takes one of the run_checks slots (the
same advisory locks), so a replay and an analysis never share the worker's memory; with every slot taken it retries
and has loaded nothing. Both return at once when MERIDIAN_REPLAY is off.
"""
import logging
import os

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.replay")

# Same ceiling as run_checks (MERIDIAN_CHECKS_TIME_LIMIT): a replay runs the same rules on the same data.
_CHECKS_LIMIT = int(os.getenv("MERIDIAN_CHECKS_TIME_LIMIT", str(24 * 3600)))


@celery_app.task(name="workers.tasks.replay.record_original", bind=True, soft_time_limit=1800, time_limit=2100)
def record_original(self, tenant_id: str, version_id: str) -> dict:
    from api.config import settings
    if not settings.replay:
        return {"status": "disabled"}
    from api.services import replay
    with tenant_session(get_sync_engine(), tenant_id) as session:
        rid = replay.record_original(session, str(tenant_id), str(version_id))
        session.commit()
    return {"status": "done" if rid else "skipped", "id": rid}


@celery_app.task(name="workers.tasks.replay.run_replay", bind=True, soft_time_limit=_CHECKS_LIMIT,
                 time_limit=_CHECKS_LIMIT + 300, max_retries=None)
def run_replay(self, tenant_id: str, replay_id: str) -> dict:
    from api.config import settings
    if not settings.replay:
        return {"status": "disabled"}
    from api.services import replay
    from workers.tasks.run_checks import _SLOT_WAIT_S
    engine = get_sync_engine()
    with replay.checks_slot(engine) as slot:
        if slot is None:
            logger.info("replay %s waits for a free checks slot", replay_id)
            raise self.retry(countdown=_SLOT_WAIT_S, max_retries=None)
        try:
            with tenant_session(engine, tenant_id) as session:
                return replay.execute(session, str(tenant_id), str(replay_id))
        except SoftTimeLimitExceeded:  # the hard limit follows and runs no handler: say so now
            with tenant_session(engine, tenant_id) as session:
                session.execute(text("UPDATE replay_runs SET status = 'failed', error = :e, finished_at = now() "
                                     "WHERE id = CAST(:i AS uuid)"),
                                {"e": "The replay ran out of time.", "i": str(replay_id)})
                session.commit()
            raise
