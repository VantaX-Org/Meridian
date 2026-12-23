"""Record contract tasks (docs/phase2/W5-scale-aletheia-spec.md section 10).
SPINE STUB: every task answers disabled; lane C owns this file and fills them. ``evaluate`` holds a DuckDB slot.
"""
from __future__ import annotations

from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.record_contracts.evaluate", soft_time_limit=1800, time_limit=2100)
def evaluate(self, tenant_id: str, version_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(bind=True, name="workers.tasks.record_contracts.backfill", soft_time_limit=7200, time_limit=7500)
def backfill(self, tenant_id: str, contract_id: str, version_id: str) -> dict:
    return {"status": "disabled"}
