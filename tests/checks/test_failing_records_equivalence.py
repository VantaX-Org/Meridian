"""The per-column record builders return exactly what the old to_dict("records") paths returned."""
import pandas as pd

from checks import auto_fix, record_context
from checks.base import MASKED, failing_values
from checks.profiling import is_sensitive

DF = pd.DataFrame({
    "MARC.MATNR": ["000000000000000001", "000000000000000002", None, " 3 "],
    "MARC.WERKS": ["1000", "", "2000", None],
    "MARC.DISMM": [" pd ", "VB", None, "x" * 300],
    "MARA.MEINS": ["EA", "st", "", "KG"],
}).astype("string[pyarrow]")


def _old_failing_values(df, columns):
    cols = [c for c in dict.fromkeys(columns) if c in df.columns]
    if not cols:
        return [{} for _ in range(len(df))]
    out = df[cols].astype("string").fillna("")
    for c in cols:
        t, _, f = c.rpartition(".")
        if is_sensitive(t, f):
            out[c] = out[c].where(out[c].str.strip() == "", MASKED)
    return out.to_dict("records")


def test_failing_values_matches_to_dict():
    cols = ["MARC.WERKS", "MARC.MATNR", "MARC.WERKS", "MARC.DISMM", "NOPE.X"]
    assert failing_values(DF, cols) == _old_failing_values(DF, cols)
    assert failing_values(DF, ["NOPE.X"]) == [{}] * len(DF)


def test_failing_values_masks_sensitive(monkeypatch):
    import checks.profiling as profiling
    monkeypatch.setattr(profiling, "is_sensitive", lambda t, f: f == "DISMM")
    got = failing_values(DF, ["MARC.DISMM", "MARC.WERKS"])
    assert [r["MARC.DISMM"] for r in got] == [MASKED, MASKED, "", MASKED]
    assert [r["MARC.WERKS"] for r in got] == ["1000", "", "2000", ""]


def test_snapshot_matches_to_dict():
    rule = {"id": "T1", "field": "MARC.DISMM", "fields": ["MARC.WERKS", "MARA.MEINS"]}
    cols = [c for c in record_context.columns(rule) if c in DF.columns][:record_context.MAX_FIELDS]
    assert cols
    vals = DF[cols].astype("string").fillna("")
    for c in cols:
        vals[c] = vals[c].str.strip().str.slice(0, record_context.MAX_CHARS)
    old = [{c: v for c, v in r.items() if v} for r in vals.to_dict("records")]
    assert record_context.snapshot(DF, rule) == old


def test_proposals_only_reads_needed_columns_same_result():
    rule = {"id": "T2", "field": "MARC.DISMM", "check_class": "null_check",
            "auto_fix": {"steps": [{"op": "strip"}, {"op": "upper"}], "confidence": "high"}}
    rows = pd.Series([True, True, False, True], index=DF.index)
    got = auto_fix.proposals(rule, DF, rows)
    assert got == {0: ("PD", "high"), 3: ("X" * 300, "high")}
    copy = {"id": "T3", "field": "MARC.WERKS", "check_class": "null_check",
            "auto_fix": {"steps": [{"op": "copy", "from": "MARA.MEINS"}], "confidence": "medium"}}
    assert auto_fix.proposals(copy, DF, pd.Series(True, index=DF.index)) == \
        {0: ("EA", "medium"), 1: ("st", "medium"), 3: ("KG", "medium")}
