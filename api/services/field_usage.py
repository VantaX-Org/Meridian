"""Field usage map and exclusion proposals (docs/phase2/W3-process-spec.md section 9).

Spine stub: signatures are the contract, bodies belong to lane B.
"""
from __future__ import annotations


def build(con, session, run: dict) -> dict:
    """Stage "field_usage"."""
    raise NotImplementedError("field_usage.build: lane B")


def usage(session, tenant_id: str, system_id: str, module: str, *, state: str | None = None,
          limit: int = 200, after: str | None = None) -> dict:
    raise NotImplementedError("field_usage.usage: lane B")


def field(session, tenant_id: str, system_id: str, table: str, name: str) -> dict | None:
    raise NotImplementedError("field_usage.field: lane B")


def propose_exclusions(session, tenant_id: str, system_id: str) -> dict:
    raise NotImplementedError("field_usage.propose_exclusions: lane B")


def decide_exclusion(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict:
    raise NotImplementedError("field_usage.decide_exclusion: lane B")


def excluded(session, tenant_id: str, system_id: str) -> set[str]:
    """Approved TABLE.FIELD."""
    raise NotImplementedError("field_usage.excluded: lane B")
