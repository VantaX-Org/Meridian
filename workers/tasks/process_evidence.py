"""Process evidence tasks (docs/phase2/W3-process-spec.md section 14).

Spine stub: the tasks are registered and return disabled; lane A fills the bodies.
"""
from workers.celery_app import celery_app


@celery_app.task(name="workers.tasks.process_evidence.build_evidence", bind=True, soft_time_limit=7200, time_limit=7500)
def build_evidence(self, tenant_id: str, system_id: str, run_id: str, version_id: str, token: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body


@celery_app.task(name="workers.tasks.process_evidence.abort", bind=True, soft_time_limit=300, time_limit=360)
def abort(self, tenant_id: str, system_id: str, run_id: str, token: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body


@celery_app.task(name="workers.tasks.process_evidence.schedule_tick", bind=True, soft_time_limit=600, time_limit=720)
def schedule_tick(self) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body


@celery_app.task(name="workers.tasks.process_evidence.prune_evidence", bind=True, soft_time_limit=1800, time_limit=2100)
def prune_evidence(self) -> dict:
    return {"status": "disabled"}  # spine stub: lane A fills the body
