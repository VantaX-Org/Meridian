import os

from celery import Celery

broker_url = os.getenv("REDIS_URL", "redis://redis:6379/0")

# Extraction task time limit (run_extraction, run_sync): a full live read of a
# large object takes hours over RFC_READ_TABLE. Lives here so task modules can
# read it without importing each other.
EXTRACT_TIME_LIMIT = int(os.getenv("MERIDIAN_EXTRACT_TIME_LIMIT", "21600"))
# run_checks time limit (its task module reads it here too): a full-population check run can take a day.
CHECKS_TIME_LIMIT = int(os.getenv("MERIDIAN_CHECKS_TIME_LIMIT", str(24 * 3600)))
# run_extraction retries this long for the system's config sync (it waits before it extracts)
CONFIG_WAIT_SECONDS, CONFIG_WAIT_RETRIES = 30, 50

celery_app = Celery(
    "meridian",
    broker=broker_url,
    backend=broker_url,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Africa/Johannesburg",
    enable_utc=True,
    task_always_eager=False,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    # Recycle the child process after every task. A prefork child keeps whatever its task
    # allocated until it is replaced, and a failed extraction leaves its frames behind: the worker
    # was observed holding 16.88 GB while completely idle with no active task, leaving the 30 GB
    # box with 11 GB available. That starved the next run - MARC needed 17.1 GB against an
    # "available" figure reduced by the previous attempt's garbage - and it is why the memory guard
    # appeared to trip on memory nothing was using. One extraction per fresh child costs a process
    # start and removes the whole class of problem.
    worker_max_tasks_per_child=1,
    task_soft_time_limit=1800,   # 30 minutes — raises SoftTimeLimitExceeded
    task_time_limit=2100,        # 35 minutes — kills the task (was misspelt task_hard_time_limit, which Celery ignores)
    # acks_late tasks unacked past the visibility timeout (Redis default 1 h) are
    # redelivered while still running; keep it above the longest acks_late task (run_checks, 24 h by default,
    # outlives extraction; tests/test_celery_task_audit.py fails if any acks_late hard limit exceeds this).
    broker_transport_options={"visibility_timeout": max(EXTRACT_TIME_LIMIT, CHECKS_TIME_LIMIT) + 3600},
)

# Task counts and runtimes for Prometheus (api/utils/metrics.py), served by the worker on :9808.
from api.utils.metrics import connect_celery_signals  # noqa: E402

connect_celery_signals()

from api.utils.structured_logging import connect_celery_log_context  # noqa: E402

connect_celery_log_context()

# Auto-discover tasks in workers/tasks/
celery_app.autodiscover_tasks(["workers.tasks"])

# Explicit imports for task registration
import workers.tasks.run_checks  # noqa: F401, E402
import workers.tasks.run_agents  # noqa: F401, E402
import workers.tasks.generate_pdf  # noqa: F401, E402
import workers.tasks.send_notifications  # noqa: F401, E402
import workers.tasks.send_user_invitation  # noqa: F401, E402
import workers.tasks.send_password_reset  # noqa: F401, E402
import workers.tasks.run_cleaning  # noqa: F401
import workers.tasks.evaluate_contracts  # noqa: F401
import workers.tasks.run_exception_scan  # noqa: F401
import workers.tasks.compute_proven_cost  # noqa: F401 — per-version proven-cost metrics
import workers.tasks.run_sync  # noqa: F401
import workers.tasks.rule_proposal_task  # noqa: F401
import workers.tasks.ai_triage  # noqa: F401
import workers.tasks.populate_stewardship_queue  # noqa: F401
import workers.tasks.snapshot_mdm_metrics  # noqa: F401
import workers.tasks.ai_health_narrative  # noqa: F401
import workers.tasks.ai_enrich_report  # noqa: F401
import workers.tasks.mining.orchestrator  # noqa: F401 — registers dedup/anomaly/relationship + mining
import workers.tasks.run_match  # noqa: F401 — match pipeline → match_scores
import workers.tasks.build_golden_records  # noqa: F401
import workers.tasks.run_golden_writeback  # noqa: F401 — golden-record write-back (simulate / approved apply)
import workers.tasks.run_batch_writeback  # noqa: F401 — approved batch write-back in chunks
import workers.tasks.run_migration  # noqa: F401 — source→source/dest migration
import workers.tasks.run_instance_move  # noqa: F401 - move to new instance (plan, preflight, load, reconcile)
import workers.tasks.run_reconciliation  # noqa: F401 — post-load reconciliation against the target
import workers.tasks.run_system_compare  # noqa: F401 — source and target system comparison
import workers.tasks.run_extraction  # noqa: F401 — live SAP extraction → checks
import workers.tasks.run_config_sync  # noqa: F401 — SPRO/FO config sync
import workers.tasks.run_load_config  # noqa: F401 — read-only config snapshot + flow derivation
import workers.tasks.run_health_check  # noqa: F401 — scheduled connection health
import workers.tasks.root_cause  # noqa: F401 — root cause by origin after analysis
import workers.tasks.run_discovery  # noqa: F401 — source-system design discovery
import workers.tasks.run_config_intelligence  # noqa: F401 — config + Z-object intelligence per version
import workers.tasks.revalidate_licence  # noqa: F401
import workers.tasks.triage_sla  # noqa: F401 — SLA sweep + auto-assign
import workers.tasks.forced_update  # noqa: F401
import workers.tasks.run_simulation  # noqa: F401 — fix what-if on a copy of the frames
import workers.tasks.send_owner_digests  # noqa: F401 — weekly owner digest (beat)
import workers.tasks.run_process_discovery  # noqa: F401 — process discovery chain and nightly prune
import workers.tasks.purge_expired  # noqa: F401 — nightly retention purge (beat)
import workers.tasks.build_worklist  # noqa: F401 — steward work list per run
import workers.tasks.reconcile_work_counts  # registers the nightly work_counts drift check (beat)
import workers.tasks.report_schedules  # noqa: F401 — scheduled reports (beat) and run now
import workers.tasks.export_centre  # noqa: F401 — export centre files (Reports)
import workers.tasks.webhooks  # outbound webhook deliveries (beat)
import workers.tasks.chat_alerts  # noqa: F401 — Slack/Teams chat alerts from env-held URLs
import workers.tasks.workflows  # noqa: F401 — approval steps past due climb the escalation chain (beat)
import workers.tasks.change_requests  # noqa: F401 — approved master data change requests written to SAP
import workers.tasks.handoff_notices  # noqa: F401 — the emails of hand-off notices (batch waiting, approved, ...)
import workers.tasks.verify_batches  # noqa: F401 — the next run's verdict on each fix batch it covered
import workers.tasks.fix_mining  # learned rules from stewards' fixes (beat)
import workers.tasks.digests  # noqa: F401 — scheduled digests and executive mailouts (beat)
import workers.tasks.aletheia_records  # noqa: F401 — a run's records to the self-hosted engine sidecar
import workers.tasks.academy  # noqa: F401 — Academy daily job: expiries, reminders, lapsed exams
import workers.scheduler  # noqa: F401, E402 — registers beat schedule


