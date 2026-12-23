"""Signed evidence pack per load (docs/phase2/W4-programme-spec.md section 8.7). Lane D builds this module."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

FORMAT = "meridian-evidence/1"
TAG = b"meridian-evidence/1\n"


def source_snapshot(session: Any, tenant_id: str, version_id: str) -> str | None:
    raise NotImplementedError("lane D")  # snapshot_manifests.manifest_sha256 of the version (W1 adapter)


def rule_versions(session: Any, tenant_id: str, version_id: str) -> Iterator[dict]:
    raise NotImplementedError("lane D")  # the W2 adapter: findings.check_id, rule_revision, rule_hash


def decisions_applied(session: Any, tenant_id: str, run: Any, load_keys: Any) -> Iterator[dict]:
    raise NotImplementedError("lane D")


def build_handover(session: Any, tenant_id: str, export_id: str) -> tuple[dict, list[tuple[str, bytes]]]:
    raise NotImplementedError("lane D")  # manifest, attachments


def build_landed(session: Any, tenant_id: str, export_id: str,
                 reconciliation_id: str) -> tuple[dict, list[tuple[str, bytes]]]:
    raise NotImplementedError("lane D")


def seal(session: Any, tenant_id: str, manifest: dict, attachments: list[tuple[str, bytes]], actor: Any) -> dict:
    raise NotImplementedError("lane D")  # section 8.6; returns the pack row


def verify_pack(session: Any, tenant_id: str, pack_id: str) -> dict:
    raise NotImplementedError("lane D")


def bundle(session: Any, tenant_id: str, pack_id: str) -> bytes:
    raise NotImplementedError("lane D")  # the zip


def list_packs(session: Any, tenant_id: str, *, wave_id: str | None = None, run_id: str | None = None,
               limit: int = 50, after: str | None = None) -> list[dict]:
    raise NotImplementedError("lane D")
