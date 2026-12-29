"""LocalAuthMiddleware enforces must_change_password server-side: such a user reaches only
change-password, logout and me; every other /api call is 403. API keys are unaffected."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.middleware.local_auth as mw
from api.services.local_auth import create_access_token

pytestmark = pytest.mark.must_change

SECRET = "unit-test-secret-of-at-least-32-bytes!"
UID = str(uuid.uuid4())


def _client() -> TestClient:
    app = FastAPI()
    for path in ("/api/v1/ping", "/api/v1/auth/me", "/api/v1/auth/change-password", "/api/v1/auth/logout"):
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET", "POST"])
    app.add_middleware(mw.LocalAuthMiddleware)
    return TestClient(app)


@pytest.fixture
def flag(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    state = {"must": True}
    mw._must_change_cache.clear()
    monkeypatch.setattr(mw, "_lookup_must_change", lambda _u, _t: state["must"])
    monkeypatch.setattr(mw, "_current_token_version", lambda _u, _t: 0)
    monkeypatch.setattr(mw, "_load_jwt_secret", lambda: SECRET)
    yield state
    mw._must_change_cache.clear()


def _h() -> dict[str, str]:
    tok = create_access_token(UID, mw.DEV_TENANT_ID, "u@example.test", "viewer", SECRET, token_version=0)
    return {"Authorization": f"Bearer {tok}"}


def test_must_change_user_blocked_except_allowed_routes(flag: dict[str, bool]) -> None:
    c = _client()
    r = c.get("/api/v1/ping", headers=_h())
    assert r.status_code == 403 and "change your password" in r.json()["detail"]
    assert c.post("/api/v1/ping", headers=_h()).status_code == 403
    assert c.get("/api/v1/auth/me", headers=_h()).status_code == 200
    assert c.post("/api/v1/auth/change-password", headers=_h()).status_code == 200
    assert c.post("/api/v1/auth/logout", headers=_h()).status_code == 200


def test_normal_user_unaffected(flag: dict[str, bool]) -> None:
    flag["must"] = False
    assert _client().get("/api/v1/ping", headers=_h()).status_code == 200


def test_forget_token_version_clears_flag_cache(flag: dict[str, bool]) -> None:
    c = _client()
    assert c.get("/api/v1/ping", headers=_h()).status_code == 403
    flag["must"] = False
    mw.forget_token_version(UID)  # what change-password does
    assert c.get("/api/v1/ping", headers=_h()).status_code == 200


def test_true_is_never_cached_so_other_workers_see_a_password_change(flag: dict[str, bool]) -> None:
    c = _client()
    assert c.get("/api/v1/ping", headers=_h()).status_code == 403
    flag["must"] = False  # another worker cleared it; this process has no cache entry to forget
    assert c.get("/api/v1/ping", headers=_h()).status_code == 200
