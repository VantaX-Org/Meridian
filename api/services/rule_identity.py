"""Rule result identity: which rule, which revision of it, on which snapshot (docs/phase2/W2-semantic-spec.md
section 5). Spine stub; lane A fills the bodies. Migration 210.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from api.services.purge import Actor


def register(session, tenant_id: str, version_id: str, rules: list[tuple[dict, str]]) -> dict[tuple[str, str], int]:
    raise NotImplementedError


def snapshot_id(session, tenant_id: str, version_id: str) -> str | None:
    raise NotImplementedError


def current(session, tenant_id: str, check_ids: list[str] | None = None) -> dict[str, dict]:
    raise NotImplementedError


def history(session, tenant_id: str, check_id: str) -> list[dict]:
    raise NotImplementedError


def backfill(session, tenant_id: str, batch: int = 50_000) -> dict:
    raise NotImplementedError
