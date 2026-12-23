"""Normalisation tasks: learn the word list from steward decisions, count a word's impact
(docs/phase2/W2-semantic-spec.md section 12). All are idempotent, use workers.db.get_sync_engine() and set the
tenant before any query.
"""
import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.worker.normalisation")


def _enabled() -> bool:
    from api.config import settings
    return bool(settings.glossary_learn)


def _tenants(session) -> list[str]:
    return [str(t) for (t,) in session.execute(text("SELECT id FROM tenants"))]


@celery_app.task(name="workers.tasks.normalisation.learn", bind=True, soft_time_limit=900, time_limit=1020)
def learn(self, tenant_id: str) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from api.services import normalisation
    with Session(get_sync_engine()) as session:
        session.execute(text("SET app.tenant_id = :t"), {"t": str(tenant_id)})
        out = normalisation.learn(session, str(tenant_id))
        session.commit()
    return out


@celery_app.task(name="workers.tasks.normalisation.nightly", bind=True, soft_time_limit=3600, time_limit=3900)
def nightly(self) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from api.services import normalisation
    engine = get_sync_engine()
    with Session(engine) as session:
        tenants = _tenants(session)
    done, failed = 0, 0
    for tid in tenants:
        try:
            with Session(engine) as session:
                session.execute(text("SET app.tenant_id = :t"), {"t": tid})
                normalisation.learn(session, tid)
                todo = [str(i) for (i,) in session.execute(text(
                    "SELECT id FROM normalisation_terms WHERE tenant_id = CAST(:t AS uuid) AND status = 'proposed' "
                    "AND impact_n IS NULL AND kind <> 'unit'"), {"t": tid})]
                for term_id in todo:
                    normalisation.term_impact(session, tid, term_id)
                session.commit()
            done += 1
        except Exception as e:  # one tenant never stops the others
            failed += 1
            logger.error(f"normalisation nightly failed for tenant {tid}: {e}")
    return {"status": "ok", "tenants": done, "failed": failed}


@celery_app.task(name="workers.tasks.normalisation.term_impact", bind=True, soft_time_limit=600, time_limit=720)
def term_impact(self, tenant_id: str, term_id: str) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from api.services import normalisation
    with Session(get_sync_engine()) as session:
        session.execute(text("SET app.tenant_id = :t"), {"t": str(tenant_id)})
        out = normalisation.term_impact(session, str(tenant_id), str(term_id))
        session.commit()
    return out
