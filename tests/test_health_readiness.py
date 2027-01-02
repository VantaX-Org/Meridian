"""GET /health probes Postgres and Redis and answers 503 when either is down (D-26); /health/live stays shallow.

Workers are probed and reported (with a "degraded" list) but do not gate readiness (edge-ops #41)."""

from __future__ import annotations

import os
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

UP = {"status": "up", "latency_ms": 1, "detail": None}
DOWN = {"status": "down", "latency_ms": None, "detail": "OperationalError"}


def _client(monkeypatch: pytest.MonkeyPatch, db: dict[str, Any] | None = None,
            redis: dict[str, Any] | None = None, workers: dict[str, Any] | None = None) -> TestClient:
    from api.routes import health

    monkeypatch.setattr(health, "email_backend_name", lambda: None)
    monkeypatch.setattr(health, "get_cached_licence", lambda: {})
    if db is not None:
        monkeypatch.setattr(health, "_probe_db", lambda: db)
    if redis is not None:
        monkeypatch.setattr(health, "_probe_redis", lambda: redis)
    monkeypatch.setattr(health, "_probe_workers", lambda: workers or UP)
    monkeypatch.setattr(health, "_probe_beat", lambda: UP)
    monkeypatch.setattr(health, "_probe_disk", lambda: UP)
    app = FastAPI()
    app.include_router(health.router)
    app.dependency_overrides[health.require_manage_system] = lambda: None  # the full report is admin-only
    return TestClient(app)


def _full(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/system/health")
    assert r.status_code == 200, r.text
    return r.json()


def test_ready_when_both_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _client(monkeypatch, UP, UP)
    r = c.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"  # scripts/update.sh greps for "status":"ok"
    assert '"status":"ok"' in r.text
    full = _full(c)
    assert full["components"] == {"db": UP, "redis": UP, "workers": UP, "beat": UP, "disk": UP}
    assert full["degraded"] == []
    assert {"version", "licence", "email_backend", "timestamp"} <= set(full)


def test_unauthenticated_health_answers_status_and_version_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """No licence, components, email backend or time for an anonymous scan; update.sh reads status and version."""
    for db in (UP, DOWN):
        body = _client(monkeypatch, db, UP).get("/health").json()
        assert set(body) == {"status", "version"}, body


def test_full_report_needs_manage_system(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.routes import health

    app = FastAPI()
    app.include_router(health.router)
    r = TestClient(app).get("/api/v1/system/health")
    assert r.status_code in (401, 403)


@pytest.mark.parametrize("db,redis,down", [(DOWN, UP, "db"), (UP, DOWN, "redis"), (DOWN, DOWN, None)])
def test_503_with_per_component_status_when_one_is_down(monkeypatch: pytest.MonkeyPatch, db: dict[str, Any],
                                                        redis: dict[str, Any], down: str | None) -> None:
    c = _client(monkeypatch, db, redis)
    r = c.get("/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"
    body = _full(c)
    assert body["status"] == "degraded"
    assert body["components"]["db"]["status"] == db["status"]
    assert body["components"]["redis"]["status"] == redis["status"]
    if down:
        assert body["components"][down]["detail"] == "OperationalError"
        assert body["degraded"] == [down]


def test_stopped_workers_are_reported_but_do_not_fail_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    workers = {"status": "down", "latency_ms": None, "detail": "No worker answered the ping"}
    c = _client(monkeypatch, UP, UP, workers)
    r = c.get("/health")
    assert r.status_code == 200
    body = _full(c)
    assert body["status"] == "ok"
    assert body["components"]["workers"]["status"] == "down"
    assert body["degraded"] == ["workers"]


def test_health_probe_degraded_lists_faults_only() -> None:
    from api.services.health_probe import Component, degraded

    comps = [Component(id=i, label=i, status=s) for i, s in
             (("db", "up"), ("redis", "degraded"), ("workers", "down"), ("garage", "not_configured"))]
    assert degraded(comps) == ["redis", "workers"]


def test_live_touches_no_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> dict[str, Any]:
        raise AssertionError("liveness must not probe dependencies")

    r = _client(monkeypatch, boom, boom).get("/health/live")  # type: ignore[arg-type]
    assert r.status_code == 200 and r.json()["status"] == "ok" and "version" in r.json()


@pytest.mark.offline_probe
def test_unreachable_redis_is_down_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    c = _client(monkeypatch, db=UP)
    assert c.get("/health").status_code == 503
    redis = _full(c)["components"]["redis"]
    assert redis["status"] == "down" and "127.0.0.1" not in (redis["detail"] or "")


@pytest.mark.skipif(not (os.environ.get("MERIDIAN_TEST_DB_URL") and os.environ.get("REDIS_URL")),
                    reason="needs the test Postgres (MERIDIAN_TEST_DB_URL) and Redis (REDIS_URL)")
def test_real_probes_against_the_test_services(monkeypatch: pytest.MonkeyPatch) -> None:
    c = _client(monkeypatch)
    assert c.get("/health").status_code == 200
    comps = _full(c)["components"]
    assert comps["db"]["status"] == comps["redis"]["status"] == "up"  # no worker runs beside the test services


def test_beat_and_disk_are_degraded_when_stale_or_low(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stopped beat or a nearly full disk is reported (edge-ops #41) and never gates readiness."""
    import time

    from api.services import health_probe

    stamp: dict[str, Any] = {}
    monkeypatch.setattr(health_probe, "_redis_client", lambda: type("R", (), {"get": lambda s, k: stamp.get(k)})())
    assert health_probe.probe_beat().status == "degraded"  # never ticked
    stamp[health_probe.BEAT_KEY] = str(time.time() - 60)
    assert health_probe.probe_beat().status == "up"
    stamp[health_probe.BEAT_KEY] = str(time.time() - health_probe.BEAT_STALE_S - 60)
    assert health_probe.probe_beat().status == "degraded"
    monkeypatch.setenv("MERIDIAN_DISK_WARN_GB", "1e9")
    assert health_probe.probe_disk().status == "degraded"
    monkeypatch.setenv("MERIDIAN_DISK_WARN_GB", "0")
    assert health_probe.probe_disk().status == "up"


def test_health_leaks_no_llm_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unauthenticated /health must not name the LLM provider/model or expose llm_* keys.

    Server scans hit /health anonymously; the deployment must not be identifiable as running
    a particular LLM. Connectivity stays on the authed /health/llm (bool + reason, no name)."""
    body = _client(monkeypatch, UP, UP).get("/health").json()
    assert not ({"llm_provider", "llm_source", "llm_connected"} & set(body)), body.keys()
    blob = str(body).lower()
    for mark in ("anthropic", "claude", "openai", "gpt", "ollama", "azure"):
        assert mark not in blob, f"/health leaks LLM fingerprint: {mark!r}"
