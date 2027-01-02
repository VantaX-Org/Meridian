"""TLS to Meridian's own Postgres (db/tls.py): each MERIDIAN_DB_SSLMODE maps to the right psycopg2 and asyncpg
settings, unset adds nothing, a typo refuses, and every engine the app and workers build takes the settings."""
from __future__ import annotations

import ssl
import subprocess
from pathlib import Path

import pytest

from db import tls

ROOT = Path(__file__).resolve().parents[1]
_VARS = ("MERIDIAN_DB_SSLMODE", "MERIDIAN_DB_SSLROOTCERT", "MERIDIAN_DB_SSLCERT", "MERIDIAN_DB_SSLKEY")


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def ca(tmp_path: Path) -> Path:
    """A self-signed CA certificate and key, made with openssl."""
    key, crt = tmp_path / "ca.key", tmp_path / "ca.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out",
                    str(crt), "-days", "1", "-subj", "/CN=db"], check=True, capture_output=True)
    return crt


def test_unset_adds_nothing() -> None:
    assert tls.sslmode() == "" and tls.sync_connect_args() == {} and tls.async_connect_args() == {}


def test_an_unknown_mode_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", "verify_full")
    with pytest.raises(ValueError, match="MERIDIAN_DB_SSLMODE"):
        tls.sync_connect_args()


def test_disable_and_the_opportunistic_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", "disable")
    assert tls.sync_connect_args() == {"sslmode": "disable"} and tls.async_connect_args() == {"ssl": False}
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", "Prefer")
    assert tls.sync_connect_args() == {"sslmode": "prefer"} and tls.async_connect_args() == {"ssl": "prefer"}


def test_require_encrypts_without_verifying(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", "require")
    assert tls.sync_connect_args() == {"sslmode": "require"}
    ctx = tls.async_connect_args()["ssl"]
    assert isinstance(ctx, ssl.SSLContext) and not ctx.check_hostname and ctx.verify_mode == ssl.CERT_NONE


@pytest.mark.parametrize("mode,hostname", [("verify-ca", False), ("verify-full", True)])
def test_verify_modes_check_the_ca_and_only_verify_full_the_host(monkeypatch: pytest.MonkeyPatch, ca: Path,
                                                                   mode: str, hostname: bool) -> None:
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", mode)
    monkeypatch.setenv("MERIDIAN_DB_SSLROOTCERT", str(ca))
    assert tls.sync_connect_args() == {"sslmode": mode, "sslrootcert": str(ca)}
    ctx = tls.async_connect_args()["ssl"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is hostname
    assert any(c.get("subject") == ((("commonName", "db"),),) for c in ctx.get_ca_certs())


def test_a_client_certificate_is_loaded(monkeypatch: pytest.MonkeyPatch, ca: Path) -> None:
    monkeypatch.setenv("MERIDIAN_DB_SSLMODE", "verify-full")
    monkeypatch.setenv("MERIDIAN_DB_SSLROOTCERT", str(ca))
    monkeypatch.setenv("MERIDIAN_DB_SSLCERT", str(ca))
    monkeypatch.setenv("MERIDIAN_DB_SSLKEY", str(ca.with_name("ca.key")))
    assert tls.sync_connect_args()["sslkey"].endswith("ca.key")
    assert isinstance(tls.async_connect_args()["ssl"], ssl.SSLContext)  # load_cert_chain accepted the pair


# Every engine on Meridian's own database in the app and workers (scripts take a URL on the command line).
ENGINE_MODULES = ["api/deps.py", "workers/db.py", "db/migrations/env.py", "api/utils/llm_logger.py",
                  "api/routes/match_rules.py", "api/services/llm_decision_cache.py", "api/services/db_role_guard.py",
                  "workers/tasks/build_golden_records.py", "workers/tasks/academy.py",
                  "workers/tasks/run_config_intelligence.py", "api/middleware/local_auth.py", "db/queries/tenants.py"]


def test_every_engine_takes_the_tls_settings() -> None:
    import re

    found = set()
    for top in ("api", "workers", "db"):
        for p in (ROOT / top).rglob("*.py"):
            src = p.read_text()
            rel = p.relative_to(ROOT).as_posix()
            if rel == "api/services/external_db.py" or "/seeds/" in rel:
                continue  # customer source databases; seed scripts run by hand
            calls = re.findall(r"(create_async_engine|create_engine|engine_from_config|psycopg2\.connect)\(", src)
            if calls:
                found.add(rel)
                uses = len(re.findall(r"(?:sync|async)_connect_args\(\)", src)) - src.count("def sync_connect_args")
                assert uses >= len(calls), f"{rel}: {len(calls)} engine(s), {uses} use(s) of the db.tls settings"
    assert found == set(ENGINE_MODULES)
