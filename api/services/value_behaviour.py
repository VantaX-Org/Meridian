"""Value mapping by behaviour (docs/phase2/W3-process-spec.md section 11).

Spine stub: signatures are the contract, bodies belong to lane D.
"""
from __future__ import annotations

FIELDS: tuple[dict, ...] = ()  # lane D: the ten profiled fields of spec section 11.2, validated against the dictionary


def build(con, session, run: dict) -> dict:
    """Stage "value_behaviour"."""
    raise NotImplementedError("value_behaviour.build: lane D")


def configured_similarity(a: dict, b: dict, skip: set[str]) -> tuple[float, int]:
    """(score, attributes compared)."""
    raise NotImplementedError("value_behaviour.configured_similarity: lane D")


def observed_similarity(a: dict, b: dict) -> tuple[float, list[dict]]:
    """(score, per-feature detail)."""
    raise NotImplementedError("value_behaviour.observed_similarity: lane D")


def compare(session, tenant_id: str, source_id: str, field: str | None = None) -> dict:
    raise NotImplementedError("value_behaviour.compare: lane D")


def propose(session, tenant_id: str, source_id: str, min_score: float = 0.85) -> dict:
    raise NotImplementedError("value_behaviour.propose: lane D")
