"""L6 field actions: which transaction wrote which table field (docs/phase2/W3-process-spec.md section 6).

Spine stub: signatures are the contract, bodies belong to lane B.
"""
from __future__ import annotations


def build(con, session, run: dict) -> dict:
    """Stage "field_actions". Returns counts."""
    raise NotImplementedError("field_actions.build: lane B")


def resolve_l5(doc: "ProcessModelDocument", tcode: str, table: str) -> tuple[str | None, str | None]:  # noqa: F821
    """(l5_id, l4_id) by transaction code and table (spec section 6.3)."""
    raise NotImplementedError("field_actions.resolve_l5: lane B")


def for_l5(session, tenant_id: str, system_id: str, l5_id: str, limit: int = 200) -> list[dict]:
    raise NotImplementedError("field_actions.for_l5: lane B")


def for_field(session, tenant_id: str, system_id: str, table: str, field: str) -> list[dict]:
    raise NotImplementedError("field_actions.for_field: lane B")


def outside_model(session, tenant_id: str, system_id: str, limit: int, after: str | None) -> dict:
    """Rows with no L5: {items, next}."""
    raise NotImplementedError("field_actions.outside_model: lane B")
