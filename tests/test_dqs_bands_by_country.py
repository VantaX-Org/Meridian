"""Per-dimension Target/Warning/Critical bands and the by_country clean-record breakdown."""
import pandas as pd

from api.services.scoring import CleanRecords, quality_band, resolve_thresholds, with_bands
from checks.record_context import record_countries


def _keys(*vals: str) -> pd.Series:
    return pd.Series(list(vals), dtype="string")


def test_quality_band_three_levels() -> None:
    t = {"target": 85, "warning": 70, "critical": 50}
    assert quality_band(None, t) is None
    assert quality_band(85, t) == "target"
    assert quality_band(84.9, t) == "warning"
    assert quality_band(70, t) == "warning"
    assert quality_band(69.9, t) == "critical"


def test_with_bands_uses_module_row_then_star_then_fallback() -> None:
    rows = [{"module": "*", "dimension": "overall", "target": 85, "warning": 70, "critical": 50},
            {"module": "material_master", "dimension": "completeness", "target": 99, "warning": 95, "critical": 90}]
    bands = resolve_thresholds(rows, "material_master", {"target": 90, "warning": 75, "critical": 60})
    s = {"composite_score": 80.0, "dimension_scores": {"completeness": 96.0, "accuracy": 80.0, "validity": None},
         "by_country": [{"country": "ZAF", "records": 10, "failing_records": 1, "score": 90.0}]}
    out = with_bands(s, bands)
    assert out["band"] == "warning"                      # 80 vs '*' overall 85/70
    assert out["dimension_bands"] == {"completeness": "warning",   # module row 99/95
                                      "accuracy": "warning"}       # fallback 90/75
    assert out["by_country"][0]["band"] == "target"       # 90 vs overall 85
    assert "band" not in s and "band" not in s["by_country"][0]  # input untouched


def test_record_countries_customer_land1() -> None:
    frames = {"KNA1": pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"], "KNA1.LAND1": ["ZA", "NA", ""]})}
    assert record_countries(frames, "KNA1", ["KUNNR"]) == {("1",): {"ZA"}, ("2",): {"NA"}}


def test_record_countries_material_by_plant() -> None:
    frames = {"MARA": pd.DataFrame({"MARA.MATNR": ["M1", "M2", "M3"]}),
              "MARC": pd.DataFrame({"MARC.MATNR": ["M1", "M1", "M2", "M3"],
                                    "MARC.WERKS": ["1000", "2000", "1000", "9999"]}),
              "T001W": pd.DataFrame({"T001W.WERKS": ["1000", "2000"], "T001W.LAND1": ["ZA", "BW"]})}
    assert record_countries(frames, "MARA", ["MATNR"]) == {("M1",): {"ZA", "BW"}, ("M2",): {"ZA"}}


def test_record_countries_none_without_source() -> None:
    frames = {"MARA": pd.DataFrame({"MARA.MATNR": ["M1"]})}
    assert record_countries(frames, "MARA", ["MATNR"]) is None
    assert record_countries(frames, None, []) is None


def test_clean_records_by_country_with_unknown() -> None:
    cr = CleanRecords("KNA1", ["KUNNR"], records=4)
    cr.add("R1", _keys("KUNNR=1", "KUNNR=4"))
    countries = {("1",): {"ZA"}, ("2",): {"ZA"}, ("3",): {"NA"}}  # customer 4 has no country
    rows = {r["country"]: r for r in cr.result(countries)["by_country"]}
    assert rows["ZA"] == {"country": "ZA", "records": 2, "failing_records": 1, "score": 50.0}
    assert rows["NA"] == {"country": "NA", "records": 1, "failing_records": 0, "score": 100.0}
    assert rows["unknown"] == {"country": "unknown", "records": 1, "failing_records": 1, "score": 0.0}
    assert cr.result(None)["by_country"] is None
