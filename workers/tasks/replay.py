"""Replay tasks: record the original run's digests, and run a replay.

Spine stub (docs/phase2/W1-foundation-spec.md section 11): the task is registered and returns disabled;
lane C fills the body.
"""
import os

from workers.celery_app import celery_app

# Same ceiling as run_checks (MERIDIAN_CHECKS_TIME_LIMIT): a replay runs the same rules on the same data.
_CHECKS_LIMIT = int(os.getenv("MERIDIAN_CHECKS_TIME_LIMIT", str(24 * 3600)))


@celery_app.task(name="workers.tasks.replay.record_original", bind=True, soft_time_limit=1800, time_limit=2100)
def record_original(self, tenant_id: str, version_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane C fills the body


@celery_app.task(name="workers.tasks.replay.run_replay", bind=True, soft_time_limit=_CHECKS_LIMIT, time_limit=_CHECKS_LIMIT + 300)
def run_replay(self, tenant_id: str, replay_id: str) -> dict:
    return {"status": "disabled"}  # spine stub: lane C fills the body
