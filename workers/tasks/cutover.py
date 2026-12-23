"""Cutover simulation tasks (docs/phase2/W4-programme-spec.md section 10). Both are idempotent: a capture inserts only
timings it has not stored, and a nightly simulation is one more stored row."""
from __future__ import annotations

import logging
from types import SimpleNamespace

from sqlalchemy import text

from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _enabled() -> bool:
    from api.config import settings
    return bool(settings.cutover_sim)


@celery_app.task(bind=True, name="workers.tasks.cutover.capture_stage", soft_time_limit=600, time_limit=720)
def capture_stage(self, tenant_id: str, wave_id: str, stage: str, job_id: str | None = None) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from api.services import cutover, jobs
    from workers.db import get_sync_engine, tenant_session

    try:
        with tenant_session(get_sync_engine(), tenant_id) as session:
            out = cutover.capture(session, tenant_id, wave_id, stage)
            session.commit()
    except Exception as e:  # noqa: BLE001
        if job_id:
            jobs.finish_job(tenant_id, job_id, "failed", error=type(e).__name__)
        raise
    if job_id:
        jobs.finish_job(tenant_id, job_id, "completed", result={"captured": out["captured"]})
    return out


def nightly_for_tenant(session, tenant_id: str) -> dict:
    """Capture the current stage of each wave that has steps, then store a simulation for it."""
    from api.services import cutover

    waves = session.execute(text("""
        SELECT w.id::text AS id, w.name, w.stage, w.modules, w.target_date FROM migration_waves w
         WHERE w.tenant_id = CAST(:t AS uuid) AND EXISTS (SELECT 1 FROM cutover_steps s WHERE s.wave_id = w.id
                                                          AND s.removed_at IS NULL)"""), {"t": tenant_id}).fetchall()
    out = {"waves": 0, "captured": 0, "simulated": 0}
    for w in waves:
        try:
            if w.stage in cutover.STAGES:
                out["captured"] += cutover.capture(session, tenant_id, w.id, w.stage)["captured"]
            cutover.simulate(session, tenant_id, SimpleNamespace(**w._mapping), save=True)
            session.commit()
            out["simulated"] += 1
        except Exception:  # noqa: BLE001 - one wave must not stop the others
            session.rollback()
            logger.exception("cutover nightly failed for wave %s", w.id)
        out["waves"] += 1
    return out


@celery_app.task(bind=True, name="workers.tasks.cutover.nightly", soft_time_limit=1800, time_limit=2100)
def nightly(self) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from sqlalchemy.orm import Session

    from workers.db import get_sync_engine, tenant_session

    engine = get_sync_engine()
    with Session(engine) as s:
        tenant_ids = [str(r[0]) for r in s.execute(text("SELECT id FROM tenants")).fetchall()]
    total = {"tenants": 0, "waves": 0, "captured": 0, "simulated": 0}
    for tid in tenant_ids:
        try:
            with tenant_session(engine, tid) as session:
                r = nightly_for_tenant(session, tid)
            total["tenants"] += 1
            for k in ("waves", "captured", "simulated"):
                total[k] += r[k]
        except Exception:  # noqa: BLE001 - one tenant must not stop the others
            logger.exception("cutover nightly failed for tenant %s", tid)
    return total
