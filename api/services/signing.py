"""Ed25519 signing for evidence packs and readiness certificates (docs/phase2/W4-programme-spec.md sections 8.5, 8.7).
Lane D builds this module with ``cryptography.hazmat.primitives.asymmetric.ed25519`` (already locked). The private
seed is encrypted with ``api/utils/crypto.py`` and never returned or logged."""
from __future__ import annotations

from typing import Any


def active_key(session: Any, tenant_id: str, purpose: str = "evidence") -> dict:
    raise NotImplementedError("lane D")  # creates on first use; never returns the seed


def sign(session: Any, tenant_id: str, tag: bytes, digest: bytes) -> tuple[bytes, str, str]:
    raise NotImplementedError("lane D")  # signature, key_id, fingerprint


def verify(public_key: bytes, tag: bytes, digest: bytes, signature: bytes) -> bool:
    raise NotImplementedError("lane D")  # pure


def public_keys(session: Any, tenant_id: str) -> list[dict]:
    raise NotImplementedError("lane D")  # id, fingerprint, pem, created_at, retired_at


def rotate(session: Any, tenant_id: str, actor: Any) -> dict:
    raise NotImplementedError("lane D")
