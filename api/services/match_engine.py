"""Weighted match scoring engine — scores candidate record pairs.

For each candidate pair, applies each active match_rule for the domain:
  - exact: equality check
  - fuzzy: Levenshtein distance normalised by string length
  - phonetic: Soundex/Metaphone comparison
  - numeric_range: within tolerance
  - semantic: delegates to ai_semantic_matcher.py

Sums weighted scores to total_score. Routes (merge_explain.AUTO_MERGE / REVIEW_FLOOR):
  - 95+ → auto-merge
  - below 30 → auto-dismiss
  - 30-95 → route to stewardship_queue as merge_decision items

SAP comparators (name_legal, address_tokens, tax_exact, phone_e164, bank_exact) and
the per-attribute explanation live in api/services/merge_explain.py. A steward
do_not_match / always_match pair overrides the band.
"""

import logging
import uuid
from typing import Optional

import jellyfish
from sqlalchemy import text
from sqlalchemy.orm import Session
from thefuzz import fuzz

from api.services.ai_semantic_matcher import compute_semantic_score

logger = logging.getLogger("meridian.match_engine")


# ── Scorers ──────────────────────────────────────────────────────────────────


def _exact_scorer(a: str, b: str) -> float:
    """Return 1.0 if values are equal (case-insensitive, trimmed), else 0.0."""
    return 1.0 if str(a).strip().lower() == str(b).strip().lower() else 0.0


def _fuzzy_scorer(a: str, b: str) -> float:
    """Return normalised Levenshtein similarity 0.0-1.0."""
    return fuzz.ratio(str(a), str(b)) / 100.0


def _phonetic_scorer(a: str, b: str) -> float:
    """Return phonetic similarity using Soundex and Metaphone.

    1.0 if both Soundex and Metaphone match, 0.5 if one matches, 0.0 if neither.
    """
    str_a, str_b = str(a).strip(), str(b).strip()
    if not str_a or not str_b:
        return 0.0

    try:
        soundex_match = jellyfish.soundex(str_a) == jellyfish.soundex(str_b)
    except Exception:
        soundex_match = False

    try:
        metaphone_match = jellyfish.metaphone(str_a) == jellyfish.metaphone(str_b)
    except Exception:
        metaphone_match = False

    if soundex_match and metaphone_match:
        return 1.0
    if soundex_match or metaphone_match:
        return 0.5
    return 0.0


def _numeric_range_scorer(a: str, b: str) -> float:
    """Return numeric proximity 0.0-1.0. Returns 0.0 on parse failure."""
    try:
        fa, fb = float(a), float(b)
    except (ValueError, TypeError):
        return 0.0

    denominator = max(abs(fa), abs(fb), 1.0)
    score = 1.0 - abs(fa - fb) / denominator
    return max(0.0, min(1.0, score))


# ── Scorer dispatch ──────────────────────────────────────────────────────────

SCORERS = {
    "exact": _exact_scorer,
    "fuzzy": _fuzzy_scorer,
    "phonetic": _phonetic_scorer,
    "numeric_range": _numeric_range_scorer,
}


# ── Main scoring function ────────────────────────────────────────────────────


def score_candidate_pair(
    tenant_id: str,
    domain: str,
    candidate_a: dict,
    candidate_b: dict,
    candidate_a_key: str,
    candidate_b_key: str,
    session: Session,
    dry_run: bool = False,
    sources: Optional[list[dict]] = None,
    calibration: Optional[dict] = None,
) -> dict:
    """Score a candidate pair using all active match rules for the domain.

    Args:
        tenant_id: Tenant UUID string
        domain: SAP domain (e.g. 'business_partner')
        candidate_a: Dict of field → value for first candidate
        candidate_b: Dict of field → value for second candidate
        candidate_a_key: Unique key for candidate A
        candidate_b_key: Unique key for candidate B
        session: Sync SQLAlchemy session (RLS will be set)
        dry_run: If True, compute scores but don't write to DB
        sources: For a pair across systems, ``[{key, system_id, system_name, text}]`` of both
            sides; kept in the explanation

    Returns:
        Dict with total_score, field_scores, auto_action, ai_semantic_score
    """
    # Set RLS context
    session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})

    # Load active match rules for this domain
    rows = session.execute(
        text(
            "SELECT id, field, match_type, weight, threshold "
            "FROM match_rules "
            "WHERE tenant_id = :tid AND domain = :domain AND active = true "
            "ORDER BY weight DESC"
        ),
        {"tid": tenant_id, "domain": domain},
    ).fetchall()

    if not rows:
        return {
            "total_score": 0.0,
            "field_scores": {},
            "auto_action": "dismissed",
            "ai_semantic_score": None,
        }

    from api.services.merge_explain import AUTO_MERGE, REVIEW_FLOOR, explain_pair, pair_key

    lo, hi = pair_key(candidate_a_key, candidate_b_key)
    constraint = session.execute(
        text("SELECT kind FROM mdm_pair_constraints WHERE tenant_id = :tid AND domain = :d "
             "AND key_lo = :lo AND key_hi = :hi"),
        {"tid": tenant_id, "d": domain, "lo": lo, "hi": hi},
    ).scalar()

    semantic_scores: list[float] = []

    def _semantic(field: str, va: str, vb: str) -> Optional[float]:
        r = compute_semantic_score(tenant_id, domain, field, va, vb)
        if r is not None:
            semantic_scores.append(r)
        return r

    explanation = explain_pair(
        [{"id": str(r[0]), "field": r[1], "match_type": r[2], "weight": r[3], "threshold": r[4]} for r in rows],
        candidate_a, candidate_b, auto_merge=AUTO_MERGE, review_floor=REVIEW_FLOOR,
        constraint=constraint, semantic=_semantic, calibration=calibration,
    )
    if sources:
        explanation["sources"] = sources
    field_scores: dict = {}
    for x in explanation["attributes"]:
        fs = {"match_type": x["comparator"], "score": x["similarity"] or 0.0, "weight": x["weight"]}
        if x["skipped"]:
            fs.update(skipped=True, reason=x["reason"])
        field_scores[x["field"]] = fs
    total_score = explanation["total"]
    auto_action = explanation["auto_action"]
    ai_semantic_score: Optional[float] = semantic_scores[-1] if semantic_scores else None

    result = {
        "total_score": round(total_score, 4),
        "field_scores": field_scores,
        "auto_action": auto_action,
        "ai_semantic_score": round(ai_semantic_score, 4) if ai_semantic_score is not None else None,
        "explanation": explanation,
    }

    if not dry_run:
        _persist_score(
            session, tenant_id, domain,
            candidate_a_key, candidate_b_key,
            total_score, field_scores, ai_semantic_score, auto_action, explanation,
        )

    return result


def _persist_score(
    session: Session,
    tenant_id: str,
    domain: str,
    candidate_a_key: str,
    candidate_b_key: str,
    total_score: float,
    field_scores: dict,
    ai_semantic_score: Optional[float],
    auto_action: str,
    explanation: Optional[dict] = None,
) -> None:
    """Upsert the pair's match_scores row; queue a new review-band pair in cleaning_queue."""
    import json

    score_id = str(uuid.uuid4())

    # One row per pair (migration 073). A rescore updates an open pair in place, so its
    # stewardship item stays linked; a reviewed pair is final and the WHERE leaves it alone.
    row = session.execute(
        text(
            "INSERT INTO match_scores "
            "(id, tenant_id, candidate_a_key, candidate_b_key, domain, "
            " total_score, field_scores, ai_semantic_score, auto_action, explanation) "
            "VALUES (:id, :tid, :a_key, :b_key, :domain, "
            " :total, CAST(:fs AS jsonb), :ai_score, :action, CAST(:ex AS jsonb)) "
            "ON CONFLICT (tenant_id, domain, (LEAST(candidate_a_key, candidate_b_key)), "
            " (GREATEST(candidate_a_key, candidate_b_key))) DO UPDATE SET "
            " total_score = EXCLUDED.total_score, field_scores = EXCLUDED.field_scores, "
            " ai_semantic_score = EXCLUDED.ai_semantic_score, auto_action = EXCLUDED.auto_action, "
            " explanation = EXCLUDED.explanation "
            "WHERE match_scores.reviewed_at IS NULL AND match_scores.steward_decision IS NULL "
            "RETURNING (xmax = 0) AS inserted"
        ),
        {
            "id": score_id,
            "tid": tenant_id,
            "a_key": candidate_a_key,
            "b_key": candidate_b_key,
            "domain": domain,
            "total": total_score,
            "fs": json.dumps(field_scores),
            "ai_score": ai_semantic_score,
            "action": auto_action,
            "ex": json.dumps(explanation) if explanation is not None else None,
        },
    ).first()
    inserted = bool(row and row.inserted)

    # Route new queued pairs to stewardship via cleaning_queue.
    # ponytail: a rescore that drops out of the review band leaves its open queue item;
    # resolve stale items in populate_queue if stewards start seeing them.
    if inserted and auto_action == "queued":
        queue_id = str(uuid.uuid4())
        session.execute(
            text(
                "INSERT INTO cleaning_queue "
                "(id, tenant_id, object_type, record_key, status, confidence, priority) "
                "VALUES (:id, :tid, :obj_type, :record_key, 'detected', :conf, 2)"
            ),
            {
                "id": queue_id,
                "tid": tenant_id,
                "obj_type": domain,
                "record_key": f"{candidate_a_key}|{candidate_b_key}",
                "conf": total_score,
            },
        )

    session.commit()
