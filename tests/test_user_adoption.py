"""GET /api/v1/users/adoption: who signs in and who has done the lessons; admin and auditor only."""

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import users
from api.routes.users import adoption_row, lesson_ids

LESSONS = ("intro", "runs", "fixes")
U1, U2, U3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


class _Row(tuple):
    @property
    def _mapping(self):
        return dict(zip(("id", "name", "email", "role", "last_login", "preferences"), self))


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _DB:
    def __init__(self):
        self.sql = []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.sql.append(sql)
        if "FROM users" in sql:
            seen = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
            return _Result([
                _Row((U1, "Ada", "ada@x.example", "admin", seen,
                      {"tours_done": ["intro", "runs", "fixes"],
                       "tours_done_at": {"intro": "2026-11-01T10:00:00Z", "fixes": "2026-11-03T10:00:00Z"}})),
                _Row((U2, "Ben", "ben@x.example", "viewer", seen, {"tours_done": ["runs", "retired-lesson"]})),
                _Row((U3, "Cy", "cy@x.example", "analyst", None, None)),
            ])
        if "FROM audit_log" in sql:
            return _Result([(U1, 7), (U2, 2), (None, 4)])
        return _Result([])


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr(users, "lesson_ids", lambda: LESSONS)


def _client(db: _DB) -> TestClient:
    api = FastAPI()
    api.include_router(users.router)

    async def _db():
        yield db

    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(api)


@pytest.mark.parametrize("role", ["admin", "auditor"])
def test_admin_and_auditor_read(role):
    db = _DB()
    r = _client(db).get("/api/v1/users/adoption", headers={"X-User-Role": role})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["lessons"] == list(LESSONS) and body["lessons_total"] == 3 and body["window_days"] == 30
    by = {u["name"]: u for u in body["users"]}
    assert by["Ada"]["status"] == "done" and by["Ada"]["signins_30d"] == 7 and by["Ada"]["lessons_done"] == 3
    assert [c["id"] for c in by["Ada"]["recently_completed"]] == ["fixes", "intro"]
    assert by["Ben"]["status"] == "pending" and by["Ben"]["lessons_done"] == 1
    assert by["Ben"]["lessons_not_done"] == ["intro", "fixes"]
    assert by["Cy"]["status"] == "never" and by["Cy"]["signins_30d"] == 0 and by["Cy"]["last_login"] is None
    signins = next(s for s in db.sql if "FROM audit_log" in s)
    assert "auth.login" in signins and "auth.sso_login" in signins


@pytest.mark.parametrize("role", ["viewer", "analyst", "steward", "data_owner"])
def test_everyone_else_is_403(role):
    r = _client(_DB()).get("/api/v1/users/adoption", headers={"X-User-Role": role})
    assert r.status_code == 403


def test_row_ignores_retired_lessons_and_counts_none_done():
    row = adoption_row({"id": U2, "last_login": "2026-12-01T00:00:00Z", "preferences": '{"tours_done": ["old"]}'}, 0, LESSONS)
    assert row["lessons_done"] == 0 and row["status"] == "pending" and row["lessons_not_done"] == list(LESSONS)


def test_shipped_tours_give_lessons():
    lesson_ids.cache_clear()
    ids = lesson_ids()
    assert len(ids) > 0 and len(ids) == len(set(ids))
