"""Shadow load core without Postgres: log parsing, key resolution, the comparison counts, mining, ranking, and the
Parquet store round trip (local filesystem)."""
from __future__ import annotations

import duckdb
import pandas as pd
import pyarrow as pa
import pytest

from api.services.migration import post_load, shadow_load as sl, shadow_store as ss
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")
T, R = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def local_fs(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    from api.services import columnar

    if hasattr(columnar, "_fs_cache"):
        columnar._fs_cache = None
    return tmp_path


def _pred(rows):
    cols = ("module", "source_table", "record_key", "target_table", "target_key", "target_field", "predictor",
            "severity", "basis", "provisional", "org_unit", "value_digest")
    return pa.Table.from_pylist([dict(zip(cols, r)) for r in rows], schema=pa.schema([(c, pa.bool_() if c == "provisional" else pa.string()) for c in cols]))


def test_parse_neutralise_and_suggest():
    csv = b"Key,Type,Class,Number,Text\n0000100001|1000,E,F2,123,=cmd|calc\n0000100002|1000,S,,,ok\n"
    df = sl.parse_table(csv, "log.csv")
    assert list(df.columns) == ["Key", "Type", "Class", "Number", "Text"] and len(df) == 2
    assert sl.neutralise(df)["Text"].iloc[0].startswith("'=")  # no formula runs in a spreadsheet
    m = sl.suggest_map(list(df.columns))
    assert m == {"msg_type": "Type", "msg_class": "Class", "msg_no": "Number", "msg_text": "Text", "key": ["Key"]}
    assert sl.parse_table(b"a\tb\n1\t2\n", "x.txt").shape == (1, 2)
    with pytest.raises(ValueError):
        sl.parse_table(b"x", "x.exe")
    with pytest.raises(ValueError):
        sl.parse_table(b"\xff\xfe", "x.csv")
    assert sl.header_key(["B ", "a"]) == sl.header_key(["a", "b"])


def _index():
    load = pd.DataFrame({"LIFNR": ["0000100001", "0000100002", "0000100003"], "BUKRS": ["1000"] * 3,
                         "SOURCE_RECORD": ["LIFNR=1|BUKRS=1000", "LIFNR=2|BUKRS=1000", "LIFNR=3|BUKRS=1000"]})
    load["_key"] = post_load._match_keys(load, "LFB1", ["LIFNR", "BUKRS"], S4)
    return {"load": {"LFB1": load}}


def test_build_actual_resolves_keys_and_masks_personal_values():
    df = pd.DataFrame({"K1": ["100001", "0000100002", "999"], "K2": ["1000"] * 3, "T": ["E", "E", "W"],
                       "Txt": ["bad", "Name Smith is bad", "x"]})
    cmap = {"key": ["K1", "K2"], "msg_type": "T", "msg_text": "Txt"}
    out = sl.build_actual(df, cmap, "LFB1", S4, _index(), personal={"LIFNR=2|BUKRS=1000": ["Smith"]})
    assert list(out.record_key[:2]) == ["LIFNR=1|BUKRS=1000", "LIFNR=2|BUKRS=1000"] and out.record_key.isna().iloc[2]
    assert "Smith" not in out.msg_text.iloc[1] and list(out.msg_type) == ["E", "E", "W"]
    with pytest.raises(ValueError):
        sl.build_actual(df, {"key": ["K1"], "msg_type": "T"}, "LFB1", S4, _index())  # LFB1 has two key fields
    with pytest.raises(ValueError):
        sl.build_actual(df, {"msg_type": "T"}, "LFB1", S4, _index())


def _counts(pred_rows, act_rows, load_keys, inferred=True):
    con = duckdb.connect()
    con.register("p", _pred(pred_rows).to_pandas())
    a = pd.DataFrame(act_rows, columns=["record_key", "msg_type", "msg_class", "msg_no", "msg_text"])
    con.register("a", a)
    load = pd.DataFrame({"record_key": load_keys})
    return sl.counts(con, "p", "a", load, pd.DataFrame({"record_key": ["held1"]}), inferred)


def _p(key, predictor="SL-CT", sev="high", prov=False):
    return ("m", "T", key, "LFB1", None, "ZTERM", predictor, sev, "live", prov, "(client)", None)


def test_counts_confusion_matrix_and_match_rate():
    r = _counts(
        [_p("a"), _p("b"), _p("e", "SL-NR-INT", "low"), _p("held1")],      # a,b predicted; e is a warning only; h1 held back
        [("a", "E", "F2", "1", "bad term"), ("c", "E", "F2", "1", "bad term"), ("e", "W", "x", "2", "warn")],
        ["a", "b", "c", "d", "e"])
    assert (r["tp"], r["fp"], r["fn"], r["tn"]) == (1, 1, 1, 2) and r["scope_records"] == 5
    assert r["match_rate"] == 0.6 and r["precision"] == 0.5 and r["recall"] == 0.5
    assert r["by_predictor"] == [{"predictor": "SL-CT", "predicted": 2, "confirmed": 1, "precision": 0.5}]
    (m,) = r["by_message"]
    assert (m["msg_class"], m["msg_no"], m["records"], m["predicted"], m["top_predictor"]) == ("F2", "1", 2, 1, "SL-CT")
    assert r["unpredicted"] == []  # the message group has a predicted record
    assert r["held_back_predicted"] == 1


def test_counts_measured_needs_a_success_row_and_provisional_still_counts():
    act = [("a", "E", "", "", "bad"), ("b", "S", "", "", "")]
    r = _counts([_p("a", prov=True), _p("c")], act, ["a", "b", "c"], inferred=False)
    assert (r["tp"], r["fp"], r["fn"], r["tn"]) == (1, 0, 0, 1) and r["scope_records"] == 2  # c has no row: not judged
    assert r["by_message"][0]["text"] == "bad"  # a message with no class or number is grouped by its text


def test_mine_counts_values_only_failed_records_carry():
    f = pd.DataFrame({"SOURCE_RECORD": [f"k{i}" for i in range(12)],
                      "ZTERM": ["Z099"] * 6 + ["0001"] * 6, "LAND1": ["ZA"] * 12,
                      "BUKRS": ["1000"] * 5 + ["2000"] * 7})
    failed, loaded = {f"k{i}" for i in range(6)}, {f"k{i}" for i in range(6, 12)}
    assert sl.mine(f, failed, loaded, 5, 500) == ("ZTERM", [("Z099", 6)])
    assert sl.mine(f, failed, loaded, 7, 500) == (None, [])           # below the support floor
    assert sl.mine(f, failed, loaded, 5, 1)[0] is None                # too many distinct values to mine
    f.loc[6, "ZTERM"] = "Z099"                                        # a loaded record carries it: contradicted
    assert sl.mine(f, failed, loaded, 5, 500)[0] != "ZTERM"


def test_rank_orders_by_severity_then_open_documents_then_records():
    g = lambda p, sev, n, samples=(): {"module": "fi_gl", "predictor": p, "severity": sev, "records": n, "samples": list(samples)}  # noqa: E731
    out = sl.rank([g("B", "high", 10), g("A", "critical", 1), g("C", "high", 99), g("D", "low", 500)], None)
    assert [x["predictor"] for x in out] == ["A", "C", "B", "D"] and all(x["open_documents"] is None for x in out)


def test_store_round_trip_erase_and_delete(local_fs):
    t = _pred([_p("k1"), _p("k2")])
    key, sha, n = ss.write_predicted(T, R, t.to_reader() if hasattr(t, "to_reader") else pa.RecordBatchReader.from_batches(t.schema, t.to_batches()))
    assert n == 2 and key == ss.predicted_key(T, R) and ss.sha256_of(key) == sha
    con = duckdb.connect()
    assert con.execute(f"SELECT count(*) FROM {ss.predicted_view(con, T, R)}").fetchone()[0] == 2
    assert ss.erase_keys(T, R, {"k1"}) == 1
    assert ss.read_table(key).num_rows == 1 and ss.sha256_of(key) != sha
    assert key in ss.object_keys(T, R)
    assert ss.delete_run(T, R) >= 1 and ss.object_keys(T, R) == []
