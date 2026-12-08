"""Celery signals feed meridian_celery_tasks_total and meridian_celery_task_duration_seconds."""

from __future__ import annotations

from types import SimpleNamespace

from celery import signals

from api.utils import metrics


def _count(task: str, status: str) -> float:
    return metrics.REGISTRY.get_sample_value("meridian_celery_tasks_total", {"task": task, "status": status}) or 0.0


def _observed(task: str) -> float:
    return metrics.REGISTRY.get_sample_value("meridian_celery_task_duration_seconds_count", {"task": task}) or 0.0


def test_success_failure_and_retry_are_counted():
    ok, bad = SimpleNamespace(name="t.metrics_ok"), SimpleNamespace(name="t.metrics_bad")
    before = (_count(ok.name, "success"), _observed(ok.name), _count(bad.name, "failure"), _count(ok.name, "retry"))

    metrics._on_task_prerun(task_id="a")
    metrics._on_task_postrun(task_id="a", task=ok, state="SUCCESS")
    metrics._on_task_prerun(task_id="b")
    metrics._on_task_failure(sender=bad)
    metrics._on_task_postrun(task_id="b", task=bad, state="FAILURE")      # counted once, by task_failure
    metrics._on_task_postrun(task_id="c", task=ok, state="RETRY")         # no prerun: counted, no duration

    assert _count(ok.name, "success") == before[0] + 1
    assert _observed(ok.name) == before[1] + 1
    assert _count(bad.name, "failure") == before[2] + 1
    assert _count(ok.name, "retry") == before[3] + 1
    assert _observed(bad.name) >= 1


def test_connect_celery_signals_wires_receivers():
    metrics.connect_celery_signals()
    metrics.connect_celery_signals()  # idempotent
    task = SimpleNamespace(name="t.metrics_signal")
    before = _count(task.name, "success")
    signals.task_prerun.send(sender=None, task_id="s1", task=task)
    signals.task_postrun.send(sender=None, task_id="s1", task=task, state="SUCCESS")
    assert _count(task.name, "success") == before + 1
