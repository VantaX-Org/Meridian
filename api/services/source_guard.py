"""Source edit guard: which standing decisions sit on a record changed in SAP since (docs/phase2 section 8).

Spine stub: signatures are the contract, bodies belong to lane C.
"""
from __future__ import annotations


def run(session, tenant_id: str, version_id: str) -> dict:
    raise NotImplementedError("source_guard.run: lane C")


def last_runs(session, tenant_id: str, system_id: str | None, limit: int = 20) -> list[dict]:
    raise NotImplementedError("source_guard.last_runs: lane C")
