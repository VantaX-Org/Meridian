"""Local authentication endpoints — login and current-user lookup.

Active only when AUTH_MODE=local.
"""

import os
import secrets
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

from api.services.rbac import (
    BUILTIN_NAMES,
    PERMISSIONS, PERSONA_ROLES, current_user_id, home_for, permissions_for, require_permission,
    unscoped_actions_sync, write_audit_sync,
)
from api.deps import get_sync_engine_or_create
from api.services.local_auth import (
    ABSOLUTE_HOURS_MAX,
    dummy_hash,
    create_access_token,
    create_mfa_challenge,
    decode_access_token,
    MIN_PASSWORD_LENGTH,
    generate_jwt_secret,
    load_policy_sync,
    mfa_needed,
    session_amr,
    session_expired,
    token_version_claim,
    validate_password,
    verify_password,
)
from api.middleware.local_auth import AUTH_COOKIE, CSRF_COOKIE, forget_token_version
from api.services.crypto import store_jwt_secret_sync, tenant_jwt_secret_sync
from api.services.rate_limiter import failure_gate, rate_limit, record_failure

# Login endpoint is unauthenticated, so rate-limit by IP: 10 attempts per
# minute. Tight enough to slow credential stuffing, loose enough that a
# legitimate user fat-fingering the password a few times isn't locked out.
_login_rate_limit = rate_limit("auth_login", limit=10, window_s=60, key_by="ip", fail_closed=True)
# Password-reset and invite-accept flows are unauthenticated and email-driven.
# Rate-limit by IP to blunt enumeration and reset-email flooding: 5/min.
_forgot_rate_limit = rate_limit("auth_forgot", limit=5, window_s=60, key_by="ip", fail_closed=True)
_reset_rate_limit = rate_limit("auth_reset", limit=5, window_s=60, key_by="ip", fail_closed=True)
_invite_rate_limit = rate_limit("auth_invite", limit=5, window_s=60, key_by="ip", fail_closed=True)
_invite_preview_rate_limit = rate_limit("auth_invite_preview", limit=5, window_s=60, key_by="ip", fail_closed=True)
# Per signed-in user (the session token's subject): bounds guessing the current password with a stolen session.
_change_password_rate_limit = rate_limit("auth_change_password", limit=5, window_s=60, key_by="user", fail_closed=True)
# Failed sign-ins per client IP: past this the address is refused (429) for the rest of the window, so one host
# cannot lock out more than FAIL_LIMIT // LOCKOUT_THRESHOLD accounts per window by guessing at them.
_FAIL_LIMIT, _FAIL_WINDOW_S = 20, 900
_login_failure_gate = failure_gate("auth_login_failed", limit=_FAIL_LIMIT, window_s=_FAIL_WINDOW_S)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# Per-account lockout (on top of the IP rate limit): this many wrong passwords in a row lock the account for
# LOCKOUT_MINUTES. Success resets the count; an admin reset or the lock running out also clears it.
LOCKOUT_THRESHOLD = 10
LOCKOUT_MINUTES = 15

# The tenant sign-in looks the user up in, and the tenant_id every issued token carries: this deployment's own
# tenant (settings.deployment_tenant_id, MERIDIAN_TENANT_ID). LocalAuthMiddleware verifies each token with the
# secret of the tenant its claim names. (The name is kept for importers such as api/routes/auth_oidc.py.)
from api.deps import deployment_tenant_id as _deployment_tenant_id  # noqa: E402

DEV_TENANT_ID = str(_deployment_tenant_id())
_column_exists_cache: dict[tuple[str, str], bool] = {}


class LoginRequest(BaseModel):
    email: str
    password: str


class UserResponse(BaseModel):
    id: str
    email: str
    name: str
    role: str
    permissions: list[str] = []
    home: str = "/"


class LoginResponse(BaseModel):
    # Empty, with no user, while a second step is still owed (mfa_required): no session exists yet.
    token: str = ""
    user: UserResponse | None = None
    # True when the authenticating user still has the default seeded
    # password. The frontend routes to a mandatory password-change
    # screen; the API returns 409 on any other endpoint until the
    # rotation completes.
    must_change_password: bool = False
    # The password was right and the account uses two-step sign-in: send the code with this challenge to
    # POST /api/v1/auth/mfa/verify within five minutes.
    mfa_required: bool = False
    mfa_challenge: str | None = None
    # Signed in, but the account must set up two-step sign-in before anything else works (an administrator, or a
    # tenant that requires it): only the enrolment routes answer until it has.
    mfa_enrolment_required: bool = False


class MeResponse(BaseModel):
    user: UserResponse
    must_change_password: bool = False
    mfa_enrolment_required: bool = False
    #: the objects (modules) this user may see; None = every object (an administrator). Empty: none assigned yet.
    objects: list[str] | None = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class ChangePasswordResponse(BaseModel):
    ok: bool = True
    # The change revokes every session issued before it, including the caller's: this is the
    # caller's replacement session token.
    token: str


def _get_sync_connection():
    """Get a synchronous DB connection for auth operations."""
    engine = get_sync_engine_or_create()
    return engine.connect()


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    key = (table_name, column_name)
    if key in _column_exists_cache:
        return _column_exists_cache[key]

    exists = bool(
        conn.execute(
            text(
                "SELECT 1 "
                "FROM information_schema.columns "
                "WHERE table_name = :table_name AND column_name = :column_name"
            ),
            {"table_name": table_name, "column_name": column_name},
        ).fetchone()
    )
    _column_exists_cache[key] = exists
    return exists


def _ensure_local_auth_schema(conn) -> None:
    has_password_hash = _column_exists(conn, "users", "password_hash")
    has_jwt_secret = _column_exists(conn, "tenants", "jwt_secret")
    if has_password_hash and has_jwt_secret:
        return

    raise HTTPException(
        status_code=503,
        detail=(
            "Local auth schema is not fully migrated. "
            "Run database migrations (`alembic upgrade head`) and restart the API."
        ),
    )


def cookie_secure(request: Request) -> bool:
    """Whether to mark auth cookies Secure. AUTH_COOKIE_SECURE=true or false forces it; by default it follows the
    address the browser used (nginx's X-Forwarded-Proto). A Secure cookie on a plain http:// install is never
    stored, so the help videos and other cookie-signed requests were refused."""
    forced = os.getenv("AUTH_COOKIE_SECURE", "auto").lower()
    if forced in ("true", "false"):
        return forced == "true"
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return (proto or request.url.scheme) == "https"


# The cookie outlives no session: the JWT inside expires first (idle limit), and no session lasts past the longest
# absolute limit a tenant may set.
_COOKIE_MAX_AGE = ABSOLUTE_HOURS_MAX * 60 * 60


def _set_csrf_cookie(response: Response, request: Request) -> None:
    """The double-submit CSRF token: not httponly, because the page reads it and echoes it in X-CSRF-Token on
    every mutating request (LocalAuthMiddleware compares the two). It guards nothing by itself; a cross-site
    page can neither read it nor set it for this origin."""
    response.set_cookie(key=CSRF_COOKIE, value=secrets.token_urlsafe(32), max_age=_COOKIE_MAX_AGE, path="/",
                        samesite="lax", httponly=False, secure=cookie_secure(request))


def _set_auth_cookie(response: Response, token: str, request: Request) -> None:
    """The browser's session: the JWT in an httponly cookie (the page never sees it), plus its CSRF token. Used
    for every request the browser makes, downloads and the help centre's <video> included. Secure on HTTPS
    (`cookie_secure`), SameSite=Lax, Path=/."""
    response.set_cookie(
        key=AUTH_COOKIE,
        value=token,
        max_age=_COOKIE_MAX_AGE,
        path="/",
        samesite="lax",
        httponly=True,
        secure=cookie_secure(request),
    )
    _set_csrf_cookie(response, request)


def issue_session(conn, request: Request, response: Response, *, user_id: str, email: str, role: str,
                  token_version: int, amr: list[str], auth_time: int | None = None,
                  step_up_at: int | None = None) -> str:
    """Mint a session under the tenant's policy (idle and absolute limits) and set it as the browser's cookie."""
    secret = tenant_jwt_secret_sync(conn, DEV_TENANT_ID)
    if not secret:
        secret = generate_jwt_secret()
        store_jwt_secret_sync(conn, DEV_TENANT_ID, secret)
        conn.commit()
    token = create_access_token(user_id=user_id, tenant_id=DEV_TENANT_ID, email=email, role=role, secret=secret,
                                token_version=token_version, auth_time=auth_time,
                                policy=load_policy_sync(conn, DEV_TENANT_ID), amr=amr, step_up_at=step_up_at)
    _set_auth_cookie(response, token, request)
    return token


def count_failed_sign_in(conn, request: Request, user_id: str, email: str) -> None:
    """One more failure on the account (wrong password or wrong second-step code): LOCKOUT_THRESHOLD in a row lock it
    for LOCKOUT_MINUTES, audited as auth.lockout. Atomic; a count left over from an expired lock restarts at one.
    The caller commits."""
    counted = conn.execute(
        text("UPDATE users SET "
             "failed_login_count = CASE WHEN locked_until <= now() THEN 1 ELSE failed_login_count + 1 END, "
             "locked_until = CASE WHEN (CASE WHEN locked_until <= now() THEN 1 ELSE failed_login_count + 1 END) "
             ">= :n THEN now() + make_interval(mins => :m) ELSE locked_until END WHERE id = :uid "
             "RETURNING failed_login_count, COALESCE(locked_until > now(), false)"),
        {"n": LOCKOUT_THRESHOLD, "m": LOCKOUT_MINUTES, "uid": user_id}).fetchone()
    if counted and counted[1]:
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.lockout", "user", user_id, None,
                         {"email": email, "failed_login_count": int(counted[0]), "locked_minutes": LOCKOUT_MINUTES},
                         actor_user_id=user_id, actor_email=email, status_code=401)


def session_token(request: Request) -> str:
    """The session JWT of this request: the bearer header, else the browser's cookie."""
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    return request.cookies.get(AUTH_COOKIE, "")


@router.post("/login", response_model=LoginResponse,
             dependencies=[Depends(_login_rate_limit), Depends(_login_failure_gate)])
def login(body: LoginRequest, request: Request, response: Response):
    """Authenticate with email/password and receive a JWT."""
    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        conn.execute(text(f"SET app.tenant_id = \'{str(DEV_TENANT_ID)}\'"))
        supports_must_change = _column_exists(conn, "users", "must_change_password")

        # Look up user
        must_change_select = "must_change_password" if supports_must_change else "false as must_change_password"
        row = conn.execute(
            text(
                f"SELECT id, email, name, role, password_hash, is_active, {must_change_select}, token_version, "
                "CASE WHEN locked_until > now() THEN CEIL(EXTRACT(EPOCH FROM (locked_until - now())) / 60)::int END, "
                "mfa_enabled_at IS NOT NULL "
                "FROM users WHERE LOWER(email) = LOWER(:email) AND tenant_id = :tid"
            ),
            {"email": (body.email or "").strip(), "tid": DEV_TENANT_ID},
        ).fetchone()

        # SSO enforced (api/routes/auth_oidc.py): password sign-in is for administrators only (break-glass). Unknown
        # emails get the same answer as non-administrators, so this reveals nothing about who has an account.
        from api.services import oidc as _oidc

        typed_email = (body.email or "").strip()[:320]

        def refuse(status: int, detail: str, reason: str) -> HTTPException:
            """Audit the refused sign-in (email as typed and the address, never the password) and commit it."""
            write_audit_sync(conn, DEV_TENANT_ID, request, "auth.login_failed", "user",
                             str(row[0]) if row else None, None, {"email": typed_email, "reason": reason},
                             actor_user_id=str(row[0]) if row else None, actor_email=typed_email,
                             status_code=status)
            conn.commit()
            if status == 401:
                record_failure(request, "auth_login_failed", _FAIL_WINDOW_S)
            return HTTPException(status_code=status, detail=detail)

        if _oidc.is_enforced(_oidc.load_config(conn, DEV_TENANT_ID)) and not _oidc.holds_break_glass(
                conn, DEV_TENANT_ID, str(row[0]) if row else None, row[3] if row else None):
            raise refuse(403, "Your organisation requires single sign-on. Use Continue with single sign-on.",
                         "sso_required")

        # Every refusal below costs one Argon2 verify and returns the same 401, so neither the response time nor
        # its shape tells a guesser whether the account exists, has a password or is locked (the reason is audited).
        if not row or not row[5]:  # not found or inactive
            verify_password(body.password, dummy_hash())
            raise refuse(401, "Invalid credentials", "unknown_or_inactive")

        if not row[4]:  # no password_hash set
            verify_password(body.password, dummy_hash())
            raise refuse(401, "Invalid credentials", "no_password")

        if row[8]:  # locked: refused before the password is looked at, so a guesser learns nothing from it
            verify_password(body.password, dummy_hash())
            raise refuse(401, "Invalid credentials", "locked")

        if not verify_password(body.password, row[4]):
            # The lock starts on the LOCKOUT_THRESHOLD-th failure. A locked account never reaches this update (it is
            # refused above), so "locked after it" means this failure started the lock.
            count_failed_sign_in(conn, request, str(row[0]), row[1])
            raise refuse(401, "Invalid credentials", "wrong_password")

        must_change = bool(row[6])
        user_id = str(row[0])

        if row[9]:
            # Two-step sign-in: the password was right, the session waits for the code (POST /auth/mfa/verify). The
            # failure count stays until the code is right too, so guessed codes lock the account like guessed passwords.
            jwt_secret = tenant_jwt_secret_sync(conn, DEV_TENANT_ID)
            if not jwt_secret:
                jwt_secret = generate_jwt_secret()
                store_jwt_secret_sync(conn, DEV_TENANT_ID, jwt_secret)
            challenge = create_mfa_challenge(user_id, DEV_TENANT_ID, jwt_secret, int(row[7]),
                                             int(datetime.now(timezone.utc).timestamp()))
            write_audit_sync(conn, DEV_TENANT_ID, request, "auth.mfa_challenge", "user", user_id, None,
                             {"email": row[1]}, actor_user_id=user_id, actor_email=row[1])
            conn.commit()
            return LoginResponse(mfa_required=True, mfa_challenge=challenge)

        token = issue_session(conn, request, response, user_id=user_id, email=row[1], role=row[3],
                              token_version=int(row[7]), amr=["pwd"])
        enrol = mfa_needed(row[3], load_policy_sync(conn, DEV_TENANT_ID))

        # Update last_login
        conn.execute(
            text("UPDATE users SET last_login = :now, failed_login_count = 0, locked_until = NULL WHERE id = :uid"),
            {"now": datetime.now(timezone.utc), "uid": user_id},
        )
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.login", "user", user_id, None,
                         {"email": row[1], "method": "password"}, actor_user_id=user_id, actor_email=row[1])
        conn.commit()

        return LoginResponse(
            token=token,
            user=UserResponse(id=user_id, email=row[1], name=row[2], role=row[3],
                              permissions=unscoped_actions_sync(conn, str(DEV_TENANT_ID), user_id, row[3]),
                              home=home_for(row[3])),
            must_change_password=must_change,
            mfa_enrolment_required=enrol,
        )


@router.get("/roles", dependencies=[Depends(require_permission("view"))])
async def role_matrix() -> dict[str, list[str]]:
    """The permission matrix itself (api/services/rbac.py) — the UI never keeps a copy."""
    return {role: permissions_for(role) for role in (*PERMISSIONS, *PERSONA_ROLES)}


@router.get("/me", response_model=MeResponse)
def me(request: Request, response: Response):
    """Return the current authenticated user from the JWT (bearer header or the session cookie).

    A bearer-authenticated call is how a browser that still holds a pre-cookie localStorage token moves over: the
    session cookies are issued here, then the page drops its stored copy. A cookie session missing its CSRF cookie
    gets one too, so a lost cookie heals on the next page load."""
    token = session_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    via_bearer = request.headers.get("authorization", "").startswith("Bearer ")

    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        supports_must_change = _column_exists(conn, "users", "must_change_password")
        # Get jwt_secret
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)

        if not secret_row or not secret_row[0]:
            raise HTTPException(status_code=401, detail="Not authenticated")

        payload = decode_access_token(token, secret_row[0])
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid or expired token")

        # Look up user
        conn.execute(text(f"SET app.tenant_id = \'{str(DEV_TENANT_ID)}\'"))
        must_change_select = "must_change_password" if supports_must_change else "false as must_change_password"
        row = conn.execute(
            text(
                f"SELECT id, email, name, role, is_active, {must_change_select}, mfa_enabled_at IS NOT NULL "
                "FROM users WHERE id = :uid AND tenant_id = :tid"
            ),
            {"uid": payload["sub"], "tid": DEV_TENANT_ID},
        ).fetchone()

        if not row or not row[4]:
            raise HTTPException(status_code=401, detail="Not authenticated")

        amr = session_amr(payload)
        enrol = ("otp" not in amr and "sso" not in amr and not row[6]
                 and mfa_needed(row[3], load_policy_sync(conn, DEV_TENANT_ID)))

        if via_bearer and not payload.get("purpose"):
            _set_auth_cookie(response, token, request)
        elif not request.cookies.get(CSRF_COOKIE):
            _set_csrf_cookie(response, request)

        return MeResponse(
            user=UserResponse(id=str(row[0]), email=row[1], name=row[2], role=row[3],
                              permissions=unscoped_actions_sync(conn, str(DEV_TENANT_ID), str(row[0]), row[3]),
                              home=home_for(row[3])),
            must_change_password=bool(row[5]) if len(row) > 5 else False,
            mfa_enrolment_required=enrol,
            objects=None if (o := getattr(request.state, "object_scope", None)) is None else sorted(o),
        )


@router.post("/refresh", status_code=204)
def refresh(request: Request, response: Response) -> None:
    """Keep the browser's session alive while the person uses the page: a fresh cookie for the same user.

    The page calls it on user activity (a click or a key, at most once a minute; background polling does not count),
    so a session left alone ends after the tenant's idle limit (30 minutes by default). LocalAuthMiddleware has already
    checked the cookie, its CSRF token, the idle and absolute limits and that the session was not revoked. The new
    token keeps the sign-in time (``auth_time``; ``iat`` for older tokens), how it was authenticated (``amr``) and the
    last step-up (``su``), and it expires no later than the absolute limit (12 hours by default) after the sign-in.
    The CSRF cookie keeps its value (requests already in flight still match) and gets the new lifetime."""
    token = request.cookies.get(AUTH_COOKIE, "")
    if not token or request.headers.get("authorization", "").startswith("Bearer "):
        raise HTTPException(status_code=400, detail="Only a browser session can be refreshed")
    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        secret = tenant_jwt_secret_sync(conn, DEV_TENANT_ID)
        payload = decode_access_token(token, secret) if secret else None
        if not payload or payload.get("purpose"):
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        policy = load_policy_sync(conn, DEV_TENANT_ID)
        signed_in = payload.get("auth_time", payload.get("iat"))
        if not isinstance(signed_in, int) or isinstance(signed_in, bool):
            raise HTTPException(status_code=401, detail="Your session has ended. Sign in again.")
        ended = session_expired(payload, policy)
        if ended:
            raise HTTPException(status_code=401, detail=ended)
        conn.execute(text(f"SET app.tenant_id = \'{str(DEV_TENANT_ID)}\'"))
        row = conn.execute(text("SELECT email, role, is_active, token_version FROM users "
                                "WHERE id = :uid AND tenant_id = :tid"),
                           {"uid": payload["sub"], "tid": DEV_TENANT_ID}).fetchone()
        # The middleware's token_version cache can be seconds stale; a refresh never outlives a revocation.
        if not row or not row[2] or token_version_claim(payload) < int(row[3] or 0):
            raise HTTPException(status_code=401, detail="Not authenticated")
        su = payload.get("su")
        fresh = create_access_token(user_id=str(payload["sub"]), tenant_id=DEV_TENANT_ID, email=row[0], role=row[1],
                                    secret=secret, token_version=int(row[3] or 0), auth_time=signed_in,
                                    policy=policy, amr=session_amr(payload),
                                    step_up_at=su if isinstance(su, int) and not isinstance(su, bool) else None)
    response.set_cookie(key=AUTH_COOKIE, value=fresh, max_age=_COOKIE_MAX_AGE, path="/", samesite="lax",
                        httponly=True, secure=cookie_secure(request))
    csrf = request.cookies.get(CSRF_COOKIE)
    if csrf:
        response.set_cookie(key=CSRF_COOKIE, value=csrf, max_age=_COOKIE_MAX_AGE, path="/", samesite="lax",
                            httponly=False, secure=cookie_secure(request))
    else:
        _set_csrf_cookie(response, request)


# ── Password rotation ────────────────────────────────────────────────────────

# Password policy (api/services/local_auth.validate_password): 12+ characters, not the email's name, not on the
# bundled common list, not the current password. Operators can plug in something stricter
# by configuring their identity provider and bypassing local auth.


@router.post("/change-password", response_model=ChangePasswordResponse,
             dependencies=[Depends(_change_password_rate_limit)])
def change_password(body: ChangePasswordRequest, request: Request, response: Response):
    """Rotate the password for the currently-authenticated user.

    Accepted even when `must_change_password` is true on the account —
    in fact that's the intended path. Clears the flag on success so
    the user can proceed with normal API use. Writes an ``auth.password_change`` audit row.

    Revokes every other session: bumps ``users.token_version``, so LocalAuthMiddleware rejects
    any token issued before the change (a stolen session dies with the old password). The
    caller's own session is replaced, not ended: the response carries a fresh token (and
    cookie) at the new version; the browser keeps only the cookie, machine clients may use the token.
    """
    token = session_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    new_password = (body.new_password or "").strip()
    if new_password == body.current_password:
        raise HTTPException(status_code=422, detail="New password must differ from the current one.")

    from api.services.local_auth import hash_password

    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)
        if not secret_row or not secret_row[0]:
            raise HTTPException(status_code=401, detail="Not authenticated")

        payload = decode_access_token(token, secret_row[0])
        if not payload:
            raise HTTPException(status_code=401, detail="Invalid or expired token")

        conn.execute(text(f"SET app.tenant_id = \'{str(DEV_TENANT_ID)}\'"))
        row = conn.execute(
            text("SELECT id, password_hash, is_active, email, role FROM users WHERE id = :uid AND tenant_id = :tid"),
            {"uid": payload["sub"], "tid": DEV_TENANT_ID},
        ).fetchone()
        if not row or not row[2]:
            raise HTTPException(status_code=401, detail="Not authenticated")

        if not row[1] or not verify_password(body.current_password, row[1]):
            # 422 like the other input errors here: a 401 would sign the user out (frontend/lib/api/client.ts)
            raise HTTPException(status_code=422, detail="Current password is incorrect")

        reason = validate_password(new_password, row[3])
        if reason:
            raise HTTPException(status_code=422, detail=reason)

        version = conn.execute(
            text(
                "UPDATE users "
                "SET password_hash = :ph, must_change_password = false, token_version = token_version + 1, "
                "password_changed_at = now() "
                "WHERE id = :uid RETURNING token_version"
            ),
            {"ph": hash_password(new_password), "uid": str(row[0])},
        ).fetchone()
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.password_change", "user", str(row[0]), None,
                         {"email": row[3], "sessions_revoked": True},
                         actor_user_id=str(row[0]), actor_email=row[3])
        conn.commit()
        forget_token_version(str(row[0]))
        # The replacement session keeps how and when the person signed in (a code already given stays given).
        token = issue_session(conn, request, response, user_id=str(row[0]), email=row[3], role=row[4],
                              token_version=int(version[0]), amr=session_amr(payload),
                              auth_time=payload.get("auth_time") if isinstance(payload.get("auth_time"), int) else None,
                              step_up_at=int(datetime.now(timezone.utc).timestamp()))
    return ChangePasswordResponse(token=token)


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    """Sign out: clear the session cookie and write an ``auth.logout`` audit row.

    Behind LocalAuthMiddleware, so only a signed-in caller reaches it. The browser drops its own token;
    other sessions of the same user stay valid (changing the password is what revokes them)."""
    from api.middleware.local_auth import get_current_user

    user_id = current_user_id(request)
    email = (get_current_user() or {}).get("email")
    try:
        user_id = str(uuid.UUID(str(user_id))) if user_id else None
    except ValueError:
        user_id = None  # an API key or service principal: there is no session to end
    if user_id:
        engine = get_sync_engine_or_create()
        with engine.connect() as conn:
            conn.execute(text(f"SET app.tenant_id = \'{str(DEV_TENANT_ID)}\'"))
            known = conn.execute(text("SELECT 1 FROM users WHERE id = CAST(:u AS uuid) AND tenant_id = :t"),
                                 {"u": user_id, "t": DEV_TENANT_ID}).fetchone()
            write_audit_sync(conn, DEV_TENANT_ID, request, "auth.logout", "user", user_id, None,
                             {"email": email} if email else None,
                             actor_user_id=user_id if known else None, actor_email=email)
            conn.commit()
    out = Response(status_code=204)
    for name in (AUTH_COOKIE, CSRF_COOKIE):
        out.delete_cookie(name, path="/", samesite="lax", httponly=name == AUTH_COOKIE, secure=cookie_secure(request))
    return out


class AcceptInviteRequest(BaseModel):
    token: str
    password: str


@router.post("/accept-invite", dependencies=[Depends(_invite_rate_limit)])
def accept_invite(body: AcceptInviteRequest):
    """Accept an invitation: set a new user's first password from an emailed token.

    The token is a signed JWT issued by /users/invite with a ``purpose`` of
    ``invite_accept``. Single-use: only succeeds while the user still has
    ``password_hash IS NULL`` — once they've set a password, the link is
    rejected so a leaked email link can't reset an active account.
    """
    new_password = (body.password or "").strip()
    if len(new_password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")

    from api.services.local_auth import hash_password

    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)
        if not secret_row or not secret_row[0]:
            raise HTTPException(status_code=503, detail="Auth not configured")

        payload = decode_access_token(body.token, secret_row[0])
        if not payload or payload.get("purpose") != "invite_accept":
            raise HTTPException(
                status_code=400,
                detail="Invitation link is invalid or has expired. Please request a new invitation.",
            )

        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=400, detail="Invalid invitation token")

        conn.execute(text(f"SET app.tenant_id = '{str(DEV_TENANT_ID)}'"))

        pending = conn.execute(
            text("SELECT email FROM users WHERE id = :uid AND tenant_id = :tid AND password_hash IS NULL "
                 "AND is_active = true"),
            {"uid": user_id, "tid": DEV_TENANT_ID},
        ).fetchone()
        if pending:
            reason = validate_password(new_password, pending[0])
            if reason:
                raise HTTPException(status_code=422, detail=reason)

        # Atomic: only succeeds if no password set yet. Replay after the user
        # has activated returns 409 instead of silently overwriting.
        result = conn.execute(
            text(
                "UPDATE users "
                "SET password_hash = :ph, must_change_password = false, invite_status = 'accepted', "
                "password_changed_at = now() "
                "WHERE id = :uid AND tenant_id = :tid AND password_hash IS NULL AND is_active = true "
                "RETURNING id, email"
            ),
            {"ph": hash_password(new_password), "uid": user_id, "tid": DEV_TENANT_ID},
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(
                status_code=409,
                detail="This invitation has already been used. Sign in with the password you set, or ask an admin to resend the invite.",
            )
        conn.commit()

    return {"ok": True, "email": row[1]}


class InvitePreviewRequest(BaseModel):
    token: str


@router.post("/invite/preview", dependencies=[Depends(_invite_preview_rate_limit)])
def invite_preview(body: InvitePreviewRequest):
    """What an invite grants, shown before the invitee sets a password.

    Validates the token exactly as accept-invite does. Any failure (bad, expired, wrong
    purpose, already used) is one generic 404 so the response never confirms which.
    """
    not_found = HTTPException(status_code=404, detail="Not found")
    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)
        if not secret_row or not secret_row[0]:
            raise not_found
        payload = decode_access_token(body.token, secret_row[0])
        user_id = payload.get("sub") if payload and payload.get("purpose") == "invite_accept" else None
        if not user_id:
            raise not_found
        conn.execute(text(f"SET app.tenant_id = '{str(DEV_TENANT_ID)}'"))
        user = conn.execute(
            text("SELECT email, role FROM users WHERE id = :uid AND tenant_id = :tid AND password_hash IS NULL AND is_active = true"),
            {"uid": user_id, "tid": DEV_TENANT_ID},
        ).fetchone()
        if not user:
            raise not_found
        rows = conn.execute(
            text(
                "SELECT g.role_key, r.name, g.system_id, s.name, g.module "
                "FROM user_role_scopes g "
                "LEFT JOIN roles r ON r.key = g.role_key AND r.tenant_id = g.tenant_id "
                "LEFT JOIN sap_systems s ON s.id = g.system_id AND s.tenant_id = g.tenant_id "
                "WHERE g.user_id = :uid AND g.tenant_id = :tid ORDER BY g.role_key"
            ),
            {"uid": user_id, "tid": DEV_TENANT_ID},
        ).fetchall()
    grants = [
        {"role_key": r[0], "role_label": r[1] or BUILTIN_NAMES.get(r[0], r[0]), "system_id": str(r[2]) if r[2] else None,
         "system_name": r[3], "module": r[4]}
        for r in rows
    ] or [{"role_key": user[1], "role_label": BUILTIN_NAMES.get(user[1], user[1]), "system_id": None, "system_name": None, "module": None}]
    return {"email": user[0], "grants": grants}


class ForgotPasswordRequest(BaseModel):
    email: str


@router.post("/forgot-password", dependencies=[Depends(_forgot_rate_limit)])
def forgot_password(body: ForgotPasswordRequest):
    """Send a password-reset email to the given address.

    Always returns 200 — never reveals whether an account exists for that
    email, to prevent enumeration. The reset link is sent asynchronously
    via the worker; queue/send failures are logged, not surfaced.
    """
    email = (body.email or "").strip().lower()
    if not email:
        return {"ok": True}

    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)
        if not secret_row or not secret_row[0]:
            return {"ok": True}

        conn.execute(text(f"SET app.tenant_id = '{str(DEV_TENANT_ID)}'"))
        row = conn.execute(
            text(
                "SELECT id, name, token_version, password_hash IS NOT NULL, role FROM users "
                "WHERE LOWER(email) = :em AND tenant_id = :tid AND is_active = true"
            ),
            {"em": email, "tid": DEV_TENANT_ID},
        ).fetchone()

        if row and not row[3]:
            # Invited but never set a password: a reset link would have nothing to reset, so send a
            # fresh invite (new 7-day token, same as Admin > Users > Resend) to the same address.
            from api.services.local_auth import INVITE_TTL_DAYS, create_invite_token

            invite_token = create_invite_token(str(row[0]), DEV_TENANT_ID, secret_row[0])
            conn.execute(
                text("UPDATE users SET invite_expires_at = now() + make_interval(days => :days), "
                     "invite_status = 'queued', invite_sent_at = now() WHERE id = :uid AND tenant_id = :tid"),
                {"days": INVITE_TTL_DAYS, "uid": str(row[0]), "tid": DEV_TENANT_ID},
            )
            conn.commit()
            try:
                from workers.tasks.send_user_invitation import send_invitation_email

                send_invitation_email.delay(
                    user_id=str(row[0]),
                    tenant_id=DEV_TENANT_ID,
                    recipient_email=email,
                    recipient_name=row[1] or email.split("@")[0],
                    role=row[4] or "viewer",
                    invite_token=invite_token,
                )
            except Exception as e:
                import logging
                logging.getLogger("meridian.auth").error(f"Could not queue invite email: {e}")
        elif row:
            from api.services.local_auth import create_password_reset_token

            reset_token = create_password_reset_token(
                str(row[0]), DEV_TENANT_ID, secret_row[0], token_version=int(row[2])
            )
            try:
                from workers.tasks.send_password_reset import send_password_reset_email

                send_password_reset_email.delay(
                    user_id=str(row[0]),
                    tenant_id=DEV_TENANT_ID,
                    recipient_email=email,
                    recipient_name=row[1] or email.split("@")[0],
                    reset_token=reset_token,
                )
            except Exception as e:
                import logging
                logging.getLogger("meridian.auth").error(
                    f"Could not queue password reset email: {e}"
                )

    return {"ok": True}


class ResetPasswordRequest(BaseModel):
    token: str
    password: str


@router.post("/reset-password", dependencies=[Depends(_reset_rate_limit)])
def reset_password(body: ResetPasswordRequest):
    """Reset a user's password from an emailed reset token."""
    new_password = (body.password or "").strip()
    if len(new_password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")

    from api.services.local_auth import hash_password

    engine = get_sync_engine_or_create()
    with engine.connect() as conn:
        _ensure_local_auth_schema(conn)
        secret_row = (tenant_jwt_secret_sync(conn, DEV_TENANT_ID),)
        if not secret_row or not secret_row[0]:
            raise HTTPException(status_code=503, detail="Auth not configured")

        payload = decode_access_token(body.token, secret_row[0])
        if not payload or payload.get("purpose") != "password_reset":
            raise HTTPException(
                status_code=400,
                detail="Reset link is invalid or has expired. Request a new one from the Forgot password page.",
            )

        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=400, detail="Invalid reset token")

        conn.execute(text(f"SET app.tenant_id = '{str(DEV_TENANT_ID)}'"))

        current = conn.execute(
            text("SELECT email, password_hash, token_version FROM users WHERE id = :uid AND tenant_id = :tid "
                 "AND is_active = true"),
            {"uid": user_id, "tid": DEV_TENANT_ID},
        ).fetchone()
        if current:
            # A link carrying the version it was minted at works once: the reset bumps token_version.
            if "tv" in payload and payload["tv"] != current[2]:
                raise HTTPException(
                    status_code=400,
                    detail="Reset link is invalid or has expired. Request a new one from the Forgot password page.",
                )
            reason = validate_password(new_password, current[0], current[1])
            if reason:
                raise HTTPException(status_code=422, detail=reason)

        result = conn.execute(
            text(
                "UPDATE users "
                "SET password_hash = :ph, must_change_password = false, token_version = token_version + 1, "
                "password_changed_at = now(), failed_login_count = 0, locked_until = NULL "
                "WHERE id = :uid AND tenant_id = :tid AND is_active = true "
                "RETURNING id, email"
            ),
            {"ph": hash_password(new_password), "uid": user_id, "tid": DEV_TENANT_ID},
        )
        row = result.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Account not found or inactive")
        conn.commit()
        # Every session issued before the reset is revoked (users.token_version).
        forget_token_version(str(row[0]))

    return {"ok": True, "email": row[1]}
