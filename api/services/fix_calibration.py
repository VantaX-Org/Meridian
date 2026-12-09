"""Calibrated fix confidence learned from steward decisions.

A proposal's static label (high, medium, low) is a promise made by whoever wrote the rule. This module checks that
promise against what stewards actually did. For each proposal source it fits an isotonic (monotone) curve from the
raw score to the share of proposals stewards kept, using the pool-adjacent-violators algorithm in plain numpy, and
reports that share with a Wilson interval and the number of decisions behind it. When too few decisions exist the
static label stands and the result says why.

Outcome of one proposal, read from remediation_items:
  * kept      - still carries the source that made it, has a value, and was accepted by a person or its batch
                was approved; an auto-accept alone does not count, since no person looked at it.
  * overridden - a steward replaced the value, so proposal_source no longer equals origin_source.
Anything else is undecided and ignored.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

MIN_N = 30
SCORE = {"high": 0.9, "medium": 0.6, "low": 0.3}

# The decided proposals: FROM and WHERE shared with the fix-quality read (api/routes/fix_quality.py).
DECIDED = """
      FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
     WHERE it.tenant_id = CAST(:t AS uuid)
       AND it.origin_source IN ('rule', 'cleaning', 'simulation')
       AND it.origin_confidence IN ('high', 'medium', 'low')
       AND (it.proposal_source <> it.origin_source
            OR (it.proposed_value IS NOT NULL
                AND (b.status IN ('approved', 'awaiting_load', 'exported')
                     OR EXISTS (SELECT 1 FROM remediation_events e
                                 WHERE e.item_id = it.id AND e.action = 'accepted'))))"""

DECISIONS_SQL = """
    SELECT it.origin_source AS source, it.origin_confidence AS label,
           (it.proposal_source = it.origin_source) AS kept""" + DECIDED


def score_for(label: str, agreement: Optional[float] = None) -> float:
    """The raw score a proposal enters calibration with: the peer agreement share when the proposal carries one
    (impute_peer), else the static score of its label."""
    if agreement is None:
        return SCORE.get(label, SCORE["medium"])
    return min(1.0, max(0.0, float(agreement)))


def label(p: float) -> str:
    """The label a calibrated probability earns, on the same cut points as the static scores."""
    return "high" if p >= 0.9 else "medium" if p >= 0.6 else "low"


def wilson(k: float, n: float, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials; (0, 1) when n is zero."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def fit(scores: list[float], outcomes: list[int]) -> list[dict]:
    """Isotonic fit by pool-adjacent-violators. Returns blocks ordered by score, each with its score range,
    kept count k, decision count n and fitted share p; p never falls as the score rises."""
    if not scores:
        return []
    x = np.asarray(scores, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    xs = np.unique(x)
    idx = np.searchsorted(xs, x)
    k = np.bincount(idx, weights=y, minlength=len(xs))
    n = np.bincount(idx, minlength=len(xs)).astype(float)
    blocks: list[list[float]] = []  # lo, hi, k, n
    for i in range(len(xs)):
        blocks.append([xs[i], xs[i], k[i], n[i]])
        while len(blocks) > 1 and blocks[-2][2] / blocks[-2][3] > blocks[-1][2] / blocks[-1][3]:
            lo, _, k2, n2 = blocks.pop(-2)
            b = blocks[-1]
            b[0], b[2], b[3] = lo, b[2] + k2, b[3] + n2
    return [{"lo": float(lo), "hi": float(hi), "k": int(kk), "n": int(nn), "p": float(kk / nn)}
            for lo, hi, kk, nn in blocks]


def calibrate(curve: Optional[list[dict]], score: float, fallback: str, min_n: int = MIN_N) -> dict:
    """The kept share for one raw score, with its Wilson interval and support. Below min_n decisions in the block
    that covers the score, the static label stands and ``reason`` says so."""
    # The block holding the score, else the nearest one (curves are fitted on a few fixed scores).
    block = min(curve or [], key=lambda b: max(b["lo"] - score, score - b["hi"], 0.0), default=None)
    n = block["n"] if block else 0
    if n < min_n:
        return {"p": None, "low": None, "high": None, "n": n, "label": fallback, "calibrated": False,
                "reason": f"fewer than {min_n} steward decisions ({n}); the rule's own rating of {fallback} stands"}
    assert block is not None
    low, high = wilson(block["k"], n)
    return {"p": block["p"], "low": low, "high": high, "n": n, "label": label(block["p"]), "calibrated": True,
            "reason": f"stewards kept {block['k']:,} of {n:,} proposals scored like this one"}


def load(session: Session, tenant_id: str) -> dict[str, list[dict]]:
    """One fitted curve per proposal source for the tenant, from its steward decisions."""
    by: dict[str, tuple[list[float], list[int]]] = {}
    for src, lab, kept in session.execute(text(DECISIONS_SQL), {"t": str(tenant_id)}):
        xs, ys = by.setdefault(str(src), ([], []))
        xs.append(SCORE[str(lab)])
        ys.append(1 if kept else 0)
    return {src: fit(xs, ys) for src, (xs, ys) in by.items()}
