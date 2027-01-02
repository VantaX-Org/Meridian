"""Local authentication service — password hashing & JWT tokens.

Used only when AUTH_MODE=local (air-gapped / customer deployments).
"""

import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import text

_ph = PasswordHasher()

# JWT config
_JWT_ALGORITHM = "HS256"

# Session lifetimes (OWASP ASVS 4.0.3 V3.3.2, level 2: re-authenticate after 12 hours, or after 30 minutes idle).
# A session token expires IDLE minutes after it was issued; POST /api/v1/auth/refresh, called by the page on user
# activity, issues a fresh one, never past ABSOLUTE hours after the sign-in. Each tenant may set both lower
# (tenants.session_idle_minutes, tenants.session_absolute_hours, migration 261), never higher.
IDLE_MINUTES_DEFAULT, IDLE_MINUTES_MIN, IDLE_MINUTES_MAX = 30, 5, 30
ABSOLUTE_HOURS_DEFAULT, ABSOLUTE_HOURS_MIN, ABSOLUTE_HOURS_MAX = 12, 1, 12
SESSION_ABSOLUTE_HOURS = ABSOLUTE_HOURS_DEFAULT  # kept for importers; the tenant's own value is in SessionPolicy
# A step-up (password or authenticator code typed again) lets the session approve live writes for this long.
STEP_UP_SECONDS = 5 * 60
# Roles that always need two-step sign-in when they sign in with a password (single sign-on relies on the IdP).
MFA_ROLES = frozenset({"admin", "platform_admin"})


@dataclass(frozen=True)
class SessionPolicy:
    """A tenant's session rules: idle minutes, absolute hours, and whether every password account needs MFA."""

    idle_minutes: int = IDLE_MINUTES_DEFAULT
    absolute_hours: int = ABSOLUTE_HOURS_DEFAULT
    mfa_required: bool = False


def clamp_policy(idle: object, absolute: object, mfa_required: object = False) -> SessionPolicy:
    """A SessionPolicy from stored values, each forced into its allowed range (a bad value never lengthens a session)."""
    def _int(v: object, default: int, lo: int, hi: int) -> int:
        try:
            n = int(v)  # type: ignore[call-overload]
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, n))

    return SessionPolicy(_int(idle, IDLE_MINUTES_DEFAULT, IDLE_MINUTES_MIN, IDLE_MINUTES_MAX),
                         _int(absolute, ABSOLUTE_HOURS_DEFAULT, ABSOLUTE_HOURS_MIN, ABSOLUTE_HOURS_MAX),
                         bool(mfa_required))


POLICY_SELECT = "SELECT session_idle_minutes, session_absolute_hours, mfa_required FROM tenants WHERE id = CAST(:t AS uuid)"


def load_policy_sync(conn: Any, tenant_id: object) -> SessionPolicy:
    """The tenant's session policy through a sync connection; the defaults when the tenant has no row."""
    row = conn.execute(text(POLICY_SELECT), {"t": str(tenant_id)}).fetchone()
    return clamp_policy(*row) if row else SessionPolicy()


def session_expired(payload: dict, policy: SessionPolicy, now: float | None = None) -> str | None:
    """Why a decoded session token is no longer a session under ``policy``, or None.

    Idle: issued (``iat``) more than idle minutes ago; a refresh re-issues the token, so this is time since the last
    activity the page reported. Absolute: signed in (``auth_time``, else ``iat``) more than absolute hours ago. A
    token with no ``iat`` is not one this module minted (tests stub the decode) and is left to its ``exp``."""
    now = time.time() if now is None else now
    iat = payload.get("iat")
    if not isinstance(iat, (int, float)) or isinstance(iat, bool):
        return None
    signed_in = payload.get("auth_time", iat)
    if not isinstance(signed_in, (int, float)) or isinstance(signed_in, bool):
        signed_in = iat
    if now - signed_in > policy.absolute_hours * 3600:
        return "Your session has ended. Sign in again."
    if now - iat > policy.idle_minutes * 60:
        return "Your session timed out after a period of inactivity. Sign in again."
    return None


def mfa_needed(role: str | None, policy: SessionPolicy) -> bool:
    """Whether an account must use two-step sign-in with a password: an administrator always, anyone when the tenant
    requires it."""
    return policy.mfa_required or (role or "") in MFA_ROLES


def session_amr(payload: dict) -> list[str]:
    """How the session was authenticated (RFC 8176 ``amr`` values: pwd, otp, sso). A token from before migration 261
    carries none and counts as a password session."""
    amr = payload.get("amr")
    return [a for a in amr if isinstance(a, str)] if isinstance(amr, list) else ["pwd"]


def stepped_up(payload: dict, now: float | None = None) -> bool:
    """Whether the session re-authenticated (or signed in) within the last STEP_UP_SECONDS."""
    now = time.time() if now is None else now
    at = payload.get("su", payload.get("auth_time"))
    return isinstance(at, (int, float)) and not isinstance(at, bool) and 0 <= now - at <= STEP_UP_SECONDS


def hash_password(plain: str) -> str:
    """Argon2id hash of a plaintext password."""
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _ph.verify(hashed, plain)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """Argon2 hash of a random secret, built once: verified against on refused sign-ins so an unknown, inactive or
    locked account costs the same time as a wrong password."""
    return _ph.hash(secrets.token_hex(16))


MIN_PASSWORD_LENGTH = 12
INVITE_TTL_DAYS = 7  # the invite JWT's exp and users.invite_expires_at both use it
_COMMON_PASSWORDS = Path(__file__).resolve().parent.parent / "data" / "common_passwords.txt"


@lru_cache(maxsize=1)
def _common_passwords() -> frozenset[str]:
    """The bundled list of refused passwords (lower case); empty if the file is missing."""
    try:
        lines = _COMMON_PASSWORDS.read_text(encoding="utf-8").splitlines()
    except OSError:
        return frozenset()
    return frozenset(x.strip().lower() for x in lines if x.strip() and not x.startswith("#"))


def validate_password(password: str, email: str, current_hash: str | None = None) -> str | None:
    """None when `password` is acceptable, else a plain-sentence reason. Deterministic and offline.

    At least 12 characters; does not contain the email's name part (3+ characters); is not on the bundled
    common-password list, alone or with digits and punctuation added to the end; is not the user's current
    password (`current_hash`, their stored hash)."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    low = password.lower()
    local = (email or "").split("@")[0].strip().lower()
    if len(local) >= 3 and local in low:
        return "Password must not contain your email name."
    common = _common_passwords()
    if low in common or re.sub(r"[\d\W_]+$", "", low) in common:
        return "That password is too common. Choose a longer or less predictable one."
    if current_hash and verify_password(password, current_hash):
        return "New password must differ from the current one."
    return None


def generate_jwt_secret() -> str:
    """Generate a random 64-char hex secret for JWT signing."""
    return secrets.token_hex(32)


def create_access_token(
    user_id: str,
    tenant_id: str,
    email: str,
    role: str,
    secret: str,
    token_version: int = 0,
    auth_time: int | None = None,
    *,
    policy: SessionPolicy | None = None,
    amr: list[str] | None = None,
    step_up_at: int | None = None,
) -> str:
    """Create a signed JWT access token.

    ``auth_time`` is when the user actually signed in (epoch seconds); a refresh carries it over so the session's
    absolute limit counts from the sign-in, not from the last refresh. The token expires ``policy.idle_minutes``
    after issue, and never after ``auth_time`` plus ``policy.absolute_hours``.

    ``tv`` is the user's ``users.token_version`` at issue time. LocalAuthMiddleware rejects a token
    whose ``tv`` is below the user's current value, so bumping the column (password change or reset,
    deactivation, MFA reset) revokes every session issued before it.

    ``amr`` says how the session was authenticated (pwd, otp, sso); ``su`` (``step_up_at``) is when the person last
    typed a password or code again, for the step-up check on live-write approvals (``stepped_up``).
    """
    policy = policy or SessionPolicy()
    now = datetime.now(timezone.utc)
    signed_in = int(auth_time if auth_time is not None else now.timestamp())
    exp = min(now + timedelta(minutes=policy.idle_minutes),
              datetime.fromtimestamp(signed_in, timezone.utc) + timedelta(hours=policy.absolute_hours))
    payload: dict[str, Any] = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "email": email,
        "role": role,
        "tv": token_version,
        "auth_time": signed_in,
        "amr": amr or ["pwd"],
        "iat": now,
        "exp": exp,
    }
    if step_up_at is not None:
        payload["su"] = int(step_up_at)
    return jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)


def decode_access_token(token: str, secret: str) -> dict | None:
    """Decode and verify a JWT. Returns payload dict or None if invalid."""
    try:
        return jwt.decode(token, secret, algorithms=[_JWT_ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def token_version_claim(payload: dict) -> int:
    """The ``tv`` claim of a decoded access token. Tokens issued before migration 092 carry none and
    count as version 0, so they stay valid until they expire unless the user's sessions were revoked."""
    tv = payload.get("tv", 0)
    return tv if isinstance(tv, int) and not isinstance(tv, bool) else 0


def create_invite_token(user_id: str, tenant_id: str, secret: str, ttl_days: int = INVITE_TTL_DAYS) -> str:
    """Create a signed JWT for accepting an invitation (sets first password).

    Same HS256 + tenant secret as access tokens, with a distinct ``purpose``
    claim so an access token can't be substituted for an invite acceptance
    and vice versa. Default 7-day expiry.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "purpose": "invite_accept",
        "iat": now,
        "exp": now + timedelta(days=ttl_days),
    }
    return jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)


def create_password_reset_token(
    user_id: str, tenant_id: str, secret: str, ttl_minutes: int = 60, token_version: int | None = None
) -> str:
    """Create a signed JWT for the forgot-password flow.

    Short TTL (default 1 hour) and a distinct ``purpose`` claim so it can't
    be confused with an access token or invite token. With ``token_version`` (the user's
    ``users.token_version`` at mint time) as the ``tv`` claim the link works once: the reset
    bumps the column, so the same link is refused afterwards.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "purpose": "password_reset",
        "iat": now,
        "exp": now + timedelta(minutes=ttl_minutes),
    }
    if token_version is not None:
        payload["tv"] = token_version
    return jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)


MFA_CHALLENGE_MINUTES = 5


def create_mfa_challenge(user_id: str, tenant_id: str, secret: str, token_version: int, auth_time: int) -> str:
    """The proof, after a correct password, that only the second step is left (POST /auth/mfa/verify).

    A distinct ``purpose`` so it is never a session; five minutes; bound to ``token_version`` so a password change
    or an MFA reset in between voids it. ``auth_time`` is when the password was accepted."""
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "tenant_id": tenant_id, "purpose": "mfa_challenge", "tv": token_version,
               "auth_time": auth_time, "iat": now, "exp": now + timedelta(minutes=MFA_CHALLENGE_MINUTES)}
    return jwt.encode(payload, secret, algorithm=_JWT_ALGORITHM)
