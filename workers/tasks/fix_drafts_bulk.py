"""Celery task: draft and verify a fix for every failing rule and move check of the latest runs
(api/services/fix_drafts_bulk.py). Takes a checks slot like the precision gate's sample (workers/tasks/rule_gate.py),
so a bulk draft never runs next to a full analysis in the worker's memory; idempotent (decided drafts are left alone).
"""
from __future__ import annotations

import logging
from typing import Optional

from celery.exceptions import SoftTimeLimitExceeded

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.worker.fix_drafts_bulk")

_SLOT_WAIT_S = 60
_SLOT_RETRIES = 120


@celery_app.task(bind=True, name="workers.tasks.fix_drafts_bulk.draft_all", soft_time_limit=3300, time_limit=3600,
                 max_retries=None)
def draft_all(self, tenant_id: str, requested_by: Optional[str] = None, modules: Optional[list[str]] = None,
              use_llm: bool = False) -> dict:
    from api.services import fix_drafts_bulk
    from workers.tasks.rule_gate import _context, checks_slot

    engine = get_sync_engine()
    with checks_slot(engine) as got:
        if not got:
            raise self.retry(countdown=_SLOT_WAIT_S, max_retries=_SLOT_RETRIES)
        with tenant_session(engine, tenant_id) as s:
            try:
                out = fix_drafts_bulk.run(
                    s, engine, tenant_id, requested_by=requested_by, modules=modules, use_llm=use_llm,
                    refs_of=lambda sess, vid, meta, frames: _context(engine, sess, tenant_id, vid, meta, frames))
            except SoftTimeLimitExceeded:
                s.rollback()
                fix_drafts_bulk.put_sync(s, tenant_id, fix_drafts_bulk.RUN_KEY, {"status": "timed_out"})
                s.commit()
                logger.warning("bulk fix drafts timed out for tenant %s", tenant_id)
                return {"status": "timed_out"}
    return {"status": out["status"], "modules": len(out["modules"]),
            "drafted": sum(m["drafted"] for m in out["modules"])}
