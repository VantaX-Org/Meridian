"""TOTP (RFC 6238), recovery codes, the QR encoder, session lifetimes and the step-up check, without a database.

The Postgres flows (sign-in with a code, enrolment, step-up, the idle and absolute limits over HTTP) are in
tests/test_mfa_sessions_pg.py.
"""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException

from api.services import qr, totp
from api.services.local_auth import (
    SessionPolicy,
    clamp_policy,
    create_access_token,
    decode_access_token,
    mfa_needed,
    session_amr,
    session_expired,
    stepped_up,
)

RFC_KEY = b"12345678901234567890"  # RFC 6238 appendix B, SHA-1 seed


@pytest.mark.parametrize("t,code", [
    (59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
    (2000000000, "69279037"), (20000000000, "65353130"),
])
def test_rfc6238_appendix_b_sha1_vectors(t: int, code: str) -> None:
    assert totp.hotp(RFC_KEY, t // 30, digits=8) == code


def test_rfc4226_appendix_d_vectors() -> None:
    expected = ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"]
    assert [totp.hotp(RFC_KEY, i) for i in range(10)] == expected


def test_verify_accepts_one_step_of_drift_and_never_a_used_step() -> None:
    secret = totp.new_secret()
    key = totp._key(secret)
    now = 1_800_000_000.0
    step = totp.step_at(now)
    assert totp.verify(secret, totp.hotp(key, step), now=now) == step
    assert totp.code_at(secret, now) == totp.hotp(key, step)
    assert totp.verify(secret, totp.hotp(key, step - 1), now=now) == step - 1
    assert totp.verify(secret, totp.hotp(key, step + 1), now=now) == step + 1
    assert totp.verify(secret, totp.hotp(key, step - 2), now=now) is None
    assert totp.verify(secret, totp.hotp(key, step), now=now, last_step=step) is None  # replay
    assert totp.verify(secret, totp.hotp(key, step - 1), now=now, last_step=step) is None  # older than the last
    assert totp.verify(secret, f" {totp.hotp(key, step)[:3]} {totp.hotp(key, step)[3:]} ", now=now) == step
    for bad in ("", "12345", "1234567", "abcdef", None):
        assert totp.verify(secret, bad, now=now) is None  # type: ignore[arg-type]


def test_secret_is_160_bits_and_the_uri_names_issuer_and_account() -> None:
    secret = totp.new_secret()
    assert len(totp._key(secret)) == 20 and secret == secret.upper() and "=" not in secret
    uri = totp.provisioning_uri(secret, "first.last@example.com")
    assert uri.startswith("otpauth://totp/Meridian:first.last@example.com?")
    assert f"secret={secret}" in uri and "issuer=Meridian" in uri and "digits=6" in uri and "period=30" in uri


def test_recovery_codes_are_ten_distinct_and_normalise() -> None:
    codes = totp.new_recovery_codes()
    assert len(codes) == 10 == len(set(codes))
    assert all(len(c) == 11 and c[5] == "-" for c in codes)
    assert totp.normalise_recovery_code(" ABCDE-12345 ") == "abcde12345"
    assert totp.looks_like_recovery_code("abcde-12345") and not totp.looks_like_recovery_code("123456")


def test_qr_has_the_fixed_patterns_and_the_right_size() -> None:
    rows = qr.encode(totp.provisioning_uri(totp.new_secret(), "someone@example.com"))
    n = len(rows)
    assert all(len(r) == n for r in rows) and (n - 17) % 4 == 0
    finder = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]
    for ox, oy in ((0, 0), (n - 7, 0), (0, n - 7)):
        assert [rows[oy + i][ox:ox + 7] for i in range(7)] == finder
    assert rows[6][8:n - 8] == "".join("1" if i % 2 == 0 else "0" for i in range(8, n - 8))  # timing pattern
    assert rows[n - 8][8] == "1"  # the dark module


def test_qr_decodes_with_opencv() -> None:
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    for text in ("hello", totp.provisioning_uri(totp.new_secret(), "a.very.long.name@subsidiary.example.com"),
                 "x" * 300):
        rows = qr.encode(text)
        n, scale = len(rows), 8
        img = np.full(((n + 8) * scale, (n + 8) * scale), 255, np.uint8)
        for y, r in enumerate(rows):
            for x, c in enumerate(r):
                if c == "1":
                    img[(y + 4) * scale:(y + 5) * scale, (x + 4) * scale:(x + 5) * scale] = 0
        assert cv2.QRCodeDetectorAruco().detectAndDecode(img)[0] == text


def test_policy_is_clamped_never_longer_than_the_asvs_limits() -> None:
    assert clamp_policy(90, 48) == SessionPolicy(30, 12, False)
    assert clamp_policy(1, 0, True) == SessionPolicy(5, 1, True)
    assert clamp_policy(None, "x") == SessionPolicy()
    assert SessionPolicy() == SessionPolicy(30, 12, False)


def test_token_expires_after_the_idle_limit_and_never_past_the_absolute_limit() -> None:
    now = int(time.time())
    tok = create_access_token("u", "t", "e@x", "viewer", "s" * 32, policy=SessionPolicy(20, 12))
    claims = decode_access_token(tok, "s" * 32)
    assert claims and claims["exp"] - claims["iat"] == 20 * 60 and claims["amr"] == ["pwd"]
    late = create_access_token("u", "t", "e@x", "viewer", "s" * 32, auth_time=now - 12 * 3600 + 60,
                               policy=SessionPolicy(30, 12), amr=["pwd", "otp"], step_up_at=now)
    claims = jwt.decode(late, "s" * 32, algorithms=["HS256"], options={"verify_exp": False})
    assert claims["exp"] <= now - 12 * 3600 + 60 + 12 * 3600 and claims["su"] == now and claims["amr"] == ["pwd", "otp"]


def test_session_expired_idle_and_absolute() -> None:
    p, now = SessionPolicy(30, 12), 2_000_000_000
    assert session_expired({"iat": now - 60, "auth_time": now - 3600}, p, now) is None
    assert "inactivity" in (session_expired({"iat": now - 31 * 60, "auth_time": now - 3600}, p, now) or "")
    assert "ended" in (session_expired({"iat": now - 60, "auth_time": now - 12 * 3600 - 1}, p, now) or "")
    assert "ended" in (session_expired({"iat": now - 60}, SessionPolicy(30, 1), now + 3600) or "")
    assert "inactivity" in (session_expired({"iat": now - 11 * 60}, SessionPolicy(10, 12), now) or "")
    assert session_expired({}, p, now) is None  # not a token this module minted: left to its exp


def test_mfa_needed_for_admins_always_and_everyone_when_required() -> None:
    assert mfa_needed("admin", SessionPolicy()) and mfa_needed("platform_admin", SessionPolicy())
    assert not mfa_needed("viewer", SessionPolicy())
    assert mfa_needed("viewer", SessionPolicy(mfa_required=True))
    assert session_amr({}) == ["pwd"] and session_amr({"amr": ["sso", 3]}) == ["sso"]


def test_stepped_up_within_five_minutes_only() -> None:
    now = 2_000_000_000
    assert stepped_up({"auth_time": now - 100}, now)
    assert not stepped_up({"auth_time": now - 301}, now)
    assert stepped_up({"auth_time": now - 9999, "su": now - 299}, now)
    assert not stepped_up({"auth_time": now, "su": now - 301}, now)  # su, once set, is what counts
    assert not stepped_up({}, now) and not stepped_up({"su": True}, now)


@pytest.mark.mfa
def test_require_step_up_answers_401_with_the_header_and_refuses_api_keys() -> None:
    from api.services.step_up import STEP_UP_HEADER, require_step_up

    def req(**state):  # type: ignore[no-untyped-def]
        return SimpleNamespace(state=SimpleNamespace(**state))

    now = int(time.time())
    asyncio.run(require_step_up(req(session_claims={"auth_time": now})))  # fresh sign-in passes
    with pytest.raises(HTTPException) as e:
        asyncio.run(require_step_up(req(session_claims={"auth_time": now - 600})))
    assert e.value.status_code == 401 and (e.value.headers or {}).get(STEP_UP_HEADER) == "required"
    with pytest.raises(HTTPException) as e:
        asyncio.run(require_step_up(req(session_claims=None)))
    assert e.value.status_code == 401
    with pytest.raises(HTTPException) as e:
        asyncio.run(require_step_up(req(api_key_id="k", session_claims=None)))
    assert e.value.status_code == 403
