"""Record contracts without a database (docs/phase2/W5-scale-aletheia-spec.md section 7): the term, the compiled clauses,
the refusals, and the changed-record read and judgement over in-memory Arrow under real DuckDB."""
from __future__ import annotations

import pandas as pd
import pyarrow as pa
import pytest

from api.services import record_contracts as rc
from sap.ddic import get_dictionary
from tests import test_replay_support as sup

D = get_dictionary("s4hana")
CID = "12345678-aaaa-bbbb-cccc-1234567890ab"


def term(*clauses, **more):
    return {"module": "material_master", "clauses": list(clauses), **more}


def test_field_clauses_compile_to_existing_check_classes():
    t = term({"id": "c1", "rule": "MM013"}, {"id": "c2", "field": "MARA.MATKL", "mandatory": True},
             {"id": "c3", "field": "MARA.MTART", "allowed_values": ["FERT", "HALB"]},
             {"id": "c4", "field": "MARA.MEINS", "format": "^[A-Z0-9]{1,3}$"})
    assert rc.validate(t, D) == []
    out = {c["_clause"]["id"]: c for c in rc.compile_clauses({"id": CID, "record_contract": t}, D, {})}
    assert out["c1"]["id"] == "MM013" and out["c1"]["check_class"] == "domain_value_check"
    assert (out["c2"]["id"], out["c2"]["check_class"], out["c2"]["field"]) == ("CT-12345678-c2", "null_check", "MARA.MATKL")
    assert out["c3"]["check_class"] == "domain_value_check" and out["c3"]["allowed_values"] == ["FERT", "HALB"]
    assert out["c4"]["check_class"] == "regex_check" and out["c4"]["pattern"] == "^[A-Z0-9]{1,3}$"
    from checks.runner import REGISTRY
    assert all(c["check_class"] in REGISTRY for c in out.values())


def test_applies_when_scopes_the_clauses_of_its_table_only():
    t = term({"id": "c2", "field": "MARA.MATKL", "mandatory": True}, {"id": "c9", "field": "MARC.WERKS", "mandatory": True},
             applies_when={"MARA.MTART": ["FERT"]})
    out = {c["_clause"]["id"]: c for c in rc.compile_clauses({"id": CID, "record_contract": t}, D, {})}
    assert out["c2"]["applies_when"] == {"MARA.MTART": ["FERT"]} and "applies_when" not in out["c9"]


def test_a_rule_the_tenant_switched_off_judges_nothing():
    t = term({"id": "c1", "rule": "MM013"})
    (c,) = rc.compile_clauses({"id": CID, "record_contract": t}, D, {"MM013": {"enabled": False}})
    assert c["_clause"]["disabled"] is True and "check_class" not in c


def test_cross_record_and_cross_table_rules_are_refused():
    for rid in ("MM138", "MM216"):  # uniqueness, and an exists check against CEPC
        errors = rc.validate(term({"id": "c1", "rule": rid}), D)
        assert errors == [f"Clause c1: {rc.CROSS_RECORD}"]
    assert rc.CROSS_RECORD == ("This rule compares records with each other or across tables, so it is judged in a full run, "
                               "not per changed record.")


@pytest.mark.parametrize("bad,why", [
    ({"id": "c1", "field": "MARA.NOPE", "mandatory": True}, "not a field of the data dictionary"),
    ({"id": "c1", "field": "MARA.MATKL"}, "exactly one of mandatory"),
    ({"id": "c1", "field": "MARA.MATKL", "format": "(["}, "not a valid pattern"),
    ({"id": "c1", "rule": "NOPE999"}, "not a shipped or tenant rule"),
    ({"id": "c1", "no_delete": True, "table": "NOPE"}, "no_delete needs table"),
    ({"id": "c1", "field": "MARA.MATKL", "mandatory": True, "rule": "MM013"}, "exactly one of rule"),
])
def test_bad_clauses_are_refused_with_a_sentence(bad, why):
    (e,) = rc.validate(term(bad), D)
    assert why in e


def test_term_level_errors():
    ok = {"id": "c1", "field": "MARA.MATKL", "mandatory": True}
    assert rc.validate(term(ok, {**ok}), D) == ["Clause id c1 is used twice."]
    assert rc.validate(term(ok, stream={"max_changed_pct": 120}), D) == ["stream.max_changed_pct must be a number from 0 to 100."]
    assert rc.validate(term(ok, tolerance={"max_violations": -1}), D)
    assert rc.validate(term(ok, on_breach=["shout"]), D)
    assert rc.validate(term(ok, applies_when={"MARA.MTART": ["FERT"], "MARC.WERKS": ["1000"]}), D)
    assert rc.validate({"clauses": []}, D) and rc.validate("x", D)
    assert rc.validate(term(ok, schema={"frozen": True}, stream={"max_changed": 10, "max_deleted": 0}, tolerance={"max_violations": 3},
                            on_breach=["notify", "exception"]), D) == []


# ── reading and judging changed records ─────────────────────────────────────────────────────────────────────────

def _tables(rows_now, delta):
    """The sealed MARA table and its delta set as the columnar engine reads them."""
    cols = ("MARA.MATNR", "MARA.MATKL", "MARA.MTART", "MARA.LVORM")
    table = pa.table({c: [r[i] for r in rows_now] for i, c in enumerate(cols)})
    d = pa.table({"MATNR": [k for k, _ in delta], "record_key": [f"MATNR={k}" for k, _ in delta], "op": [o for _, o in delta],
                  "hash_before": ["a"] * len(delta), "hash_after": ["b"] * len(delta)})
    return {("table", "MARA"): table, ("delta", "MARA"): d}


def _read(monkeypatch, tables, columns, batch=200_000):
    sup.fake_snapshot(monkeypatch, tables)
    from api.services import columnar
    with columnar.connect() as con:
        return list(rc.changed_rows(con, None, "t", "v", "MARA", columns, batch))


def test_only_changed_rows_are_read_with_op_and_key(monkeypatch):
    rows = [("M1", "", "FERT", ""), ("M2", "G1", "FERT", ""), ("M3", "", "HALB", ""), ("M4", "", "FERT", "")]
    tables = _tables(rows, [("M1", "U"), ("M3", "I"), ("M4", "D")])  # M2 unchanged; M4 deleted (not read as a row)
    (df,) = _read(monkeypatch, tables, ["MARA.MATKL", "MARA.MTART"])
    assert sorted(df["record_key"]) == ["MATNR=M1", "MATNR=M3"]
    assert dict(zip(df["record_key"], df["op"])) == {"MATNR=M1": "U", "MATNR=M3": "I"}
    assert "MARA.MATNR" in df.columns and "MARA.MATKL" in df.columns


def test_batches_are_bounded(monkeypatch):
    rows = [(f"M{i:03d}", "", "FERT", "") for i in range(25)]
    tables = _tables(rows, [(r[0], "U") for r in rows])
    frames = _read(monkeypatch, tables, ["MARA.MATKL"], batch=10)
    assert [len(f) for f in frames] and max(len(f) for f in frames) <= 10 and sum(len(f) for f in frames) == 25


def test_judging_a_batch_names_failing_changed_records_only(monkeypatch):
    rows = [("M1", "", "FERT", ""), ("M2", "", "FERT", ""), ("M3", "G", "FERT", "")]
    tables = _tables(rows, [("M1", "U"), ("M3", "U")])  # M2 would fail but did not change
    (df,) = _read(monkeypatch, tables, ["MARA.MATKL", "MARA.MTART"])
    t = term({"id": "c2", "field": "MARA.MATKL", "mandatory": True})
    (rule,) = rc.compile_clauses({"id": CID, "record_contract": t}, D, {})
    run, done = rc._Run(10), []
    rc._judge_frame(df, "MARA", [rule], D, run, {}, "material_master", done)
    assert run.counts == {"c2": 1} and [r["k"] for r in run.rows] == ["MATNR=M1"] and run.rows[0]["op"] == "U"
    clause, keys, complete, failing = done[0]
    assert clause == "c2" and complete and failing == {"MATNR=M1"} and sorted(keys) == ["MATNR=M1", "MATNR=M3"]


def test_stored_rows_are_capped_and_counts_stay_exact():
    run = rc._Run(2)
    for i in range(5):
        run.add("c1", f"MATNR={i}", "U", "MARA.MATKL", {}, "MARA")
    assert run.counts == {"c1": 5} and run.stored == 2 and len(run.rows) == 2


def test_sensitive_values_are_masked_in_violation_rows(monkeypatch):
    # LFA1.NAME1 is personal data: the engine keeps MASKED, never the value
    from checks.base import MASKED
    df = pd.DataFrame({"LFA1.LIFNR": ["V1", "V2"], "LFA1.NAME1": ["", "Acme"], "op": ["U", "U"],
                       "record_key": ["LIFNR=V1", "LIFNR=V2"]}).astype("string")
    t = term({"id": "c1", "field": "LFA1.NAME1", "mandatory": True})
    (rule,) = rc.compile_clauses({"id": CID, "record_contract": t}, D, {})
    run = rc._Run(10)
    rc._judge_frame(df, "LFA1", [rule], D, run, {}, "business_partner", [])
    assert [r["k"] for r in run.rows] == ["LIFNR=V1"]
    assert all(v in ("", MASKED) for v in run.rows[0]["vals"].values())


def test_readings_are_sentences():
    assert rc.reading({"id": "c", "no_delete": True, "table": "MARA"}) == "A record of MARA must not be deleted."
    assert rc.reading({"id": "c", "field": "MARA.MATKL", "mandatory": True}) == "MARA.MATKL must not be empty."


def test_stream_terms_compare_the_limit_with_the_change_log():
    class S:
        def execute(self, *_a, **_k):
            class R:
                @staticmethod
                def fetchall():
                    return [("MARA", 10, 30, 5, 100)]  # 45 changed of 100 rows, 5 deleted
            return R()
    c = {"record_contract": term({"id": "c1", "field": "MARA.MATKL", "mandatory": True},
                                 stream={"max_changed": 40, "max_changed_pct": 50, "max_deleted": 0})}
    got = {t["term"]: t["actual"] for t in rc.stream_terms(S(), "t", "v", c)}
    assert got == {"max_changed": 45, "max_deleted": 5}  # 45% is within 50%
