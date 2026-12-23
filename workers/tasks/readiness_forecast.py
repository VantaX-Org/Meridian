"""Readiness forecast tasks (docs/phase2/W4-programme-spec.md section 10). Idempotent: a second run on the same day
replaces the first. Both return {"status": "disabled"} at once when MERIDIAN_READINESS_FORECAST is off."""
import logging

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.readiness_forecast")


@celery_app.task(bind=True, name="workers.tasks.readiness_forecast.snapshot_wave", soft_time_limit=1200,
                 time_limit=1500)
def snapshot_wave(self, tenant_id: str, wave_id: str) -> dict:
    from api.config import settings

    if not settings.readiness_forecast:
        return {"status": "disabled"}
    from api.services import readiness_forecast

    with tenant_session(get_sync_engine(), tenant_id) as session:
        return readiness_forecast.snapshot(session, str(tenant_id), str(wave_id))


@celery_app.task(bind=True, name="workers.tasks.readiness_forecast.nightly", soft_time_limit=7200, time_limit=7800)
def nightly(self) -> dict:
    """Every tenant, every wave not signed off; then prune snapshots older than 400 days."""
    from api.config import settings

    if not settings.readiness_forecast:
        return {"status": "disabled"}
    from api.services import readiness_forecast

    engine = get_sync_engine()
    with tenant_session(engine, "00000000-0000-0000-0000-000000000000") as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    done = failed = pruned = 0
    for tid in tenants:
        try:
            with tenant_session(engine, tid) as session:
                waves = [str(r[0]) for r in session.execute(text(
                    "SELECT id FROM migration_waves WHERE tenant_id = CAST(:t AS uuid) AND signed_off_at IS NULL"),
                    {"t": tid}).fetchall()]
            for wid in waves:
                try:
                    with tenant_session(engine, tid) as session:
                        readiness_forecast.snapshot(session, tid, wid)
                    done += 1
                except Exception:  # noqa: BLE001 - one wave never stops the others
                    failed += 1
                    logger.exception("readiness snapshot failed for wave %s", wid)
            with tenant_session(engine, tid) as session:
                pruned += readiness_forecast.prune(session)
        except Exception:  # noqa: BLE001 - one tenant never stops the others
            logger.exception("readiness nightly failed for tenant %s", tid)
    return {"status": "done", "tenants": len(tenants), "waves": done, "failed": failed, "pruned": pruned}
