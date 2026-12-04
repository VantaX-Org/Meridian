"""The DQS formula and the critical caps, pinned at their boundaries (system test plan, data accuracy layer).

DQS = completeness 0.25 + accuracy 0.25 + consistency 0.20 + timeliness 0.10 + uniqueness 0.10 + validity 0.10.
One critical breach over tolerance caps the score at 85, two or more cap it at 70. A cap never raises a score.
"""
import pytest

from api.services.scoring import DEFAULT_WEIGHTS, _cap, _composite, effective_weights, rescore

ALL = {d: True for d in DEFAULT_WEIGHTS}


def test_default_weights_are_the_documented_formula():
    assert DEFAULT_WEIGHTS == {"completeness": 0.25, "accuracy": 0.25, "consistency": 0.20,
                               "timeliness": 0.10, "uniqueness": 0.10, "validity": 0.10}
    assert sum(DEFAULT_WEIGHTS.values()) == pytest.approx(1.0)


def test_weighted_composite_matches_hand_calculation():
    scores = {"completeness": 90, "accuracy": 80, "consistency": 70, "timeliness": 60, "uniqueness": 100, "validity": 50}
    composite, capped, reason, _ = _composite(scores, ALL, [], effective_weights(None))
    assert composite == pytest.approx(90 * .25 + 80 * .25 + 70 * .2 + 60 * .1 + 100 * .1 + 50 * .1)
    assert not capped and reason is None


@pytest.mark.parametrize("score, breaches, expected, capped", [
    (99.0, [], 99.0, False),
    (99.0, ["A"], 85.0, True),
    (85.0, ["A"], 85.0, False),       # at the cap: not lowered, not flagged
    (85.01, ["A"], 85.0, True),
    (60.0, ["A"], 60.0, False),       # a cap never raises a score
    (99.0, ["A", "B"], 70.0, True),
    (70.0, ["A", "B"], 70.0, False),
    (70.01, ["A", "B", "C"], 70.0, True),
    (40.0, ["A", "B"], 40.0, False),
])
def test_cap_boundaries(score, breaches, expected, capped):
    got, was_capped, reason = _cap(score, breaches)
    assert got == expected and was_capped is capped
    assert (reason is not None) is capped


def test_unmeasured_dimensions_are_excluded_and_nothing_measured_is_none():
    scores = {"completeness": 80, "accuracy": 60}
    composite, _, _, w = _composite(scores, {"completeness": True, "accuracy": True}, [], effective_weights(None))
    assert composite == pytest.approx(70.0) and w == {"completeness": 0.5, "accuracy": 0.5}
    assert _composite({}, {}, ["A"], effective_weights(None))[0] is None


def test_rescore_of_legacy_summary_caps_on_critical_count():
    summary = {"dimension_scores": {"completeness": 95}, "dimension_coverage": {"completeness": True}, "critical_count": 2}
    out = rescore(summary, None)
    assert out["composite_score"] == 70.0 and out["raw_score"] == 95.0 and out["capped"]
