"""API and worker refuse to start on a database role that bypasses row-level security (api/services/db_role_guard.py)."""
from __future__ import annotations

import os
from typing import Any

import pytest

from api.services.db_role_guard import OVERRIDE_ENV, UnsafeDatabaseRole, check_role


class _Conn:
    def __init__(self, superuser: bool, bypass: bool) -> None:
        self.row = ("meridian", superuser, bypass)

    def execute(self, _stmt: Any) -> Any:
        row = self.row
        return type("R", (), {"one": lambda s: row})()


def test_app_role_passes() -> None:
    assert check_role(_Conn(False, False), "production", "API") is True


@pytest.mark.parametrize("superuser,bypass", [(True, False), (False, True), (True, True)])
def test_bypass_role_refused_in_production(monkeypatch: pytest.MonkeyPatch, superuser: bool, bypass: bool) -> None:
    monkeypatch.delenv(OVERRIDE_ENV, raising=False)
    with pytest.raises(UnsafeDatabaseRole, match="row-level security is OFF"):
        check_role(_Conn(superuser, bypass), "production", "API")


@pytest.mark.parametrize("env", ["development", "test"])
def test_bypass_role_allowed_in_dev_and_test(env: str) -> None:
    assert check_role(_Conn(True, False), env, "worker") is False


def test_override_lets_it_start_and_logs_an_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv(OVERRIDE_ENV, "1")
    assert check_role(_Conn(False, True), "production", "API") is False
    assert any(r.levelname == "ERROR" and "STARTING ANYWAY" in r.message for r in caplog.records)


class _Engine:
    """Stands in for create_engine: records the pool class and whether it was disposed."""
    made: list["_Engine"] = []

    def __init__(self, url: str, superuser: bool, **kw: Any) -> None:
        self.url, self.kw, self.superuser, self.disposed = url, kw, superuser, False
        _Engine.made.append(self)

    def connect(self) -> Any:
        conn = _Conn(self.superuser, False)
        return type("CM", (), {"__enter__": lambda s: conn, "__exit__": lambda s, *a: None})()

    def dispose(self) -> None:
        self.disposed = True


def _fake_create_engine(monkeypatch: pytest.MonkeyPatch, superuser: bool) -> None:
    import sqlalchemy

    _Engine.made = []
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda url, **kw: _Engine(url, superuser, **kw))


@pytest.mark.parametrize("superuser", [False, True])
def test_worker_check_uses_a_throwaway_engine_never_the_shared_one(monkeypatch: pytest.MonkeyPatch, superuser: bool) -> None:
    """worker_init runs before the prefork pool forks: a pooled connection opened there would be shared by every
    child. The check builds a NullPool engine, disposes it, and leaves workers.db's shared engine unbuilt."""
    from sqlalchemy.pool import NullPool

    from api.config import settings
    from workers import celery_app, db

    monkeypatch.delenv(OVERRIDE_ENV, raising=False)
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app@db/m")
    monkeypatch.setenv("DATABASE_URL_SYNC", "postgresql://app@db/m")
    _fake_create_engine(monkeypatch, superuser)
    if superuser:
        with pytest.raises(SystemExit):  # Celery swallows an Exception from a signal receiver
            celery_app._worker_role_check()
    else:
        celery_app._worker_role_check()
    assert db._engine is None
    assert [e.url for e in _Engine.made] == ["postgresql://app@db/m"]  # async and sync URL are one database here
    assert all(e.kw.get("poolclass") is NullPool and e.disposed for e in _Engine.made)


def test_api_check_covers_the_async_and_sync_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services.db_role_guard import check_urls

    _fake_create_engine(monkeypatch, False)
    assert check_urls(["postgresql+asyncpg://app@db/a", "postgresql://other@db/a", ""], "production", "API")
    assert [e.url for e in _Engine.made] == ["postgresql://app@db/a", "postgresql://other@db/a"]
    assert all(e.disposed for e in _Engine.made)


def test_beat_runs_the_same_check(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.config import settings
    from workers import celery_app

    monkeypatch.delenv(OVERRIDE_ENV, raising=False)
    monkeypatch.setattr(settings, "env", "production")
    monkeypatch.setenv("DATABASE_URL_SYNC", "postgresql://owner@db/m")
    _fake_create_engine(monkeypatch, True)
    with pytest.raises(SystemExit):
        celery_app._beat_role_check()


def test_child_process_drops_inherited_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    from workers import celery_app, db

    calls: list = []
    monkeypatch.setattr(db, "_engine", type("E", (), {"dispose": lambda s, close=True: calls.append(close)})())
    celery_app._fresh_pool_in_child()
    assert calls == [False]  # close=False: the parent's connections are left to the parent
    monkeypatch.setattr(db, "_engine", None)
    celery_app._fresh_pool_in_child()  # nothing built yet: nothing to do


@pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="needs the test Postgres")
def test_against_the_test_database() -> None:
    """The test owner role is a superuser: refused as production, allowed as test."""
    from sqlalchemy import create_engine

    from api.services.db_role_guard import check_urls

    url = os.environ["MERIDIAN_TEST_DB_URL"]
    eng = create_engine(url)
    with eng.connect() as c:
        bypass = c.execute(__import__("sqlalchemy").text(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()
    if bypass:
        with pytest.raises(UnsafeDatabaseRole):
            check_urls([url], "production", "API")
    assert check_urls([url], "test", "API") is (not bypass)
