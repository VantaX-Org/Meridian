"""Key and number collision forecast before systems, company codes or plants are merged
(docs/phase2/W2-semantic-spec.md section 8.7). Spine stub; lane B fills the bodies. Migration 212.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from api.services.purge import Actor


def create_scenario(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    raise NotImplementedError


def request_run(session, tenant_id: str, scenario_id: str, actor: "Actor") -> dict:
    raise NotImplementedError


def execute(session, tenant_id: str, run_id: str) -> dict:
    raise NotImplementedError


def collisions_page(session, tenant_id: str, run_id: str, object: str, *, cls: str | None, group: str | None,
                    needs_decision: bool | None, limit: int, after: str | None) -> dict:
    raise NotImplementedError


def propose_rules(summary: dict, ranges: dict, key_length: int, headroom: float) -> list[dict]:
    raise NotImplementedError


def set_rule(session, tenant_id: str, scenario_id: str, body: dict, actor: "Actor") -> dict:
    raise NotImplementedError


def decide_rules(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    raise NotImplementedError


def set_override(session, tenant_id: str, scenario_id: str, body: dict, actor: "Actor") -> dict:
    raise NotImplementedError


def decide_overrides(session, tenant_id: str, ids: list[str], decision: str, actor: "Actor") -> dict:
    raise NotImplementedError


def materialise(session, tenant_id: str, scenario_id: str) -> dict:
    raise NotImplementedError


def validate(session, tenant_id: str, scenario_id: str) -> dict:
    raise NotImplementedError


def agree(session, tenant_id: str, scenario_id: str, actor: "Actor") -> dict:
    raise NotImplementedError


def open_mapping(session, tenant_id: str, scenario_id: str, object: str, fmt: str) -> Iterator[bytes]:
    raise NotImplementedError
