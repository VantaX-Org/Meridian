"""Decision reviews: the one queue for decisions that need a second look (migration 198, docs/phase2 section 7.5).

Spine stub: signatures are the contract, bodies belong to lane B.
"""
from __future__ import annotations

from datetime import datetime


def open_review(session, tenant_id: str, ledger_id: str, kind: str, version_id: str, *, status: str = "open",
                before: dict | None = None, after: dict | None = None, changed_fields: list[str] | None = None,
                timing: str | None = None, match: str | None = None, changed_by: str | None = None,
                changed_tcode: str | None = None, changed_at: datetime | None = None,
                change_number: str | None = None, change_count: int | None = None) -> str | None:
    """The review id, or None when a live review already covers the decision."""
    raise NotImplementedError("decision_reviews.open_review: lane B")


def list_reviews(session, tenant_id: str, *, kind=None, status="open", module=None, assignee=None,
                 limit: int = 50, after: str | None = None) -> dict:
    raise NotImplementedError("decision_reviews.list_reviews: lane B")


def summary(session, tenant_id: str, user_id: str | None) -> dict:
    """Open by kind, mine, oldest."""
    raise NotImplementedError("decision_reviews.summary: lane B")


def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict:
    """action: confirm, revise or dismiss."""
    raise NotImplementedError("decision_reviews.resolve: lane B")
