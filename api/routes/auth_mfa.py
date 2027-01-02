"""Two-step sign-in (TOTP) for password accounts, step-up re-authentication, and the tenant's session policy.

* The second step of a password sign-in: POST /mfa/verify with the challenge /auth/login returned and a code from
  the authenticator app, or a recovery code.
* Enrolment: GET /mfa (the caller's state and the tenant policy), POST /mfa/enrol/start (password again; the secret
  and its QR code are shown once), POST /mfa/enrol/confirm (the first code; ten recovery codes shown once),
  POST /mfa/recovery-codes (new codes for a code), POST /mfa/disable (password and code; refused where required).
* Step-up: POST /step-up with the password, or the code once enrolled, opens five minutes in which the session may
  approve or send a live write (api/services/step_up.py). Single sign-on sessions re-authenticate at the identity
  provider instead (GET /oidc/start?reauth=1).
* Administration: GET and PUT /session-policy (idle and absolute limits, MFA for everyone), and POST
  /mfa/reset/{user_id} for a person who lost their device.

MFA is required for administrators who sign in with a password, and for every password account when the tenant
sets mfa_required; LocalAuthMiddleware holds such a session to the enrolment routes until it has enrolled. Single
sign-on users rely on their identity provider's MFA. Every change is audited (auth.mfa_*, auth.step_up*,
auth.session_policy).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from api.deps import get_sync_engine_or_create
from api.middleware.local_auth import forget_session_policy, forget_token_version
from api.routes.auth import (
    DEV_TENANT_ID,
    LoginResponse,
    UserResponse,
    count_failed_sign_in,
    issue_session,
)
from api.services import qr, totp
from api.services.crypto import decrypt_api_key, encrypt_api_key, tenant_jwt_secret_sync
from api.services.local_auth import (
    ABSOLUTE_HOURS_MAX,
    ABSOLUTE_HOURS_MIN,
    IDLE_MINUTES_MAX,
    IDLE_MINUTES_MIN,
    STEP_UP_SECONDS,
    decode_access_token,
    hash_password,
    load_policy_sync,
    mfa_needed,
    session_amr,
    verify_password,
)
from api.services.rate_limiter import failure_gate, rate_limit, record_failure
from api.services.rbac import home_for, require_permission, unscoped_actions_sync, write_audit_sync
from api.services.step_up import require_step_up

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_FAIL_WINDOW_S = 900
# The second step is public (the caller has only a challenge): per address, like the password step.
_verify_rate_limit = rate_limit("auth_mfa_verify", limit=10, window_s=60, key_by="ip", fail_closed=True)
_verify_failure_gate = failure_gate("auth_login_failed", limit=20, window_s=_FAIL_WINDOW_S)
# Signed-in routes that check a password or a code: per person, so a stolen session cannot guess quickly.
_self_rate_limit = rate_limit("auth_mfa_self", limit=5, window_s=60, key_by="user", fail_closed=True)
_step_up_rate_limit = rate_limit("auth_step_up", limit=5, window_s=60, key_by="user", fail_closed=True)

WRONG_CODE = "That code is not right. Type the current code from your authenticator app, or a recovery code."
WRONG_FIRST_CODE = "That code is not right. Type the code your authenticator app shows now."
WRONG_PASSWORD = "Your password is not right."
SSO_HANDLES_IT = "Your organisation's identity provider handles two-step sign-in for single sign-on accounts."


# ── shared ──────────────────────────────────────────────────────────────────────────────────────────────────────

_USER_SQL = ("SELECT id, email, name, role, is_active, token_version, password_hash, mfa_secret, mfa_pending_secret, "
             "mfa_enabled_at, mfa_last_step, COALESCE(cardinality(mfa_recovery_hashes), 0), mfa_recovery_hashes, "
             "COALESCE(locked_until > now(), false), must_change_password "
             "FROM users WHERE id = CAST(:uid AS uuid) AND tenant_id = CAST(:tid AS uuid)")


def _now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _conn() -> Any:
    conn = get_sync_engine_or_create().connect()
    conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(DEV_TENANT_ID)})
    return conn


def _user(conn: Any, user_id: str) -> Any:
    return conn.execute(text(_USER_SQL), {"uid": user_id, "tid": str(DEV_TENANT_ID)}).fetchone()


def _claims(request: Request) -> dict:
    """The caller's verified session claims (set by LocalAuthMiddleware). An API key has none: 403."""
    claims = getattr(request.state, "session_claims", None)
    if not claims or getattr(request.state, "api_key_id", None):
        raise HTTPException(status_code=403, detail="Only a person signed in to Meridian can do this.")
    return claims


def _seal(conn: Any, secret: str) -> str:
    return encrypt_api_key(secret, tenant_jwt_secret_sync(conn, DEV_TENANT_ID))


def _open(conn: Any, sealed: str | None) -> str:
    return decrypt_api_key(sealed or "", tenant_jwt_secret_sync(conn, DEV_TENANT_ID)) if sealed else ""


def _check_code(conn: Any, row: Any, code: str, *, recovery: bool = True) -> str | None:
    """"totp" or "recovery_code" when ``code`` is a current authenticator code (never one used before) or an unused
    recovery code of the user ``row``; None otherwise. Consumes what it accepts, atomically."""
    secret = _open(conn, row[7])
    step = totp.verify(secret, code, last_step=row[10]) if secret else None
    if step is not None:
        took = conn.execute(text(
            "UPDATE users SET mfa_last_step = :s WHERE id = :u AND (mfa_last_step IS NULL OR mfa_last_step < :s) "
            "RETURNING 1"), {"s": step, "u": str(row[0])}).fetchone()
        return "totp" if took else None
    if recovery and totp.looks_like_recovery_code(code):
        plain = totp.normalise_recovery_code(code)
        for h in row[12] or []:
            if verify_password(plain, h):
                took = conn.execute(text(
                    "UPDATE users SET mfa_recovery_hashes = array_remove(mfa_recovery_hashes, :h) "
                    "WHERE id = :u AND :h = ANY(mfa_recovery_hashes) RETURNING 1"),
                    {"h": h, "u": str(row[0])}).fetchone()
                return "recovery_code" if took else None
    return None


def _new_recovery(conn: Any, user_id: str) -> list[str]:
    codes = totp.new_recovery_codes()
    conn.execute(text("UPDATE users SET mfa_recovery_hashes = CAST(:h AS text[]) WHERE id = :u"),
                 {"h": [hash_password(totp.normalise_recovery_code(c)) for c in codes], "u": user_id})
    return codes


def _audit(conn: Any, request: Request, action: str, row: Any, after: dict | None = None, status: int = 200) -> None:
    write_audit_sync(conn, DEV_TENANT_ID, request, action, "user", str(row[0]), None, after or {"email": row[1]},
                     actor_user_id=current_actor(request) or str(row[0]), actor_email=row[1], status_code=status)


def current_actor(request: Request) -> str | None:
    uid = getattr(request.state, "local_user_id", None)
    return str(uid) if uid else None


def _fail(conn: Any, request: Request, row: Any, reason: str, status: int, detail: str, action: str) -> HTTPException:
    """Count the failure against the account (lockout), audit it, commit, and return the HTTP answer."""
    count_failed_sign_in(conn, request, str(row[0]), row[1])
    _audit(conn, request, action, row, {"email": row[1], "reason": reason}, status)
    conn.commit()
    return HTTPException(status_code=status, detail=detail)


# ── the second step of a password sign-in ──────────────────────────────────────────────────────────────────────

class MfaVerifyRequest(BaseModel):
    challenge: str = Field(max_length=4096)
    code: str = Field(max_length=64)


@router.post("/mfa/verify", response_model=LoginResponse,
             dependencies=[Depends(_verify_rate_limit), Depends(_verify_failure_gate)])
def mfa_verify(body: MfaVerifyRequest, request: Request, response: Response) -> LoginResponse:
    """Finish a password sign-in with the authenticator code (or a recovery code): the session starts here."""
    # The header tells the sign-in page to go back to the password rather than ask for another code.
    expired = HTTPException(status_code=401, detail="The sign-in took too long. Sign in again.",
                            headers={"X-Meridian-Mfa": "challenge_expired"})
    with _conn() as conn:
        secret = tenant_jwt_secret_sync(conn, DEV_TENANT_ID)
        claims = decode_access_token(body.challenge, secret) if secret else None
        if not claims or claims.get("purpose") != "mfa_challenge" or str(claims.get("tenant_id")) != str(DEV_TENANT_ID):
            raise expired
        try:
            user_id = str(uuid.UUID(str(claims.get("sub"))))
        except ValueError:
            raise expired from None
        row = _user(conn, user_id)
        if not row or not row[4] or row[9] is None or claims.get("tv") != int(row[5]):
            raise expired
        if row[13]:  # locked while the code was being typed
            write_audit_sync(conn, DEV_TENANT_ID, request, "auth.login_failed", "user", user_id, None,
                             {"email": row[1], "reason": "locked"}, actor_user_id=user_id, actor_email=row[1],
                             status_code=401)
            conn.commit()
            raise HTTPException(status_code=401, detail=WRONG_CODE)
        method = _check_code(conn, row, body.code)
        if not method:
            record_failure(request, "auth_login_failed", _FAIL_WINDOW_S)
            raise _fail(conn, request, row, "wrong_mfa_code", 401, WRONG_CODE, "auth.login_failed")
        conn.execute(text("UPDATE users SET last_login = now(), failed_login_count = 0, locked_until = NULL "
                          "WHERE id = :u"), {"u": user_id})
        left = conn.execute(text("SELECT COALESCE(cardinality(mfa_recovery_hashes), 0) FROM users WHERE id = :u"),
                            {"u": user_id}).scalar()
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.login", "user", user_id, None,
                         {"email": row[1], "method": f"password+{method}", "recovery_codes_left": int(left or 0)},
                         actor_user_id=user_id, actor_email=row[1])
        conn.commit()
        auth_time = claims.get("auth_time") if isinstance(claims.get("auth_time"), int) else _now()
        token = issue_session(conn, request, response, user_id=user_id, email=row[1], role=row[3],
                              token_version=int(row[5]), amr=["pwd", "otp"], auth_time=auth_time, step_up_at=_now())
        return LoginResponse(
            token=token,
            user=UserResponse(id=user_id, email=row[1], name=row[2], role=row[3],
                              permissions=unscoped_actions_sync(conn, str(DEV_TENANT_ID), user_id, row[3]),
                              home=home_for(row[3])),
            must_change_password=bool(row[14]),
        )


# ── the caller's own two-step sign-in ───────────────────────────────────────────────────────────────────────────

class PolicyOut(BaseModel):
    idle_minutes: int
    absolute_hours: int
    mfa_required: bool


class MfaStatus(BaseModel):
    enrolled: bool
    enabled_at: datetime | None = None
    #: this account must use two-step sign-in with a password (an administrator, or the tenant requires it)
    required: bool
    #: false for a single sign-on session: the identity provider handles the second step
    available: bool
    recovery_codes_left: int = 0
    #: epoch seconds until which this session may approve live writes without confirming again (0: it must confirm)
    step_up_until: int = 0
    #: how this session confirms a step-up: "code" (enrolled), "password", or "sso" (the identity provider)
    step_up_with: str
    policy: PolicyOut


@router.get("/mfa", response_model=MfaStatus)
def mfa_status(request: Request) -> MfaStatus:
    """The caller's two-step sign-in, how they confirm a step-up, and the tenant's session policy."""
    claims = _claims(request)
    sso = "sso" in session_amr(claims)
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row:
            raise HTTPException(status_code=401, detail="Not authenticated")
        policy = load_policy_sync(conn, DEV_TENANT_ID)
    at = claims.get("su", claims.get("auth_time"))
    until = int(at) + STEP_UP_SECONDS if isinstance(at, int) and not isinstance(at, bool) else 0
    return MfaStatus(enrolled=row[9] is not None, enabled_at=row[9], required=mfa_needed(row[3], policy) and not sso,
                     available=not sso and bool(row[6]), recovery_codes_left=int(row[11]),
                     step_up_until=until if until > _now() else 0,
                     step_up_with="sso" if sso else ("code" if row[9] is not None else "password"),
                     policy=PolicyOut(idle_minutes=policy.idle_minutes, absolute_hours=policy.absolute_hours,
                                      mfa_required=policy.mfa_required))


class PasswordIn(BaseModel):
    password: str = Field(max_length=1024)


class EnrolStartOut(BaseModel):
    #: the shared secret in base32, for typing into an app that cannot scan; shown this once
    secret: str
    otpauth_uri: str
    #: the QR code of otpauth_uri: rows of "1" (dark) and "0" (light), without the quiet zone
    qr: list[str]
    account: str


@router.post("/mfa/enrol/start", response_model=EnrolStartOut, dependencies=[Depends(_self_rate_limit)])
def mfa_enrol_start(body: PasswordIn, request: Request) -> EnrolStartOut:
    """Begin enrolment: the password again, then a new secret (shown once) awaiting its first code."""
    claims = _claims(request)
    if "sso" in session_amr(claims):
        raise HTTPException(status_code=409, detail=SSO_HANDLES_IT)
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row or not row[4]:
            raise HTTPException(status_code=401, detail="Not authenticated")
        if row[9] is not None:
            raise HTTPException(status_code=409, detail="Two-step sign-in is already on for your account.")
        if not row[6] or not verify_password(body.password, row[6]):
            raise _fail(conn, request, row, "wrong_password", 422, WRONG_PASSWORD, "auth.mfa_enrol_failed")
        secret = totp.new_secret()
        conn.execute(text("UPDATE users SET mfa_pending_secret = :s WHERE id = :u"),
                     {"s": _seal(conn, secret), "u": str(row[0])})
        _audit(conn, request, "auth.mfa_enrol_started", row)
        conn.commit()
    uri = totp.provisioning_uri(secret, row[1])
    return EnrolStartOut(secret=secret, otpauth_uri=uri, qr=qr.encode(uri), account=row[1])


class CodeIn(BaseModel):
    code: str = Field(max_length=64)


class EnrolConfirmOut(BaseModel):
    #: ten single-use recovery codes, shown this once; only their hashes are kept
    recovery_codes: list[str]
    enabled_at: datetime


@router.post("/mfa/enrol/confirm", response_model=EnrolConfirmOut, dependencies=[Depends(_self_rate_limit)])
def mfa_enrol_confirm(body: CodeIn, request: Request, response: Response) -> EnrolConfirmOut:
    """Finish enrolment with the first code from the app. Every other session of the account ends; this one goes on,
    now counted as a two-step session."""
    claims = _claims(request)
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row or not row[4]:
            raise HTTPException(status_code=401, detail="Not authenticated")
        pending = _open(conn, row[8])
        if not pending:
            raise HTTPException(status_code=409, detail="Start the setup again: no new secret is waiting for a code.")
        step = totp.verify(pending, body.code)
        if step is None:
            raise _fail(conn, request, row, "wrong_mfa_code", 422, WRONG_FIRST_CODE,
                        "auth.mfa_enrol_failed")
        done = conn.execute(text(
            "UPDATE users SET mfa_secret = mfa_pending_secret, mfa_pending_secret = NULL, mfa_enabled_at = now(), "
            "mfa_last_step = :s, token_version = token_version + 1, failed_login_count = 0 "
            "WHERE id = :u AND mfa_pending_secret IS NOT NULL RETURNING token_version, mfa_enabled_at"),
            {"s": step, "u": str(row[0])}).fetchone()
        if not done:
            raise HTTPException(status_code=409, detail="Start the setup again: no new secret is waiting for a code.")
        codes = _new_recovery(conn, str(row[0]))
        _audit(conn, request, "auth.mfa_enrolled", row, {"email": row[1], "sessions_revoked": True})
        conn.commit()
        forget_token_version(str(row[0]))
        issue_session(conn, request, response, user_id=str(row[0]), email=row[1], role=row[3],
                      token_version=int(done[0]), amr=[*dict.fromkeys([*session_amr(claims), "otp"])],
                      auth_time=claims.get("auth_time") if isinstance(claims.get("auth_time"), int) else None,
                      step_up_at=_now())
    return EnrolConfirmOut(recovery_codes=codes, enabled_at=done[1])


class RecoveryOut(BaseModel):
    recovery_codes: list[str]


@router.post("/mfa/recovery-codes", response_model=RecoveryOut, dependencies=[Depends(_self_rate_limit)])
def mfa_recovery_codes(body: CodeIn, request: Request) -> RecoveryOut:
    """Ten new recovery codes for a current authenticator code; the old ones stop working."""
    claims = _claims(request)
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row or row[9] is None:
            raise HTTPException(status_code=409, detail="Two-step sign-in is not on for your account.")
        if _check_code(conn, row, body.code, recovery=False) != "totp":
            raise _fail(conn, request, row, "wrong_mfa_code", 422, WRONG_FIRST_CODE,
                        "auth.mfa_recovery_failed")
        codes = _new_recovery(conn, str(row[0]))
        _audit(conn, request, "auth.mfa_recovery_codes", row)
        conn.commit()
    return RecoveryOut(recovery_codes=codes)


class DisableIn(BaseModel):
    password: str = Field(max_length=1024)
    code: str = Field(max_length=64)


@router.post("/mfa/disable", status_code=204, dependencies=[Depends(_self_rate_limit)])
def mfa_disable(body: DisableIn, request: Request, response: Response) -> Response:
    """Turn two-step sign-in off (password and a code). Refused where the role or the tenant requires it."""
    claims = _claims(request)
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row or row[9] is None:
            raise HTTPException(status_code=409, detail="Two-step sign-in is not on for your account.")
        if mfa_needed(row[3], load_policy_sync(conn, DEV_TENANT_ID)):
            raise HTTPException(status_code=409, detail="Your role or your organisation requires two-step sign-in.")
        if not row[6] or not verify_password(body.password, row[6]):
            raise _fail(conn, request, row, "wrong_password", 422, WRONG_PASSWORD, "auth.mfa_disable_failed")
        if not _check_code(conn, row, body.code):
            raise _fail(conn, request, row, "wrong_mfa_code", 422, WRONG_CODE, "auth.mfa_disable_failed")
        version = conn.execute(text(
            "UPDATE users SET mfa_secret = NULL, mfa_pending_secret = NULL, mfa_enabled_at = NULL, "
            "mfa_last_step = NULL, mfa_recovery_hashes = NULL, token_version = token_version + 1 "
            "WHERE id = :u RETURNING token_version"), {"u": str(row[0])}).scalar()
        _audit(conn, request, "auth.mfa_disabled", row, {"email": row[1], "sessions_revoked": True})
        conn.commit()
        forget_token_version(str(row[0]))
        out = Response(status_code=204)
        issue_session(conn, request, out, user_id=str(row[0]), email=row[1], role=row[3], token_version=int(version),
                      amr=["pwd"], auth_time=claims.get("auth_time") if isinstance(claims.get("auth_time"), int) else None,
                      step_up_at=_now())
    return out


# ── step-up ─────────────────────────────────────────────────────────────────────────────────────────────────────

class StepUpIn(BaseModel):
    password: str | None = Field(default=None, max_length=1024)
    code: str | None = Field(default=None, max_length=64)


class StepUpOut(BaseModel):
    #: epoch seconds until which this session may approve live writes
    step_up_until: int
    #: the renewed session token, for a machine client holding one (the browser keeps only the cookie)
    token: str


@router.post("/step-up", response_model=StepUpOut, dependencies=[Depends(_step_up_rate_limit)])
def step_up(body: StepUpIn, request: Request, response: Response) -> StepUpOut:
    """Confirm it is you before approving a live write: the authenticator code when two-step sign-in is on (a
    recovery code works too), else the password. Opens five minutes. Single sign-on sessions answer 409: they confirm
    at the identity provider (GET /api/v1/auth/oidc/start?reauth=1)."""
    claims = _claims(request)
    amr = session_amr(claims)
    if "sso" in amr:
        raise HTTPException(status_code=409, detail="Confirm with your organisation's sign-in.")
    with _conn() as conn:
        row = _user(conn, str(claims.get("sub")))
        if not row or not row[4]:
            raise HTTPException(status_code=401, detail="Not authenticated")
        if row[13]:
            raise HTTPException(status_code=423, detail="Your account is locked for a few minutes after too many "
                                                        "wrong attempts. Try again later.")
        if row[9] is not None:
            method = _check_code(conn, row, body.code or "") if body.code else None
            if not method:
                raise _fail(conn, request, row, "wrong_mfa_code", 422, WRONG_CODE, "auth.step_up_failed")
        else:
            if not body.password or not row[6] or not verify_password(body.password, row[6]):
                raise _fail(conn, request, row, "wrong_password", 422, WRONG_PASSWORD, "auth.step_up_failed")
            method = "password"
        conn.execute(text("UPDATE users SET failed_login_count = 0 WHERE id = :u"), {"u": str(row[0])})
        _audit(conn, request, "auth.step_up", row, {"email": row[1], "method": method})
        conn.commit()
        now = _now()
        token = issue_session(conn, request, response, user_id=str(row[0]), email=row[1], role=row[3],
                              token_version=int(row[5]), amr=amr, auth_time=claims.get("auth_time") if isinstance(claims.get("auth_time"), int)
                              else None, step_up_at=now)
    return StepUpOut(step_up_until=now + STEP_UP_SECONDS, token=token)


# ── administration ──────────────────────────────────────────────────────────────────────────────────────────────

class PolicyIn(BaseModel):
    idle_minutes: int = Field(ge=IDLE_MINUTES_MIN, le=IDLE_MINUTES_MAX)
    absolute_hours: int = Field(ge=ABSOLUTE_HOURS_MIN, le=ABSOLUTE_HOURS_MAX)
    mfa_required: bool


@router.get("/session-policy", response_model=PolicyOut, dependencies=[Depends(require_permission("manage_users"))])
def get_session_policy() -> PolicyOut:
    """The tenant's session limits and whether every password account needs two-step sign-in."""
    with _conn() as conn:
        p = load_policy_sync(conn, DEV_TENANT_ID)
    return PolicyOut(idle_minutes=p.idle_minutes, absolute_hours=p.absolute_hours, mfa_required=p.mfa_required)


@router.put("/session-policy", response_model=PolicyOut,
            dependencies=[Depends(require_permission("manage_users")), Depends(require_step_up)])
def put_session_policy(body: PolicyIn, request: Request) -> PolicyOut:
    """Set the limits (idle 5 to 30 minutes, absolute 1 to 12 hours) and MFA for everyone. Applies to sessions
    already issued within 30 seconds. Needs a step-up."""
    with _conn() as conn:
        before = load_policy_sync(conn, DEV_TENANT_ID)
        conn.execute(text("UPDATE tenants SET session_idle_minutes = :i, session_absolute_hours = :a, "
                          "mfa_required = :m WHERE id = CAST(:t AS uuid)"),
                     {"i": body.idle_minutes, "a": body.absolute_hours, "m": body.mfa_required, "t": str(DEV_TENANT_ID)})
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.session_policy", "tenant", str(DEV_TENANT_ID),
                         {"idle_minutes": before.idle_minutes, "absolute_hours": before.absolute_hours,
                          "mfa_required": before.mfa_required}, body.model_dump(), actor_user_id=current_actor(request))
        conn.commit()
    forget_session_policy()
    return PolicyOut(**body.model_dump())


@router.post("/mfa/reset/{user_id}", status_code=204,
             dependencies=[Depends(require_permission("manage_users")), Depends(require_step_up)])
def mfa_reset(user_id: uuid.UUID, request: Request) -> Response:
    """Clear another person's two-step sign-in (a lost device) and end their sessions; they enrol again at their next
    sign-in where it is required. Your own is turned off from Me, with a code."""
    if str(user_id) == current_actor(request):
        raise HTTPException(status_code=409, detail="Turn your own two-step sign-in off from Me, with a code.")
    with _conn() as conn:
        row = _user(conn, str(user_id))
        if not row:
            raise HTTPException(status_code=404, detail="No such person.")
        conn.execute(text(
            "UPDATE users SET mfa_secret = NULL, mfa_pending_secret = NULL, mfa_enabled_at = NULL, mfa_last_step = NULL, "
            "mfa_recovery_hashes = NULL, token_version = token_version + 1 WHERE id = :u"), {"u": str(user_id)})
        write_audit_sync(conn, DEV_TENANT_ID, request, "auth.mfa_reset", "user", str(user_id),
                         {"mfa_enrolled": row[9] is not None}, {"email": row[1], "sessions_revoked": True},
                         actor_user_id=current_actor(request))
        conn.commit()
    forget_token_version(str(user_id))
    return Response(status_code=204)

