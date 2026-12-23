"""Attribute extraction task (docs/phase2/W5-scale-aletheia-spec.md section 10).
SPINE STUB: answers disabled; lane B owns this file and fills it. Holds a DuckDB slot when built.
"""
from __future__ import annotations

from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.attributes.run_extraction", soft_time_limit=14400, time_limit=15000)
def run_extraction(self, tenant_id: str, run_id: str) -> dict:
    return {"status": "disabled"}
