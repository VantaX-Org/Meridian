"""Dormant records and variant pruning (docs/phase2/W3-process-spec.md section 10).

Spine stub: signatures are the contract, bodies belong to lane D.
"""
from __future__ import annotations


def build(con, session, run: dict) -> dict:
    """Stage "dormant"."""
    raise NotImplementedError("pruning.build: lane D")


def candidates(session, tenant_id: str, system_id: str, *, object: str | None, level: str | None,
               eligible: bool | None, status: str | None, limit: int, after: str | None) -> dict:
    raise NotImplementedError("pruning.candidates: lane D")


def propose(session, tenant_id: str, ids: list[str], actor) -> dict:
    raise NotImplementedError("pruning.propose: lane D")


def decide(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict:
    raise NotImplementedError("pruning.decide: lane D")


def draft_batch(session, tenant_id: str, ids: list[str], actor) -> dict:
    """A draft fix batch that sets the deletion flag (spec section 10.3)."""
    raise NotImplementedError("pruning.draft_batch: lane D")


def scoped_out(session, tenant_id: str, system_id: str, object: str) -> set[tuple[str, str]]:
    """Approved (object_id, org_key)."""
    raise NotImplementedError("pruning.scoped_out: lane D")
