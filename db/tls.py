"""TLS to Meridian's own Postgres, set once for every engine (ASVS 4.0.3 V9.2.2: TLS to databases).

``MERIDIAN_DB_SSLMODE`` takes the libpq modes: disable, allow, prefer, require, verify-ca, verify-full. Unset (the
default, as the bundled database on the compose network) nothing is added and each driver keeps its own default.
verify-ca and verify-full check the server's certificate against ``MERIDIAN_DB_SSLROOTCERT`` (a PEM file; unset:
the system's trust store); verify-full also checks that the host name in the database URL is the certificate's.
``MERIDIAN_DB_SSLCERT`` and ``MERIDIAN_DB_SSLKEY`` give a client certificate when the server asks for one.

``sync_connect_args`` is for psycopg2 (libpq reads the same names); ``async_connect_args`` for asyncpg, which takes
an ssl.SSLContext. tests/test_db_tls.py holds the mapping; docs/ops/database-tls.md says how to turn it on.
"""
from __future__ import annotations

import os
import ssl
from typing import Any

MODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")


def sslmode() -> str:
    """The configured mode, "" when unset. An unknown value raises: a typo must never mean "no TLS"."""
    mode = os.getenv("MERIDIAN_DB_SSLMODE", "").strip().lower()
    if mode and mode not in MODES:
        raise ValueError(f"MERIDIAN_DB_SSLMODE={mode!r}: use one of {', '.join(MODES)}")
    return mode


def _files() -> dict[str, str]:
    out = {k: os.getenv(f"MERIDIAN_DB_{k.upper()}", "").strip() for k in ("sslrootcert", "sslcert", "sslkey")}
    return {k: v for k, v in out.items() if v}


def sync_connect_args() -> dict[str, Any]:
    """psycopg2 / libpq keyword arguments; {} when no mode is set."""
    mode = sslmode()
    return {"sslmode": mode, **_files()} if mode else {}


def async_connect_args() -> dict[str, Any]:
    """asyncpg's ``ssl`` argument; {} when no mode is set."""
    mode = sslmode()
    if not mode:
        return {}
    if mode == "disable":
        return {"ssl": False}
    files = _files()
    if mode in ("allow", "prefer"):
        return {"ssl": mode}  # asyncpg's own opportunistic modes, with no verification
    if mode == "require":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # libpq's require: encrypted, not verified
    else:
        ctx = ssl.create_default_context(cafile=files.get("sslrootcert"))
        ctx.check_hostname = mode == "verify-full"
        ctx.verify_mode = ssl.CERT_REQUIRED
    if files.get("sslcert"):
        ctx.load_cert_chain(files["sslcert"], files.get("sslkey"))
    return {"ssl": ctx}
