"""Carry-forward: a standing decision stays while the values it judged are unchanged (docs/phase2 section 7.3).

Spine stub: signatures are the contract, bodies belong to lane B.
"""
from __future__ import annotations


def carry_forward(session, tenant_id: str, version_id: str, scope: str, mode: str) -> dict:
    raise NotImplementedError("ledger_carry.carry_forward: lane B")


def summary(session, tenant_id: str, version_id: str) -> dict | None:
    raise NotImplementedError("ledger_carry.summary: lane B")
