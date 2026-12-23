"""Record contract tasks (docs/phase2/W5-scale-aletheia-spec.md section 10). Both hold a DuckDB slot while they judge
(``columnar.connect(slot=True)``, added by the scale step) and answer ``disabled`` at once when the flag is off."""
from __future__ import annotations

import logging

from celery.exceptions import SoftTimeLimitExceeded

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.record_contracts")
RETRY_AFTER = 120


def _busy(e: Exception) -> bool:
    return type(e).__name__ in ("SlotBusy", "SlotUnavailable")


@celery_app.task(bind=True, name="workers.tasks.record_contracts.evaluate", soft_time_limit=1800, time_limit=2100,
                 max_retries=20)
def evaluate(self, tenant_id: str, version_id: str) -> dict:
    from api.config import settings

    if not settings.record_contracts:
        return {"status": "disabled"}
    from api.services import contract_compliance

    try:
        with tenant_session(get_sync_engine(), tenant_id) as session:
            results = contract_compliance.evaluate_records(session, str(tenant_id), str(version_id))
            session.commit()
        return {"status": "done", "contracts": len(results), "breached": sum(1 for r in results if not r["compliant"])}
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        if _busy(e):  # another DuckDB job holds the slot: back off as run_checks does
            raise self.retry(countdown=min(RETRY_AFTER * 2 ** self.request.retries, 1800), exc=e)
        logger.exception("record contracts failed for %s", version_id)
        return {"status": "failed", "error": type(e).__name__}


@celery_app.task(bind=True, name="workers.tasks.record_contracts.backfill", soft_time_limit=7200, time_limit=7500,
                 max_retries=20)
def backfill(self, tenant_id: str, contract_id: str, version_id: str) -> dict:
    from api.config import settings

    if not settings.record_contracts:
        return {"status": "disabled"}
    from api.services import record_contracts

    try:
        with tenant_session(get_sync_engine(), tenant_id) as session:
            out = record_contracts.backfill(session, str(tenant_id), str(contract_id), str(version_id))
            session.commit()
        return {k: out[k] for k in ("status", "reason", "violations", "stored", "changed_records") if k in out}
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        if _busy(e):
            raise self.retry(countdown=min(RETRY_AFTER * 2 ** self.request.retries, 3600), exc=e)
        logger.exception("record contract back-fill failed for %s", contract_id)
        return {"status": "failed", "error": type(e).__name__}
