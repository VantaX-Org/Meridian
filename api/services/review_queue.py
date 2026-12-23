"""The review queue: a sampler that picks the records whose verdict settles a rule's precision best
(docs/phase2/W2-semantic-spec.md section 7). Spine stub; lane A fills the bodies. Migration 211.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from api.services.purge import Actor


def rule_weight(e: dict, policy: dict, demoted: bool) -> tuple[str, float] | None:
    raise NotImplementedError


def order_key(salt: str, record_key: str) -> str:
    raise NotImplementedError


def pick_records(candidates: list[dict], decided_by_stratum: dict[str, int], quota: int) -> list[dict]:
    raise NotImplementedError


def plan(session, tenant_id: str) -> dict:
    raise NotImplementedError


def close(session, tenant_id: str) -> dict:
    raise NotImplementedError


def list_items(session, tenant_id: str, *, assignee: str | None, check_id: str | None, status: str = "pending",
               limit: int = 50, after: str | None = None) -> dict:
    raise NotImplementedError


def summary(session, tenant_id: str, user_id: str | None) -> dict:
    raise NotImplementedError


def verdict(session, tenant_id: str, ids: list[str], verdict: str, note: str | None, actor: "Actor") -> dict:
    raise NotImplementedError
