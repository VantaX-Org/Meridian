"""Key and number collision forecast without Postgres (docs/phase2/W2-semantic-spec.md section 16, lane B).

Real DuckDB over in-memory Arrow tables stands in for the sealed snapshots; the golden evidence of the database layer is
replaced by an ``evidence_fn`` that returns what the test says.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import os
from datetime import date

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.config import settings
from api.services import columnar, key_forecast as kf
from api.services.golden_keys import KEY_OBJECTS

CUST = KEY_OBJECTS["customer"]
MAT = KEY_OBJECTS["material"]
AS_OF = date(2026, 12, 1)


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    with columnar.connect() as c:
        yield c


def side(con, name, system, table, rows: dict, as_of=AS_OF, extra: dict | None = None, org=None) -> kf.Side:
    """A Side whose views are Arrow tables of strings named TABLE.FIELD."""
    s = kf.Side(system, f"v-{name}", as_of=as_of, org=org)
    for tb, data in {table: rows, **(extra or {})}.items():
        df = pd.DataFrame(data).astype("string")
        con.register(f"{name}_{tb}", pa.Table.from_pandas(df, preserve_index=False))
        s.views[tb] = f"{name}_{tb}"
        s.columns[tb] = kf.describe(con, f"{name}_{tb}")
    return s


def cust(keys, names=None, group="0001", city=None, created="20260601"):
    n = len(keys)
    d = {"KNA1.KUNNR": keys, "KNA1.KTOKD": [group] * n if isinstance(group, str) else group,
         "KNA1.NAME1": names or [f"NAME {k}" for k in keys], "KNA1.LAND1": ["DE"] * n,
         "KNA1.ORT01": city or ["BERLIN"] * n}
    if created:
        d["KNA1.ERDAT"] = [created] * n
    return d


def cfg(intervals, groups):
    """Customer configuration: intervals [(nr, extern, from, to, level)], groups {KTOKD: NUMKR}."""
    return kf.range_config(CUST, {
        "NRIV": [{"OBJECT": "DEBITOR", "NRRANGENR": nr, "EXTERNIND": "X" if ext else "", "FROMNUMBER": f"{f:010d}",
                  "TONUMBER": f"{t:010d}", "NRLEVEL": f"{lvl:020d}"} for nr, ext, f, t, lvl in intervals],
        "T077D": [{"KTOKD": g, "NUMKR": nr} for g, nr in groups.items()]}, "DEBITOR")


def classify(con, src, tgt, config, evidence=None, tag="x", **kw):
    return kf.classify_source(con, CUST, tgt, src, tag=tag, width=10, cfg=config, evidence_fn=evidence, **kw)


def states(con, c):
    return dict(con.execute(f"SELECT k, range_state FROM {c.table}").fetchall())


# ---------------------------------------------------------------------------------------------------------------------
# propose_rules (pure)
# ---------------------------------------------------------------------------------------------------------------------

def _g(count=10, different=0, conflicts=0, clear=False, runs=((1, 10),), numeric=True):
    return {"count": count, "different_object": different, "range_conflicts": conflicts, "all_clear": clear,
            "numeric": numeric, "source_runs": list(runs)}


def test_propose_rules_table():
    ext = {"range": "02", "from": 100_000, "to": 199_999}
    internal = {"range": "01", "from": 1, "to": 9_999, "issued_to": 5_000, "left": 4_999, "rate": 100.0}
    rng = lambda **kw: {"by_group": {"A": {"external": kw.get("ext", []), "internal": kw.get("internal", [])}},  # noqa: E731
                        "target_runs": kw.get("occupied", [(1, 5_000)])}
    one = lambda s, r, **kw: kf.propose_rules({"A": s}, r, 10, kw.get("headroom", 0.2))[0]  # noqa: E731
    # keep: nothing collides and every key is fine
    assert one(_g(clear=True), rng())["strategy"] == "keep"
    # external range with a free band at least as wide as the key span: the smallest offset that places the keys in it
    p = one(_g(different=3, runs=[(1, 3000)]), rng(ext=[ext]))
    assert (p["strategy"], p["params"]) == ("external_range", {"range": "02", "offset": 99_999})
    # no external interval: the smallest free power of ten
    p = one(_g(different=3, runs=[(1, 3000)]), rng(internal=[internal]))
    assert (p["strategy"], p["params"]) == ("offset", {"offset": 10_000})
    # keys with letters cannot be shifted: new internal numbers (with the capacity left after)
    p = one(_g(count=50, different=50, numeric=False, runs=[]), rng(internal=[internal]))
    assert p["strategy"] == "renumber_internal" and p["params"] == {"range": "01"}
    assert p["basis"]["left_after"] == 4_999 - 50 and p["basis"]["months_left_after"] == round((4_999 - 50) / 100, 1)
    # the range is exhausted: no proposal, and the group says so
    full = dict(internal, left=10)
    p = one(_g(count=50, different=50, numeric=False, runs=[]), rng(internal=[full]))
    assert p["strategy"] is None and p["range_exhausted"] is True


def test_offset_is_smallest_free_power_of_ten():
    group = _g(different=3, runs=[(1, 3000)])
    rng = {"by_group": {"A": {"external": [], "internal": []}}, "target_runs": [(1, 5000)]}
    assert kf.propose_rules({"A": group}, rng, 10, 0.2)[0]["params"] == {"offset": 10_000}
    # an internal interval ahead of the counter at 10000 to 99999 pushes it to 100000
    rng["by_group"]["A"]["internal"] = [{"range": "01", "from": 10_000, "to": 99_999, "issued_to": 9_999, "left": 90_000}]
    assert kf.propose_rules({"A": group}, rng, 10, 0.2)[0]["params"] == {"offset": 100_000}
    # a shifted key longer than the key field is never proposed
    assert kf.propose_rules({"A": group}, rng, 5, 0.0)[0]["strategy"] == "renumber_internal"


def test_free_gaps():
    assert list(kf.free_gaps([(5, 10), (20, 25)], 1, 30)) == [(1, 4), (11, 19), (26, 30)]
    assert list(kf.free_gaps([], 3, 4)) == [(3, 4)]


# ---------------------------------------------------------------------------------------------------------------------
# the engine
# ---------------------------------------------------------------------------------------------------------------------

def test_free_same_and_different_objects(con):
    src = side(con, "s", "s1", "KNA1", cust(["1000", "1001", "1002"], ["ALPHA", "BETA", "GAMMA"], city=["BERLIN", "ROME", "OSLO"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["1001", "1002"], ["beta", "OTHER CO"], city=["rome ", "PARIS"]), as_of=AS_OF)
    c = classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}))
    got = {r[0]: r[1:] for r in con.execute(f"SELECT k, class, evidence, fields_compared, fields_equal FROM {c.table}").fetchall()}
    assert got["0000001000"][0] == "free"
    assert got["0000001001"] == ("same_object", "identity_fields", 3, 3)    # name, country, city equal after normalising
    assert got["0000001002"][0] == "different_object" and got["0000001002"][3] < got["0000001002"][2]


def test_too_few_fields_needs_decision(con, tmp_path):
    src = side(con, "s", "s1", "KNA1", {"KNA1.KUNNR": ["1"], "KNA1.KTOKD": ["0001"], "KNA1.NAME1": ["ALPHA"]})
    tgt = side(con, "t", "t1", "KNA1", {"KNA1.KUNNR": ["1"], "KNA1.KTOKD": ["0001"], "KNA1.NAME1": ["ALPHA"]})
    c = classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}))
    assert con.execute(f"SELECT class, evidence, fields_compared FROM {c.table}").fetchall() == [("different_object", "none", 1)]
    out = kf.apply_rules_sql(con, c, CUST, {"0001": {"strategy": "offset", "params": {"offset": 10}}}, "n")
    kf.write_collisions(con, CUST, [(out, "s1")], str(tmp_path / "n.parquet"))


def test_golden_evidence_beats_identity_fields(con):
    src = side(con, "s", "s1", "KNA1", cust(["1", "2"], ["ONE", "TWO"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["1", "2"], ["ONE", "TWO"]))
    ev = lambda con_, view, sid: ([("0000000001", "different_object", "pair_constraint"),  # noqa: E731
                                   ("0000000002", "same_object", "golden_cluster")], [])
    c = classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}), evidence=ev)
    assert dict(con.execute(f"SELECT k, evidence FROM {c.table}").fetchall()) == {
        "0000000001": "pair_constraint", "0000000002": "golden_cluster"}
    assert dict(con.execute(f"SELECT k, class FROM {c.table}").fetchall())["0000000001"] == "different_object"


def test_duplicate_under_other_number_is_duplicate_of(con):
    src = side(con, "s", "s1", "KNA1", cust(["1000"], ["ACME"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["7000"], ["ACME"]))
    ev = lambda con_, view, sid: ([], [("0000001000", "0000007000", "golden_cluster")])  # noqa: E731
    c = classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}), evidence=ev)
    assert con.execute(f"SELECT class, target_key, evidence FROM {c.table}").fetchall() == [
        ("duplicate_of", "0000007000", "golden_cluster")]


def test_range_states(con):
    config = cfg([("01", False, 1, 9_999, 5_000), ("02", True, 20_000, 29_999, 0), ("04", False, 40_000, 49_999, 0)],
                 {"0001": "01", "0002": "02", "0003": "03", "0005": "04"})
    src = side(con, "s", "s1", "KNA1", cust(["4000", "7000", "15000", "20005", "5", "8"],
                                          group=["0001", "0001", "0001", "0002", "0003", "0004"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["99999"], group=["0001"]))
    c = classify(con, src, tgt, config, tag="r")
    st = states(con, c)
    assert st["0000004000"] == "in_internal_issued"
    assert st["0000007000"] == "in_internal_ahead"
    assert st["0000015000"] == "outside_all"
    assert st["0000020005"] == "fits_external"
    assert st["0000000005"] == "unresolved" and st["0000000008"] == "unresolved"  # 0003: no interval for its number; 0004: no group
    assert sorted(c.coverage["ranges_unresolved"]) == ["0003", "0004"]


def test_unchecked_by_config_for_material_with_envop(con):
    mcfg = kf.range_config(MAT, {"T134": [{"MTART": "ROH", "NUMKI": "01", "NUMKE": "02", "ENVOP": "X"},
                                          {"MTART": "FERT", "NUMKI": "01", "NUMKE": "02", "ENVOP": ""}],
                                 "NRIV": [{"OBJECT": "MATERIALNR", "NRRANGENR": "01", "EXTERNIND": "", "FROMNUMBER": "1",
                                           "TONUMBER": "99", "NRLEVEL": "0"}]}, "MATERIALNR")
    rows = {"MARA.MATNR": ["500", "600"], "MARA.MTART": ["ROH", "FERT"], "MARA.MEINS": ["ST", "ST"]}
    src = side(con, "s", "s1", "MARA", rows)
    tgt = side(con, "t", "t1", "MARA", {"MARA.MATNR": ["1"], "MARA.MTART": ["ROH"], "MARA.MEINS": ["ST"]})
    c = kf.classify_source(con, MAT, tgt, src, tag="m", width=18, cfg=mcfg)
    st = states(con, c)
    assert st["000000000000000500"] == "unchecked_by_config" and st["000000000000000600"] == "outside_all"


def test_issued_to_uses_highest_existing_key_when_above_nrlevel(con):
    src = side(con, "s", "s1", "KNA1", cust(["120"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["150"], created=None))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 100)], {"0001": "01"}))
    assert c.ranges["intervals"][0]["issued_to"] == 150 and c.ranges["intervals"][0]["left"] == 9_999 - 150
    assert states(con, c)["0000000120"] == "in_internal_issued"        # 120 is below the highest key the target has used


def test_reached_in_months_from_created_dates(con):
    keys = [str(i) for i in range(1, 121)]
    tgt = side(con, "t", "t1", "KNA1", cust(keys, created="20260601"))      # 120 records in the 12 months before the snapshot
    src = side(con, "s", "s1", "KNA1", cust(["170"]))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 120)], {"0001": "01"}))
    assert con.execute(f"SELECT range_state, reached_in_months FROM {c.table}").fetchall() == [("in_internal_ahead", 5.0)]
    iv = c.ranges["intervals"][0]
    assert iv["rate"] == 10.0 and iv["rate_basis"] == "created_dates" and iv["months_left"] == round((9_999 - 120) / 10, 1)
    # no dates, no forecast
    tgt2 = side(con, "t2", "t2", "KNA1", cust(keys, created=None))
    c2 = classify(con, src, tgt2, cfg([("01", False, 1, 9_999, 120)], {"0001": "01"}), tag="y")
    assert con.execute(f"SELECT reached_in_months FROM {c2.table}").fetchall() == [(None,)]
    assert c2.ranges["intervals"][0]["rate"] is None and c2.ranges["intervals"][0]["months_left"] is None


def test_rate_from_two_snapshots_is_preferred(con):
    tgt = side(con, "t", "t1", "KNA1", cust([str(i) for i in range(1, 121)]), as_of=date(2026, 9, 1))
    older = side(con, "o", "t1", "KNA1", cust([str(i) for i in range(1, 61)]), as_of=date(2026, 3, 1))
    src = side(con, "s", "s1", "KNA1", cust(["170"]))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 120)], {"0001": "01"}), older=older)
    iv = c.ranges["intervals"][0]
    assert iv["rate_basis"] == "nriv_delta"
    assert iv["rate"] == pytest.approx(60 / ((date(2026, 9, 1) - date(2026, 3, 1)).days / 30.4375), rel=1e-6)


def test_capacity_after_merge_and_overlaps(con):
    # letters in the keys: no shift is possible, so the proposal is new internal numbers from the target range
    keys = [f"C{i:09d}" for i in range(1, 51)]
    src = side(con, "s", "s1", "KNA1", cust(keys, [f"S{i}" for i in range(50)]))
    tgt = side(con, "t", "t1", "KNA1", cust(keys, [f"T{i}" for i in range(50)]))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 1_000)], {"0001": "01"}))
    p = c.proposals[0]
    assert p["strategy"] == "renumber_internal"
    merged = kf._merge_ranges("customer", [(c, src, None)])
    assert merged[0]["incoming"] == 50 and merged[0]["left"] == 9_999 - 1_000 and merged[0]["left_after"] == 9_999 - 1_000 - 50
    # a source interval that meets a target interval is listed
    scfg = cfg([("01", False, 500, 20_000, 700)], {"0001": "01"})
    con.execute("CREATE TEMP TABLE sk_ov AS SELECT 800::HUGEINT AS kn")
    c.sk = "sk_ov"
    kf._with_overlaps(merged, [(c, src, scfg)], con)
    assert merged[0]["overlaps"] == [{"source_system_id": "s1", "source_range": "01", "source_extern": False,
                                      "source_issued_to": 800, "target_issued_to": 1_000, "from": 500, "to": 9_999}]


def test_base_unit_conflicts_counted(con):
    mcfg = kf.range_config(MAT, {}, "MATERIALNR")
    src = side(con, "s", "s1", "MARA", {"MARA.MATNR": ["1", "2"], "MARA.MTART": ["ROH"] * 2, "MARA.MEINS": ["KG", "ST"]})
    tgt = side(con, "t", "t1", "MARA", {"MARA.MATNR": ["1", "2"], "MARA.MTART": ["ROH"] * 2, "MARA.MEINS": ["LB", "ST"]})
    ev = lambda con_, view, sid: ([("000000000000000001", "same_object", "golden_cluster"),  # noqa: E731
                                   ("000000000000000002", "same_object", "golden_cluster")], [])
    c = kf.classify_source(con, MAT, tgt, src, tag="b", width=18, cfg=mcfg, evidence_fn=ev)
    assert c.counts["base_unit_differs"] == 1 and c.counts["same_object"] == 2


def test_result_files_hold_keys_and_codes_only_and_are_deterministic(con, tmp_path):
    src = side(con, "s", "s1", "KNA1", cust(["1000", "1001"], ["ALPHA", "BETA"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["1001"], ["OTHER"]))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 0)], {"0001": "01"}))
    digests = []
    for n in range(2):
        out = kf.apply_rules_sql(con, c, CUST, {"0001": {"strategy": "offset", "params": {"offset": 10_000}}}, f"d{n}")
        path = str(tmp_path / f"customer{n}.parquet")
        assert kf.write_collisions(con, CUST, [(out, "s1")], path) == 2
        digests.append(kf._digest([path.replace(f"customer{n}", "customer")] if False else [path]))
    t = pq.read_table(path)
    assert t.column_names == ["KNA1.KUNNR", "source_system_id", "object", "group_value", "class", "target_key", "evidence",
                              "fields_compared", "fields_equal", "range_state", "reached_in_months", "strategy",
                              "proposed_target_key", "needs_decision", "score"]
    rows = t.to_pylist()
    assert [r["class"] for r in rows] == ["different_object", "free"]       # the keys that need a decision come first
    assert {r["KNA1.KUNNR"]: r["proposed_target_key"] for r in rows} == {"0000001000": "0000011000", "0000001001": "0000011001"}
    # a name, address or tax number is never in a file
    assert not any(any(w in c for w in ("NAME", "ORT", "STCEG", "PSTLZ")) for c in t.column_names)
    # the same snapshots give the same bytes
    assert pq.read_table(str(tmp_path / "customer0.parquet")).equals(pq.read_table(str(tmp_path / "customer1.parquet")))


def test_company_code_scenario_same_system_has_segments_and_no_collision_classes(con, tmp_path):
    kn = lambda ks, cc, extra=None: {"KNB1.KUNNR": ks, "KNB1.BUKRS": [cc] * len(ks), **(extra or {})}  # noqa: E731
    src = side(con, "s", "sys", "KNA1", cust(["1", "2", "3"]), extra={"KNB1": kn(["1", "2", "3"], "1000", {"KNB1.AKONT": ["A", "B", "C"]})},
               org=["1000"])
    tgt = side(con, "t", "sys", "KNA1", cust(["2", "3", "4"]), extra={"KNB1": kn(["2", "3", "4"], "2000", {"KNB1.AKONT": ["B", "X", "D"]})})
    out = kf.compare_segments(con, CUST, tgt, src, kind="company_code", target_org="2000", width=10, out_dir=str(tmp_path), tag="cc")
    t = out["tables"][0]
    assert (t["table"], t["both"], t["source_only"], t["target_only"], t["comparable"]) == ("KNB1", 2, 1, 1, True)
    assert t["fields"] == [{"field": "KNB1.AKONT", "differing"
                            if False else "differing": 1}]
    rows = pq.read_table(str(tmp_path / "parts" / "KNB1.sys.parquet")).to_pylist()
    assert {(r["KNB1.KUNNR"], r["side"], r["fields_differing"]) for r in rows} == {
        ("0000000001", "source", None), ("0000000002", "both", 0), ("0000000003", "both", 1), ("0000000004", "target", None)}


def test_plant_scenario_reports_valuation_area_mismatch(con, tmp_path):
    rows = lambda w: {"T001W": [{"WERKS": "P1", "BWKEY": "P1"}, {"WERKS": "P2", "BWKEY": "P2"}],  # noqa: E731
                      "T001K": [{"BWKEY": "P1", "BUKRS": "1000"}, {"BWKEY": "P2", "BUKRS": w}]}
    val = kf.plant_valuation(rows("1000"), rows("2000"), ["P1"], "P2")
    assert val["same"] is False and "different company codes" in val["reason"]
    assert "valuation areas" in kf.plant_valuation(rows("1000"), rows("1000"), ["P1"], "P2")["reason"]
    assert kf.plant_valuation(rows("1000"), rows("1000"), ["P1"], "P1")["same"] is True
    assert kf.plant_valuation({}, {}, ["P1"], "P2")["known"] is False
    mb = lambda w, ks: {"MBEW.MATNR": ks, "MBEW.BWKEY": [w] * len(ks), "MBEW.VERPR": ["1"] * len(ks)}  # noqa: E731
    base = {"MARA.MATNR": ["1"], "MARA.MTART": ["ROH"]}
    src = side(con, "s", "a", "MARA", base, extra={"MBEW": mb("P1", ["1"])}, org=["P1"])
    tgt = side(con, "t", "b", "MARA", base, extra={"MBEW": mb("P2", ["1"])})
    out = kf.compare_segments(con, MAT, tgt, src, kind="plant", target_org="P2", width=18, out_dir=str(tmp_path), tag="pl",
                              valuation=val)
    t = next(x for x in out["tables"] if x["table"] == "MBEW")
    assert t["comparable"] is False and "different company codes" in t["reason"]


# ---------------------------------------------------------------------------------------------------------------------
# where the files sit: erasure, suppression and listing
# ---------------------------------------------------------------------------------------------------------------------

def test_keymaps_are_not_listed_as_tables(monkeypatch):
    import workers.dataset as dataset

    tid, vid, run = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222", "run"
    names = [f"staging/{tid}/{vid}/KNA1.parquet", f"staging/{tid}/{kf.prefix_of(tid, run).split(tid + '/')[1]}customer.parquet",
             f"staging/{tid}/_delta/{vid}/KNA1.parquet"]

    class Client:
        def list_objects(self, bucket, prefix="", recursive=False):
            return [type("O", (), {"object_name": n}) for n in names if n.startswith(prefix)]

    monkeypatch.setattr(dataset, "_client", lambda: Client())
    monkeypatch.setattr(dataset, "_read", lambda c, b, n: _parquet({"KNA1.KUNNR": ["1"]}))
    from sap.ddic import get_dictionary

    frames, _flat, rows, _cols = dataset.load_dataset(f"staging/{tid}/{vid}/", get_dictionary("ecc6"))
    assert list(frames.frames) == ["KNA1"] and rows == 1
    assert kf.prefix_of(tid, run) == f"staging/{tid}/_keymaps/{run}/"


def _parquet(cols: dict) -> bytes:
    buf = io.BytesIO()
    pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in cols.items()}), buf)
    return buf.getvalue()


def test_suppression_filter_covers_keymap_files(monkeypatch, con, tmp_path):
    from api.services import suppression

    tid = "11111111-1111-1111-1111-111111111111"
    base = hmac.new(b"secret", f"suppress:{tid}:".encode(), hashlib.sha256)
    h = base.copy()
    h.update(b"KUNNR=0000001000")
    monkeypatch.setattr(suppression, "_load", lambda t: {"base": base, "groups": {("KUNNR",): {h.digest(): h.hexdigest()}}})
    src = side(con, "s", "s1", "KNA1", cust(["1000", "1001"]))
    tgt = side(con, "t", "t1", "KNA1", cust(["5"]))
    c = classify(con, src, tgt, cfg([("01", False, 1, 9_999, 0)], {"0001": "01"}))
    out = kf.apply_rules_sql(con, c, CUST, {}, "e")
    path = str(tmp_path / "customer.parquet")
    kf.write_collisions(con, CUST, [(out, "s1")], path)
    name = f"staging/{tid}/_keymaps/run-1/customer.parquet"
    assert suppression.tenant_of(name) == tid
    data, counts, _t = suppression.filter_parquet(name, open(path, "rb").read())
    left = pq.read_table(io.BytesIO(data)).column("KNA1.KUNNR").to_pylist()
    assert left == ["0000001001"] and sum(counts.values()) == 1


def test_erasure_scrubs_target_key_of_the_forecast_files(monkeypatch):
    """POPIA: a subject known by a number in the target system is in the target_key column of _keymaps files, which no
    source key column carries. The erasure scan removes those rows too, and leaves other subjects alone."""
    from api.services import subject_requests as sr

    tid = "11111111-1111-1111-1111-111111111111"
    name = f"staging/{tid}/_keymaps/run-1/mapping.customer.parquet"
    t = pa.table({"KNA1.KUNNR": ["0000000001", "0000000002", "0000000003"], "target_key": ["0000009001", "0000000002", None],
                  "basis": ["rule:offset", "same_object", "none"]})
    buf = io.BytesIO()
    pq.write_table(t, buf)
    store = {name: buf.getvalue()}
    monkeypatch.setattr(sr.storage, "list_prefix", lambda b, p: [(n, len(v)) for n, v in store.items()])
    monkeypatch.setattr(sr.storage, "download_file", lambda b, n: store[n])
    monkeypatch.setattr(sr.storage, "upload_file", lambda b, n, data, ct: store.__setitem__(n, data))
    scan = sr.scan_extracts(tid, ["KUNNR=0000009001"], rewrite=True)  # the number it has in the target
    assert scan["rows"] == 1 and scan["complete"]
    left = pq.read_table(io.BytesIO(store[name])).column("KNA1.KUNNR").to_pylist()
    assert left == ["0000000002", "0000000003"]
    scan = sr.scan_extracts(tid, ["KUNNR=0000000002"], rewrite=True)  # also by its source key, as before
    assert scan["rows"] == 1
    assert pq.read_table(io.BytesIO(store[name])).column("KNA1.KUNNR").to_pylist() == ["0000000003"]
