"""Celery config: real time-limit key, per-task limits, and no redelivery of SAP-writing tasks."""
from workers.celery_app import celery_app


def _own_tasks():
    return {n: t for n, t in celery_app.tasks.items() if n.startswith(("workers.", "revalidate_licence", "forced_update_check"))}


def test_global_hard_limit_uses_real_celery_key():
    assert celery_app.conf.task_time_limit and "task_hard_time_limit" not in celery_app.conf.changes
    assert celery_app.conf.task_time_limit > celery_app.conf.task_soft_time_limit


def test_every_task_has_its_own_limits():
    bad = [n for n, t in _own_tasks().items()
           if not (t.soft_time_limit and t.time_limit and t.time_limit > t.soft_time_limit)]
    assert not bad, f"tasks relying on the global default limits: {bad}"


def test_sap_writing_tasks_are_not_redelivered():
    for name in ("workers.tasks.run_instance_move.run_move", "workers.tasks.run_batch_writeback.run_batch_writeback",
                 "workers.tasks.run_golden_writeback.run_golden_writeback",
                 "workers.tasks.change_requests.write_to_sap"):
        t = celery_app.tasks[name]
        assert not t.acks_late and not t.reject_on_worker_lost, name


def test_idempotent_analysis_tasks_keep_redelivery():
    # run_migration / run_reconciliation only read datasets and rewrite their own result rows
    for name in ("workers.tasks.run_migration.run_migration", "workers.tasks.run_reconciliation.run_reconciliation"):
        assert celery_app.tasks[name].acks_late
