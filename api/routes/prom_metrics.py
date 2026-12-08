"""Prometheus /metrics endpoint.

Unauthenticated on purpose: standard Prometheus scrape pattern assumes
the endpoint is only reachable on the cluster's internal network. In
customer deployments the endpoint is exposed only on the private docker
network (nginx doesn't proxy it), so external scrapers never see it.

Mounted at the root `/metrics` so standard Prometheus service-discovery
finds it without extra config.
"""

from fastapi import APIRouter
from starlette.responses import Response

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

import logging
import os

from api.utils.metrics import CELERY_QUEUE_DEPTH, JOBS_STALE, REGISTRY

logger = logging.getLogger("meridian.metrics")

router = APIRouter(tags=["metrics"])


def _refresh_scrape_gauges() -> None:
    """Queue depth and stale jobs, read from Redis at scrape time (-1 when Redis cannot say), for the
    CeleryQueueBacklog and StuckJobs alerts."""
    from api.services import jobs
    from api.services.health_probe import queue_names
    from api.services.task_progress import _redis_client

    client = _redis_client()
    for q in queue_names():
        try:
            CELERY_QUEUE_DEPTH.labels(queue=q).set(int(client.llen(q)) if client is not None else -1)
        except Exception as exc:
            logger.warning("queue depth %s: %s", q, exc)
            CELERY_QUEUE_DEPTH.labels(queue=q).set(-1)
    try:
        JOBS_STALE.set(jobs.stale_job_count(float(os.getenv("MERIDIAN_JOB_STALE_SECONDS", jobs.STALE_SECONDS))))
    except Exception as exc:
        logger.warning("stale jobs: %s", exc)
        JOBS_STALE.set(-1)


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> Response:
    """Expose the Prometheus text format for scraping. Sync on purpose: the Redis reads run in the threadpool."""
    _refresh_scrape_gauges()
    payload = generate_latest(REGISTRY)
    return Response(content=payload, media_type=CONTENT_TYPE_LATEST)
