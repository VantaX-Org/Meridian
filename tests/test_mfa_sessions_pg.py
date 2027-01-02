"""Session lifetimes, two-step sign-in and step-up over HTTP, behind the real LocalAuthMiddleware on Postgres.

Covers OWASP ASVS 4.0.3 V3.3.2 at level 2 (idle 30 minutes, absolute 12 hours, per tenant and never longer), TOTP
enrolment with a secret and QR shown once and recovery codes kept as Argon2id hashes, the second step of a password
sign-in, replay refusal, lockout on guessed codes, the hold on an administrator who has not enrolled, the tenant's
MFA-for-everyone switch, an administrator's reset, and the five-minute step-up a live write approval needs.

Runs with MERIDIAN_TEST_DB_URL (see tests/test_session_revocation_pg.py); skipped otherwise.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import jwt
import pytest
from sqlalchemy import Engine, text

from tests.test_rbac_escalation_pg import owner, pytestmark  # noqa: F401  (owner is a module-scoped fixture)

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

pytestmark = [pytestmark, pytest.mark.mfa, pytest.mark.session_revocation, pytest.mark.must_change]

DEV = "00000000-0000-0000-0000-000000000001"
PW = "the-original-password"
LIVE = "/api/v1/test-live-approve"


def _user(owner: Engine, role: str = "viewer") -> tuple[str, str, str]:
    from api.services.local_auth import generate_jwt_secret, hash_password

    uid, email = str(uuid.uuid4()), f"mfa-{uuid.uuid4().hex[:8]}@example.test"
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, 'Dev') ON CONFLICT (id) DO NOTHING"), {"t": DEV})
        c.execute(text("UPDATE tenants SET jwt_secret = COALESCE(jwt_secret, :s), session_idle_minutes = 30, "
                       "session_absolute_hours = 12, mfa_required = false WHERE id = :t"),
                  {"s": generate_jwt_secret(), "t": DEV})
        secret = c.execute(text("SELECT jwt_secret FROM tenants WHERE id = :t"), {"t": DEV}).scalar_one()
        c.execute(text("INSERT INTO users (id, tenant_id, email, name, role, is_active, password_hash) "
                       "VALUES (:i, :t, :e, 'Mfa', :r, true, :ph)"),
                  {"i": uid, "t": DEV, "e": email, "r": role, "ph": hash_password(PW)})
    return uid, email, secret


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, owner: Engine):  # type: ignore[no-untyped-def]
    """The auth and MFA routers and one route guarded like a live-write approval, behind the real middleware."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    import api.middleware.local_auth as mw
    from api.routes import auth, auth_mfa, systems
    from api.services.step_up import require_step_up

    for cache in ("_jwt_secret_cache", "_token_version_cache", "_must_change_cache", "_mfa_state_cache",
                  "_policy_cache"):
        monkeypatch.setattr(mw, cache, {})
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(auth_mfa.router)
    app.include_router(systems.router)

    @app.post(LIVE, dependencies=[Depends(require_step_up)])
    def approve() -> dict:
        return {"ok": True}

    app.add_middleware(mw.LocalAuthMiddleware)

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from api.deps import get_db

    async def _db():  # type: ignore[no-untyped-def]
        # TestClient runs each request on its own event loop: an engine per request, no pooled connection.
        aeng = create_async_engine(owner.url.set(drivername="postgresql+asyncpg"), poolclass=NullPool)
        try:
            async with AsyncSession(aeng, expire_on_commit=False) as session:
                yield session
        finally:
            await aeng.dispose()

    app.dependency_overrides[get_db] = _db
    for dep in (auth._login_rate_limit, auth._login_failure_gate, auth._change_password_rate_limit,
                auth_mfa._verify_rate_limit, auth_mfa._verify_failure_gate, auth_mfa._self_rate_limit,
                auth_mfa._step_up_rate_limit):
        app.dependency_overrides[dep] = lambda: None
    yield TestClient(app)
    with owner.begin() as c:
        c.execute(text("UPDATE tenants SET session_idle_minutes = 30, session_absolute_hours = 12, "
                       "mfa_required = false WHERE id = :t"), {"t": DEV})


def _csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("mn_csrf") or ""}


def _login(client: TestClient, email: str) -> dict:
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()


def _claims(client: TestClient, secret: str) -> dict:
    return jwt.decode(client.cookies["mn_auth_token"], secret, algorithms=["HS256"])


def _code(secret_b32: str, offset: int = 0) -> str:
    from api.services import totp

    return totp.hotp(totp._key(secret_b32), totp.step_at() + offset)


def _token(uid: str, email: str, secret: str, *, iat: int, auth_time: int, role: str = "viewer",
           amr: list[str] | None = None, su: int | None = None) -> str:
    claims = {"sub": uid, "tenant_id": DEV, "email": email, "role": role, "tv": 0, "iat": iat, "auth_time": auth_time,
              "exp": int(time.time()) + 3600, "amr": amr or ["pwd"]}
    if su is not None:
        claims["su"] = su
    return jwt.encode(claims, secret, algorithm="HS256")


def _me(client: TestClient, token: str):  # type: ignore[no-untyped-def]
    client.cookies.clear()
    return client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})


def _enrol(client: TestClient) -> tuple[str, list[str]]:
    r = client.post("/api/v1/auth/mfa/enrol/start", json={"password": PW}, headers=_csrf(client))
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post("/api/v1/auth/mfa/enrol/confirm", json={"code": _code(secret)}, headers=_csrf(client))
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


# ── session lifetimes ────────────────────────────────────────────────────────────────────────────────────────

def test_a_session_lasts_the_idle_limit_and_refresh_keeps_the_sign_in_time(owner, client) -> None:
    uid, email, secret = _user(owner)
    body = _login(client, email)
    assert not body["mfa_required"] and not body["mfa_enrolment_required"]
    c = _claims(client, secret)
    assert c["exp"] - c["iat"] == 30 * 60 and c["amr"] == ["pwd"]
    assert "max-age=43200" in " ".join(client.post("/api/v1/auth/refresh", headers=_csrf(client))
                                       .headers.get_list("set-cookie")).lower()
    assert _claims(client, secret)["auth_time"] == c["auth_time"]


def test_an_idle_session_is_refused_after_30_minutes(owner, client) -> None:
    uid, email, secret = _user(owner)
    now = int(time.time())
    assert _me(client, _token(uid, email, secret, iat=now - 29 * 60, auth_time=now - 3600)).status_code == 200
    r = _me(client, _token(uid, email, secret, iat=now - 31 * 60, auth_time=now - 3600))
    assert r.status_code == 401 and "inactivity" in r.json()["detail"]


def test_a_session_ends_12_hours_after_sign_in_however_active(owner, client) -> None:
    uid, email, secret = _user(owner)
    now = int(time.time())
    stale = _token(uid, email, secret, iat=now - 60, auth_time=now - 12 * 3600 - 5)
    r = _me(client, stale)
    assert r.status_code == 401 and "ended" in r.json()["detail"]
    client.cookies.set("mn_auth_token", stale)
    client.cookies.set("mn_csrf", "c")
    assert client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": "c"}).status_code == 401


def test_a_tenant_may_shorten_the_limits_and_it_applies_to_issued_sessions(owner, client) -> None:
    uid, email, secret = _user(owner)
    now = int(time.time())
    eleven = _token(uid, email, secret, iat=now - 11 * 60, auth_time=now - 2 * 3600)
    assert _me(client, eleven).status_code == 200
    with owner.begin() as c:
        c.execute(text("UPDATE tenants SET session_idle_minutes = 10, session_absolute_hours = 1 WHERE id = :t"),
                  {"t": DEV})
    import api.middleware.local_auth as mw
    mw.forget_session_policy()
    assert _me(client, eleven).status_code == 401
    assert _me(client, _token(uid, email, secret, iat=now - 60, auth_time=now - 3601)).status_code == 401
    with owner.begin() as c, pytest.raises(Exception):
        c.execute(text("UPDATE tenants SET session_idle_minutes = 60 WHERE id = :t"), {"t": DEV})  # CHECK constraint


# ── enrolment and the second step ────────────────────────────────────────────────────────────────────────────

def test_enrolment_shows_the_secret_once_keeps_it_sealed_and_gives_hashed_recovery_codes(owner, client) -> None:
    uid, email, secret = _user(owner)
    _login(client, email)
    assert client.post("/api/v1/auth/mfa/enrol/start", json={"password": "wrong-password!!"},
                       headers=_csrf(client)).status_code == 422
    r = client.post("/api/v1/auth/mfa/enrol/start", json={"password": PW}, headers=_csrf(client))
    assert r.status_code == 200, r.text
    start = r.json()
    assert start["otpauth_uri"].startswith("otpauth://totp/Meridian:") and len(start["qr"]) >= 21
    assert client.post("/api/v1/auth/mfa/enrol/confirm", json={"code": "000000"},
                       headers=_csrf(client)).status_code == 422
    other = _login_second_device(client, email)
    _login(client, email)
    start = client.post("/api/v1/auth/mfa/enrol/start", json={"password": PW}, headers=_csrf(client))
    assert start.status_code == 200
    totp_secret = start.json()["secret"]
    r = client.post("/api/v1/auth/mfa/enrol/confirm", json={"code": _code(totp_secret)}, headers=_csrf(client))
    assert r.status_code == 200, r.text
    codes = r.json()["recovery_codes"]
    assert len(codes) == 10
    assert set(_claims(client, secret)["amr"]) == {"pwd", "otp"}
    with owner.connect() as c:
        row = c.execute(text("SELECT mfa_secret, mfa_pending_secret, mfa_recovery_hashes, token_version "
                             "FROM users WHERE id = :u"), {"u": uid}).one()
    assert row[0] and totp_secret not in row[0] and row[1] is None
    assert len(row[2]) == 10 and all(h.startswith("$argon2id$") for h in row[2])
    assert all(code.replace("-", "") not in " ".join(row[2]) for code in codes)
    status = client.get("/api/v1/auth/mfa").json()
    assert status["enrolled"] and status["recovery_codes_left"] == 10 and status["step_up_with"] == "code"
    assert row[3] == 1 and _me(client, other).status_code == 401  # sessions from before enrolment end


def _login_second_device(client: TestClient, email: str) -> str:
    _login(client, email)
    return client.cookies["mn_auth_token"]


def test_sign_in_needs_the_code_refuses_replay_and_locks_on_guesses(owner, client) -> None:
    uid, email, secret = _user(owner)
    _login(client, email)
    totp_secret, codes = _enrol(client)

    body = _login(client, email)
    assert body["mfa_required"] and body["token"] == "" and body["user"] is None
    assert not client.cookies.get("mn_auth_token")  # no session before the second step
    challenge = body["mfa_challenge"]
    assert client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": "123456"}).status_code == 401
    used = _code(totp_secret, +1)
    r = client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": used})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["email"] == email and set(_claims(client, secret)["amr"]) == {"pwd", "otp"}
    assert client.get("/api/v1/auth/me").status_code == 200

    challenge = _login(client, email)["mfa_challenge"]
    assert client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": used}).status_code == 401
    r = client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": codes[0].upper()})
    assert r.status_code == 200, r.text  # a recovery code, once
    challenge = _login(client, email)["mfa_challenge"]
    assert client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": codes[0]}).status_code == 401
    assert client.get("/api/v1/auth/mfa").status_code == 401  # still signed out
    with owner.connect() as c:
        assert c.execute(text("SELECT cardinality(mfa_recovery_hashes) FROM users WHERE id = :u"),
                         {"u": uid}).scalar() == 9

    for _ in range(9):
        client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": "000000"})
    with owner.connect() as c:
        assert c.execute(text("SELECT locked_until > now() FROM users WHERE id = :u"), {"u": uid}).scalar()
    r = client.post("/api/v1/auth/mfa/verify", json={"challenge": challenge, "code": _code(totp_secret)})
    assert r.status_code == 401  # locked: even the right code waits
    forged = jwt.encode({"sub": uid, "tenant_id": DEV, "purpose": "mfa_challenge", "tv": 1,
                         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, "not-the-secret", algorithm="HS256")
    assert client.post("/api/v1/auth/mfa/verify", json={"challenge": forged, "code": "123456"}).status_code == 401


def test_an_administrator_without_mfa_is_held_to_enrolment(owner, client) -> None:
    uid, email, secret = _user(owner, "admin")
    body = _login(client, email)
    assert body["mfa_enrolment_required"] and body["user"]["role"] == "admin"
    assert client.get("/api/v1/auth/me").json()["mfa_enrolment_required"]
    r = client.get("/api/v1/auth/roles")
    assert r.status_code == 403 and r.json()["code"] == "mfa_enrolment_required"
    assert client.get("/api/v1/auth/mfa").json()["required"]
    _enrol(client)
    assert client.get("/api/v1/auth/roles").status_code == 200
    assert not client.get("/api/v1/auth/me").json()["mfa_enrolment_required"]
    assert client.post("/api/v1/auth/mfa/disable", json={"password": PW, "code": "000000"},
                       headers=_csrf(client)).status_code == 409  # required for the role


def test_the_tenant_can_require_mfa_for_everyone(owner, client) -> None:
    uid, email, secret = _user(owner)
    with owner.begin() as c:
        c.execute(text("UPDATE tenants SET mfa_required = true WHERE id = :t"), {"t": DEV})
    import api.middleware.local_auth as mw
    mw.forget_session_policy()
    assert _login(client, email)["mfa_enrolment_required"]
    assert client.get("/api/v1/auth/roles").status_code == 403


def test_sso_sessions_rely_on_the_identity_provider(owner, client) -> None:
    uid, email, secret = _user(owner, "admin")
    now = int(time.time())
    sso = _token(uid, email, secret, iat=now, auth_time=now - 600, role="admin", amr=["sso"])
    assert _me(client, sso).status_code == 200 and not _me(client, sso).json()["mfa_enrolment_required"]
    client.cookies.clear()
    hdr = {"Authorization": f"Bearer {sso}"}
    assert client.get("/api/v1/auth/mfa", headers=hdr).json()["step_up_with"] == "sso"
    assert client.post("/api/v1/auth/step-up", json={"password": PW}, headers=hdr).status_code == 409
    assert client.post("/api/v1/auth/mfa/enrol/start", json={"password": PW}, headers=hdr).status_code == 409


# ── step-up ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_live_approval_needs_a_step_up_within_five_minutes(owner, client) -> None:
    uid, email, secret = _user(owner)
    now = int(time.time())
    old = _token(uid, email, secret, iat=now, auth_time=now - 600)
    client.cookies.clear()
    hdr = {"Authorization": f"Bearer {old}"}
    r = client.post(LIVE, headers=hdr)
    assert r.status_code == 401 and r.headers["x-meridian-step-up"] == "required"
    assert client.post("/api/v1/auth/step-up", json={"password": "wrong-password!!"}, headers=hdr).status_code == 422
    r = client.post("/api/v1/auth/step-up", json={"password": PW}, headers=hdr)
    assert r.status_code == 200, r.text
    fresh = r.json()["token"]
    assert r.json()["step_up_until"] >= now + 290
    claims = jwt.decode(fresh, secret, algorithms=["HS256"])
    assert claims["auth_time"] == now - 600 and claims["su"] >= now  # the sign-in time is kept
    assert client.post(LIVE, headers={"Authorization": f"Bearer {fresh}"}).status_code == 200
    stale = _token(uid, email, secret, iat=now, auth_time=now - 600, su=now - 301)
    assert client.post(LIVE, headers={"Authorization": f"Bearer {stale}"}).status_code == 401
    with owner.connect() as c:
        actions = [a for (a,) in c.execute(text("SELECT action FROM audit_log WHERE entity_id = :u ORDER BY 1"),
                                           {"u": uid})]
    assert "auth.step_up" in actions and "auth.step_up_failed" in actions


def test_once_enrolled_the_step_up_is_the_code_not_the_password(owner, client) -> None:
    uid, email, secret = _user(owner)
    _login(client, email)
    totp_secret, _codes = _enrol(client)
    with owner.connect() as c:
        tv = c.execute(text("SELECT token_version FROM users WHERE id = :u"), {"u": uid}).scalar()
    now = int(time.time())
    old = jwt.encode({"sub": uid, "tenant_id": DEV, "email": email, "role": "viewer", "tv": tv, "iat": now,
                      "auth_time": now - 900, "exp": now + 600, "amr": ["pwd", "otp"]}, secret, algorithm="HS256")
    client.cookies.clear()
    hdr = {"Authorization": f"Bearer {old}"}
    assert client.post("/api/v1/auth/step-up", json={"password": PW}, headers=hdr).status_code == 422
    r = client.post("/api/v1/auth/step-up", json={"code": _code(totp_secret, +1)}, headers=hdr)
    assert r.status_code == 200, r.text
    assert client.post(LIVE, headers={"Authorization": f"Bearer {r.json()['token']}"}).status_code == 200


# ── administration ───────────────────────────────────────────────────────────────────────────────────────────

def test_session_policy_needs_manage_users_a_step_up_and_stays_in_range(owner, client) -> None:
    uid, email, secret = _user(owner, "admin")
    now = int(time.time())
    # an administrator who enrolled (the token says otp) and signed in ten minutes ago
    with owner.begin() as c:
        c.execute(text("UPDATE users SET mfa_enabled_at = now() WHERE id = :u"), {"u": uid})
    hdr = {"Authorization": f"Bearer {_token(uid, email, secret, iat=now, auth_time=now - 600, role='admin', amr=['pwd', 'otp'])}"}
    client.cookies.clear()
    assert client.get("/api/v1/auth/session-policy", headers=hdr).json() == {
        "idle_minutes": 30, "absolute_hours": 12, "mfa_required": False}
    body = {"idle_minutes": 15, "absolute_hours": 8, "mfa_required": True}
    assert client.put("/api/v1/auth/session-policy", json=body, headers=hdr).status_code == 401  # no step-up
    fresh = {"Authorization": f"Bearer {_token(uid, email, secret, iat=now, auth_time=now - 600, role='admin', amr=['pwd', 'otp'], su=now)}"}
    assert client.put("/api/v1/auth/session-policy", json={**body, "idle_minutes": 45}, headers=fresh).status_code == 422
    assert client.put("/api/v1/auth/session-policy", json={**body, "absolute_hours": 13}, headers=fresh).status_code == 422
    r = client.put("/api/v1/auth/session-policy", json=body, headers=fresh)
    assert r.status_code == 200 and r.json() == body
    assert client.get("/api/v1/auth/mfa", headers=fresh).json()["policy"] == body
    viewer, v_email, _ = _user(owner)
    with owner.begin() as c:  # _user reset the policy; set it again for the viewer's check
        c.execute(text("UPDATE tenants SET mfa_required = false WHERE id = :t"), {"t": DEV})
    vhdr = {"Authorization": f"Bearer {_token(viewer, v_email, secret, iat=now, auth_time=now, su=now)}"}
    import api.middleware.local_auth as mw
    mw.forget_session_policy()
    assert client.get("/api/v1/auth/session-policy", headers=vhdr).status_code == 403


def test_an_administrator_resets_a_lost_device_and_ends_the_sessions(owner, client) -> None:
    uid, email, secret = _user(owner)
    _login(client, email)
    _enrol(client)
    held = client.cookies["mn_auth_token"]
    admin, a_email, _ = _user(owner, "admin")
    with owner.begin() as c:
        c.execute(text("UPDATE users SET mfa_enabled_at = now() WHERE id = :u"), {"u": admin})
    now = int(time.time())
    hdr = {"Authorization": f"Bearer {_token(admin, a_email, secret, iat=now, auth_time=now, role='admin', amr=['pwd', 'otp'])}"}
    client.cookies.clear()
    assert client.post(f"/api/v1/auth/mfa/reset/{admin}", headers=hdr).status_code == 409  # not your own
    assert client.post(f"/api/v1/auth/mfa/reset/{uid}", headers=hdr).status_code == 204
    with owner.connect() as c:
        row = c.execute(text("SELECT mfa_secret, mfa_enabled_at, mfa_recovery_hashes FROM users WHERE id = :u"),
                        {"u": uid}).one()
    assert row == (None, None, None)
    assert _me(client, held).status_code == 401
    assert not _login(client, email)["mfa_required"]


def test_opening_a_production_system_to_writes_needs_a_step_up_closing_it_never(owner, client) -> None:
    """The real route (api/routes/systems.py), behind the real permission check: 401 and the header without a step-up,
    done after one; closing the system again needs none."""
    uid, email, secret = _user(owner, role="admin")
    sid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, environment) "
                       "VALUES (:s, :t, 'PRD', 'ecc', 'PRD')"), {"s": sid, "t": DEV})
    now = int(time.time())
    url = f"/api/v1/systems/{sid}/production-writes"
    client.cookies.clear()
    stale = {"Authorization": f"Bearer {_token(uid, email, secret, iat=now, auth_time=now - 900, role='admin', amr=['pwd', 'otp'])}"}
    r = client.patch(url, json={"enabled": True}, headers=stale)
    assert r.status_code == 401 and r.headers["x-meridian-step-up"] == "required", r.text
    with owner.connect() as c:
        assert c.execute(text("SELECT production_writes_allowed FROM sap_systems WHERE id = :s"), {"s": sid}).scalar() is False
    fresh = {"Authorization": f"Bearer {_token(uid, email, secret, iat=now, auth_time=now - 900, role='admin', amr=['pwd', 'otp'], su=now)}"}
    r = client.patch(url, json={"enabled": True}, headers=fresh)
    assert r.status_code == 200 and r.json()["production_writes_allowed"] is True, r.text
    assert client.patch(url, json={"enabled": False}, headers=stale).status_code == 200
    viewer_uid, viewer_email, _ = _user(owner, role="viewer")
    viewer = {"Authorization": f"Bearer {_token(viewer_uid, viewer_email, secret, iat=now, auth_time=now - 900)}"}
    assert client.patch(url, json={"enabled": True}, headers=viewer).status_code == 403  # the permission answers first
