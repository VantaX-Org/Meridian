from api.services.insights_readiness import (
    ReadinessCell,
    blocking_gaps,
    build_wave_cells,
    cell_verdict,
    wave_verdict,
)


def test_engine_verdicts_map_to_grid_verdicts():
    assert cell_verdict("no-go", 50.0, 90.0, 95, None) == "no_go"
    assert cell_verdict("conditional", 96.0, 90.0, 95, None) == "at_risk"
    assert cell_verdict("go", 100.0, 90.0, 95, None) == "go"
    assert cell_verdict(None, None, None, 95, None) == "no_go"


def test_go_drops_to_at_risk_below_a_threshold():
    assert cell_verdict("go", 94.9, None, 95, None) == "at_risk"
    assert cell_verdict("go", 100.0, 60.0, 95, 70) == "at_risk"
    assert cell_verdict("go", 100.0, 70.0, 95, 70) == "go"
    assert cell_verdict("go", 100.0, None, 95, 70) == "go"


def test_blocking_gaps_ignore_informational_types():
    assert blocking_gaps({"unmapped_field": 9, "target_config_unverified": 2, "value_unmapped": 3,
                          "key_missing": 1}) == 4
    assert blocking_gaps({"case_change": 5}) == 0
    assert blocking_gaps({}) == 0


def test_cells_carry_score_and_records_blocked():
    gap_summary = {"material_master": {"records": 100, "blocked_records": 4, "score": 96.0,
                                       "verdict": "conditional", "gaps": {"value_unmapped": 4, "unmapped_field": 2}}}
    cells = build_wave_cells("Wave 1", ["material_master", "asset_accounting"], gap_summary,
                             {"material_master": 88.0}, 95, None)
    assert cells == [
        ReadinessCell("material_master", "Wave 1", "at_risk", 4, 88.0, 96.0, 4),
        ReadinessCell("asset_accounting", "Wave 1", "no_go", 0, None, None, 0),
    ]


def test_wave_verdict_is_the_worst_cell():
    def c(v: str) -> ReadinessCell:
        return ReadinessCell("m", "W", v, 0, None, None, 0)

    assert wave_verdict([c("go"), c("go")]) == "go"
    assert wave_verdict([c("go"), c("at_risk")]) == "at_risk"
    assert wave_verdict([c("at_risk"), c("no_go")]) == "no_go"
    assert wave_verdict([]) == "no_go"


# ── Wave 4: readiness_score, combine, forecast_status (docs/phase2/W4-programme-spec.md section 6) ────────────
from datetime import date  # noqa: E402

from api.services.insights_readiness import (  # noqa: E402
    ReadinessCount,
    allowed_not_ready,
    combine,
    forecast_status,
    readiness_score,
)

D = date(2027, 3, 1)


def test_readiness_score_two_decimals_and_the_99_99_rule():
    assert readiness_score(1000, 0) == 100.0
    assert readiness_score(1000, 250) == 75.0
    assert readiness_score(3, 1) == 66.67
    # 1 not ready in 100,000 rounds to 100.00: shown as 99.99, never 100 while a record waits
    assert readiness_score(100_000, 1) == 99.99
    assert readiness_score(0, 0) == 100.0


def test_count_score_and_combine_pool_by_records():
    a = ReadinessCount("material_master", 1000, 900, 80, 20, 10)
    b = ReadinessCount("fi_gl", 100, 100)
    assert a.score == 90.0
    c = combine([a, b], "PTP")
    assert (c.records, c.ready, c.open_rule, c.open_decision, c.open_load) == (1100, 1000, 80, 20, 10)
    assert c.score == 90.91


def test_allowed_not_ready_is_what_the_threshold_leaves():
    assert allowed_not_ready(1000, 95) == 50
    assert allowed_not_ready(1000, 100) == 0
    assert allowed_not_ready(10, 95) == 0


def test_forecast_status_every_row_of_the_table():
    open_ = {"rule": 40, "decision": 0, "load": 0}
    up = {"rule": 10, "decision": 0, "load": 0}
    dl = date(2027, 4, 1)
    assert forecast_status(D, D, dl, {"rule": 0, "decision": 0, "load": 0}, {}, 0) == "ready"
    assert forecast_status(None, None, dl, open_, {"rule": 0}, 0) == "no_history"
    assert forecast_status(None, None, dl, open_, {"rule": -5}, 3) == "not_converging"
    assert forecast_status(None, None, dl, open_, {"rule": 0}, 3) == "not_converging"
    assert forecast_status(date(2027, 3, 20), date(2027, 3, 30), None, open_, up, 3) == "no_deadline"
    assert forecast_status(date(2027, 3, 20), date(2027, 3, 30), dl, open_, up, 3) == "on_track"
    assert forecast_status(date(2027, 3, 20), date(2027, 4, 2), dl, open_, up, 3) == "at_risk"
    assert forecast_status(date(2027, 3, 20), None, dl, open_, up, 3) == "at_risk"
    assert forecast_status(date(2027, 4, 2), date(2027, 4, 9), dl, open_, up, 3) == "will_miss"
    # one class converging does not hide another that is not
    two = {"rule": 40, "decision": 5, "load": 0}
    assert forecast_status(D, D, dl, two, {"rule": 10, "decision": 0}, 3) == "not_converging"
