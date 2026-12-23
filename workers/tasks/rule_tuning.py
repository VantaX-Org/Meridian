"""Rule tuning tasks: measure precision, evaluate demotions, plan the review queue.
Idempotent; each uses workers.db.get_sync_engine() and sets the tenant before any query
(docs/phase2/W2-semantic-spec.md section 12). ``tune`` is sent by name at the end of an analysis; ``nightly`` runs
the identity back-fill and the same steps for every tenant.
"""
import logging

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.rule_tuning")

_MAX_BACKFILL_STEPS = 200  # 200 batches of 50,000 rows a night; the rest follows on the next night


def _steps(session, tenant_id: str, mode: str) -> dict:
    """measure, evaluate, close, plan, notify. Each step commits, so a later failure keeps the earlier ones."""
    from api.config import settings
    from api.services import review_queue, rule_precision, rule_tuning
    out: dict = {"mode": mode}
    out["measured"] = rule_precision.measure(session, tenant_id)
    session.commit()
    out["evaluate"] = rule_tuning.evaluate(session, tenant_id, mode)
    session.commit()
    if settings.review_queue:
        out["closed"] = review_queue.close(session, tenant_id)
        out["plan"] = review_queue.plan(session, tenant_id)
        session.commit()
    out["notified"] = rule_tuning.notify_owners(
        session, tenant_id, [r[0] for r in session.execute(text(
            "SELECT id::text FROM rule_demotions WHERE tenant_id = CAST(:t AS uuid) AND notified_at IS NULL "
            "AND state IN ('advisory', 'proposed')"), {"t": tenant_id})]) if mode == "on" else 0
    session.commit()
    return out


@celery_app.task(name="workers.tasks.rule_tuning.tune", bind=True, soft_time_limit=600, time_limit=720)
def tune(self, tenant_id: str) -> dict:
    from api.config import settings
    mode = settings.rule_tuning
    if mode == "off":
        return {"status": "disabled"}
    with tenant_session(get_sync_engine(), tenant_id) as session:
        return {"status": "done", **_steps(session, str(tenant_id), mode)}


@celery_app.task(name="workers.tasks.rule_tuning.nightly", bind=True, soft_time_limit=3600, time_limit=3900)
def nightly(self) -> dict:
    from api.config import settings
    from api.services import rule_identity
    mode = settings.rule_tuning
    engine = get_sync_engine()
    with tenant_session(engine, "00000000-0000-0000-0000-000000000000") as session:
        tenants = [str(r[0]) for r in session.execute(text("SELECT id FROM tenants")).fetchall()]
    done = 0
    for tid in tenants:
        try:
            if settings.rule_identity:
                for _ in range(_MAX_BACKFILL_STEPS):  # until nothing is left to fill
                    with tenant_session(engine, tid) as session:
                        step = rule_identity.backfill(session, tid)
                        session.commit()
                    if step["done"]:
                        break
            if mode != "off":
                with tenant_session(engine, tid) as session:
                    _steps(session, tid, mode)
            done += 1
        except Exception:  # noqa: BLE001 - one tenant never stops the others
            logger.exception("rule tuning failed for tenant %s", tid)
    return {"status": "done", "tenants": len(tenants), "done": done}
