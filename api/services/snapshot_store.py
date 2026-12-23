"""Sealed snapshot manifests (migration 196): digests of every object an extraction stored, write-once.

Spine stub (docs/phase2/W1-foundation-spec.md section 4.6): signatures are the contract, bodies belong to lane A.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    import pyarrow as pa


@dataclass(frozen=True)
class SealedObject:
    kind: str  # 'table' | 'delta' | 'changedocs'
    table: str
    object_key: str
    row_count: int
    bytes: int
    sha256: str
    schema_hash: str


def schema_hash(schema: "pa.Schema") -> str:
    raise NotImplementedError("snapshot_store.schema_hash: lane A")


def manifest_digest(objects: Iterable[SealedObject]) -> str:
    raise NotImplementedError("snapshot_store.manifest_digest: lane A")


def describe(table: str, kind: str, object_key: str, data: bytes) -> SealedObject:
    raise NotImplementedError("snapshot_store.describe: lane A")


def delta_prefix(tenant_id: str, version_id: str) -> str:
    raise NotImplementedError("snapshot_store.delta_prefix: lane A")


def seal(session, tenant_id: str, version_id: str, objects: list[SealedObject], *, system_id: str | None,
         extraction_mode: str, baseline_version_id: str | None, sealed_by: str = "extraction") -> str:
    """Manifest id; idempotent."""
    raise NotImplementedError("snapshot_store.seal: lane A")


def manifest(session, tenant_id: str, version_id: str) -> dict | None:
    """Header, current objects, events."""
    raise NotImplementedError("snapshot_store.manifest: lane A")


def current_objects(session, tenant_id: str, version_id: str, kind: str = "table") -> dict[str, dict]:
    raise NotImplementedError("snapshot_store.current_objects: lane A")


def pending_tombstones(session, tenant_id: str, version_id: str) -> set[str]:
    """Table names with a tombstone newer than the current generation."""
    raise NotImplementedError("snapshot_store.pending_tombstones: lane A")


def record_tombstones(session, tenant_id: str, files: dict[str, int], request_id: str) -> int:
    raise NotImplementedError("snapshot_store.record_tombstones: lane A")


def compact(session, tenant_id: str, manifest_id: str, table: str) -> dict:
    raise NotImplementedError("snapshot_store.compact: lane A")


def verify(session, tenant_id: str, version_id: str, *, byte_budget: int | None = None) -> dict:
    raise NotImplementedError("snapshot_store.verify: lane A")


def mark_purged(session, tenant_id: str, version_id: str, actor_label: str | None) -> None:
    raise NotImplementedError("snapshot_store.mark_purged: lane A")


def backfill(session, tenant_id: str, version_id: str) -> str | None:
    """Seal an existing version from its stored objects."""
    raise NotImplementedError("snapshot_store.backfill: lane A")
