"""Tests run as a development deployment (no licence key needed; see api/middleware/licence.py)."""

import os
import zlib

import pytest

os.environ.setdefault("MERIDIAN_ENV", "development")

# Route tests run the app against the test DB, as CI does (unit-tests.yml sets these).
# Without them the app engine points at the compose host "db" and every request
# fails with socket.gaierror.
if _test_db := os.environ.get("MERIDIAN_TEST_DB_URL"):
    os.environ.setdefault("DATABASE_URL", _test_db.replace("postgresql://", "postgresql+asyncpg://", 1))
    os.environ.setdefault("DATABASE_URL_SYNC", _test_db)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """PYTEST_SHARD="i/n" keeps only shard i (1-based) of n, split by test id.

    CI runs the suite as n parallel jobs. Split per test, not per file: one
    rule-proof file holds over half the suite. Module fixtures are rebuilt
    in each shard that uses them.
    """
    shard = os.environ.get("PYTEST_SHARD")
    if not shard:
        return
    i, n = (int(p) for p in shard.split("/"))
    keep, drop = [], []
    for item in items:
        (keep if zlib.crc32(item.nodeid.encode()) % n == i - 1 else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


@pytest.fixture(autouse=True)
def _session_revocation_off(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """LocalAuthMiddleware reads users.token_version for every session token (session revocation).
    Route tests bypass authentication by stubbing the token decode with a user that need not exist,
    so the lookup answers "version 0" for them. Tests marked ``session_revocation`` keep the real one."""
    if request.node.get_closest_marker("session_revocation"):
        return
    try:
        import api.middleware.local_auth  # noqa: F401
    except ModuleNotFoundError:
        return  # engine-only environments (the 400k perf bench installs no web stack) have
        # no auth middleware and run no route tests — there is nothing here to neutralise.
    monkeypatch.setattr("api.middleware.local_auth._current_token_version", lambda _uid, _tid: 0)


@pytest.fixture(autouse=True)
def _live_writeback_on(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fakes stand in for SAP, so write paths run with the flag on. Tests marked ``writeback_off`` keep it off."""
    if request.node.get_closest_marker("writeback_off"):
        return
    try:
        from api.config import settings
    except ModuleNotFoundError:
        return
    monkeypatch.setattr(settings, "live_writeback_enabled", True, raising=False)
