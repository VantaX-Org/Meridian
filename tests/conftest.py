"""Tests run as a development deployment (no licence key needed; see api/middleware/licence.py)."""

import ipaddress
import os
import socket
import zlib
from typing import Optional
from urllib.parse import urlsplit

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
def _must_change_off(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The must_change_password check reads users; route tests stub auth with users that need not exist.
    Tests marked ``must_change`` keep the real lookup (they stub the DB read themselves)."""
    if request.node.get_closest_marker("must_change"):
        return
    try:
        import api.middleware.local_auth  # noqa: F401
    except ModuleNotFoundError:
        return
    monkeypatch.setattr("api.middleware.local_auth._must_change_password", lambda _uid, _tid: False)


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
def _mfa_and_step_up_off(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """LocalAuthMiddleware reads the tenant's session policy and the user's MFA state for a password session, and live
    write approvals need a step-up within five minutes (api/services/step_up.py). Route tests stub the token decode
    with a user that need not exist and carries no sign-in time, so these answer "default policy, no MFA needed,
    stepped up". Tests marked ``mfa`` keep the real ones."""
    if request.node.get_closest_marker("mfa"):
        return
    try:
        import api.middleware.local_auth  # noqa: F401
        import api.services.step_up  # noqa: F401
        from api.services.local_auth import SessionPolicy
    except ModuleNotFoundError:
        return
    monkeypatch.setattr("api.middleware.local_auth._session_policy", lambda _tid: SessionPolicy())
    monkeypatch.setattr("api.middleware.local_auth._mfa_state", lambda _uid, _tid: (False, False))
    monkeypatch.setattr("api.services.step_up.step_up_fresh", lambda _claims: True)


@pytest.fixture(autouse=True)
def _outbound_dns_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Webhook/alert URL checks (api/services/outbound_url.py) resolve the host; tests run offline, so every name
    resolves to a public address. tests/test_outbound_url.py sets its own resolver."""
    from api.services import outbound_url

    monkeypatch.setattr(outbound_url, "_resolve", lambda host, port: ["8.8.8.8"])


class SimClock:
    """A clock that only moves when something sleeps on it: a wait costs no real time."""

    def __init__(self) -> None:
        import threading

        self.now = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.now += max(0.0, seconds)


@pytest.fixture(autouse=True)
def _sf_rate_budget_simulated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test gets its own SuccessFactors tenant budgets (sap.successfactors.rate_guard) on a simulated clock, so
    a suite that sends hundreds of calls neither waits a minute per 17 upserts nor shares a budget with the test
    before it. tests/test_sf_rate_budget.py drives the guard itself."""
    from sap import successfactors as sf

    clock, guards = SimClock(), {}

    def guard(host: str, company_id: str) -> "sf.RateGuard":
        return guards.setdefault((host.lower(), company_id or ""), sf.RateGuard(clock=clock, sleep=clock.sleep))

    monkeypatch.setattr(sf, "rate_guard", guard)


class _WindowCounters:
    """The part of Redis the API's rate limiter uses (incr, expire, get), in memory."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def expire(self, key: str, ttl: int) -> bool:
        return True

    def get(self, key: str) -> Optional[int]:
        return self.counts.get(key)


@pytest.fixture(autouse=True)
def _rate_limits_per_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test gets its own rate-limit counters (api/services/rate_limiter.py), so the fixed-window buckets of one
    test, or of another test process on the same Redis, never push a later request into a 429. The limits still
    apply inside a test; tests/test_rate_limiter.py and the route tests that count to the limit patch get_redis
    themselves."""
    from api.services import rate_limiter

    counters = _WindowCounters()
    monkeypatch.setattr(rate_limiter, "get_redis", lambda: counters)


# ---------------------------------------------------------------------------------------------------------------------
# Network guard. A test may reach the local Postgres and Redis it was pointed at, and loopback servers it started itself
# (a stub HTTP server, a throwaway redis-server on a port this process bound first). Any other connect is refused with
# NetworkBlocked before a packet leaves, and the test that tried it fails, even when the code under test swallows the
# error. No SAP system, SaaS API or LLM provider can be reached from the suite by accident.
# ---------------------------------------------------------------------------------------------------------------------
class NetworkBlocked(ConnectionRefusedError):
    """Raised instead of a real connect. A ConnectionRefusedError, so code under test takes its offline path."""


_URL_ENVS = ("MERIDIAN_TEST_DB_URL", "DATABASE_URL", "DATABASE_URL_SYNC", "DATABASE_URL_MIGRATE", "REDIS_URL",
             "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND")
_LOCAL_SERVICE_PORTS = {5432, 6379}   # the Postgres and Redis services CI and the dev compose file publish
_bound_ports: set[int] = set()        # loopback ports a socket in this process bound (stub servers)
_blocked: list[str] = []              # connects refused during the current test
_real_connect, _real_connect_ex, _real_bind = socket.socket.connect, socket.socket.connect_ex, socket.socket.bind


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _allowed_services() -> set[tuple[str, int]]:
    """(address, port) of every service a URL variable names, resolved once when the guard is installed."""
    out: set[tuple[str, int]] = set()
    for env in _URL_ENVS:
        url = os.environ.get(env)
        if not url:
            continue
        u = urlsplit(url)
        if not u.hostname:
            continue
        port = u.port or (6379 if u.scheme.startswith("redis") else 5432)
        try:
            out |= {(ai[4][0], port) for ai in socket.getaddrinfo(u.hostname, port, type=socket.SOCK_STREAM)}
        except OSError:
            pass
    return out


_services: set[tuple[str, int]] = set()


def _permitted(sock: socket.socket, address) -> bool:
    if sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(address, tuple):
        return True   # Unix sockets (a local Postgres socket, the Docker socket is never used by tests) stay open
    host, port = str(address[0]), int(address[1])
    if (host, port) in _services:
        return True
    return _is_loopback(host) and (port in _LOCAL_SERVICE_PORTS or port in _bound_ports)


def _refuse(address) -> NetworkBlocked:
    msg = f"network guard: tests may not connect to {address!r} (only local Postgres, Redis and in-process servers)"
    _blocked.append(msg)
    return NetworkBlocked(msg)


def _guarded_connect(self: socket.socket, address) -> None:
    if not _permitted(self, address):
        raise _refuse(address)
    return _real_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address) -> int:
    if not _permitted(self, address):
        _refuse(address)
        return 111   # ECONNREFUSED: connect_ex reports, it does not raise
    return _real_connect_ex(self, address)


def _tracking_bind(self: socket.socket, address) -> None:
    _real_bind(self, address)
    if self.family in (socket.AF_INET, socket.AF_INET6):
        _bound_ports.add(self.getsockname()[1])


def pytest_configure(config: pytest.Config) -> None:
    if os.environ.get("MERIDIAN_TEST_ALLOW_NETWORK") == "1":   # an explicit, visible opt-out for a live probe
        return
    _services.update(_allowed_services())
    socket.socket.connect, socket.socket.connect_ex, socket.socket.bind = (
        _guarded_connect, _guarded_connect_ex, _tracking_bind)


def pytest_unconfigure(config: pytest.Config) -> None:
    socket.socket.connect, socket.socket.connect_ex, socket.socket.bind = _real_connect, _real_connect_ex, _real_bind


@pytest.fixture(autouse=True)
def _no_real_network(request: pytest.FixtureRequest) -> None:
    """Fail the test that tried to reach the network, even if the code under test caught the refusal. A test marked
    ``offline_probe`` points code at an address on purpose to prove it degrades: the refusal is what it wants."""
    _blocked.clear()
    yield
    if _blocked and request.node.get_closest_marker("offline_probe"):
        _blocked.clear()
    if _blocked:
        tried = sorted(set(_blocked))
        _blocked.clear()
        pytest.fail("\n".join(tried), pytrace=False)


def pytest_terminal_summary(terminalreporter, exitstatus: int, config: pytest.Config) -> None:
    """Say once why the Postgres tests did not run, instead of leaving them in an anonymous skip count."""
    if os.environ.get("MERIDIAN_TEST_DB_URL"):
        return
    n = sum(1 for r in terminalreporter.stats.get("skipped", [])
            if "MERIDIAN_TEST_DB_URL" in str(getattr(r, "longrepr", "")))
    if n:
        terminalreporter.write_line(
            f"{n:,} Postgres tests skipped: MERIDIAN_TEST_DB_URL is not set. Point it at a throwaway Postgres 16 "
            "database (CI does) for a full run; a green run without it is not a full run.", yellow=True)
