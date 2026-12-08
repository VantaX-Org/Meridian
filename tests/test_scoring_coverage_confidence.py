"""Coverage confidence per dimension, the opt-in coverage-weighted score, and lifecycle/freshness sub-scores.

The default score must not move: confidence and sub-scores are reported only. Coverage weighting
changes the score only when the tenant opts in (dqs_weights.coverage_weighted = true).
"""

from __future__ import annotations

import pytest

from api.services.scoring import (
    coverage_confidence, coverage_weights, dimension_confidence, rescore, score_module, scoring_config,
)
from checks.base import CheckResult


def _result(check_id: str, dimension: str, pass_rate: float, field: str = "MARA.MATKL") -> CheckResult:
    total = 100
    affected = int(round(total * (100 - pass_rate) / 100))
    return CheckResult(check_id=check_id, module="material_master", field=field, severity="medium",
                       dimension=dimension, passed=affected == 0, affected_count=affected, total_count=total,
                       pass_rate=pass_rate, message="", details={})


# accuracy backed by one rule on one field (low coverage); validity by 12 rules on 4 fields (full coverage)
FINDINGS = [_result("MM900", "accuracy", 40.0)] + [
    _result(f"MM{n}", "validity", 100.0, field=f"MARA.F{n % 4}") for n in range(12)]


def test_confidence_flags_thin_dimensions() -> None:
    conf = dimension_confidence(FINDINGS)
    assert conf["accuracy"] == {"rules": 1, "fields": 1, "confidence": 0.1, "low": True}
    assert conf["validity"] == {"rules": 12, "fields": 4, "confidence": 1.0, "low": False}
    assert conf["completeness"]["low"] is False and conf["completeness"]["rules"] == 0  # unmeasured: not "low"
    assert coverage_confidence(0) == 0.0 and coverage_confidence(5) == 0.5 and coverage_confidence(50) == 1.0


def test_default_score_ignores_coverage_and_reports_it() -> None:
    res = score_module(FINDINGS, {})
    assert res.coverage_weighted is False
    assert res.dimension_confidence["accuracy"]["low"] is True
    # accuracy 40 and validity 100 at the default 0.25 / 0.10 weights
    assert res.composite_score == pytest.approx((40 * 0.25 + 100 * 0.10) / 0.35, abs=0.01)


def test_opt_in_weights_dimensions_by_coverage() -> None:
    assert scoring_config({})["coverage_weighted"] is False
    assert scoring_config({"coverage_weighted": "yes"})["coverage_weighted"] is False  # only a real true opts in
    res = score_module(FINDINGS, {"coverage_weighted": True})
    assert res.coverage_weighted is True
    assert res.composite_score == pytest.approx((40 * 0.25 * 0.1 + 100 * 0.10) / (0.025 + 0.10), abs=0.01)
    assert coverage_weights({"accuracy": 0.25}, {"accuracy": 1}) == {"accuracy": 0.025}


def test_rescore_honours_the_opt_in() -> None:
    stored = score_module(FINDINGS, {}).model_dump()
    assert rescore(stored, {})["composite_score"] == stored["composite_score"]
    opted = rescore(stored, {"coverage_weighted": True})
    assert opted["coverage_weighted"] is True
    assert opted["composite_score"] == score_module(FINDINGS, {"coverage_weighted": True}).composite_score


def test_lifecycle_and_freshness_are_reported_without_moving_the_score() -> None:
    base = [_result("MM1", "timeliness", 100.0), _result("MM2", "completeness", 100.0)]
    with_subs = base + [_result("MM3", "lifecycle", 60.0), _result("MM4", "freshness", 80.0)]
    res = score_module(with_subs, {})
    assert res.sub_scores == {"freshness": 80.0, "lifecycle": 60.0}
    assert score_module(base, {}).sub_scores == {"freshness": None, "lifecycle": None}
    # the sub-scores sit inside timeliness (aliases, D-08); the six weights are unchanged
    assert set(res.dimension_scores) == {"completeness", "accuracy", "consistency", "timeliness",
                                         "uniqueness", "validity"}
