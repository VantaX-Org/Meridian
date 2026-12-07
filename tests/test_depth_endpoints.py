from api.services import depth as d


def test_plant_of_reads_werks_only_from_plant_keys():
    assert d.plant_of("MATNR=1|WERKS=1000") == "1000"
    assert d.plant_of("MATNR=1") is None
    assert d.plant_of("MATNR=1|WERKS=") is None


def test_country_of_resolves_or_says_unknown():
    assert d.country_of({"COUNTRY": "ZA"}) == "ZA"
    assert d.country_of({}) == d.UNKNOWN_COUNTRY
    assert d.country_of(None) == d.UNKNOWN_COUNTRY


def test_heatmap_ranks_rules_and_names_the_worst_column():
    counts = [("A", "1000", 5), ("A", "2000", 9), ("B", "1000", 2)]
    rules = {"A": {"severity": "high", "field": "MEINS", "records": 14}}
    h = d.shape_heatmap("plant", "r1", counts, rules, {"2000": "2000 Durban"})
    assert [r["check_id"] for r in h["rows"]] == ["A", "B"]
    assert h["rows"][0]["worst"] == {"key": "2000", "records": 9}
    assert h["rows"][1]["cells"] == {"2000": 0, "1000": 2}
    assert h["columns"][0] == {"key": "2000", "label": "2000 Durban", "records": 9}
    assert h["reason"] is None


def test_heatmap_empty_states_a_reason():
    assert "plant" in d.shape_heatmap("plant", "r", [], {})["reason"]
    assert "country" in d.shape_heatmap("country", "r", [], {})["reason"]


def test_heatmap_caps_columns_and_flags_truncation():
    counts = [("A", str(i), i + 1) for i in range(d.MAX_COLUMNS + 3)]
    h = d.shape_heatmap("plant", "r", counts, {})
    assert len(h["columns"]) == d.MAX_COLUMNS and h["truncated"]


def test_stack_splits_auto_and_manual_and_reasons_when_no_country():
    s = d.shape_stack([("ZA", 3, 1), ("NA", 0, 2), (d.UNKNOWN_COUNTRY, 1, 1)])
    assert s["countries"][0]["country"] == "ZA" and s["auto"] == 4 and s["manual"] == 4 and s["reason"] is None
    assert d.shape_stack([(d.UNKNOWN_COUNTRY, 1, 1)])["reason"]


def test_waterfall_skips_steps_without_a_score():
    w = d.shape_waterfall(64, 58, None, [])
    assert [(x["kind"], x["value"]) for x in w] == [("total", 64), ("delta", -6.0), ("total", 58)]
    assert d.shape_waterfall(None, None, None, []) == []


def test_openapi_publishes_the_three_endpoints():
    from api.main import app

    paths = app.openapi()["paths"]
    for suffix in ("rule-heatmap", "country-stack", "paired"):
        assert f"/api/v1/depth/{{module}}/{suffix}" in paths
    assert {"by", "run_id"} <= {x["name"] for x in paths["/api/v1/depth/{module}/rule-heatmap"]["get"]["parameters"]}
