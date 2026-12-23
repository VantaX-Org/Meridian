"""Source edit guard task (docs/phase2/W1-foundation-spec.md sections 8 and 11).

Sent by name from the extraction after it seals a delta, and by POST /source-guard/run. Idempotent: a second run for
the same version opens no second review for the same decision. Returns at once when the guard is turned off.
"""
import logging

from celery.exceptions import SoftTimeLimitExceeded

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.decision_guard")


@celery_app.task(name="workers.tasks.decision_guard.run_source_guard", bind=True, soft_time_limit=1800, time_limit=2100)
def run_source_guard(self, tenant_id: str, version_id: str) -> dict:
    from api.config import settings
    if not settings.source_guard:
        return {"status": "disabled"}
    from api.services import source_guard
    engine = get_sync_engine()
    try:
        with tenant_session(engine, tenant_id) as session:
            out = source_guard.run(session, str(tenant_id), str(version_id))
            session.commit()
            return out
    except SoftTimeLimitExceeded:
        _failed(engine, tenant_id, version_id, "The guard ran out of time.")
        raise
    except Exception as e:
        logger.exception("source guard failed for %s", version_id)
        _failed(engine, tenant_id, version_id, f"{type(e).__name__}: {e}"[:500])
        return {"status": "failed"}


def _failed(engine, tenant_id: str, version_id: str, message: str) -> None:
    from api.services import source_guard
    try:
        with tenant_session(engine, tenant_id) as session:
            source_guard.record_failure(session, str(tenant_id), str(version_id), message)
            session.commit()
    except Exception:
        logger.exception("source guard failure for %s not recorded", version_id)
