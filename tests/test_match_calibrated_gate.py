"""Calibrated-probability banding: off by default, gated on steward decisions, and moves the auto-merge
and auto-dismiss bands only when explicitly enabled."""
from api.services import automation_settings
from api.services.match_calibration import band_for_probability, calibrate, gate, match_probability
from api.services.merge_explain import explain_pair

RULES = [{"field": "NAME", "match_type": "exact", "weight": 60, "threshold": 1.0},
         {"field": "CITY", "match_type": "exact", "weight": 40, "threshold": 1.0}]
ON = {"use_calibrated_probability": True, "min_decisions": 50, "prior_match": 0.1,
      "auto_accept_probability": 0.99, "auto_reject_probability": 0.01}


def _pair(decision, name, city):
    return {"steward_decision": decision, "field_scores": {
        "NAME": {"score": name, "weight": 60}, "CITY": {"score": city, "weight": 40}}}


def _decided(n_each=60):
    # matches: name always agrees, city mostly; non-matches: name rarely agrees, city often does
    pairs = [_pair("accept", 1.0, 1.0 if i % 10 else 0.0) for i in range(n_each)]
    pairs += [_pair("reject", 1.0 if i % 10 == 0 else 0.0, 1.0 if i % 2 else 0.0) for i in range(n_each)]
    return pairs


def test_setting_defaults_off_and_conservative() -> None:
    d = automation_settings.merged(None)["match_calibration"]
    assert d["use_calibrated_probability"] is False
    assert d["auto_accept_probability"] >= 0.99 and d["min_decisions"] >= 50


def test_gate_is_none_when_off_thin_or_estimated() -> None:
    full = calibrate(RULES, _decided(60))
    assert gate(full, {**ON, "use_calibrated_probability": False}) is None
    assert gate(full, ON) is not None
    assert gate(calibrate(RULES, _decided(20)), ON) is None            # under min_decisions
    unlabelled = [_pair(None, 1.0, 1.0)] * 150 + [_pair(None, 0.0, 0.0)] * 150
    est = calibrate(RULES, unlabelled)
    assert est["weights_source"]["kind"] == "estimated" and gate(est, ON) is None
    assert gate(full, {**ON, "min_decisions": 100}) is None             # setting raises the bar


def test_probability_rises_with_agreement_and_bands_follow_thresholds() -> None:
    cal = gate(calibrate(RULES, _decided(60)), ON)
    both = match_probability({"NAME": (1.0, 1.0), "CITY": (1.0, 1.0)}, cal)
    name_only = match_probability({"NAME": (1.0, 1.0), "CITY": (0.0, 1.0)}, cal)
    none = match_probability({"NAME": (0.0, 1.0), "CITY": (0.0, 1.0)}, cal)
    assert none < name_only < both
    assert match_probability({"NAME": (None, 1.0)}, cal) == match_probability({}, cal)  # missing drops out
    assert band_for_probability(0.995, cal) == "auto_merge"
    assert band_for_probability(0.5, cal) == "steward_review"
    assert band_for_probability(0.001, cal) == "auto_dismiss"


def test_explain_pair_unchanged_without_calibration_and_banded_with_it() -> None:
    a, b = {"NAME": "ACME", "CITY": "Cape Town"}, {"NAME": "ACME", "CITY": "Cape Town"}
    plain = explain_pair(RULES, a, b)
    assert plain["band"] == "auto_merge" and plain["match_probability"] is None
    cal = gate(calibrate(RULES, _decided(60)), ON)
    strict = {**cal, "accept": 0.999999}
    ex = explain_pair(RULES, a, b, calibration=strict)
    assert ex["band"] == "steward_review" and "calibrated probability" in ex["fired"]
    assert ex["match_probability"] is not None
    c = {"NAME": "Zzz", "CITY": "Elsewhere"}
    assert explain_pair(RULES, a, c, calibration={**cal, "reject": 0.9})["band"] == "auto_dismiss"
    # a steward constraint still beats the calibrated band
    assert explain_pair(RULES, a, b, calibration=strict, constraint="always_match")["band"] == "auto_merge"
