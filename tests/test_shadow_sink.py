"""Shadow sink (docs/phase2/W4-programme-spec.md section 13, lane A): every failing record reaches the sink while the
findings stay at their cap, and a call without a sink returns exactly what it returned before. No Postgres."""
from __future__ import annotations

import pandas as pd

from api.services.migration import load_sim
from api.services.migration import shadow_predictors as sp
from api.services.migration.engine import MAX_FINDINGS_PER_GAP, analyze, seed_mappings
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from tests.test_migration_engine import _frames

ECC, S4 = get_dictionary("ecc6"), get_dictionary("s4hana")
KEY = b"k" * 32


def _rows(sink: sp.ShadowSink) -> pd.DataFrame:
    reader = sink.finish()
    try:
        return reader.read_all().to_pandas()
    finally:
        sink.cleanup()


def test_120k_failing_records_are_all_predicted_while_findings_stay_capped(tmp_path):
    n = 120_000
    lfb1 = pd.DataFrame({"LFB1.LIFNR": [f"{i:010d}" for i in range(n)], "LFB1.BUKRS": ["1000"] * n,
                         "LFB1.AKONT": ["160000"] * n, "LFB1.ZTERM": ["Z099"] * n})
    frames = TableFrames({"LFB1": lfb1}, ECC, module="accounts_payable")
    maps = seed_mappings({"LFB1": list(lfb1.columns)}, ECC, S4)
    cfg = {"T052.ZTERM": {"0001"}}  # Z099 is not in the target's payment terms
    sink = sp.ShadowSink(KEY, "live", flush_rows=30_000, directory=str(tmp_path))
    gaps, res = analyze("accounts_payable", frames, ["LFB1"], maps, S4, {}, cfg, None, True, shadow=sink)
    ct = [g for g in gaps if g.gap_type == "check_table_value" and g.target_field == "LFB1.ZTERM"]
    assert len(ct) == MAX_FINDINGS_PER_GAP  # the findings are capped ...
    df = _rows(sink)
    mine = df[(df.predictor == "SL-CT") & (df.target_field == "ZTERM")]
    assert len(mine) == n  # ... the predictions are not
    assert set(mine.severity) == {"high"} and set(mine.basis) == {"live"} and not mine.provisional.any()
    assert mine.value_digest.nunique() == 1 and "Z099" not in mine.value_digest.iloc[0]  # a keyed hash, never the value
    assert res.blocked_records == n


def test_baseline_config_makes_check_table_predictions_provisional(tmp_path):
    frames = _frames()
    maps = seed_mappings({t: list(df.columns) for t, df in frames.frames.items()}, ECC, S4)
    sink = sp.ShadowSink(KEY, "baseline", directory=str(tmp_path))
    analyze("accounts_payable", frames, ["LFA1", "LFB1"], maps, S4, {}, {"T052.ZTERM": {"0009"}}, None, False,
            config_basis="baseline", shadow=sink)
    df = _rows(sink)
    ct = df[df.predictor == "SL-CT"]
    assert len(ct) and set(ct.basis) == {"baseline"} and ct.provisional.all()


def test_analyze_without_a_sink_returns_what_it_returned_before(tmp_path):
    frames = _frames()
    maps = seed_mappings({t: list(df.columns) for t, df in frames.frames.items()}, ECC, S4)
    plain, plain_res = analyze("accounts_payable", frames, ["LFA1", "LFB1"], maps, S4, {}, {}, None, False)
    sink = sp.ShadowSink(KEY, "live", directory=str(tmp_path))
    with_sink, with_res = analyze("accounts_payable", frames, ["LFA1", "LFB1"], maps, S4, {}, {}, None, False,
                                  shadow=sink)
    sink.cleanup()
    assert type(plain) is list and type(with_sink) is list  # the helper list never leaks out
    assert [g.__dict__ for g in plain] == [g.__dict__ for g in with_sink] and plain_res == with_res


def test_s4_rules_feed_the_sink_and_the_return_is_unchanged(tmp_path):
    mara = pd.DataFrame({"MATNR": ["a" * 41, "ok"], "MTART": ["ROH", "ROH"]})
    frames = TableFrames({"MARA": mara.add_prefix("MARA.")}, get_dictionary("s4hana"))
    before = load_sim.simulate(frames, "material_master", {})
    sink = sp.ShadowSink(KEY, "live", directory=str(tmp_path))
    after = load_sim.simulate(frames, "material_master", {}, sink=sink)
    assert [g.__dict__ for g in before] == [g.__dict__ for g in after]
    df = _rows(sink)
    assert set(df.predictor) >= {"SL-S4L-MM-MATNR-LEN"} and set(df.source_table) == {"MARA"}
    assert (df.record_key == "MATNR=" + "a" * 41).any()


def test_sink_failure_never_raises_into_the_analysis(tmp_path):
    sink = sp.ShadowSink(KEY, "live", directory=str(tmp_path))
    sink.add("T", ["k"], "check_table_value", "T.F", "high", "x", object())  # not a sequence of values
    assert sink.failed and "TypeError" in sink.failed
    sink.add("T", ["k2"], "check_table_value", "T.F", "high", "x", ["v"])  # later calls are ignored, not raised
    assert sink.rows == 0
    sink.cleanup()


def test_parquet_has_no_value_column(tmp_path):
    sink = sp.ShadowSink(KEY, "live", directory=str(tmp_path))
    sink.add("LFB1", ["LIFNR=1"], "check_table_value", "LFB1.ZTERM", "high", "target_live_config", ["Z099"])
    df = _rows(sink)
    assert list(df.columns) == list(sp.COLUMNS) and "value" not in df.columns
    assert df.value_digest.iloc[0] and "Z099" not in str(df.iloc[0].tolist())
