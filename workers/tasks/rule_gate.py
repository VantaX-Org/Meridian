"""Precision gate and intent check tasks (docs/phase2/W5-scale-aletheia-spec.md section 10).
SPINE STUB: every task answers disabled; lane A owns this file and fills them.
"""
from __future__ import annotations

from workers.celery_app import celery_app


@celery_app.task(bind=True, name="workers.tasks.rule_gate.draw_sample", soft_time_limit=1800, time_limit=2100)
def draw_sample(self, tenant_id: str, review_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(bind=True, name="workers.tasks.rule_gate.build_intent", soft_time_limit=1800, time_limit=2100)
def build_intent(self, tenant_id: str, intent_id: str) -> dict:
    return {"status": "disabled"}


@celery_app.task(bind=True, name="workers.tasks.rule_gate.reassess", soft_time_limit=3600, time_limit=3900)
def reassess(self) -> dict:
    return {"status": "disabled"}
