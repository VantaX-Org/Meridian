"""Prometheus metrics registry for the Meridian API.

One module so every import reaches the same Counter/Histogram objects.
Metrics are exposed at /metrics (see api/routes/prom_metrics.py) and
populated by api/middleware/metrics.py plus a few call-site hooks for
Celery tasks and the LLM provider.

Naming follows the Prometheus conventions:
    meridian_<subject>_<verb>{_total|_seconds|_bytes}

Label cardinality is kept low on purpose — tenant_id is NOT a label
because a tenant proliferation would blow up the metric count. Per-tenant
views belong in the product analytics surface, not /metrics.
"""

from __future__ import annotations

import os
import time

# The worker sets PROMETHEUS_MULTIPROC_DIR (compose: a tmpfs, wiped on restart). prometheus_client then
# keeps every value in a file there, opened as each metric is created, so the folder must exist first.
if os.getenv("PROMETHEUS_MULTIPROC_DIR"):
    os.makedirs(os.environ["PROMETHEUS_MULTIPROC_DIR"], exist_ok=True)

from prometheus_client import CollectorRegistry, Counter, Histogram, Gauge  # noqa: E402


# Dedicated registry so we don't pick up the default process/gc
# collectors twice if something else (e.g. a worker) imports prometheus_client
# in the same python image.
REGISTRY = CollectorRegistry()


# ── HTTP ─────────────────────────────────────────────────────────────────────

HTTP_REQUESTS_TOTAL = Counter(
    "meridian_http_requests_total",
    "Count of HTTP requests handled, by method, route, and status.",
    labelnames=("method", "route", "status"),
    registry=REGISTRY,
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "meridian_http_request_duration_seconds",
    "HTTP request duration, by method and route.",
    labelnames=("method", "route"),
    # Buckets tuned for a data-quality API: most calls are reads under 200ms,
    # a few uploads + analyses sit in the 1-30s band.
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
    registry=REGISTRY,
)

HTTP_REQUESTS_IN_FLIGHT = Gauge(
    "meridian_http_requests_in_flight",
    "Requests currently being handled.",
    registry=REGISTRY,
)


# ── Celery ───────────────────────────────────────────────────────────────────

CELERY_TASKS_TOTAL = Counter(
    "meridian_celery_tasks_total",
    "Celery tasks executed, by task name and status (success | failure).",
    labelnames=("task", "status"),
    registry=REGISTRY,
)

CELERY_TASK_DURATION_SECONDS = Histogram(
    "meridian_celery_task_duration_seconds",
    "Celery task runtime, by task name.",
    labelnames=("task",),
    buckets=(1.0, 5.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0),
    registry=REGISTRY,
)


# Scrape-time gauges, set by api/routes/prom_metrics.py from Redis on each scrape.
CELERY_QUEUE_DEPTH = Gauge(
    "meridian_celery_queue_depth",
    "Messages waiting on a Celery queue (Redis list length); -1 when Redis cannot say.",
    labelnames=("queue",),
    registry=REGISTRY,
)

JOBS_STALE = Gauge(
    "meridian_jobs_stale",
    "Queued or running jobs with no progress write for longer than MERIDIAN_JOB_STALE_SECONDS; -1 when unknown.",
    registry=REGISTRY,
)


_task_started: dict[str, float] = {}


def _on_task_prerun(task_id=None, **_kw) -> None:  # type: ignore[no-untyped-def]
    if task_id:
        _task_started[task_id] = time.monotonic()


def _on_task_postrun(task_id=None, task=None, state=None, **_kw) -> None:  # type: ignore[no-untyped-def]
    name = getattr(task, "name", None) or "unknown"
    started = _task_started.pop(task_id, None) if task_id else None
    if started is not None:
        CELERY_TASK_DURATION_SECONDS.labels(task=name).observe(time.monotonic() - started)
    # task_failure counts failures; postrun counts every other end state (SUCCESS, RETRY, REVOKED ...).
    if state != "FAILURE":
        CELERY_TASKS_TOTAL.labels(task=name, status="success" if state == "SUCCESS" else str(state or "unknown").lower()).inc()


def _on_task_failure(sender=None, **_kw) -> None:  # type: ignore[no-untyped-def]
    CELERY_TASKS_TOTAL.labels(task=getattr(sender, "name", None) or "unknown", status="failure").inc()


def _start_worker_metrics_server(**_kw) -> None:  # type: ignore[no-untyped-def]
    """Serve the Celery metrics of every child process on MERIDIAN_WORKER_METRICS_PORT (default 9808).

    Children are recycled after every task (worker_max_tasks_per_child=1), so their values only survive in
    the multiprocess folder; without PROMETHEUS_MULTIPROC_DIR there is nothing to serve and this does nothing."""
    if not os.getenv("PROMETHEUS_MULTIPROC_DIR"):
        return
    from prometheus_client import start_http_server
    from prometheus_client.multiprocess import MultiProcessCollector

    class _CeleryOnly:
        # The worker also imports the HTTP/audit gauges; per-pid copies of those would pile up here.
        def __init__(self) -> None:
            self.inner = MultiProcessCollector(None)

        def collect(self):  # type: ignore[no-untyped-def]
            return (m for m in self.inner.collect() if m.name.startswith("meridian_celery_"))

    registry = CollectorRegistry()
    registry.register(_CeleryOnly())  # type: ignore[arg-type]
    # ponytail: one value file per child pid accumulates until the container restarts (tmpfs);
    # move to a celery events exporter if scrape time grows.
    start_http_server(int(os.getenv("MERIDIAN_WORKER_METRICS_PORT", "9808")), registry=registry)


def connect_celery_signals() -> None:
    """Wire the Celery task metrics. Idempotent: Celery signals dedupe by receiver."""
    from celery import signals

    signals.task_prerun.connect(_on_task_prerun, weak=False, dispatch_uid="meridian_metrics_prerun")
    signals.task_postrun.connect(_on_task_postrun, weak=False, dispatch_uid="meridian_metrics_postrun")
    signals.task_failure.connect(_on_task_failure, weak=False, dispatch_uid="meridian_metrics_failure")
    signals.worker_ready.connect(_start_worker_metrics_server, weak=False, dispatch_uid="meridian_metrics_server")


# ── LLM ──────────────────────────────────────────────────────────────────────

LLM_CALLS_TOTAL = Counter(
    "meridian_llm_calls_total",
    "LLM calls dispatched, by service + result (success | error | deterministic_hit).",
    labelnames=("service", "result"),
    registry=REGISTRY,
)

LLM_CALL_DURATION_SECONDS = Histogram(
    "meridian_llm_call_duration_seconds",
    "LLM call latency, by service.",
    labelnames=("service",),
    buckets=(0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0),
    registry=REGISTRY,
)


# ── Audit ────────────────────────────────────────────────────────────────────

AUDIT_ROWS_TOTAL = Counter(
    "meridian_audit_rows_total",
    "audit_log rows appended, by result (written | dropped).",
    labelnames=("result",),
    registry=REGISTRY,
)

AUDIT_PENDING = Gauge(
    "meridian_audit_pending",
    "Outstanding fire-and-forget audit writes.",
    registry=REGISTRY,
)


# ── Checks engine ────────────────────────────────────────────────────────────

CHECKS_EXECUTIONS_TOTAL = Counter(
    "meridian_checks_executions_total",
    "Check rule executions, by engine (pandas | polars) and module.",
    labelnames=("engine", "module"),
    registry=REGISTRY,
)
