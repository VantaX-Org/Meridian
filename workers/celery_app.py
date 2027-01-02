import os

from celery import Celery

from api.secret_files import load_secret_files

load_secret_files()  # NAME_FILE secrets (REDIS_URL_FILE and others) before anything reads the environment

broker_url = os.getenv("REDIS_URL", "redis://redis:6379/0")

# Extraction task time limit (run_extraction, run_sync): a full live read of a
# large object takes hours over RFC_READ_TABLE. Lives here so task modules can
# read it without importing each other.
EXTRACT_TIME_LIMIT = int(os.getenv("MERIDIAN_EXTRACT_TIME_LIMIT", "21600"))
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
    # Defaults only: every task in workers/ sets its own soft_time_limit + time_limit
    # (tests/test_celery_limits.py enforces it). `task_hard_time_limit` is not a Celery key; the
    # real one is task_time_limit, so no global hard limit was ever applied.
    task_soft_time_limit=1800,   # 30 minutes — raises SoftTimeLimitExceeded
    task_time_limit=2100,        # 35 minutes — kills the task
    # acks_late tasks unacked past the visibility timeout (Redis default 1 h) are
    # redelivered while still running; keep it above the longest task (extraction).
    broker_transport_options={"visibility_timeout": EXTRACT_TIME_LIMIT + 3600},
)

# Task counts and runtimes for Prometheus (api/utils/metrics.py), served by the worker on :9808.
from api.utils.metrics import connect_celery_signals  # noqa: E402

connect_celery_signals()

from celery.signals import beat_init, worker_init, worker_process_init  # noqa: E402


def _refuse_rls_bypass_role(process: str = "worker") -> None:
    """A superuser or BYPASSRLS role turns tenant isolation off: refuse to start (api/services/db_role_guard.py).
    Runs in the Celery main process before the pool forks, so it uses a throwaway NullPool engine and never the
    shared workers.db engine (a pooled connection there would be inherited by every child)."""
    import logging

    from api.config import settings
    from api.services.db_role_guard import UnsafeDatabaseRole, check_urls, env_urls

    log = logging.getLogger("meridian.db_role_guard")
    try:
        check_urls(env_urls(), settings.env, process)
    except UnsafeDatabaseRole as e:
        log.critical(str(e))
        # SystemExit, not the error itself: Celery's Signal.send logs and swallows an Exception from a receiver.
        raise SystemExit(3) from e
    except Exception as e:  # noqa: BLE001 - an unreachable database is reported by the health probes
        log.warning(f"Database role check skipped: {type(e).__name__}")


@worker_init.connect
def _worker_role_check(**_: object) -> None:
    _refuse_rls_bypass_role("worker")


@beat_init.connect
def _beat_role_check(**_: object) -> None:
    _refuse_rls_bypass_role("beat")


@worker_process_init.connect
def _fresh_pool_in_child(**_: object) -> None:
    """Belt and braces: a child never reuses a connection opened in the parent before the fork."""
    from workers import db

    if db._engine is not None:
        db._engine.dispose(close=False)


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
import workers.tasks.run_sf_preflight  # noqa: F401 — SF count, permission and feature probe
import workers.tasks.run_s4_catalogue  # noqa: F401 — S/4HANA Cloud service $metadata read
import workers.tasks.run_destination_load  # noqa: F401 — a load of the load contract, off the request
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
import workers.tasks.fix_drafts_bulk  # noqa: F401 — verified fix drafts for every failing rule and move check (on request)
import workers.tasks.digests  # noqa: F401 — scheduled digests and executive mailouts (beat)
import workers.tasks.aletheia_records  # noqa: F401 — a run's records to the self-hosted engine sidecar
import workers.tasks.academy  # noqa: F401 — Academy daily job: expiries, reminders, lapsed exams
import workers.tasks.snapshots  # noqa: F401 — snapshot verification and the nightly seal, compact, verify
import workers.tasks.ledger  # noqa: F401 — decision ledger back-fill and nightly anchor
import workers.tasks.decision_guard  # noqa: F401 — source edit guard after a delta extraction
import workers.tasks.replay  # noqa: F401 — original run digests and replays
import workers.tasks.rule_tuning  # noqa: F401 — rule precision, demotions and the review queue
import workers.tasks.key_forecast  # noqa: F401 — key and number collision forecast
import workers.tasks.normalisation  # noqa: F401 — word list learning and term impact
import workers.tasks.process_evidence  # noqa: F401 — process evidence runs, schedule and pruning
import workers.tasks.blast  # noqa: F401 — blast assessments of large batches, merge request expiry
import workers.tasks.shadow_load  # noqa: F401 — W4 shadow load: load log ingest and comparison
import workers.tasks.readiness_forecast  # noqa: F401 — W4 daily readiness snapshot and exit forecast
import workers.tasks.cutover  # noqa: F401 — W4 cutover step timings and simulation
import workers.tasks.evidence  # noqa: F401 — W4 signed evidence packs and nightly verification
import workers.tasks.rule_gate  # noqa: F401 — W5 precision gate sampling, intent tests, daily reassessment
import workers.tasks.attributes  # noqa: F401 — W5 attributes from text
import workers.tasks.record_contracts  # noqa: F401 — W5 record-level contract evaluation
import workers.scheduler  # noqa: F401, E402 — registers beat schedule


