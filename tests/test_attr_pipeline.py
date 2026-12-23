"""Lane B: the DuckDB half of the pipeline on in-memory tables (no database, no object store). The sealed-table
registration is replaced by tables of the same names; everything after it is the production code."""
import pytest

from api.services import attr_extraction as svc
from tests.attr_support import _con

U = svc.units()


@pytest.fixture
def pipe(monkeypatch):
    monkeypatch.setattr(svc, "_register", lambda *a, **k: {})
    monkeypatch.setattr(svc, "_languages", lambda s, t: ["E"])
    return lambda con: svc.targets(con, None, "t", "v", "material_master")


def test_expected_characteristics_come_from_class_usage(pipe):
    c = _con()
    assert [t["id"] for t in pipe(c) if t["kind"] == "characteristic"] == ["0000000100"]
    t = next(t for t in pipe(c) if t["kind"] == "characteristic")
    assert t["name"] == "COLOUR" and t["single"] and sorted(t["values"]) == ["BLUE", "RED"]
    # 19 objects hold it: under 20 objects
    assert [t for t in pipe(_con(held=19)) if t["kind"] == "characteristic"] == []
    # 20 of 400 is 5%: at the line, expected
    assert len([t for t in pipe(_con(held=20)) if t["kind"] == "characteristic"]) == 1
    # 20 of 401 is under 5%
    assert [t for t in pipe(_con(n_class=401, held=20)) if t["kind"] == "characteristic"] == []
    assert {t["id"] for t in pipe(c) if t["kind"] == "field"} >= {"MARA.NORMT", "MARA.BRGEW"}


def test_distinct_texts_are_parsed_once(pipe, monkeypatch):
    c = _con()
    tg = pipe(c)
    svc._build_sql_views(c, "material_master", ["E"], ["001"], None)
    svc._pairs(c, tg)
    distinct = svc._distinct(c)
    assert distinct == [("MAKT.MAKTX", "BALL VALVE RED 2,5 kg")]  # 400 objects, one text
    calls = []
    real = svc._parse_text
    monkeypatch.setattr(svc, "_parse_text", lambda *a: calls.append(a[0]) or real(*a))
    svc._parse_all(distinct, svc._index(tg), {}, U)
    assert calls == ["BALL VALVE RED 2,5 kg"]


def test_gap_is_filled_and_conflict_is_reported(pipe):
    c = _con()
    tg = pipe(c)
    svc._build_sql_views(c, "material_master", ["E"], ["001"], None)
    svc._pairs(c, tg)
    assert c.execute("SELECT COUNT(*) FROM attr_pairs WHERE existing IS NULL AND target = '0000000100'").fetchone()[0] == 100
    parsed = svc._parse_all(svc._distinct(c), svc._index(tg), {}, U)
    out = {}
    for obj, t, m in svc._merged(c, parsed, svc._index(tg), U, 0.9, {}):
        out.setdefault(obj, []).append((t["id"], m["value"], m["outcome"], m["existing_value"]))
    assert ("0000000100", "RED", "proposed", None) in out["M0350"]                 # a gap gets a proposal
    assert ("0000000100", "RED", "conflict", "BLUE") in out["M0001"]              # stored BLUE, text says RED
    assert "0000000100" not in {x[0] for x in out.get("M0002", [])}               # stored RED agrees: nothing proposed
    # a record with a unit of KG: 2,5 kg is a gap on BRGEW and is proposed as 2.5
    assert ("MARA.BRGEW", "2.5", "proposed", None) in out["M0002"]


def test_low_confidence_goes_to_review_and_high_to_proposed(pipe):
    c = _con()
    tg = pipe(c)
    svc._build_sql_views(c, "material_master", ["E"], ["001"], None)
    svc._pairs(c, tg)
    parsed = svc._parse_all(svc._distinct(c), svc._index(tg), {}, U)
    for auto, want in ((0.95, "proposed"), (0.96, "review")):  # allowed_value starts at 0.95
        got = {m["outcome"] for o, t, m in svc._merged(c, parsed, svc._index(tg), U, auto, {}) if o == "M0350" and t["id"] == "0000000100"}
        assert got == {want}, auto
    # an observed acceptance rate replaces the prior
    got = {m["outcome"] for o, t, m in svc._merged(c, parsed, svc._index(tg), U, 0.9, {("0000000100", "allowed_value"): 0.5})
           if o == "M0350" and t["id"] == "0000000100"}
    assert got == {"review"}


def test_a_field_is_not_read_from_itself(pipe):
    c = _con()
    tg = pipe(c)
    idx = svc._index(tg)
    hits = svc._parse_text("DIN 933", "MARA.NORMT", idx, {}, U)
    assert not [h for h in hits if h["target"] == "MARA.NORMT"]
    assert [h for h in svc._parse_text("DIN 933", "MAKT.MAKTX", idx, {}, U) if h["target"] == "MARA.NORMT"]


def test_lexicon_stage_uses_enabled_entries_and_validates(pipe):
    c = _con()
    tg = pipe(c)
    idx = svc._index(tg)
    lex = {"CRIMSON": [("0000000100", "RED", 0.97), ("0000000100", "NOT A CAWN VALUE", 0.99)]}
    hits = [h for h in svc._parse_text("VALVE crimson", "MAKT.MAKTX", idx, lex, U) if h["method"] == "lexicon"]
    assert [(h["value"], h["conf"]) for h in hits] == [("RED", 0.97)]
    assert "VALVE crimson"[hits[0]["start"]:hits[0]["end"]] == "crimson"


class _Rec:
    """A session that records statements."""

    def __init__(self, rows=None):
        self.calls, self.rows = [], rows or {}

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params))
        return self

    def fetchone(self):
        return self.rows.get("one")

    def scalar(self):
        return self.rows.get("scalar")


def test_mined_entry_needs_support_and_agreement_in_duckdb(pipe):
    # 400 materials: 300 hold a value and all their texts carry the token VALVE; only RED / BLUE vary
    c = _con(extra_text=lambda i: "VALVE SS316 " + ("ODD" if i in (2, 3) else ""))
    pipe(c)
    rec = _Rec()
    n = svc.mine_lexicon(c, rec, "t", "v", "material_master")
    got = {p["tok"]: p for _s, p in rec.calls if p and "tok" in p}
    # RED on 299 of 300 objects (M0001 holds BLUE): 99.7% agreement, support 300: both tokens are entries
    assert n == len(got) and got["VALVE"]["v"] == "RED" and got["VALVE"]["s"] == 300 and got["VALVE"]["c"] >= 0.99
    assert "ODD" not in got  # two objects: under 20


def test_bulk_accept_needs_the_gate(monkeypatch):
    from api.services import rule_gate

    seen = []

    def require(session, tenant_id, cand):
        seen.append(cand)
        raise rule_gate.GateRequired({"id": "r1", "status": "open", "source": cand.source})

    monkeypatch.setattr(rule_gate, "require", require)
    rec = _Rec({"one": ("material_master", "attrs/t/r/proposals.parquet", "abc")})
    with pytest.raises(rule_gate.GateRequired) as e:
        svc.accept_bulk(rec, "t", "run-1", "0000000100", "allowed_value", None)
    c = seen[0]
    assert c.source == "extractor" and c.source_ref == "run-1:0000000100:allowed_value" and c.module == "material_master"
    assert c.body["artefact_sha256"] == "abc" and e.value.review["source"] == "extractor"
    assert not [s for s, _p in rec.calls if "remediation" in s]  # nothing was drafted


def test_remediation_item_carries_a_characteristic_key():
    r = {"target_kind": "characteristic", "target": "0000000100", "object_key": "M0350", "span_text": "RED", "method": "lexicon",
         "confidence": 0.97, "existing_value": None, "unit": None}
    it = svc.remediation_item("material_master", r, "RED")
    assert it["proposal_source"] == "attribute_extraction" and it["field"] == "AUSP.ATWRT"
    assert it["record_key"] == "OBJEK=M0350|ATINN=0000000100|KLART=001" and it["check_id"] == "ATTR:0000000100" and it["confidence"] == "high"
    f = svc.remediation_item("material_master", {**r, "target_kind": "field", "target": "MARA.NORMT"}, "DIN 933")
    assert f["field"] == "MARA.NORMT" and f["record_key"] == "MATNR=M0350" and f["grain"] == "MARA"


def test_item_and_load_path_can_carry_a_characteristic_key():
    """The open item of spec 6.8: the existing Migration Cockpit sheet builder keys an AUSP row from the record key."""
    from api.services import remediation

    class Dict:
        def keys(self, table):
            return ["MANDT", "OBJEK", "ATINN", "ATZHL", "MAFID", "KLART", "ADZHL"]

    it = svc.remediation_item("material_master", {"target_kind": "characteristic", "target": "0000000100", "object_key": "M0350",
                                                  "span_text": None, "method": "lexicon", "confidence": 0.9, "unit": None}, "RED")
    sheets = remediation.cockpit_sheets([it], Dict())
    row = sheets["AUSP"].iloc[0].to_dict()
    assert row == {"OBJEK": "M0350", "ATINN": "0000000100", "KLART": "001", "ATWRT": "RED"}


def test_run_without_classification_tables_is_409_names_the_tables(monkeypatch):
    from api.services import snapshot_store

    monkeypatch.setattr(snapshot_store, "current_objects", lambda *a, **k: {"MARA": {}, "MAKT": {}, "CABN": {}, "AUSP": {}})
    with pytest.raises(svc.MissingTables) as e:
        svc._register(None, None, "t", "v", "material_master")
    assert e.value.names == ["CAWN", "KSSK", "KLAH", "INOB"]
