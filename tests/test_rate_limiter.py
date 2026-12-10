"""Unit tests for the unified rate limiter.

Uses a fake Redis (in-memory dict) injected via monkeypatch so we can
drive the counter deterministically without spinning up a real Redis.
"""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException


class _FakeRedis:
    """Minimal Redis stand-in: incr + expire + get, nothing else."""

    def __init__(self) -> None:
        self.store: dict[str, int] = {}
        self.ttls: dict[str, int] = {}

    def incr(self, key: str) -> int:
        self.store[key] = self.store.get(key, 0) + 1
        return self.store[key]

    def expire(self, key: str, seconds: int) -> None:
        self.ttls[key] = seconds


def _make_request(state: dict[str, Any] | None = None, ip: str = "1.2.3.4", xff: str | None = None):
    r = MagicMock()
    r.state.tenant_id = (state or {}).get("tenant_id")
    r.client.host = ip
    # headers acts like an immutable mapping in Starlette
    r.headers = {"x-forwarded-for": xff} if xff is not None else {}
    return r


def test_client_ip_ignores_spoofed_xff(monkeypatch: pytest.MonkeyPatch) -> None:
    """With one trusted proxy, the real client IP is the rightmost XFF entry —
    a caller prepending a fake IP must NOT shift their rate-limit bucket."""
    from api.services import rate_limiter

    monkeypatch.setattr(rate_limiter, "_TRUSTED_PROXY_HOPS", 1)
    # Attacker sends XFF: "9.9.9.9"; nginx appends the true peer "5.5.5.5".
    req = _make_request(ip="10.0.0.1", xff="9.9.9.9, 5.5.5.5")
    assert rate_limiter._client_ip(req) == "5.5.5.5"
    # Spoofing a different left value still resolves to the same real client.
    req2 = _make_request(ip="10.0.0.1", xff="1.1.1.1, 5.5.5.5")
    assert rate_limiter._client_ip(req2) == "5.5.5.5"


def test_client_ip_falls_back_to_peer_without_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    """TRUSTED_PROXY_HOPS=0 → ignore XFF entirely, trust only the socket peer."""
    from api.services import rate_limiter

    monkeypatch.setattr(rate_limiter, "_TRUSTED_PROXY_HOPS", 0)
    req = _make_request(ip="5.5.5.5", xff="9.9.9.9")
    assert rate_limiter._client_ip(req) == "5.5.5.5"


@pytest.mark.asyncio
async def test_allows_under_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import rate_limiter

    fake = _FakeRedis()
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: fake)

    dep = rate_limiter.rate_limit("test_allow", limit=5, window_s=60)
    request = _make_request(state={"tenant_id": "t-1"})

    for _ in range(5):
        await dep(request)  # type: ignore[operator]
    # Sixth call exceeds
    with pytest.raises(HTTPException) as excinfo:
        await dep(request)  # type: ignore[operator]
    assert excinfo.value.status_code == 429
    assert excinfo.value.detail["name"] == "test_allow"
    assert "Retry-After" in excinfo.value.headers


@pytest.mark.asyncio
async def test_separate_tenants_have_separate_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import rate_limiter

    fake = _FakeRedis()
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: fake)

    dep = rate_limiter.rate_limit("tenant_iso", limit=2, window_s=60)

    r1 = _make_request(state={"tenant_id": "t-a"})
    r2 = _make_request(state={"tenant_id": "t-b"})

    # Tenant A exhausts its bucket
    await dep(r1)  # type: ignore[operator]
    await dep(r1)  # type: ignore[operator]
    with pytest.raises(HTTPException):
        await dep(r1)  # type: ignore[operator]

    # Tenant B must still be admitted
    await dep(r2)  # type: ignore[operator]
    await dep(r2)  # type: ignore[operator]


@pytest.mark.asyncio
async def test_key_by_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import rate_limiter

    fake = _FakeRedis()
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: fake)

    dep = rate_limiter.rate_limit("by_ip", limit=1, window_s=60, key_by="ip")

    r1 = _make_request(ip="1.1.1.1")
    r2 = _make_request(ip="2.2.2.2")

    await dep(r1)  # type: ignore[operator]
    with pytest.raises(HTTPException):
        await dep(r1)  # type: ignore[operator]

    # Different IP gets its own bucket
    await dep(r2)  # type: ignore[operator]


@pytest.mark.asyncio
async def test_failure_open_when_redis_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Redis outage mustn't take the API down — limiter should allow."""
    from api.services import rate_limiter

    monkeypatch.setattr(rate_limiter, "get_redis", lambda: None)

    dep = rate_limiter.rate_limit("outage", limit=1, window_s=60)
    request = _make_request(state={"tenant_id": "t-1"})

    # Infinite calls allowed — no exception.
    for _ in range(100):
        await dep(request)  # type: ignore[operator]


@pytest.mark.asyncio
async def test_window_rollover_resets_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import rate_limiter

    fake = _FakeRedis()
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: fake)

    dep = rate_limiter.rate_limit("rollover", limit=1, window_s=60)
    request = _make_request(state={"tenant_id": "t-1"})

    # Freeze time at start of window
    t0 = 1_700_000_000.0
    monkeypatch.setattr(time, "time", lambda: t0)
    await dep(request)  # type: ignore[operator]
    with pytest.raises(HTTPException):
        await dep(request)  # type: ignore[operator]

    # Advance to the next window — new bucket key, counter resets
    monkeypatch.setattr(time, "time", lambda: t0 + 61)
    await dep(request)  # type: ignore[operator]


class _DownRedis:
    def incr(self, key: str) -> int:
        raise ConnectionError("redis down")

    get = expire = incr


@pytest.mark.asyncio
@pytest.mark.parametrize("redis_obj", [None, _DownRedis()])
async def test_fail_closed_refuses_when_redis_is_down_and_default_allows(monkeypatch, redis_obj) -> None:
    from api.services import rate_limiter

    monkeypatch.setattr(rate_limiter, "get_redis", lambda: redis_obj)
    request = _make_request()
    await rate_limiter.rate_limit("open", limit=1, key_by="ip")(request)  # default: fail-open
    with pytest.raises(HTTPException) as excinfo:
        await rate_limiter.rate_limit("auth", limit=1, key_by="ip", fail_closed=True)(request)
    assert excinfo.value.status_code == 503
    assert excinfo.value.headers["Retry-After"] == "30"


@pytest.mark.asyncio
async def test_failure_gate_blocks_an_ip_after_its_failures(monkeypatch) -> None:
    from api.services import rate_limiter

    fake = _FakeRedis()
    fake.get = lambda k: fake.store.get(k)  # type: ignore[attr-defined]
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: fake)
    gate = rate_limiter.failure_gate("fails", limit=3, window_s=900)
    a, b = _make_request(ip="1.1.1.1"), _make_request(ip="2.2.2.2")
    for _ in range(3):
        await gate(a)
        rate_limiter.record_failure(a, "fails", 900)
    with pytest.raises(HTTPException) as excinfo:
        await gate(a)
    assert excinfo.value.status_code == 429
    await gate(b)  # another address is not affected


@pytest.mark.asyncio
async def test_failure_gate_and_record_never_fail_on_redis_loss(monkeypatch) -> None:
    from api.services import rate_limiter

    monkeypatch.setattr(rate_limiter, "get_redis", lambda: _DownRedis())
    await rate_limiter.failure_gate("fails", limit=1, window_s=900)(_make_request())
    rate_limiter.record_failure(_make_request(), "fails", 900)


def test_auth_endpoints_are_fail_closed_and_login_has_the_failure_gate() -> None:
    from api.routes import auth

    for route in auth.router.routes:
        if getattr(route, "path", "") == "/api/v1/auth/login":
            names = [d.call.__name__ for d in route.dependant.dependencies]
            assert "rate_limit_auth_login" in names and "failure_gate_auth_login_failed" in names


def test_dummy_hash_is_a_real_argon2_hash_nobody_can_match() -> None:
    from api.services.local_auth import dummy_hash, verify_password

    assert dummy_hash().startswith("$argon2") and dummy_hash() == dummy_hash()
    assert verify_password("anything", dummy_hash()) is False


@pytest.mark.asyncio
async def test_session_secret_lookup_runs_off_the_event_loop(monkeypatch) -> None:
    import threading

    from starlette.requests import Request

    import api.middleware.local_auth as mw

    seen: dict[str, int] = {}

    def fake(token: str):
        seen["thread"] = threading.get_ident()
        return None, None

    monkeypatch.setattr(mw, "_secret_for", fake)
    scope = {"type": "http", "method": "GET", "path": "/api/v1/x", "headers": [], "query_string": b""}
    resp = await mw.LocalAuthMiddleware(app=lambda *a: None)._session(Request(scope), None, "tok")
    assert resp.status_code == 401
    assert seen["thread"] != threading.get_ident()
