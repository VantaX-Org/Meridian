"""Decision ledger service (migration 197): append-only, hash-chained record of steward decisions.

Spine stub (docs/phase2/W1-foundation-spec.md section 6.5): signatures are the contract, bodies belong to lane B.
"""
from __future__ import annotations

from typing import Iterator

ACTIVE = ("accept", "fix_value", "reject", "waive")


def tenant_key(session, tenant_id: str) -> bytes:
    raise NotImplementedError("ledger.tenant_key: lane B")


def keyed(key: bytes, digest: bytes) -> bytes:
    """HMAC-SHA256(key, digest)."""
    raise NotImplementedError("ledger.keyed: lane B")


def head(session, tenant_id: str) -> dict:
    """last_seq, last_hash, anchored_seq."""
    raise NotImplementedError("ledger.head: lane B")


def anchor(session, tenant_id: str, actor=None) -> int | None:
    """The anchored seq, or None when nothing was added since the last anchor."""
    raise NotImplementedError("ledger.anchor: lane B")


def verify(session, tenant_id: str) -> dict:
    """ok, rows_checked, errors[], anchors_checked, payloads_erased."""
    raise NotImplementedError("ledger.verify: lane B")


def list_rows(session, tenant_id: str, *, module=None, check_id=None, record_key=None, decision=None,
              actor=None, after_seq: int | None = None, limit: int = 100) -> list[dict]:
    raise NotImplementedError("ledger.list_rows: lane B")


def trail(session, tenant_id: str, scope: str, module: str, record_key: str) -> list[dict]:
    raise NotImplementedError("ledger.trail: lane B")


def as_of(session, tenant_id: str, scope: str, ledger_seq: int) -> Iterator[dict]:
    """The current decision per key at a ledger position."""
    raise NotImplementedError("ledger.as_of: lane B")


def rebuild_current(session, tenant_id: str) -> int:
    raise NotImplementedError("ledger.rebuild_current: lane B")


def erase_subject(session, tenant_id: str, record_keys: list[str], user_names: list[str] | None = None) -> int:
    """Nulls ledger payloads, deletes projections and reviews (and changed_by where it matches user_names)."""
    raise NotImplementedError("ledger.erase_subject: lane B")


def backfill(session, tenant_id: str) -> dict:
    raise NotImplementedError("ledger.backfill: lane B")


def export(session, tenant_id: str, fmt: str) -> Iterator[bytes]:
    """'jsonl' or 'csv', in ledger_seq order."""
    raise NotImplementedError("ledger.export: lane B")
