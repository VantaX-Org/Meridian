"""Precision gate: no induced rule becomes active without a steward's estimate of its precision
(docs/phase2/W5-scale-aletheia-spec.md section 4). SPINE STUB: signatures only; lane A owns this file and fills it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SOURCES = ("learned", "promotion", "authored", "lifecycle", "pack", "extractor")
PASSING = ("passed", "provisional", "grandfathered")


@dataclass(frozen=True)
class Candidate:
    source: str
    source_ref: str
    module: str
    rule_id: str | None
    body: dict


class GateRequired(Exception):
    """Carries the review dict; routes answer 409 ``{detail: "sample_review_required", review: {...}}``."""

    def __init__(self, review: dict):
        super().__init__("sample_review_required")
        self.review = review


def mode() -> str:
    """off | advise | enforce, from MERIDIAN_RULE_GATE."""
    from api.config import settings

    return settings.rule_gate


def candidate_hash(body: dict) -> str:
    raise NotImplementedError


def wilson_low(correct: int, judged: int) -> float:
    raise NotImplementedError


def decide(correct: int, wrong: int, unsure: int, hits: int, census: bool, th: dict) -> tuple[str, str | None]:
    raise NotImplementedError


def thresholds(session, tenant_id: str) -> dict:
    raise NotImplementedError


def open_review(session, tenant_id: str, cand: Candidate, actor=None, intent_id: str | None = None) -> dict:
    raise NotImplementedError


def fill_sample(session, tenant_id: str, review_id: str, sample: dict, version_id: str) -> None:
    raise NotImplementedError


def answer(session, tenant_id: str, review_id: str, answers: list[dict], actor) -> dict:
    raise NotImplementedError


def top_up(session, tenant_id: str, review_id: str, actor) -> dict:
    raise NotImplementedError


def close(session, tenant_id: str, review_id: str, actor) -> dict:
    raise NotImplementedError


def require(session, tenant_id: str, cand: Candidate) -> dict | None:
    raise NotImplementedError


def bind_rule(session, tenant_id: str, review_id: str, rule_id: str) -> None:
    raise NotImplementedError


def revoke(session, tenant_id: str, rule_id: str, reason: str) -> int:
    raise NotImplementedError


def passing_rules(session) -> dict[str, str]:
    raise NotImplementedError


def grandfather(session, tenant_id: str) -> int:
    raise NotImplementedError


def evidence(session, tenant_id: str, rule_id: str) -> dict | None:
    raise NotImplementedError


def list_reviews(session, tenant_id: str, *, status=None, module=None, source=None, limit=50, after=None) -> dict:
    raise NotImplementedError


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    raise NotImplementedError
