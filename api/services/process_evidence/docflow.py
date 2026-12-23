"""Document flow edges derived from predecessor fields (docs/phase2/W3-process-spec.md section 5.4).

Spine stub: signatures are the contract, bodies belong to lane A.
"""
from __future__ import annotations


def edges_sql(views: dict[str, str]) -> str | None:
    """UNION ALL of the edges whose tables were read; None when no edge can be built."""
    raise NotImplementedError("docflow.edges_sql: lane A")


def chain(con, views: dict[str, str], doc_type: str, doc_key: str, limit: int = 50) -> list[dict]:
    raise NotImplementedError("docflow.chain: lane A")
