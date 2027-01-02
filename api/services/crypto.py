"""Symmetric encryption for secrets stored in the database (tenant LLM API key, SSO client secret, two-step sign-in
secrets, SAP write credentials).

New writes are sealed with the deployment data key, ``MERIDIAN_DATA_KEY`` (any long random string; a Fernet
key is derived from it). Values written before it existed were sealed with a key derived from the tenant's
jwt_secret ("legacy key"); decryption tries the data key first and falls back to the legacy key, so a deploy
never breaks stored secrets. ``reseal_all`` re-seals every legacy value with the data key at each API start;
after the API has restarted with the key set, rotating jwt_secret no longer touches stored secrets.

Rollback: a release before v0.0.858 reads only the legacy key, so once the API has re-sealed, rolling back below
v0.0.858 makes the SSO client secret and the LLM API key unreadable (re-enter both after such a rollback).

Without ``MERIDIAN_DATA_KEY`` everything keeps working on the legacy key, with a warning at each write.
Rotating the data key itself: put the new value in MERIDIAN_DATA_KEY and the old one in MERIDIAN_DATA_KEY_PREVIOUS,
restart the API (it re-seals), then drop the previous value.

tenants.jwt_secret (each tenant's session signing secret) is sealed with the same data key and stored as
``mdk1:<Fernet token>`` (migration 260 and ``reseal_all``), so a database read or a backup alone cannot forge a
session. Every reader goes through ``tenant_jwt_secret``/``open_jwt_secret`` and every writer through
``store_jwt_secret``/``seal_jwt_secret`` (tests/test_jwt_secret_sealing.py fails on a raw read or write elsewhere).
A value without the prefix is a legacy plain value and is used as is until it is sealed; the plain value itself
never changes, so sessions, invite links and HMACs made before sealing stay valid.
"""

import base64
import hashlib
import logging
import os

from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import text

logger = logging.getLogger("meridian.crypto")

DATA_KEY_ENV = "MERIDIAN_DATA_KEY"
PREVIOUS_DATA_KEY_ENV = "MERIDIAN_DATA_KEY_PREVIOUS"


def _derive_fernet_key(secret: str) -> bytes:
    """A 32-byte Fernet key from any secret string (SHA-256)."""
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())


def _data_fernets() -> list[Fernet]:
    """The data key, then the previous data key, as Fernets (empty when MERIDIAN_DATA_KEY is unset)."""
    cur, prev = os.getenv(DATA_KEY_ENV, "").strip(), os.getenv(PREVIOUS_DATA_KEY_ENV, "").strip()
    if not cur:
        return []
    return [Fernet(_derive_fernet_key("meridian-data-key:" + v)) for v in (cur, prev) if v]


def data_key_set() -> bool:
    return bool(os.getenv(DATA_KEY_ENV, "").strip())


def missing_deployment_keys() -> list[str]:
    """The deployment keys that are unset: the API refuses to start without them outside development."""
    return [k for k in ("CREDENTIAL_MASTER_KEY", DATA_KEY_ENV) if not os.getenv(k, "").strip()]


JWT_SECRET_PREFIX = "mdk1:"
# The only statements that read or write tenants.jwt_secret (the psycopg2 form is for the auth middleware).
JWT_SECRET_SELECT = "SELECT jwt_secret FROM tenants WHERE id = :t"
JWT_SECRET_SELECT_PG = "SELECT jwt_secret FROM tenants WHERE id = %s"
JWT_SECRET_UPDATE = "UPDATE tenants SET jwt_secret = :s WHERE id = :t"


def seal_jwt_secret(plain: str) -> str:
    """``plain`` sealed with the data key (``mdk1:`` + Fernet token). Unchanged, with a warning, without a data key."""
    if not plain or plain.startswith(JWT_SECRET_PREFIX):
        return plain
    keys = _data_fernets()
    if not keys:
        logger.warning(f"{DATA_KEY_ENV} is not set: a tenant session signing secret is stored unsealed.")
        return plain
    return JWT_SECRET_PREFIX + keys[0].encrypt(plain.encode()).decode()


def open_jwt_secret(stored: str | None) -> str:
    """The plain signing secret from a stored value: a sealed one opened with the data key (then the previous one),
    a legacy plain one as is. "" when a sealed value cannot be opened (logged; sign-in then fails closed)."""
    if not stored:
        return ""
    if not stored.startswith(JWT_SECRET_PREFIX):
        return stored
    keys = _data_fernets()
    try:
        if not keys:
            raise InvalidToken
        return MultiFernet(keys).decrypt(stored[len(JWT_SECRET_PREFIX):].encode()).decode()
    except InvalidToken:
        logger.error(f"A sealed tenant session signing secret cannot be opened: {DATA_KEY_ENV} is missing or is not "
                     f"the key it was sealed with (set the old one as {PREVIOUS_DATA_KEY_ENV}).")
        return ""


async def tenant_jwt_secret(db: Any, tenant_id: object) -> str:
    """The tenant's plain signing secret through an async session; "" when it has none."""
    stored = (await db.execute(text(JWT_SECRET_SELECT), {"t": str(tenant_id)})).scalar()
    return open_jwt_secret(stored)


def tenant_jwt_secret_sync(conn: Any, tenant_id: object) -> str:
    """The tenant's plain signing secret through a sync connection or session; "" when it has none."""
    row = conn.execute(text(JWT_SECRET_SELECT), {"t": str(tenant_id)}).fetchone()
    return open_jwt_secret(row[0] if row else None)


async def store_jwt_secret(db: Any, tenant_id: object, plain: str) -> None:
    """Store a new plain signing secret for the tenant, sealed (async session)."""
    await db.execute(text(JWT_SECRET_UPDATE), {"s": seal_jwt_secret(plain), "t": str(tenant_id)})


def store_jwt_secret_sync(conn: Any, tenant_id: object, plain: str) -> None:
    """Store a new plain signing secret for the tenant, sealed (sync connection or session)."""
    conn.execute(text(JWT_SECRET_UPDATE), {"s": seal_jwt_secret(plain), "t": str(tenant_id)})


def encrypt_api_key(api_key: str, jwt_secret: str) -> str:
    """Seal ``api_key`` with the data key (the legacy jwt-derived key only when MERIDIAN_DATA_KEY is unset)."""
    if not api_key:
        return ""
    keys = _data_fernets()
    if not keys:
        logger.warning(f"{DATA_KEY_ENV} is not set: secret sealed with the legacy jwt_secret-derived key; "
                       "rotating jwt_secret would make it unreadable. Set it and restart the API.")
        return Fernet(_derive_fernet_key(jwt_secret)).encrypt(api_key.encode()).decode()
    return keys[0].encrypt(api_key.encode()).decode()


def decrypt_api_key(encrypted: str, jwt_secret: str) -> str:
    """Open a sealed value with the data key, the previous data key, then the legacy key. "" on failure."""
    if not encrypted:
        return ""
    keys = _data_fernets()
    if jwt_secret:
        keys.append(Fernet(_derive_fernet_key(jwt_secret)))
    if not keys:
        return ""
    try:
        return MultiFernet(keys).decrypt(encrypted.encode()).decode()
    except InvalidToken:
        logger.warning("Failed to decrypt a stored secret with the data key or the legacy key")
        return ""


def reseal(encrypted: str, jwt_secret: str) -> str | None:
    """``encrypted`` sealed again with the current data key, or None when there is nothing to do (no data key,
    empty value, already on the current key) or it cannot be opened."""
    keys = _data_fernets()
    if not encrypted or not keys:
        return None
    try:
        keys[0].decrypt(encrypted.encode())
        return None  # already current
    except InvalidToken:
        pass
    plain = decrypt_api_key(encrypted, jwt_secret)
    return keys[0].encrypt(plain.encode()).decode() if plain else None


# (column, key) of every value sealed by this module: tenants.llm_config (llm_settings.py), tenants.sso_config (auth_oidc.py);
# reseal_all also re-seals users.mfa_secret and users.mfa_pending_secret (auth_mfa.py) and
# system_write_credentials.secret_sealed (the SAP write credential, write_credential.py)
SEALED = (("llm_config", "api_key_encrypted"), ("sso_config", "client_secret_encrypted"))


def reseal_all(engine) -> int:  # type: ignore[no-untyped-def]
    """Re-seal every stored secret that is not on the current data key: the sealed config values (legacy
    jwt-derived or previous data key) and tenants.jwt_secret (plain or previous data key). Runs at API startup;
    idempotent and cheap (one row per tenant). Returns how many values it re-sealed."""
    if not data_key_set():
        logger.warning(f"{DATA_KEY_ENV} is not set: stored secrets stay on the legacy jwt_secret-derived key and "
                       "session signing secrets stay unsealed. Set it (see .env.example).")
        return 0
    current = _data_fernets()[0]
    n = 0
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT id::text AS id, jwt_secret, llm_config, sso_config FROM tenants "
            "WHERE jwt_secret IS NOT NULL "
            "OR llm_config->>'api_key_encrypted' IS NOT NULL OR sso_config->>'client_secret_encrypted' IS NOT NULL "
            "FOR UPDATE"  # a concurrent settings write waits instead of being overwritten by the re-seal
        )).mappings().all()
        for r in rows:
            stored = r["jwt_secret"] or ""
            plain = open_jwt_secret(stored)
            for col, key in SEALED:
                cfg = r[col]
                new = reseal(str(cfg.get(key) or ""), plain) if isinstance(cfg, dict) else None
                if new:
                    conn.execute(text(f"UPDATE tenants SET {col} = jsonb_set({col}, CAST(:p AS text[]), to_jsonb(CAST(:v AS text))) "
                                      "WHERE id = CAST(:t AS uuid)"), {"p": "{" + key + "}", "v": new, "t": r["id"]})
                    n += 1
            # Two-step sign-in secrets (users.mfa_secret, mfa_pending_secret; api/routes/auth_mfa.py), per tenant (RLS).
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": r["id"]})
            for uid, col, val in conn.execute(text(
                    "SELECT id::text, 'mfa_secret', mfa_secret FROM users WHERE tenant_id = CAST(:t AS uuid) "
                    "AND mfa_secret IS NOT NULL UNION ALL SELECT id::text, 'mfa_pending_secret', mfa_pending_secret "
                    "FROM users WHERE tenant_id = CAST(:t AS uuid) AND mfa_pending_secret IS NOT NULL"),
                    {"t": r["id"]}).fetchall():
                new = reseal(val, plain)
                if new:
                    conn.execute(text(f"UPDATE users SET {col} = :v WHERE id = CAST(:u AS uuid)"), {"v": new, "u": uid})
                    n += 1
            # SAP write credentials (system_write_credentials.secret_sealed; api/services/write_credential.py)
            for wid, val in conn.execute(text(
                    "SELECT id::text, secret_sealed FROM system_write_credentials WHERE tenant_id = CAST(:t AS uuid)"),
                    {"t": r["id"]}).fetchall():
                new = reseal(val, plain)
                if new:
                    conn.execute(text("UPDATE system_write_credentials SET secret_sealed = :v WHERE id = CAST(:w AS uuid)"),
                                 {"v": new, "w": wid})
                    n += 1
            if plain and not _on_key(stored, current):
                conn.execute(text("UPDATE tenants SET jwt_secret = :s WHERE id = CAST(:t AS uuid)"),
                             {"s": JWT_SECRET_PREFIX + current.encrypt(plain.encode()).decode(), "t": r["id"]})
                n += 1
    if n:
        logger.info(f"Re-sealed {n} stored secret(s) with {DATA_KEY_ENV}")
    return n


def _on_key(stored: str, key: Fernet) -> bool:
    """Whether a stored jwt_secret is sealed with ``key``."""
    if not stored.startswith(JWT_SECRET_PREFIX):
        return False
    try:
        key.decrypt(stored[len(JWT_SECRET_PREFIX):].encode())
        return True
    except InvalidToken:
        return False
