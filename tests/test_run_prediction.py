"""The run prediction maths (api/services/run_prediction.py): median records, median seconds per record, the band from
the spread of the tenant's own runs, the confidence, the cost and the queue positions."""
from __future__ import annotations

import pytest

from api.services import run_prediction as rp


def test_percentile_interpolates():
    assert rp.percentile([4, 1, 3, 2], 0.25) == pytest.approx(1.75)
    assert rp.percentile([4, 1, 3, 2], 0.75) == pytest.approx(3.25)
    assert rp.percentile([5], 0.5) == 5


def test_eight_runs_median_and_interquartile_band():
    secs = [100, 110, 90, 120, 100, 95, 105, 130]
    hist = [{"records": 1000, "run_records": 1000, "seconds": s} for s in secs]
    hist += [{"records": 1, "run_records": 1, "seconds": 9999}]  # a ninth, older run is not read
    p = rp.predict_object(hist)
    assert p["runs"] == 8 and p["records"] == 1000 and p["confidence"] == "high"
    assert p["seconds"] == pytest.approx(102.5)
    assert p["seconds_low"] == pytest.approx(98.8, abs=0.06) and p["seconds_high"] == pytest.approx(112.5)


def test_linear_in_records_shared_by_the_run():
    # a run of 2000 records over two objects took 400 s: 0.2 s per record; this object checks 500 of them
    p = rp.predict_object([{"records": 500, "run_records": 2000, "seconds": 400}])
    assert p == {"runs": 1, "records": 500, "seconds": 100.0, "seconds_low": 100.0, "seconds_high": 100.0,
                 "seconds_per_record": 0.2, "confidence": "low"}


def test_few_runs_band_is_min_and_max():
    p = rp.predict_object([{"records": 200, "run_records": 200, "seconds": s} for s in (100, 120, 80)])
    assert (p["seconds"], p["seconds_low"], p["seconds_high"], p["confidence"]) == (100.0, 80.0, 120.0, "medium")


def test_no_history_predicts_nothing():
    assert rp.predict_object([])["confidence"] == "none"
    assert rp.predict_object([{"records": None, "run_records": 10, "seconds": 5}])["seconds"] is None


def test_cost_in_the_tenant_model():
    assert rp.cost_of({"per_hour": 36}, 3600, 10) == 36.0
    assert rp.cost_of({"per_hour": 36, "per_million_records": 10}, 1800, 2_000_000) == 38.0
    assert rp.cost_of(None, 100, 10) is None and rp.cost_of({}, 100, 10) is None


def test_queue_positions_in_registration_order():
    jobs = [{"id": "b", "status": "queued", "started_at": 2}, {"id": "r", "status": "running", "started_at": 0},
            {"id": "a", "status": "queued", "started_at": 1}]
    out = {j["id"]: j.get("queue_position") for j in rp.with_queue_positions(jobs)}
    assert out == {"a": 1, "b": 2, "r": None}


# ── Wave 4: predict_throughput (docs/phase2/W4-programme-spec.md section 6.4) ─────────────────────────────────
from datetime import date, timedelta  # noqa: E402

TODAY = date(2027, 3, 1)


def test_throughput_steady_net_gives_the_exit_date():
    # 400 remaining at a net of 100 a week: four weeks out
    p = rp.predict_throughput([120, 130, 110, 140], [20, 30, 10, 40], 400, TODAY)
    assert p["net_median"] == 100 and p["exit_p50"] == TODAY + timedelta(weeks=4)
    assert p["exit_early"] == p["exit_late"] == p["exit_p50"]
    assert p["weeks"] == 4 and p["confidence"] == "medium"


def test_throughput_four_weeks_use_the_quartiles():
    p = rp.predict_throughput([60, 80, 100, 120], [0, 0, 0, 0], 400, TODAY)
    assert p["net_low"] == pytest.approx(75) and p["net_high"] == pytest.approx(105)
    assert p["exit_early"] < p["exit_p50"] < p["exit_late"]


def test_throughput_one_week_band_is_that_week():
    p = rp.predict_throughput([50], [10], 80, TODAY)
    assert p["net_low"] == p["net_high"] == p["net_median"] == 40
    assert p["exit_p50"] == TODAY + timedelta(weeks=2) and p["confidence"] == "low"


def test_throughput_two_weeks_band_from_min_and_max():
    p = rp.predict_throughput([100, 50], [0, 0], 100, TODAY)
    assert (p["net_low"], p["net_high"]) == (50, 100)
    assert p["exit_early"] == TODAY + timedelta(weeks=1) and p["exit_late"] == TODAY + timedelta(weeks=2)


def test_throughput_arrivals_above_closures_gives_no_date():
    p = rp.predict_throughput([30, 40, 30, 20], [50, 60, 40, 50], 200, TODAY)
    assert p["net_median"] < 0 and p["exit_p50"] is None and p["exit_early"] is None and p["exit_late"] is None


def test_throughput_with_no_closure_has_no_weeks_and_no_date():
    p = rp.predict_throughput([0, 0, 0], [0, 5, 0], 100, TODAY)
    assert p["weeks"] == 0 and p["exit_p50"] is None and p["confidence"] == "none"


def test_throughput_nothing_remaining_is_today_and_no_data_is_empty():
    assert rp.predict_throughput([10], [0], 0, TODAY)["exit_p50"] == TODAY
    assert rp.predict_throughput([], [], 5, TODAY)["exit_p50"] is None
