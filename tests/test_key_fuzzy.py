"""Scoring of colliding numbers by the match engine (docs/phase2/W6-closeout-spec.md section 5), no Postgres.

Real DuckDB over in-memory tables; the match rules come from a fake session. Nothing here can reach a model: the
forecast scores with ``merge_explain.explain_pair`` and never passes it a semantic scorer."""
from __future__ import annotations

from types import SimpleNamespace

import pyarrow.parquet as pq
import pytest

from api.config import settings
from api.services import key_forecast as kf
from tests.test_key_forecast import CUST, cfg, classify, con, cust, side  # noqa: F401  (con is a fixture)

NAME = {"field": "NAME1", "match_type": "fuzzy", "weight": 100, "threshold": 0.8}


class _Session:
    def __init__(self, rules):
        self.rules, self.queries = rules, 0

    def execute(self, stmt, params=None):
        self.queries += 1
        return [SimpleNamespace(_mapping=r) for r in self.rules if r["match_type"] != "semantic"]  # the query's own filter


def run(con, names_src, names_tgt, rules=(NAME,), cap=100, flag=True, evidence=None):
    n = len(names_src)
    keys = [str(1000 + i) for i in range(n)]
    src = side(con, "s", "s1", "KNA1", cust(keys, names_src, city=[f"CITY{i}" for i in range(n)]))
    tgt = side(con, "t", "t1", "KNA1", cust(keys, names_tgt, city=["ELSEWHERE"] * n))
    fn = kf._fuzzy_fn(_Session(list(rules)), "t", CUST, 10) if flag else None
    c = classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}), evidence=evidence,
                 fuzzy_fn=fn, fuzzy_cap=cap)
    return c, {r[0]: r[1:] for r in con.execute(f"SELECT k, class, evidence, score, fz_review FROM {c.table} ORDER BY k").fetchall()}


def test_bands_decide_the_class(con):
    c, got = run(con, ["ACME TRADING LTD", "ACME TRADING", "ZZZ"], ["ACME TRADING LTD.", "ACME TRADE CO", "QQQQQ"])
    same, between, far = got["0000001000"], got["0000001001"], got["0000001002"]
    assert same[:2] == ("same_object", "fuzzy_score") and same[2] >= 0.95
    assert between[:2] == ("different_object", "fuzzy_score") and 0.30 <= between[2] < 0.95 and between[3] is True
    assert far[:2] == ("different_object", "fuzzy_score") and far[2] < 0.30 and far[3] is False
    assert c.coverage["fuzzy_not_scored"] == 0 and c.coverage["fuzzy_unavailable"] == 0


def test_between_is_marked_needs_decision_in_the_file(con, tmp_path):
    c, _ = run(con, ["ACME TRADING", "ZZZ"], ["ACME TRADE CO", "QQQQQ"])
    out = kf.apply_rules_sql(con, c, CUST, {"0001": {"strategy": "offset", "params": {"offset": 10_000}}}, "n")
    p = str(tmp_path / "c.parquet")
    kf.write_collisions(con, CUST, [(out, "s1")], p)
    rows = {r["KNA1.KUNNR"]: r for r in pq.read_table(p).to_pylist()}
    assert rows["0000001000"]["needs_decision"] is True and rows["0000001000"]["score"] is not None
    assert rows["0000001001"]["needs_decision"] is False      # dismissed by the engine, and a rule covers it


def test_golden_evidence_is_never_scored(con):
    ev = lambda con_, view, sid: ([("0000001000", "different_object", "pair_constraint")], [])  # noqa: E731
    c, got = run(con, ["ACME TRADING LTD", "ZZZ"], ["ACME TRADING LTD.", "QQQQQ"], evidence=ev)
    assert got["0000001000"][1] == "pair_constraint" and got["0000001000"][2] is None
    assert got["0000001001"][1] == "fuzzy_score"


def test_cap_is_honoured_in_key_order_and_counted(con):
    c, got = run(con, ["A1", "A2", "A3"], ["B1", "B2", "B3"], cap=2)
    assert [k for k, v in got.items() if v[1] == "fuzzy_score"] == ["0000001000", "0000001001"]
    assert got["0000001002"][1] == "identity_fields" and got["0000001002"][0] == "different_object"   # Wave 2 class stands
    assert c.coverage["fuzzy_not_scored"] == 1


def test_no_usable_rules_is_unavailable_and_keeps_wave_2(con):
    for rules in ((), ({**NAME, "match_type": "semantic"},), ({**NAME, "field": "NO_SUCH_FIELD"},)):
        c, got = run(con, ["ACME TRADING LTD"], ["ACME TRADING LTD."], rules=rules)
        assert got["0000001000"][:2] == ("different_object", "identity_fields")
        assert c.coverage["fuzzy_unavailable"] == 1 and c.coverage["fuzzy_not_scored"] == 0


def test_flag_off_gives_the_wave_2_classes(con):
    c, got = run(con, ["ACME TRADING LTD"], ["ACME TRADING LTD."], flag=False)
    assert got["0000001000"][:2] == ("different_object", "identity_fields") and got["0000001000"][2] is None


def test_rules_are_read_once_not_per_pair(con):
    sess = _Session([NAME])
    names = [f"NAME NUMBER {i}" for i in range(30)]
    keys = [str(1000 + i) for i in range(30)]
    src = side(con, "s", "s1", "KNA1", cust(keys, names, city=["A"] * 30))
    tgt = side(con, "t", "t1", "KNA1", cust(keys, names, city=["B"] * 30))
    classify(con, src, tgt, cfg([("01", False, 1, 99_999, 0)], {"0001": "01"}), fuzzy_fn=kf._fuzzy_fn(sess, "t", CUST, 10), fuzzy_cap=100)
    assert sess.queries == 1


def test_same_inputs_give_the_same_file(con, tmp_path):
    files = []
    for n in range(2):
        c, _ = run(con, ["ACME TRADING LTD", "ACME TRADING", "ZZZ"], ["ACME TRADING LTD.", "ACME TRADE CO", "QQQQQ"])
        out = kf.apply_rules_sql(con, c, CUST, {"0001": {"strategy": "offset", "params": {"offset": 10_000}}}, f"d{n}")
        p = str(tmp_path / f"c{n}.parquet")
        kf.write_collisions(con, CUST, [(out, "s1")], p)
        files.append(p)
    assert pq.read_table(files[0]).equals(pq.read_table(files[1]))
    assert open(files[0], "rb").read() == open(files[1], "rb").read()


def test_old_collision_files_without_score_are_listed(monkeypatch, tmp_path):
    """collisions_page reads a file written before Wave 6 (no score column): score is None."""
    import pyarrow as pa
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'fs'}")
    monkeypatch.setattr(settings, "minio_bucket_uploads", "uploads")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    d = tmp_path / "fs" / "uploads" / "p"
    d.mkdir(parents=True)
    t = {"KNA1.KUNNR": ["1"], "source_system_id": ["s"], "group_value": ["0001"], "class": ["different_object"], "target_key": ["1"],
         "evidence": ["none"], "fields_compared": [1], "fields_equal": [0], "range_state": ["unresolved"],
         "reached_in_months": [None], "strategy": [None], "proposed_target_key": [None], "needs_decision": [True]}
    pq.write_table(pa.table(t, schema=pa.schema([(k, pa.float64() if k == "reached_in_months" else
                                                  pa.int32() if k.startswith("fields") else pa.bool_() if k == "needs_decision"
                                                  else pa.string()) for k in t])), d / "customer.parquet")
    run_row = SimpleNamespace(status="done", result_prefix="p/", scenario_id="x")
    monkeypatch.setattr(kf, "_run_row", lambda *a, **k: run_row)

    class S:
        def execute(self, *a, **k):
            return []
    page = kf.collisions_page(S(), "t", "r", "customer", cls=None, group=None, needs_decision=None, limit=10, after=None)
    assert page["items"][0]["score"] is None and page["items"][0]["needs_decision"] is True
