"""Every Celery task has explicit time limits, and no acks_late task can outlive the broker visibility timeout
(Redis redelivers an unacked message after it, so a still-running task would start a second time)."""
from __future__ import annotations

import importlib.util
import pathlib

_spec = importlib.util.spec_from_file_location("audit_celery_tasks", pathlib.Path(__file__).parents[1] / "scripts" / "audit_celery_tasks.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
rows = _mod.rows
from workers.celery_app import celery_app


def test_every_task_has_ordered_time_limits():
    bad = [r["name"] for r in rows() if not (r["soft"] and r["hard"] and r["soft"] < r["hard"])]
    assert not bad, f"tasks without soft < hard time limits: {bad}"


def test_acks_late_tasks_finish_before_redelivery():
    visibility = celery_app.conf.broker_transport_options["visibility_timeout"]
    late = [r for r in rows() if r["acks_late"]]
    assert late, "audit found no acks_late tasks; the check is vacuous"
    over = [(r["name"], r["hard"]) for r in late if r["hard"] >= visibility]
    assert not over, f"acks_late tasks can outlive visibility_timeout {visibility}: {over}"
