"""Ledger tasks: back-fill from existing decisions, and the nightly anchor (docs/phase2 sections 6.4, 11, 13.1)."""
import logging

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger(__name__)


@celery_app.task(name="workers.tasks.ledger.backfill_ledger", bind=True, soft_time_limit=3600, time_limit=3900)
def backfill_ledger(self, tenant_id: str) -> dict:
    """Write ledger rows for the decisions that predate the ledger. Idempotent."""
    from api.services import ledger

    with tenant_session(get_sync_engine(), tenant_id) as session:
        out = ledger.backfill(session, tenant_id)
        session.commit()
    return {"status": "done", **out}


@celery_app.task(name="workers.tasks.ledger.anchor_nightly", bind=True, soft_time_limit=600, time_limit=720)
def anchor_nightly(self) -> dict:
    """Per tenant: anchor the ledger head into the audit chain, and queue a back-fill once for a tenant that has
    standing decisions but no ledger rows yet."""
    engine = get_sync_engine()
    with tenant_session(engine, "00000000-0000-0000-0000-000000000000") as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    anchored, queued = 0, 0
    for tid in tenants:
        try:
            with tenant_session(engine, tid) as session:
                if ledger_anchor(session, tid):
                    anchored += 1
                session.commit()
                if _needs_backfill(session, tid):
                    celery_app.send_task("workers.tasks.ledger.backfill_ledger", args=[tid])
                    queued += 1
        except Exception:  # noqa: BLE001 - one tenant never stops the others
            logger.exception("ledger nightly failed for tenant %s", tid)
    return {"status": "done", "tenants": len(tenants), "anchored": anchored, "backfills_queued": queued}


def ledger_anchor(session, tenant_id: str) -> bool:
    from api.services import ledger

    return ledger.anchor(session, tenant_id) is not None


def _needs_backfill(session, tenant_id: str) -> bool:
    return bool(session.execute(text("""
        SELECT NOT EXISTS (SELECT 1 FROM decision_ledger WHERE tenant_id = CAST(:t AS uuid))
           AND EXISTS (SELECT 1 FROM record_issues WHERE tenant_id = CAST(:t AS uuid) AND status = 'accepted'
                          AND resolution IN ('false_positive', 'accepted_risk'))"""), {"t": tenant_id}).scalar())
