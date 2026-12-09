# Celery task audit: limits, retries and worker-kill behaviour

Regenerate the table with `PYTHONPATH=. python3 scripts/audit_celery_tasks.py`. `tests/test_celery_task_audit.py` fails the build when a task has a soft limit at or above its hard limit, or when an `acks_late` task has a hard limit at or above the Redis `visibility_timeout`. Limits are in seconds.

## What happens when a worker is killed

Celery acknowledges a message when a worker starts the task (`acks_late` off) or when it finishes (`acks_late` on). So:

- **`acks_late` off (most tasks).** The message is gone once the task starts. A killed worker (OOM, deploy, host loss) loses the task. Nothing re-runs it. The recovery is a sweep:
  - `workers.scheduler.reap_orphans` runs every 10 minutes. It asks live workers which task ids they hold. A job in the Redis job registry whose task no worker holds is marked failed and its locks are freed. If no worker answers, it skips the cycle.
  - The `run_sync` sweeps fail a sync run whose worker is gone.
  - Periodic tasks run again at their next beat tick, so a lost periodic task is a missed tick, not a lost job.
- **`acks_late` on and `reject_on_worker_lost` on.** The message goes back on the queue when the worker dies, and another worker picks it up. These tasks must be safe to re-run:
  - `run_extraction` resumes from a checkpoint and a staged parquet kept for 72 hours.
  - `run_agents`, `run_checks`, `run_config_sync`, `discover_system`, `run_instance_move` (plan, preflight, run, reconcile), `run_load_config`, `run_migration`, `run_reconciliation` and `run_system_compare` are re-run from the start.
- **`acks_late` on, `reject_on_worker_lost` off.** `aletheia_records.send_records`, `run_config_intelligence` and `discover_process` are redelivered only when the broker redelivers the unacknowledged message (visibility timeout), not at the moment the worker dies. `discover_process` retries up to 24 times.

## Visibility timeout

Redis redelivers a message that stays unacknowledged longer than `visibility_timeout`. If that is shorter than a task's runtime, a second worker starts a copy while the first still runs. `workers/celery_app.py` sets it to `max(EXTRACT_TIME_LIMIT, CHECKS_TIME_LIMIT) + 3600`, which is about 25 hours with the defaults.

This audit found that `run_checks` (acks_late, 24 hour hard limit) was running under a 7 hour visibility timeout, so a long run could be started twice. The timeout now follows the longest `acks_late` limit. `MERIDIAN_CHECKS_TIME_LIMIT` sets the checks limit (default 86400).

The same audit found that `task_hard_time_limit` is not a Celery setting and was ignored. It is now `task_time_limit=2100`. Every task in the table sets its own limits, so this changes no behaviour today. It only applies to a future task that forgets to set them.

## Outliers worth knowing

- `run_checks` has no retry cap (`max_retries=None`).
- `run_sync` (6 hours) and `build_golden_records` (4 hours) are not `acks_late`; a kill is recovered by the sweeps above, not by redelivery.
- `discover_process` can retry 24 times.

## Table

| Task | soft (s) | hard (s) | acks_late | requeue on kill | max_retries |
|---|---|---|---|---|---|
| `forced_update_check` | 60 | 90 | no | no | 3 |
| `revalidate_licence` | 60 | 90 | no | no | 3 |
| `workers.scheduler.contract_freshness` | 300 | 360 | no | no | 3 |
| `workers.scheduler.daily_analysis` | 1800 | 1860 | no | no | 3 |
| `workers.scheduler.daily_digest` | 600 | 660 | no | no | 3 |
| `workers.scheduler.escalate_exceptions` | 300 | 360 | no | no | 3 |
| `workers.scheduler.monthly_report` | 1800 | 1860 | no | no | 3 |
| `workers.scheduler.reap_orphans` | 120 | 180 | no | no | 3 |
| `workers.scheduler.sync_profile_scheduler` | 120 | 180 | no | no | 3 |
| `workers.scheduler.weekly_archive` | 1800 | 1860 | no | no | 3 |
| `workers.scheduler.weekly_cleaning_batch` | 1800 | 1860 | no | no | 3 |
| `academy.academy_daily` | 540 | 600 | no | no | 3 |
| `ai_enrich_report.ai_enrich_report` | 300 | 360 | no | no | 3 |
| `ai_health_narrative.generate_health_narrative` | 180 | 240 | no | no | 3 |
| `ai_triage.triage_queue_items` | 300 | 360 | no | no | 1 |
| `aletheia_records.send_records` | 900 | 960 | yes | no | 3 |
| `build_golden_records.build_golden_records` | 14400 | 14700 | no | no | 3 |
| `build_worklist.build_worklist` | 3300 | 3600 | no | no | 3 |
| `change_requests.write_to_sap` | 240 | 300 | no | no | 3 |
| `chat_alerts.post` | 30 | 45 | no | no | 5 |
| `compute_proven_cost.compute_proven_cost` | 600 | 660 | no | no | 3 |
| `digests.send_due_digests` | 840 | 900 | no | no | 3 |
| `evaluate_contracts.evaluate_contracts` | 300 | 360 | no | no | 3 |
| `export_centre.run_export` | 900 | 960 | no | no | 3 |
| `fix_mining.mine_rules_from_fixes` | 900 | 960 | no | no | 3 |
| `generate_pdf.generate_pdf` | 120 | 180 | no | no | 3 |
| `handoff_notices.send_notice_email` | 60 | 90 | no | no | 3 |
| `health_samples.sample_health` | 60 | 90 | no | no | 3 |
| `learned_monitor_interim.check_interim` | 240 | 300 | no | no | 3 |
| `mining.anomaly.run_anomaly` | 600 | 720 | no | no | 3 |
| `mining.dedup.run_dedup` | 1800 | 2100 | no | no | 3 |
| `mining.house_rules.run_house_rules` | 3300 | 3600 | no | no | 3 |
| `mining.orchestrator.nightly_mining_all_tenants` | 1800 | 1920 | no | no | 3 |
| `mining.orchestrator.run_mining_for_version` | 900 | 1020 | no | no | 3 |
| `mining.relationship.run_relationship` | 600 | 720 | no | no | 3 |
| `populate_stewardship_queue.populate_queue` | 120 | 180 | no | no | 1 |
| `process_schedules.run_due_process_schedules` | 240 | 300 | no | no | 3 |
| `purge_expired.purge_expired` | 3300 | 3600 | no | no | 3 |
| `reconcile_work_counts.reconcile_work_counts` | 1800 | 1860 | no | no | 3 |
| `report_schedules.run_due_report_schedules` | 1500 | 1560 | no | no | 3 |
| `report_schedules.run_report_schedule` | 900 | 960 | no | no | 3 |
| `root_cause.root_cause_findings` | 1800 | 1860 | no | no | 3 |
| `rule_proposal_task.rule_proposal_task` | 180 | 240 | no | no | 3 |
| `run_agents.run_agents` | 1800 | 1860 | yes | yes | 3 |
| `run_batch_writeback.run_batch_writeback` | 540 | 600 | no | no | 3 |
| `run_checks.run_checks` | 86400 | 86460 | yes | yes | unlimited |
| `run_cleaning.run_cleaning` | 1800 | 2100 | no | no | 3 |
| `run_config_intelligence.run_config_intelligence` | 900 | 960 | yes | no | 3 |
| `run_config_sync.run_config_sync` | 300 | 360 | yes | yes | 3 |
| `run_discovery.discover_system` | 1500 | 1560 | yes | yes | 3 |
| `run_exception_scan.run_exception_scan` | 120 | 180 | no | no | 3 |
| `run_extraction.run_extraction` | 21600 | 21660 | yes | yes | 3 |
| `run_golden_writeback.run_golden_writeback` | 600 | 660 | no | no | 3 |
| `run_health_check.check_all_systems` | 300 | 360 | no | no | 3 |
| `run_health_check.run_health_check` | 120 | 180 | no | no | 3 |
| `run_instance_move.plan_move` | 1800 | 1860 | yes | yes | 3 |
| `run_instance_move.preflight_move` | 1800 | 1860 | yes | yes | 3 |
| `run_instance_move.reconcile_move` | 1800 | 1860 | yes | yes | 3 |
| `run_instance_move.run_move` | 1800 | 1860 | yes | yes | 3 |
| `run_load_config.run_load_config` | 1500 | 1560 | yes | yes | 3 |
| `run_match.run_cross_system_match` | 1800 | 2100 | no | no | 3 |
| `run_match.run_match` | 1800 | 2100 | no | no | 3 |
| `run_migration.run_migration` | 1800 | 1860 | yes | yes | 3 |
| `run_process_discovery.abort_runs` | 300 | 360 | no | no | 3 |
| `run_process_discovery.discover_process` | 7200 | 7500 | yes | no | 24 |
| `run_process_discovery.prune_events` | 1800 | 1860 | no | no | 3 |
| `run_reconciliation.run_reconciliation` | 1800 | 1860 | yes | yes | 3 |
| `run_simulation.run_simulation` | 3600 | 3660 | no | no | 3 |
| `run_sync.run_sync` | 21600 | 21660 | no | no | 3 |
| `run_system_compare.run_system_compare` | 1800 | 1860 | yes | yes | 3 |
| `send_notifications.send_alert_digest` | 600 | 660 | no | no | 3 |
| `send_notifications.send_notification` | 60 | 90 | no | no | 3 |
| `send_owner_digests.send_owner_digests` | 300 | 360 | no | no | 3 |
| `send_password_reset.send_password_reset_email` | 30 | 60 | no | no | 3 |
| `send_report_pack.send_report_pack` | 1800 | 1860 | no | no | 3 |
| `send_user_invitation.send_invitation_email` | 30 | 60 | no | no | 3 |
| `snapshot_mdm_metrics.snapshot_mdm_metrics` | 120 | 180 | no | no | 3 |
| `triage_sla.sla_sweep` | 240 | 300 | no | no | 3 |
| `verify_batches.verify_batches` | 240 | 300 | no | no | 3 |
| `webhooks.deliver_due_webhooks` | 50 | 58 | no | no | 3 |
| `workflows.sla_sweep` | 240 | 300 | no | no | 3 |
