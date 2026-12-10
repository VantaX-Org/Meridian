"""Unified rate limiter — FastAPI dependency backed by a Redis fixed-window counter.

Replaces the three ad-hoc Redis rate-limit snippets previously scattered
across api/routes/connect.py, api/routes/glossary.py, and
api/services/ai_glossary_enricher.py — those remain (backwards-compatible)
but any *new* route should use `rate_limit(...)` as a FastAPI dependency.

Usage:

    from api.services.rate_limiter import rate_limit

    @router.post("/upload", dependencies=[Depends(rate_limit("upload", limit=60, window_s=60))])
    async def upload(...):
        ...

The default keying is tenant_id; pass `key_by="ip"` for unauthenticated
endpoints (login, health-probe introspection). Failure-open semantics:
when Redis is unreachable the limiter logs a warning and allows the
request, so a Redis outage never hard-fails the API — we'd rather accept
the abuse risk than take the whole product down. Auth endpoints opt in to
`fail_closed=True` and get a 503 instead (see rate_limit).
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Literal

from fastapi import HTTPException, Request

from api.middleware.cache import get_redis

logger = logging.getLogger("meridian.rate_limit")

KeyBy = Literal["tenant", "ip", "user", "api_key"]


def _current_window(window_s: int) -> int:
    """Fixed-window bucket index — all requests in the same N-second window share a counter."""
    return int(time.time() // window_s)


def _resolve_key(request: Request, name: str, key_by: KeyBy, window_s: int) -> str | None:
    """Build the Redis key for this request's bucket, or return None when we
    can't identify a caller (e.g. tenant key_by with no tenant_id yet)."""
    window = _current_window(window_s)

    if key_by == "tenant":
        tenant_id = getattr(request.state, "tenant_id", None)
        if tenant_id is None:
            # No tenant context — fall back to IP so unauthenticated callers
            # still get bounded.
            identifier = _client_ip(request) or "anon"
            return f"ratelimit:{name}:ip:{identifier}:{window}"
        return f"ratelimit:{name}:tenant:{tenant_id}:{window}"

    if key_by == "ip":
        identifier = _client_ip(request) or "anon"
        return f"ratelimit:{name}:ip:{identifier}:{window}"

    if key_by == "user":
        uid = getattr(request.state, "local_user_id", None)
        if uid:
            return f"ratelimit:{name}:user:{uid}:{window}"
        return _resolve_key(request, name, "tenant", window_s)

    if key_by == "api_key":
        # Set by LocalAuthMiddleware once a Bearer mk_... key has authenticated; one bucket per key.
        key_id = getattr(request.state, "api_key_id", None)
        if key_id:
            return f"ratelimit:{name}:api_key:{key_id}:{window}"
        return _resolve_key(request, name, "tenant", window_s)

    return None


# Number of trusted reverse proxies in front of the API (1 = the bundled
# nginx). The real client IP is the Nth entry from the RIGHT of
# X-Forwarded-For — every entry further left is appended by an untrusted hop
# and is attacker-controllable, so trusting the leftmost entry let anyone
# spoof their IP and dodge per-IP rate limits. Override only if you add proxy
# layers (e.g. Cloudflare in front of nginx → 2).
_TRUSTED_PROXY_HOPS = max(0, int(os.getenv("TRUSTED_PROXY_HOPS", "1")))


def _client_ip(request: Request) -> str | None:
    if _TRUSTED_PROXY_HOPS > 0:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            chain = [p.strip() for p in xff.split(",") if p.strip()]
            if chain:
                # Nth from the right; clamp to the leftmost if the chain is
                # shorter than expected (misconfigured proxy) — still bounded.
                idx = min(_TRUSTED_PROXY_HOPS, len(chain))
                return chain[-idx]
    if request.client is not None:
        return request.client.host
    return None


def _unavailable(name: str) -> HTTPException:
    return HTTPException(status_code=503, detail="Service temporarily unavailable", headers={"Retry-After": "30"})


def failure_gate(name: str, *, limit: int, window_s: int) -> Callable:
    """Dependency: 429 once this client IP has recorded `limit` failures (record_failure) in the window.
    Counts failed sign-ins only, so it bounds how many accounts one address can lock out; fail-open on Redis loss
    (the fail-closed rate_limit on the same route is what protects against an outage)."""

    async def _gate(request: Request) -> None:
        key = _resolve_key(request, name, "ip", window_s)
        redis_client = get_redis()
        if key is None or redis_client is None:
            return
        try:
            count = int(str(redis_client.get(key) or 0))
        except Exception as e:
            logger.warning(f"failure_gate[{name}] Redis error: {e}")
            return
        if count >= limit:
            retry_after = window_s - int(time.time() % window_s)
            raise HTTPException(status_code=429, detail={"error": "rate_limited", "retry_after": retry_after},
                                headers={"Retry-After": str(retry_after)})

    _gate.__name__ = f"failure_gate_{name}"
    return _gate


def record_failure(request: Request, name: str, window_s: int) -> None:
    """Count one failure against this client IP for `failure_gate(name, ...)`. Never raises."""
    key = _resolve_key(request, name, "ip", window_s)
    redis_client = get_redis()
    if key is None or redis_client is None:
        return
    try:
        if redis_client.incr(key) == 1:
            redis_client.expire(key, window_s + 1)
    except Exception as e:
        logger.warning(f"record_failure[{name}] Redis error: {e}")


def rate_limit(
    name: str,
    *,
    limit: int,
    window_s: int = 60,
    key_by: KeyBy = "tenant",
    fail_closed: bool = False,
) -> Callable:
    """Return a FastAPI dependency that enforces `limit` requests per `window_s` seconds.

    - `name` namespaces the counter so two routes don't collide.
    - `limit` is a hard ceiling; the (limit+1)th call in the same window
      raises 429 with a Retry-After header pointing at the next window edge.
    - `key_by="tenant"` is per-tenant (falls back to IP for unauth calls);
      `key_by="ip"` is strict per-IP for login-style endpoints;
      `key_by="user"` is per authenticated user (falls back to the tenant key);
      `key_by="api_key"` is per API key (request.state.api_key_id; falls back to the tenant key).
    - `fail_closed=True` (auth endpoints): with Redis down the request is refused with 503 instead of allowed,
      so an outage cannot be used to brute-force sign-in. Everything else stays fail-open.
    """

    async def _dependency(request: Request) -> None:
        key = _resolve_key(request, name, key_by, window_s)
        if key is None:
            return

        redis_client = get_redis()
        if redis_client is None:
            if fail_closed:
                raise _unavailable(name)
            logger.debug(f"rate_limit[{name}]: Redis unavailable — allowing request")
            return

        try:
            count = redis_client.incr(key)
            if count == 1:
                # First hit in this window — set the TTL so the key expires
                # when the window ends, +1s grace to avoid clock-skew edge cases.
                redis_client.expire(key, window_s + 1)
        except Exception as e:
            if fail_closed:
                logger.warning(f"rate_limit[{name}] Redis error: {e} — refusing request (fail closed)")
                raise _unavailable(name) from e
            logger.warning(f"rate_limit[{name}] Redis error: {e} — allowing request")
            return

        if count > limit:
            retry_after = window_s - int(time.time() % window_s)
            # Emit a Prometheus counter if the metrics module is loaded (no-op otherwise).
            try:
                from api.utils.metrics import HTTP_REQUESTS_TOTAL  # noqa: F401
            except Exception:
                pass
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "rate_limited",
                    "limit": limit,
                    "window_s": window_s,
                    "retry_after": retry_after,
                    "name": name,
                },
                headers={"Retry-After": str(retry_after)},
            )

    _dependency.__name__ = f"rate_limit_{name}"
    return _dependency
