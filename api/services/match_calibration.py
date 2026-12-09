"""Fellegi-Sunter weight calibration from steward decisions, or from the unlabelled pairs when there are too few.

Accepted pairs are true matches, rejected pairs true non-matches. For each match rule a
field "agrees" on a pair when its stored similarity reaches the rule threshold. Then

    m = P(agree | match)      = (agree_accepted + 1) / (accepted_with_value + 2)
    u = P(agree | non-match)  = (agree_rejected + 1) / (rejected_with_value + 2)

(Laplace smoothing keeps both off 0 and 1), the agreement weight is log2(m/u) and the
disagreement weight log2((1-m)/(1-u)). The recommended rule weight is the field's
agreement weight as a share of all positive agreement weights, in whole percent, at least 1:
a field that agrees as often on non-matches as on matches earns the floor.

A new tenant has no decisions, so below MIN_DECISIONS per side m, u and the match prevalence
are estimated by expectation maximisation over the agreement patterns of every stored candidate
pair (Winkler 1988; the pairs are already blocked by the match passes). Fields are assumed
conditionally independent given match status and a missing value drops out of the likelihood.
The few decisions that do exist are not thrown away: the start point is their smoothed m and u,
and each decided pair keeps its label through the iterations (it is never re-guessed). The
result says where its weights came from. Pure function, no I/O: the route reads match_scores
and match_rules under RLS and passes them in.
"""

from math import log2
from typing import Optional

import numpy as np

from api.services.merge_explain import similarities

MIN_DECISIONS = 10  # per side; fewer and the m/u estimates are noise
MIN_EM_PAIRS = 100  # fewer candidate pairs and the mixture is not identifiable in practice
_EPS = 1e-4


def em_estimate(agree: np.ndarray, present: np.ndarray, labels: Optional[np.ndarray] = None,
                m0: Optional[np.ndarray] = None, u0: Optional[np.ndarray] = None, p0: float = 0.1,
                iters: int = 500, tol: float = 1e-7) -> tuple[np.ndarray, np.ndarray, float, int]:
    """EM for the two-class Fellegi-Sunter mixture. ``agree`` and ``present`` are (pairs, fields) 0/1 arrays;
    ``labels`` is 1 (match), 0 (non-match) or nan (unlabelled) per pair. Returns m, u, prevalence and the
    iterations run. Deterministic: fixed start, no sampling."""
    a = agree.astype(float) * present
    k = a.shape[1]
    m = np.full(k, 0.9) if m0 is None else np.asarray(m0, float).copy()
    u = np.full(k, 0.1) if u0 is None else np.asarray(u0, float).copy()
    p = p0
    fixed = None if labels is None else ~np.isnan(labels)
    it = 0
    for it in range(1, iters + 1):
        m, u = np.clip(m, _EPS, 1 - _EPS), np.clip(u, _EPS, 1 - _EPS)
        lm = np.log(p) + (a * np.log(m) + (present - a) * np.log1p(-m)).sum(1)
        lu = np.log1p(-p) + (a * np.log(u) + (present - a) * np.log1p(-u)).sum(1)
        g = 1.0 / (1.0 + np.exp(np.clip(lu - lm, -700, 700)))
        if fixed is not None and labels is not None:
            g[fixed] = labels[fixed]
        m_new = (g[:, None] * a).sum(0) / np.maximum((g[:, None] * present).sum(0), _EPS)
        u_new = ((1 - g)[:, None] * a).sum(0) / np.maximum(((1 - g)[:, None] * present).sum(0), _EPS)
        p_new = float(np.clip(g.mean(), _EPS, 1 - _EPS))
        step = max(np.abs(m_new - m).max(initial=0), np.abs(u_new - u).max(initial=0), abs(p_new - p))
        m, u, p = m_new, u_new, p_new
        if step < tol:
            break
    m, u = np.clip(m, _EPS, 1 - _EPS), np.clip(u, _EPS, 1 - _EPS)
    if (m - u).sum() < 0:  # the classes came out swapped: the match class is the one that agrees more
        m, u, p = u, m, 1 - p
    return m, u, p, it


def calibrate(rules: list[dict], pairs: list[dict], min_decisions: int = MIN_DECISIONS) -> dict:
    """``rules``: ``[{field, match_type, weight, threshold}]``.
    ``pairs``: match_scores rows with steward_decision and explanation (or field_scores)."""
    decided = [p for p in pairs if p.get("steward_decision") in ("accept", "reject")]
    acc = [similarities(p) for p in decided if p["steward_decision"] == "accept"]
    rej = [similarities(p) for p in decided if p["steward_decision"] == "reject"]

    fields = []
    for r in rules:
        f, thr = r["field"], float(r.get("threshold") if r.get("threshold") is not None else 1.0)

        def counts(rows: list[dict]) -> tuple[int, int]:
            vals = [s[f] for s in rows if s.get(f) is not None]
            return sum(v >= thr for v in vals), len(vals)

        ag_a, n_a = counts(acc)
        ag_r, n_r = counts(rej)
        fields.append({"field": f, "match_type": r["match_type"], "threshold": thr,
                       "current_weight": float(r.get("weight") or 0),
                       "accepted_with_value": n_a, "accepted_agree": ag_a,
                       "rejected_with_value": n_r, "rejected_agree": ag_r,
                       "m": (ag_a + 1) / (n_a + 2), "u": (ag_r + 1) / (n_r + 2)})

    ready = len(acc) >= min_decisions and len(rej) >= min_decisions
    unlabelled = len(pairs) - len(decided)
    source = {"kind": "decisions", "pairs": 0, "decisions": len(decided), "prevalence": None,
              "text": f"learned from {len(decided)} decisions"}
    if not ready and fields and len(pairs) >= MIN_EM_PAIRS:
        sims = [similarities(p) for p in pairs]
        thrs = [x["threshold"] for x in fields]
        present = np.array([[s.get(x["field"]) is not None for x in fields] for s in sims], float)
        agree = np.array([[(s.get(x["field"]) or 0) >= t for x, t in zip(fields, thrs)] for s in sims], float)
        lab = np.array([{"accept": 1.0, "reject": 0.0}.get(str(p.get("steward_decision")), np.nan) for p in pairs])
        seeded = len(decided) > 0
        m, u, prev, _ = em_estimate(agree, present, lab if seeded else None,
                                    np.array([x["m"] for x in fields]) if seeded else None,
                                    np.array([x["u"] for x in fields]) if seeded else None)
        for x, mi, ui in zip(fields, m, u):
            x["m"], x["u"] = float(mi), float(ui)
        text = f"estimated from {unlabelled} unlabelled pairs"
        if seeded:
            text += f", seeded with {len(decided)} decisions"
        source = {"kind": "estimated", "pairs": unlabelled, "decisions": len(decided),
                  "prevalence": round(prev, 4), "text": text}
    elif not ready:
        source = {"kind": "none", "pairs": unlabelled, "decisions": len(decided), "prevalence": None,
                  "text": f"no weights: {len(decided)} decisions and {len(pairs)} pairs, need {min_decisions} "
                          f"decisions per side or {MIN_EM_PAIRS} pairs"}

    for x in fields:
        m, u = x["m"], x["u"]
        x.update(m=round(m, 4), u=round(u, 4), agreement_weight=round(log2(m / u), 4),
                 disagreement_weight=round(log2((1 - m) / (1 - u)), 4))
    positive = sum(max(x["agreement_weight"], 0.0) for x in fields)
    for x in fields:
        x["recommended_weight"] = max(1, round(100 * max(x["agreement_weight"], 0.0) / positive)) if positive else (
            int(x["current_weight"]))
    return {"status": "ready" if ready else "insufficient", "accepted": len(acc), "rejected": len(rej),
            "min_decisions": min_decisions, "weights_source": source, "fields": fields}


def recommended_weights(result: dict) -> Optional[dict[str, float]]:
    """Field to recommended weight: from decisions once there are enough, else from the unlabelled-pair
    estimate when one ran. None when neither is available."""
    if result["status"] != "ready" and (result.get("weights_source") or {}).get("kind") != "estimated":
        return None
    return {x["field"]: float(x["recommended_weight"]) for x in result["fields"]}


# ── Calibrated probability gate ─────────────────────────────────────────────

def gate(result: dict, settings: Optional[dict]) -> Optional[dict]:
    """The calibration to band pairs on, or None. Off unless ``use_calibrated_probability`` is set, and then
    only when the m/u came from steward decisions (never from the unlabelled EM estimate) with at least
    ``min_decisions`` accepted and rejected each, so a thin or guessed calibration can never auto-merge."""
    s = settings or {}
    if not s.get("use_calibrated_probability"):
        return None
    need = max(int(s.get("min_decisions", 50)), MIN_DECISIONS)
    if (result.get("weights_source") or {}).get("kind") != "decisions" or result.get("status") != "ready":
        return None
    if result["accepted"] < need or result["rejected"] < need:
        return None
    return {"fields": {x["field"]: (x["m"], x["u"]) for x in result["fields"]},
            "prior": min(max(float(s.get("prior_match", 0.1)), _EPS), 1 - _EPS),
            "accept": float(s.get("auto_accept_probability", 0.99)),
            "reject": float(s.get("auto_reject_probability", 0.01))}


def match_probability(sims: dict, calibration: dict) -> float:
    """Posterior P(match | agreements) under the Fellegi-Sunter model: prior odds times the product of each
    present field's likelihood ratio. A field agrees when its similarity reaches the stored threshold, which the
    caller passes in ``sims`` as ``{field: (similarity, threshold)}``; fields without m/u or a value drop out."""
    llr = log2(calibration["prior"] / (1 - calibration["prior"]))
    for f, (m, u) in calibration["fields"].items():
        got = sims.get(f)
        if got is None or got[0] is None:
            continue
        sim, thr = got
        agree = sim >= (1.0 if thr is None else float(thr))
        llr += log2(m / u) if agree else log2((1 - m) / (1 - u))
    return 1.0 / (1.0 + 2.0 ** -max(min(llr, 1000.0), -1000.0))


def band_for_probability(p: float, calibration: dict) -> str:
    if p >= calibration["accept"]:
        return "auto_merge"
    return "auto_dismiss" if p < calibration["reject"] else "steward_review"
