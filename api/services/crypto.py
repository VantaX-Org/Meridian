"""Symmetric encryption for secrets stored in the database (tenant LLM API key, SSO client secret).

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
"""

import base64
import hashlib
import logging
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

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


# (column, key) of every value sealed by this module: tenants.llm_config (llm_settings.py), tenants.sso_config (auth_oidc.py)
SEALED = (("llm_config", "api_key_encrypted"), ("sso_config", "client_secret_encrypted"))


def reseal_all(engine) -> int:  # type: ignore[no-untyped-def]
    """Re-seal every stored secret that is not on the current data key (legacy jwt-derived or previous data key).
    Runs at API startup; idempotent and cheap (one row per tenant). Returns how many values it re-sealed."""
    from sqlalchemy import text

    if not data_key_set():
        logger.warning(f"{DATA_KEY_ENV} is not set: stored secrets stay on the legacy jwt_secret-derived key. "
                       "Set it (see .env.example) so rotating jwt_secret cannot lock them.")
        return 0
    n = 0
    with engine.begin() as conn:
        # never hold API startup on a busy tenant row: past this the re-seal fails, the caller logs it, the next
        # start retries, and decryption keeps falling back to the legacy key meanwhile
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        ids = conn.execute(text("SELECT id::text FROM tenants ORDER BY id")).scalars().all()
        for tid in ids:
            # each tenant's sealed columns are readable only in its own context (migration 238)
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            r = conn.execute(text(
                "SELECT CAST(:t AS text) AS id, tenant_jwt_secret(CAST(:t AS uuid)) AS jwt_secret, "
                "tenant_llm_config(CAST(:t AS uuid)) AS llm_config, tenant_sso_config(CAST(:t AS uuid)) AS sso_config"),
                {"t": tid}).mappings().one()
            for col, key in SEALED:
                cfg = r[col]
                new = reseal(str(cfg.get(key) or ""), r["jwt_secret"] or "") if isinstance(cfg, dict) else None
                if new:
                    # lock only the row being re-sealed: a concurrent settings write waits instead of being
                    # overwritten, and startup never waits on every tenant row (worker inserts hold KEY SHARE on them)
                    conn.execute(text("SELECT 1 FROM tenants WHERE id = CAST(:t AS uuid) FOR UPDATE"), {"t": r["id"]})
                    # read again under the lock: a write since the first read is re-sealed as it now stands
                    cfg = conn.execute(text(f"SELECT tenant_{col}(CAST(:t AS uuid))"), {"t": r["id"]}).scalar()
                    new = reseal(str(cfg.get(key) or ""), r["jwt_secret"] or "") if isinstance(cfg, dict) else None
                    if not new:
                        continue
                    conn.execute(text(f"UPDATE tenants SET {col} = jsonb_set(tenant_{col}(CAST(:t AS uuid)), CAST(:p AS text[]), to_jsonb(CAST(:v AS text))) "
                                      "WHERE id = CAST(:t AS uuid)"), {"p": "{" + key + "}", "v": new, "t": r["id"]})
                    n += 1
    if n:
        logger.info(f"Re-sealed {n} stored secret(s) with {DATA_KEY_ENV}")
    return n
