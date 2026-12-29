import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from api.middleware.licence import get_cached_licence
from api.services.rbac import require_permission
from api.services.user_notifications import email_backend_name
from api.services.version import APP_VERSION

logger = logging.getLogger("meridian.health")

router = APIRouter(tags=["health"])


def _probe_db() -> dict[str, Any]:
    from api.services import health_probe
    from workers.db import get_sync_engine

    try:
        engine = get_sync_engine()
    except Exception as e:  # noqa: BLE001 - class name only, never a DSN
        return {"status": "down", "latency_ms": None, "detail": type(e).__name__}
    c = health_probe.probe_db(engine)
    return {"status": c.status, "latency_ms": c.latency_ms, "detail": c.detail}


def _probe_redis() -> dict[str, Any]:
    from api.services import health_probe

    c, _depths = health_probe.probe_redis()
    return {"status": c.status, "latency_ms": c.latency_ms, "detail": c.detail}


def _probe_workers() -> dict[str, Any]:
    """Celery workers answering a broadcast ping (health_probe.probe_workers), with the queue depths."""
    from api.services import health_probe

    redis_c, depths = health_probe.probe_redis()
    c = health_probe.probe_workers(redis_c.status == "up", depths)
    return {"status": c.status, "latency_ms": c.latency_ms, "detail": c.detail}


def _probe_beat() -> dict[str, Any]:
    from api.services import health_probe

    c = health_probe.probe_beat()
    return {"status": c.status, "latency_ms": c.latency_ms, "detail": c.detail}


def _probe_disk() -> dict[str, Any]:
    from api.services import health_probe

    c = health_probe.probe_disk()
    return {"status": c.status, "latency_ms": c.latency_ms, "detail": c.detail}


# Components a request cannot be served without. Workers are reported but do not gate readiness: the worker
# container starts independently of the API, and a stopped worker must not make the API look dead to the
# container healthcheck or the update canary (they would cycle or roll back a healthy API).
GATING = ("db", "redis")


async def readiness() -> dict[str, dict[str, Any]]:
    """Postgres (SELECT 1), Redis (PING), the Celery workers (ping), the beat tick and free disk, probed in parallel; each bounded by
    health_probe.PROBE_TIMEOUT_S and never raising (a failure is ``down`` with the exception's class name,
    never its message)."""
    db, redis, workers, beat, disk = await asyncio.gather(
        asyncio.to_thread(_probe_db), asyncio.to_thread(_probe_redis), asyncio.to_thread(_probe_workers),
        asyncio.to_thread(_probe_beat), asyncio.to_thread(_probe_disk))
    return {"db": db, "redis": redis, "workers": workers, "beat": beat, "disk": disk}


@router.get("/health/live")
async def live() -> dict:
    """Liveness: the process answers. No dependency is touched, so a load balancer or restart policy never
    cycles the API because Postgres or Redis is briefly away."""
    return {"status": "ok", "version": APP_VERSION}


async def _report() -> tuple[bool, dict[str, Any]]:
    components = await readiness()
    ready = all(components[k]["status"] == "up" for k in GATING)
    return ready, {
        "status": "ok" if ready else "degraded",
        "components": components,
        "degraded": [k for k, c in components.items() if c["status"] in ("down", "degraded")],
        "version": APP_VERSION,
        "licence": get_cached_licence(),
        # graph | smtp | resend, or null when per-user email cannot be sent on this deployment
        "email_backend": email_backend_name(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/health")
async def health() -> Any:
    """Readiness: 200 with ``status: ok`` only when Postgres and Redis answer; otherwise 503 with
    ``status: degraded``. The update canary (scripts/update.sh greps "status":"ok" and reads "version") and the
    container healthcheck rely on this, so a release that cannot reach its database fails them.

    Unauthenticated, so it answers status and version only: no licence, components, email backend or LLM
    provider for an anonymous scan to fingerprint. The full report is GET /api/v1/system/health (manage_system)."""
    ready, report = await _report()
    body = {"status": report["status"], "version": APP_VERSION}
    if not ready:
        logger.warning(f"/health degraded: {report['degraded']}")
    return body if ready else JSONResponse(status_code=503, content=body)


# Module-level so a test can override it (app.dependency_overrides).
require_manage_system = require_permission("manage_system")


@router.get("/api/v1/system/health", dependencies=[Depends(require_manage_system)])
async def system_health() -> dict[str, Any]:
    """The full readiness report for administrators: per-component status (Postgres, Redis, workers, beat,
    disk), the degraded list, version, cached licence, email backend and time. Always 200; ``status`` says
    whether the API is ready."""
    return (await _report())[1]


_LLM_CACHE: dict = {"at": -1e9, "body": None}  # unauthenticated: one provider call per minute, not per hit
_LLM_TTL_S = 60.0


@router.get("/health/llm")
async def llm_health():
    import time

    if time.monotonic() - _LLM_CACHE["at"] < _LLM_TTL_S and _LLM_CACHE["body"] is not None:
        return _LLM_CACHE["body"]
    body = await _probe_llm()
    _LLM_CACHE.update(at=time.monotonic(), body=body)
    return body


async def _probe_llm():
    """Check LLM connectivity on demand.

    The frontend uses this to decide whether to show AI features prominently,
    or to show a 'degraded mode' indicator. Bounded at 10 seconds so the
    endpoint itself never hangs.
    """
    import asyncio
    from llm.provider import test_llm_connection

    try:
        ok = await asyncio.wait_for(
            asyncio.to_thread(test_llm_connection),
            timeout=10.0,
        )
        return {"llm_available": bool(ok)}
    except asyncio.TimeoutError:
        return {"llm_available": False, "reason": "timeout"}
    except Exception as e:
        # Never return str(e) — provider errors can embed the endpoint URL/key.
        logger.warning("LLM availability probe failed: %s", e)
        return {"llm_available": False, "reason": "error"}
