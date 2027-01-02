"""Time-based one-time passwords (RFC 6238 over RFC 4226 HOTP) and recovery codes for two-step sign-in.

Stdlib only: HMAC-SHA1, 6 digits, 30-second steps, the parameters every authenticator app reads from an
``otpauth://totp/`` address. A code is accepted for the current step and one step either side (clock drift), and
never for a step at or before the last one used (``users.mfa_last_step``), so a code seen over a shoulder or in a log
cannot be replayed. tests/test_mfa_totp.py checks the RFC 6238 appendix B vectors.

Recovery codes are ten random codes shown once at enrolment; only their Argon2id hashes are kept (the same hasher as
passwords, api/services/local_auth.py), and a used one is removed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
ISSUER = "Meridian"
RECOVERY_CODE_COUNT = 10


def new_secret() -> str:
    """A new shared secret: 20 random bytes (160 bits, RFC 4226 section 4) as unpadded base32."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret_b32: str) -> bytes:
    s = secret_b32.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def hotp(key: bytes, counter: int, digits: int = DIGITS, digest=hashlib.sha1) -> str:  # type: ignore[no-untyped-def]
    """RFC 4226 section 5.3: HMAC, dynamic truncation, modulo 10^digits."""
    mac = hmac.new(key, counter.to_bytes(8, "big"), digest).digest()
    off = mac[-1] & 0x0F
    return str((int.from_bytes(mac[off:off + 4], "big") & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def step_at(now: float | None = None) -> int:
    """The RFC 6238 time step T for ``now`` (epoch seconds, default the current time)."""
    return int((time.time() if now is None else now) // STEP_SECONDS)


def code_at(secret_b32: str, now: float | None = None) -> str:
    """The code an authenticator app shows for the secret at ``now``."""
    return hotp(_key(secret_b32), step_at(now))


def verify(secret_b32: str, code: str, *, last_step: int | None = None, now: float | None = None) -> int | None:
    """The step ``code`` is valid for (current step, or one either side), or None. A step at or before
    ``last_step`` is refused: the caller stores the returned step so the same code never works twice."""
    code = re.sub(r"\s+", "", code or "")
    if not re.fullmatch(rf"\d{{{DIGITS}}}", code):
        return None
    key, current = _key(secret_b32), step_at(now)
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(hotp(key, step), code):
            return step
    return None


def provisioning_uri(secret_b32: str, account: str) -> str:
    """The ``otpauth://totp/`` address an authenticator app reads from the QR code (Key Uri Format)."""
    label = quote(f"{ISSUER}:{account}", safe="@:")
    query = urlencode({"secret": secret_b32, "issuer": ISSUER, "algorithm": "SHA1", "digits": DIGITS,
                       "period": STEP_SECONDS})
    return f"otpauth://totp/{label}?{query}"


def new_recovery_codes() -> list[str]:
    """Ten codes of ten lowercase hex digits (40 bits each), shown as ``xxxxx-xxxxx``."""
    out = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = secrets.token_hex(5)
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def normalise_recovery_code(code: str) -> str:
    """What is hashed and compared: lower case, no spaces or hyphens."""
    return re.sub(r"[\s-]+", "", (code or "").lower())


def looks_like_recovery_code(code: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{10}", normalise_recovery_code(code)))
