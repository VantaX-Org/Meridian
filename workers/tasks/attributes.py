"""Attribute extraction task (docs/phase2/W5-scale-aletheia-spec.md section 10).

Idempotent: a run that is already done or failed is left alone. The DuckDB slot (section 13.3) is added by the scale
step in ``api/services/columnar.py``; until then the task relies on the unique index that allows one active run per
module and version. Checkpointing by distinct text is not built: a failed run is queued again from the start.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="workers.tasks.attributes.run_extraction", soft_time_limit=14400, time_limit=15000)
def run_extraction(self, tenant_id: str, run_id: str, job_id: str | None = None) -> dict:
    from api.config import settings

    if not settings.attr_extract:
        return {"status": "disabled"}
    from api.services import attr_extraction, jobs
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as session:
        st = session.execute(text("SELECT status FROM attr_extraction_runs WHERE id = CAST(:r AS uuid)"), {"r": run_id}).scalar()
        if st not in ("queued", "running"):
            return {"status": st or "missing"}
        try:
            out = attr_extraction.run(session, tenant_id, run_id)
        except Exception as e:  # noqa: BLE001 - run() has recorded the failure on the row
            if job_id:
                jobs.finish_job(tenant_id, job_id, "failed", error=type(e).__name__)
            raise
    if job_id:
        jobs.finish_job(tenant_id, job_id, "completed", result={"counts": out["counts"]})
    return out
