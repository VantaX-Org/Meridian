"""Rule mining from steward fixes: the original null / invalid_value kinds, and the share-based kinds
(trim, case, spaces, zero padding, prefix, value map) with their confidence."""
from datetime import datetime, timedelta, timezone

from api.services import fix_mining as fm
from checks import auto_fix
from checks.runner import REGISTRY

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
F = "MARA.MATNR"


def _edits(pairs, field=F, module="material", prefix="K"):
    return [{"module": module, "field": field, "proposed_value": n, "current_value": o, "record_key": f"{prefix}{i}",
             "updated_at": T0 + timedelta(minutes=i), "who": "steward"} for i, (o, n) in enumerate(pairs)]


def _by_pattern(found):
    return {c["evidence"]["pattern"]: c for c in found if c["kind"] == "format"}


# ── original kinds stay as they were ────────────────────────────────────────────────────────────────────────────

def test_null_kind_needs_every_old_value_blank():
    found = fm.candidates(_edits([(None, "X")] * 3 + [("", "X"), ("  ", "X")]), 5)
    assert [(c["kind"], c["confidence"], c["support_rows"]) for c in found] == [("null", 1.0, 5)]
    assert found[0]["body"]["check_class"] == "null_check" and found[0]["body"]["fix_value"] == "X"


def test_invalid_value_kind_needs_one_shared_old_value():
    found = fm.candidates(_edits([("N/A", "UNKNOWN")] * 6), 5)
    assert [c["kind"] for c in found] == ["invalid_value"]
    assert found[0]["body"]["pattern"] == "^(?!N/A$)" and found[0]["confidence"] == 1.0
    assert fm.candidates(_edits([("N/A", "U")] * 3 + [("TBD", "U")] * 3), 5) == []  # mixed old values, same new


def test_below_min_records_proposes_nothing():
    assert fm.candidates(_edits([("a ", "a")] * 4), 5) == []


def test_first_fix_per_record_counts_once():
    ed = _edits([("N/A", "U")] * 5)
    assert len(fm.candidates(ed + [dict(e, updated_at=T0 + timedelta(days=1)) for e in ed], 6)) == 0


# ── format kinds ────────────────────────────────────────────────────────────────────────────────────────────────

def test_trim_is_mined_with_share_and_confidence():
    pairs = [(f" A{i} ", f"A{i}") for i in range(30)]
    f = _by_pattern(fm.candidates(_edits(pairs), 25))["trim"]
    assert f["confidence"] == 1.0 and f["support_rows"] == 30
    assert f["body"]["auto_fix"] == {"steps": [{"op": "strip"}], "confidence": "high"}


def test_share_below_one_is_kept_and_reported():
    pairs = [(f" A{i}", f"A{i}") for i in range(48)] + [(" B", "C"), (" D", "E")]
    f = _by_pattern(fm.candidates(_edits(pairs), 25))["trim"]
    assert f["confidence"] == 0.96 and f["evidence"]["flagged"] == 50 and f["evidence"]["fixed_as_rule"] == 48
    assert f["body"]["auto_fix"]["confidence"] == "medium"


def test_share_under_threshold_proposes_nothing():
    pairs = [(f" A{i}", f"A{i}") for i in range(30)] + [(f" B{i}", f"C{i}") for i in range(10)]  # 75%
    assert "trim" not in _by_pattern(fm.candidates(_edits(pairs), 25))


def test_case_and_spaces_kinds():
    up = _by_pattern(fm.candidates(_edits([(f"ab{i}", f"AB{i}") for i in range(30)]), 25))
    assert up["upper"]["body"]["auto_fix"]["steps"] == [{"op": "upper"}]
    lo = _by_pattern(fm.candidates(_edits([(f"AB{i}", f"ab{i}") for i in range(30)]), 25))
    assert lo["lower"]["body"]["auto_fix"]["steps"] == [{"op": "lower"}]
    sp = _by_pattern(fm.candidates(_edits([(f"a  b{i}", f"a b{i}") for i in range(30)]), 25))
    assert sp["spaces"]["body"]["auto_fix"]["steps"] == [{"op": "collapse_spaces"}]


def test_zero_padding_to_one_width():
    pairs = [(str(i + 1), str(i + 1).zfill(10)) for i in range(30)]
    f = _by_pattern(fm.candidates(_edits(pairs), 25))["pad_zeros"]
    assert f["body"]["pattern"] == r"^\d{10}$"
    assert f["body"]["auto_fix"]["steps"] == [{"op": "pad_left", "width": 10, "char": "0"}]


def test_constant_prefix():
    pairs = [(f"{i:04d}", f"KMT_{i:04d}") for i in range(30)]
    f = _by_pattern(fm.candidates(_edits(pairs), 25))["prefix"]
    assert f["body"]["pattern"] == "^KMT_" and f["evidence"]["share"] == 1.0
    assert f["body"]["auto_fix"]["steps"] == [{"op": "regex_replace", "pattern": "^", "repl": "KMT_"}]


def test_mixed_prefixes_below_share_propose_nothing():
    pairs = [(f"{i:04d}", f"KMT_{i:04d}") for i in range(20)] + [(f"{i:04d}", f"ZZ_{i:04d}") for i in range(20, 40)]
    assert "prefix" not in _by_pattern(fm.candidates(_edits(pairs), 15))


def test_blank_old_values_are_not_a_format():
    assert _by_pattern(fm.candidates(_edits([(None, f"V{i}") for i in range(30)]), 25)) == {}


def _rule_for(f, field=F):
    return {"id": "LR-T", "module": "material", "severity": "medium", **f["body"], "field": field}


def test_mined_bodies_are_valid_rules_and_the_fix_does_the_work():
    cases = [(" a ", "a", "trim"), ("ab", "AB", "upper"), ("AB", "ab", "lower"), ("a  b", "a b", "spaces"),
             ("7", "0000000007", "pad_zeros"), ("0007", "KMT_0007", "prefix")]
    for old, new, name in cases:
        pairs = [(old, new)] * 30
        if name == "pad_zeros":
            pairs = [(str(i + 1), str(i + 1).zfill(10)) for i in range(30)]
        f = _by_pattern(fm.candidates(_edits(pairs), 25))[name]
        rule = _rule_for(f)
        assert auto_fix.validate_auto_fix(rule) == [], name
        assert rule["check_class"] in REGISTRY
        old0, new0 = pairs[0]
        assert auto_fix.propose(rule, {F: old0}, {}) is not None
        assert auto_fix.propose(rule, {F: old0}, {})[0] == new0, name


def test_mined_pattern_passes_the_fixed_value_and_fails_the_old():
    import re
    pairs = [(f" A{i} ", f"A{i}") for i in range(30)]
    pat = _by_pattern(fm.candidates(_edits(pairs), 25))["trim"]["body"]["pattern"]
    assert re.match(pat, "A1") and not re.match(pat, " A1 ") and not re.match(pat, "A1 ")


# ── value map ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_value_map_below_one_carries_share_as_confidence():
    pairs = [("PCS", "EA")] * 17 + [("PCS", "ST")] * 3 + [("KGS", "KG")] * 5
    found = fm.candidates(_edits(pairs, field="MARA.MEINS"), 5)
    pcs = next(c for c in found if c["evidence"]["invalid_value"] == "PCS")
    assert pcs["kind"] == "invalid_value" and pcs["evidence"]["pattern"] == "value_map" and pcs["confidence"] == 0.85
    assert pcs["support_rows"] == 17 and pcs["evidence"]["edits_of_value"] == 20
    assert pcs["body"]["fix_value"] == "EA" and pcs["body"]["pattern"] == "^(?!PCS$)"
    kgs = next(c for c in found if c["evidence"]["invalid_value"] == "KGS")  # unanimous: the exact proposal stands
    assert kgs["confidence"] == 1.0 and kgs["evidence"]["pattern"] == "same invalid value"
    assert len(found) == 2


def test_value_map_under_threshold_proposes_nothing():
    pairs = [("PCS", "EA")] * 10 + [("PCS", "ST")] * 10
    assert [c for c in fm.candidates(_edits(pairs), 5) if c["evidence"].get("pattern") == "value_map"] == []


def test_value_map_does_not_repeat_an_exact_invalid_value_proposal():
    found = fm.candidates(_edits([("N/A", "U")] * 6), 5)
    assert [c["evidence"].get("pattern") for c in found] == ["same invalid value"]


def test_value_map_replaces_the_exact_proposal_when_other_edits_disagree():
    found = fm.candidates(_edits([("PCS", "EA")] * 17 + [("PCS", "ST")] * 3), 5)
    assert [(c["evidence"]["pattern"], c["confidence"]) for c in found] == [("value_map", 0.85)]


def test_fingerprints_are_stable_and_distinct():
    pairs = [(f" A{i} ", f"A{i}") for i in range(30)] + [("PCS", "EA")] * 30
    a = fm.candidates(_edits(pairs), 25)
    b = fm.candidates(_edits(pairs), 25)
    assert [c["fingerprint"] for c in a] == [c["fingerprint"] for c in b]
    assert len({c["fingerprint"] for c in a}) == len(a)


def test_mine_writes_confidence_and_stays_pending(monkeypatch):
    calls = []

    class Res:
        def __init__(self, rows=None, one=None):
            self._rows, self._one = rows or [], one

        def mappings(self):
            return self

        def all(self):
            return self._rows

        def fetchone(self):
            return self._one

    class Sess:
        def execute(self, stmt, params=None):
            sql = str(stmt)
            if "FROM remediation_items" in sql:
                return Res(rows=_edits([(f" A{i} ", f"A{i}") for i in range(30)]))
            calls.append(params)
            return Res(one=("pid", True))

    out = fm.mine(Sess(), "t1", min_records=25)
    assert out["proposed"] == 1 and calls[0]["k"] == "format" and calls[0]["c"] == 1.0
