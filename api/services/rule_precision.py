"""Rule precision from the decision ledger (docs/phase2/W2-semantic-spec.md section 6.2 and 6.3). Spine stub; lane A
fills the bodies. Migration 211.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from api.services.purge import Actor


REAL = ("accept", "fix_value", "waive")
FALSE_POSITIVE = ("reject",)


def policy(session, tenant_id: str) -> dict:
    raise NotImplementedError


def set_policy(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    raise NotImplementedError


def z_of(confidence: float) -> float:
    raise NotImplementedError


def interval(real: int, n: int, confidence: float) -> tuple[float, float]:
    raise NotImplementedError


def measure(session, tenant_id: str, check_ids: list[str] | None = None) -> int:
    raise NotImplementedError


def evidence(session, tenant_id: str, check_id: str) -> dict | None:
    raise NotImplementedError


def list_rules(session, tenant_id: str, *, state: str | None = None, module: str | None = None,
               limit: int = 50, after: str | None = None) -> dict:
    raise NotImplementedError


def detail(session, tenant_id: str, check_id: str) -> dict | None:
    raise NotImplementedError
