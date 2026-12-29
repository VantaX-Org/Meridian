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


def test_worker_init_exits_on_a_bypass_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """Celery swallows an Exception from a signal receiver, so the worker hook raises SystemExit."""
    from api.services import db_role_guard
    from workers import celery_app, db

    monkeypatch.delenv(OVERRIDE_ENV, raising=False)
    monkeypatch.setattr(db, "get_sync_engine", lambda: object())
    monkeypatch.setattr(db_role_guard, "check_engine", lambda *a: (_ for _ in ()).throw(UnsafeDatabaseRole("x")))
    with pytest.raises(SystemExit):
        celery_app._refuse_rls_bypass_role()


@pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="needs the test Postgres")
def test_against_the_test_database() -> None:
    """The test owner role is a superuser: refused as production, allowed as test."""
    from sqlalchemy import create_engine

    from api.services.db_role_guard import check_engine

    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    with eng.connect() as c:
        bypass = c.execute(__import__("sqlalchemy").text(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()
    if bypass:
        with pytest.raises(UnsafeDatabaseRole):
            check_engine(eng, "production", "API")
    assert check_engine(eng, "test", "API") is (not bypass)
