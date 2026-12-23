"""Demotion of rules that are wrong too often, and their restoration (docs/phase2/W2-semantic-spec.md section 6.3 to
6.5). Spine stub; lane A fills the bodies. Migration 211.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from api.services.purge import Actor


def advisory_ids(session, tenant_id: str) -> set[str]:
    raise NotImplementedError


def evaluate(session, tenant_id: str, mode: str) -> dict:
    raise NotImplementedError


def confirm(session, tenant_id: str, demotion_id: str, actor: "Actor") -> dict:
    raise NotImplementedError


def restore(session, tenant_id: str, demotion_id: str, note: str, actor: "Actor") -> dict:
    raise NotImplementedError


def dismiss(session, tenant_id: str, demotion_id: str, note: str, actor: "Actor") -> dict:
    raise NotImplementedError


def notify_owners(session, tenant_id: str, demotion_ids: list[str]) -> int:
    raise NotImplementedError
