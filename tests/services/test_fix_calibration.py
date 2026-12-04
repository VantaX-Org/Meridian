"""Calibrated fix confidence: the isotonic fit recovers known acceptance rates, falls back below the minimum
number of decisions, and the static label path in Aletheia cleaning is unchanged without a curve."""
import numpy as np

from api.services import aletheia_cleaning as ac
from api.services import fix_calibration as fc


def _log(rates: dict[float, float], n: int, seed: int = 7) -> tuple[list[float], list[int]]:
    rng = np.random.default_rng(seed)
    xs, ys = [], []
    for score, rate in rates.items():
        xs += [score] * n
        ys += list((rng.random(n) < rate).astype(int))
    return xs, ys


def test_fit_recovers_true_rates_at_fixed_scores():
    rates = {0.3: 0.35, 0.6: 0.7, 0.9: 0.92}
    curve = fc.fit(*_log(rates, 2000))
    for score, rate in rates.items():
        c = fc.calibrate(curve, score, "medium")
        assert c["calibrated"] and abs(c["p"] - rate) <= 0.05
        assert c["low"] <= c["p"] <= c["high"] and c["n"] >= 2000
    assert fc.calibrate(curve, 0.9, "low")["label"] == "high"
    assert fc.calibrate(curve, 0.3, "high")["label"] == "low"


def test_fit_recovers_continuous_curve_and_is_monotone():
    rng = np.random.default_rng(3)
    x = rng.random(20000)
    y = (rng.random(20000) < x).astype(int)
    curve = fc.fit(list(x), list(y))
    ps = [b["p"] for b in curve]
    assert ps == sorted(ps)
    for s in (0.2, 0.5, 0.8):
        assert abs(fc.calibrate(curve, s, "medium")["p"] - s) <= 0.05


def test_pav_pools_violators():
    curve = fc.fit([1, 2, 3], [1, 0, 1])
    assert [b["p"] for b in curve] == [0.5, 1.0] and curve[0]["n"] == 2


def test_fallback_below_min_n():
    curve = fc.fit(*_log({0.9: 0.5}, 10))
    c = fc.calibrate(curve, 0.9, "high", min_n=30)
    assert not c["calibrated"] and c["label"] == "high" and c["p"] is None and c["n"] == 10
    assert "fewer than 30" in c["reason"]
    assert not fc.calibrate(None, 0.9, "medium")["calibrated"]


def test_wilson_bounds():
    low, high = fc.wilson(92, 100)
    assert 0.84 < low < 0.92 < high < 0.97
    assert fc.wilson(0, 0) == (0.0, 1.0)


def test_suggest_uses_curve_only_when_supported():
    rule = {"auto_fix": {"steps": [{"op": "uppercase"}], "confidence": "high"}}
    f = {"affected_count": 40}
    base = ac.suggest("R1", rule, f, [], None)
    assert base["confidence"] == 90 and not base["calibration"]["calibrated"]
    curve = fc.fit(*_log({0.9: 0.75}, 500))
    cal = ac.suggest("R1", rule, f, [], None, curve)
    assert abs(cal["confidence"] - 75) <= 5 and cal["calibration"]["label"] == "medium"
