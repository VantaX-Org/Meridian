"""Ed25519 signing for evidence packs and readiness certificates (docs/phase2/W4-programme-spec.md sections 8.5, 8.7).

One key pair per tenant and purpose, made on first use. The 32-byte seed is encrypted with the key-encryption key
(``api/utils/crypto.py``, ``LLM_KEK``) before it reaches Postgres. No function here returns the seed, and none logs
it; the plaintext seed lives in a local variable for the length of one signature.
"""
from __future__ import annotations

import hashlib
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import text


def fingerprint(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()


def pem(public_key: bytes) -> str:
    return Ed25519PublicKey.from_public_bytes(public_key).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _seal(seed: bytes) -> bytes:
    from api.utils.crypto import get_llm_encryptor

    return get_llm_encryptor().encrypt(seed.hex()).encode()


def _unseal(blob: bytes) -> bytes:
    from api.utils.crypto import get_llm_encryptor

    return bytes.fromhex(get_llm_encryptor().decrypt(bytes(blob).decode()))


def new_material() -> tuple[bytes, bytes]:
    """``(public_key, private_key_enc)`` of a fresh key pair. The seed is gone when this returns."""
    sk = Ed25519PrivateKey.generate()
    seed = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    pub = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return pub, _seal(seed)


def sign_with(private_key_enc: bytes, tag: bytes, digest: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(_unseal(private_key_enc)).sign(tag + digest)


def _public(r: Any, active: bool | None = None) -> dict:
    return {"id": str(r["id"]), "fingerprint": r["fingerprint"], "algorithm": r["algorithm"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "retired_at": r["retired_at"].isoformat() if r["retired_at"] else None,
            "active": r["retired_at"] is None if active is None else active}


_COLS = "id, public_key, fingerprint, algorithm, private_key_enc, created_at, retired_at, created_by_label"


def _active_row(session: Any, tenant_id: str, purpose: str):
    return session.execute(text(
        f"SELECT {_COLS} FROM signing_keys WHERE tenant_id = CAST(:t AS uuid) AND purpose = :p "
        "AND retired_at IS NULL"), {"t": str(tenant_id), "p": purpose}).mappings().fetchone()


def _create(session: Any, tenant_id: str, purpose: str, label: str | None) -> None:
    pub, enc = new_material()
    # the partial unique index makes a concurrent first use a no-op for the loser
    session.execute(text(
        "INSERT INTO signing_keys (tenant_id, purpose, public_key, fingerprint, private_key_enc, created_by_label) "
        "VALUES (CAST(:t AS uuid), :p, :k, :f, :e, :l) ON CONFLICT DO NOTHING"),
        {"t": str(tenant_id), "p": purpose, "k": pub, "f": fingerprint(pub), "e": enc, "l": label})


def _row(session: Any, tenant_id: str, purpose: str):
    r = _active_row(session, tenant_id, purpose)
    if r is None:
        _create(session, tenant_id, purpose, "system")
        r = _active_row(session, tenant_id, purpose)
    return r


def active_key(session: Any, tenant_id: str, purpose: str = "evidence") -> dict:
    """The tenant's active key, made on first use. Public fields only; never the seed."""
    return _public(_row(session, tenant_id, purpose))


def sign(session: Any, tenant_id: str, tag: bytes, digest: bytes) -> tuple[bytes, str, str]:
    """``(signature, key_id, fingerprint)`` over ``tag + digest`` with the tenant's active evidence key."""
    r = _row(session, tenant_id, "evidence")
    return sign_with(r["private_key_enc"], tag, digest), str(r["id"]), r["fingerprint"]


def verify(public_key: bytes, tag: bytes, digest: bytes, signature: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(bytes(public_key)).verify(bytes(signature), tag + digest)
        return True
    except (InvalidSignature, ValueError):
        return False


def public_keys(session: Any, tenant_id: str) -> list[dict]:
    """Every key of the tenant, newest first, with its PEM. Retired keys stay so old packs verify."""
    rows = session.execute(text(
        f"SELECT {_COLS} FROM signing_keys WHERE tenant_id = CAST(:t AS uuid) ORDER BY created_at DESC, id"),
        {"t": str(tenant_id)}).mappings().all()
    return [{**_public(r), "pem": pem(bytes(r["public_key"]))} for r in rows]


def public_key_of(session: Any, tenant_id: str, key_id: str) -> bytes | None:
    r = session.execute(text("SELECT public_key FROM signing_keys WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id = CAST(:i AS uuid)"), {"t": str(tenant_id), "i": str(key_id)}).fetchone()
    return bytes(r[0]) if r else None


def rotate(session: Any, tenant_id: str, actor: Any) -> dict:
    """Retire the active key and make a new one; audited as ``evidence.key_rotated``. The caller commits."""
    from api.services.purge import write_audit_row

    old = _active_row(session, tenant_id, "evidence")
    if old is not None:
        session.execute(text("UPDATE signing_keys SET retired_at = now() WHERE id = :i"), {"i": old["id"]})
    _create(session, tenant_id, "evidence", getattr(actor, "email", None) or "system")
    new = _active_row(session, tenant_id, "evidence")
    out = _public(new)
    write_audit_row(session, str(tenant_id), actor, "evidence.key_rotated", "signing_key", out["id"],
                    {"fingerprint": out["fingerprint"], "retired_key": str(old["id"]) if old else None,
                     "retired_fingerprint": old["fingerprint"] if old else None})
    return out
