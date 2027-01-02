"""tenants.jwt_secret sealed at rest with MERIDIAN_DATA_KEY (api/services/crypto.py, migration 260).

Unit tests run everywhere. The Postgres tests run with MERIDIAN_TEST_DB_URL (an owner URL of a throwaway database):
migration 260 upgrade and downgrade, reseal_all over plain and previous-key rows, and a session token signed before
sealing that still verifies through the auth middleware afterwards.
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import uuid
from pathlib import Path

import pytest

from api.services import crypto

_ROOT = Path(__file__).resolve().parents[1]
pg = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")


@pytest.fixture
def data_key(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "current-data-key-" + "a" * 32)
    monkeypatch.delenv("MERIDIAN_DATA_KEY_PREVIOUS", raising=False)
    return os.environ["MERIDIAN_DATA_KEY"]


def test_round_trip(data_key):
    sealed = crypto.seal_jwt_secret("plain-secret")
    assert sealed.startswith(crypto.JWT_SECRET_PREFIX) and "plain-secret" not in sealed
    assert crypto.open_jwt_secret(sealed) == "plain-secret"
    assert crypto.seal_jwt_secret(sealed) == sealed  # sealing twice changes nothing


def test_legacy_plain_value_opens_as_is(data_key):
    assert crypto.open_jwt_secret("0123abcd") == "0123abcd"
    assert crypto.open_jwt_secret(None) == "" and crypto.open_jwt_secret("") == ""


def test_wrong_or_missing_key_gives_empty_not_an_exception(data_key, monkeypatch):
    sealed = crypto.seal_jwt_secret("plain-secret")
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "another-key")
    assert crypto.open_jwt_secret(sealed) == ""
    monkeypatch.delenv("MERIDIAN_DATA_KEY")
    assert crypto.open_jwt_secret(sealed) == ""


def test_without_a_data_key_the_value_stays_plain(monkeypatch):
    monkeypatch.delenv("MERIDIAN_DATA_KEY", raising=False)
    assert crypto.seal_jwt_secret("plain-secret") == "plain-secret"


def test_previous_key_still_opens(data_key, monkeypatch):
    sealed = crypto.seal_jwt_secret("plain-secret")
    monkeypatch.setenv("MERIDIAN_DATA_KEY_PREVIOUS", data_key)
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "rotated-key")
    assert crypto.open_jwt_secret(sealed) == "plain-secret"


def test_missing_deployment_keys(monkeypatch):
    monkeypatch.delenv("MERIDIAN_DATA_KEY", raising=False)
    monkeypatch.setenv("CREDENTIAL_MASTER_KEY", "x")
    assert crypto.missing_deployment_keys() == ["MERIDIAN_DATA_KEY"]
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "y")
    assert crypto.missing_deployment_keys() == []


def _migration():
    spec = importlib.util.spec_from_file_location("m260", _ROOT / "db/migrations/versions/260_seal_jwt_secret.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_derives_the_same_key_as_crypto(data_key):
    m = _migration()
    assert m.PREFIX == crypto.JWT_SECRET_PREFIX
    token = m.PREFIX + m._fernets()[0].encrypt(b"plain-secret").decode()
    assert crypto.open_jwt_secret(token) == "plain-secret"


# Old migrations that created or documented the column; crypto.py is the one place that reads and writes it.
_ALLOWED = {"api/services/crypto.py", "db/migrations/versions/026_local_auth.py",
            "db/migrations/versions/035_decouple_llm_kek.py", "db/migrations/versions/098_sso.py",
            "db/migrations/versions/197_decision_ledger.py", "db/migrations/versions/260_seal_jwt_secret.py"}
_RAW = re.compile(r"jwt_secret\s+FROM\s+tenants|SET\s+jwt_secret\b|jwt_secret[\w\s,]*\bFROM\s+tenants", re.I)


def test_no_raw_jwt_secret_access_outside_crypto():
    offenders = []
    for top in ("api", "workers", "llm", "sap", "agents", "checks", "db"):
        for p in (_ROOT / top).rglob("*.py"):
            rel = p.relative_to(_ROOT).as_posix()
            if rel not in _ALLOWED and _RAW.search(p.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(rel)
    assert offenders == [], f"read or write tenants.jwt_secret through api.services.crypto: {offenders}"


# ---- Postgres ----


def _alembic(*args: str, **env: str) -> str:
    r = subprocess.run(["alembic", *args], cwd=_ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"],
                            "PYTHONPATH": str(_ROOT), **env})
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout + r.stderr


@pytest.fixture(scope="module")
def owner():
    from sqlalchemy import create_engine, text

    _alembic("upgrade", "head", MERIDIAN_DATA_KEY="")
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    with eng.connect() as c:  # reseal_all seals every tenant: other suites' rows are put back as they were
        before = c.execute(text("SELECT id::text, jwt_secret FROM tenants")).fetchall()
    yield eng
    with eng.begin() as c:  # sealed rows left behind would stop a later downgrade through 260 that has no key
        c.execute(text("DELETE FROM tenants WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": _CREATED})
        for tid, secret in before:
            c.execute(text("UPDATE tenants SET jwt_secret = :s WHERE id = CAST(:t AS uuid)"), {"s": secret, "t": tid})
    eng.dispose()


_CREATED: list[str] = []


def _tenant(owner, secret: str | None) -> str:
    from sqlalchemy import text

    tid = str(uuid.uuid4())
    _CREATED.append(tid)
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name, jwt_secret) VALUES (:t, :n, :s)"),
                  {"t": tid, "n": f"J-{tid[:8]}", "s": secret})
    return tid


def _stored(owner, tid: str) -> str | None:
    from sqlalchemy import text

    with owner.connect() as c:
        return c.execute(text("SELECT jwt_secret FROM tenants WHERE id = :t"), {"t": tid}).scalar()


@pg
def test_migration_260_seals_and_downgrade_opens(owner):
    key = "migration-key-" + "b" * 32
    _alembic("downgrade", "257", MERIDIAN_DATA_KEY=key)
    tid = _tenant(owner, "plain-before-260")
    out = _alembic("upgrade", "260", MERIDIAN_DATA_KEY=key)
    assert "260: sealed" in out
    stored = _stored(owner, tid)
    assert stored and stored.startswith("mdk1:") and "plain-before-260" not in stored
    os.environ["MERIDIAN_DATA_KEY"] = key
    try:
        assert crypto.open_jwt_secret(stored) == "plain-before-260"
    finally:
        del os.environ["MERIDIAN_DATA_KEY"]
    # no key, no downgrade: an older image must never be handed a value it would misread
    r = subprocess.run(["alembic", "downgrade", "257"], cwd=_ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"],
                            "PYTHONPATH": str(_ROOT), "MERIDIAN_DATA_KEY": ""})
    assert r.returncode != 0 and "MERIDIAN_DATA_KEY is not set" in r.stderr
    _alembic("downgrade", "257", MERIDIAN_DATA_KEY=key)
    assert _stored(owner, tid) == "plain-before-260"
    _alembic("upgrade", "head", MERIDIAN_DATA_KEY="")  # without a key the upgrade changes nothing
    assert _stored(owner, tid) == "plain-before-260"


@pg
def test_reseal_all_seals_plain_and_previous_key_rows(owner, data_key, monkeypatch):
    plain_tid = _tenant(owner, "plain-row-secret")
    monkeypatch.setenv("MERIDIAN_DATA_KEY", "old-data-key")
    old_tid = _tenant(owner, crypto.seal_jwt_secret("old-key-row-secret"))
    monkeypatch.setenv("MERIDIAN_DATA_KEY_PREVIOUS", "old-data-key")
    monkeypatch.setenv("MERIDIAN_DATA_KEY", data_key)
    assert crypto.reseal_all(owner) >= 2
    for tid, plain in ((plain_tid, "plain-row-secret"), (old_tid, "old-key-row-secret")):
        stored = _stored(owner, tid)
        assert stored and stored.startswith("mdk1:")
        monkeypatch.delenv("MERIDIAN_DATA_KEY_PREVIOUS")
        assert crypto.open_jwt_secret(stored) == plain  # on the current key alone
        monkeypatch.setenv("MERIDIAN_DATA_KEY_PREVIOUS", "old-data-key")
    before = {t: _stored(owner, t) for t in (plain_tid, old_tid)}
    crypto.reseal_all(owner)
    assert {t: _stored(owner, t) for t in (plain_tid, old_tid)} == before  # idempotent


@pg
def test_session_signed_before_sealing_still_verifies(owner, data_key, monkeypatch):
    from api.middleware import local_auth as mw
    from api.services.local_auth import create_access_token, decode_access_token

    tid = _tenant(owner, "session-secret-plain-" + "c" * 43)
    token = create_access_token(str(uuid.uuid4()), tid, "a@example.com", "admin", "session-secret-plain-" + "c" * 43)
    crypto.reseal_all(owner)
    assert _stored(owner, tid).startswith("mdk1:")
    monkeypatch.setenv("DATABASE_URL_SYNC", os.environ["MERIDIAN_TEST_DB_URL"])
    mw.forget_jwt_secret()
    secret = mw._load_jwt_secret_for(tid)
    assert secret == "session-secret-plain-" + "c" * 43
    assert decode_access_token(token, secret)["tenant_id"] == tid
    mw.forget_jwt_secret()
