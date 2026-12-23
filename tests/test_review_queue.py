"""Review queue sampler: weights, order and spread, with no database (docs/phase2/W2-semantic-spec.md section 7)."""
from __future__ import annotations

import math

from api.services import review_queue as rq

POL = {"floor": 0.8, "min_decisions": 30}


def _e(**kw):
    return {"severity": "high", "n_eff": 40, "wilson_low": 0.9, "wilson_high": 0.99, "open_undecided": 99, **kw}


def test_rule_weight_cases():
    assert rq.rule_weight(_e(), POL, True) == ("recheck", 3.0)
    reason, w = rq.rule_weight(_e(n_eff=15), POL, False)
    assert reason == "unrated" and math.isclose(w, 0.5 * 3.0 * math.log10(100))
    reason, w = rq.rule_weight(_e(wilson_low=0.7, wilson_high=0.85), POL, False)  # contains the floor
    assert reason == "near_floor" and math.isclose(w, 0.15 * 3.0 * math.log10(100))
    assert rq.rule_weight(_e(wilson_low=0.85, wilson_high=0.95), POL, False)[0] == "near_floor"  # contains the target
    assert rq.rule_weight(_e(wilson_low=0.91, wilson_high=0.99), POL, False) is None  # wholly above the target
    assert rq.rule_weight(_e(wilson_low=0.82, wilson_high=0.88), POL, False) is None  # between: nothing to settle
    assert rq.rule_weight(_e(wilson_low=0.3, wilson_high=0.6), POL, False)[0] == "near_floor"  # below, not yet demoted
    assert rq.rule_weight(_e(open_undecided=0), POL, False) is None
    no_floor = {"floor": None, "min_decisions": 30}
    assert rq.rule_weight(_e(wilson_low=0.85, wilson_high=0.95), no_floor, False)[0] == "near_floor"
    assert rq.rule_weight(_e(wilson_low=0.3, wilson_high=0.6), no_floor, False) is None
    assert rq.rule_weight(_e(severity="critical", n_eff=0), POL, False)[1] > rq.rule_weight(_e(n_eff=0), POL, False)[1]


def test_order_key_is_stable_and_salted():
    assert rq.order_key("s", "K1") == rq.order_key("s", "K1")
    assert rq.order_key("s", "K1") != rq.order_key("t", "K1")
    keys = [f"K{i}" for i in range(20)]
    assert sorted(keys, key=lambda k: rq.order_key("s", k)) != sorted(keys, key=lambda k: rq.order_key("t", k))
    assert len(rq.order_key("s", "K1")) == 32


def _cands(spec: dict[str, int]):
    out = []
    for stratum, n in spec.items():
        for i in range(n):
            out.append({"issue_id": f"{stratum}{i}", "order_key": f"{i:03d}{stratum}", "strata": [stratum]})
    return out


def test_pick_spreads_over_strata_then_by_order_key():
    picked = rq.pick_records(_cands({"MTART=A": 5, "MTART=B": 5, "MTART=C": 5}), {}, 6)
    by = {}
    for p in picked:
        by.setdefault(p["stratum"], []).append(p["issue_id"])
    assert {k: len(v) for k, v in by.items()} == {"MTART=A": 2, "MTART=B": 2, "MTART=C": 2}
    assert by["MTART=A"] == ["MTART=A0", "MTART=A1"]  # lowest order_key first
    fewer = rq.pick_records(_cands({"MTART=A": 5, "MTART=B": 5, "MTART=C": 5}), {"MTART=A": 2}, 6)
    assert sum(p["stratum"] == "MTART=A" for p in fewer) == 1  # a value already decided twice gets fewer


def test_pick_handles_no_context_and_small_pools():
    one = {"issue_id": "x", "order_key": "1", "strata": []}
    assert rq.pick_records([one], {}, 5) == [{**one, "stratum": None}]
    assert rq.pick_records([], {}, 3) == []
    both = {"issue_id": "y", "order_key": "2", "strata": ["A=1", "B=2"]}
    assert len(rq.pick_records([both], {}, 5)) == 1  # one record is never picked twice
