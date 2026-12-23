"""Intent check: the rule read back in words and the real records that test it (docs/phase2/W5 section 5), no database."""
import pandas as pd
import pytest

from api.services import rule_authoring as ra
from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")


def _r(cls, **kw):
    return {"id": "X1", "module": "accounts_payable", "check_class": cls, "severity": "high", "dimension": "validity",
            "message": "m", **kw}


GOLDEN = [
    (_r("null_check", field="LFA1.LAND1"), "Flags a record when Country Key (LFA1.LAND1) is empty."),
    (_r("domain_value_check", field="LFA1.KTOKK", allowed_values=["KRED", "LIEF"]),
     "Flags a record when Vendor account group (LFA1.KTOKK) is not one of the allowed values: KRED or LIEF."),
    (_r("regex_check", field="LFA1.STCD1", pattern="^[0-9]{10}$"),
     "Flags a record when Tax Number 1 (LFA1.STCD1) does not match the pattern ^[0-9]{10}$."),
    (_r("referential_check", field="LFA1.LAND1", reference_table="T005"),
     "Flags a record when Country Key (LFA1.LAND1) does not exist in T005."),
    (_r("freshness_check", field="LFA1.ERDAT", max_age_hours=48, time_field="LFA1.ERDAT"),
     "Flags a record when Date on which the Record Was Created (LFA1.ERDAT) is older than 48 hours."),
    (_r("uniqueness_check", field="LFA1.STCD1"), "Flags a record when Tax Number 1 (LFA1.STCD1) repeats on another record."),
]


@pytest.mark.parametrize("rule,want", GOLDEN, ids=[g[0]["check_class"] for g in GOLDEN])
def test_paraphrase_per_check_class(rule, want):
    out = ra.paraphrase(rule, D)
    assert out["text"].startswith(want) and out["parts"][0]["kind"] == "condition"
    assert out["parts"][0]["text"] == want and out["complete"] is True


def test_untemplated_class_or_expression_is_not_complete():
    assert ra.paraphrase(_r("hierarchy_check", field="LFA1.LIFNR"), D)["complete"] is False
    out = ra.paraphrase(_r("cross_field_check", fields=["LFA1.LAND1"], fail_when="`LFA1.LAND1` == ''"), D)
    assert out["complete"] is False and "`LFA1.LAND1` == ''" in out["text"]
    assert ra.paraphrase(_r("null_check", field="LFA1.LAND1", surprise_key=1), D)["complete"] is False


def test_paraphrase_renders_applies_when_and_population():
    rule = _r("null_check", field="LFA1.LAND1", applies_when={"LFA1.KTOKK": ["KRED", "LIEF"], "LFA1.SPERR": {"blank": True}})
    out = ra.paraphrase(rule, D)
    kinds = [p["kind"] for p in out["parts"]]
    assert kinds == ["condition", "scope", "population"] and out["complete"] is True
    assert "Only for records where Vendor account group (LFA1.KTOKK) is KRED or LIEF" in out["text"]
    assert "Central posting block (LFA1.SPERR) is empty" in out["text"]
    assert "flagged for deletion" in out["parts"][2]["text"]  # the SAP-standard population exclusion, in words


def _frames(n=40, blank_every=4):
    df = pd.DataFrame({"LFA1.LIFNR": [f"{i:08d}" for i in range(n)],
                       "LFA1.LAND1": ["" if i % blank_every == 0 else "ZA" for i in range(n)],
                       "LFA1.KTOKK": ["KRED" if i % 5 else "LIEF" for i in range(n)]})
    return TableFrames({"LFA1": df}, D)


def _state(rule, frames, key):
    cap = {}
    _, res = run_rule({**rule, "_capture": cap}, frames)
    keys = cap["scoped"]["LFA1.LIFNR"].tolist()
    i = keys.index(key.split("=")[1]) if key.split("=")[1] in keys else None
    return None if i is None else bool(cap["check"].evaluation.failing.iloc[i])


def test_build_tests_kinds_and_counts():
    rule = _r("null_check", field="LFA1.LAND1", applies_when={"LFA1.KTOKK": ["KRED"]})
    f = _frames()
    tests = ra.build_tests(rule, f, per_side=3, seed=11)
    by = {k: [t for t in tests if t["kind"] == k] for k in ("real_fail", "real_pass", "out_of_scope", "derived_fail")}
    assert (len(by["real_fail"]), len(by["real_pass"]), len(by["out_of_scope"]), len(by["derived_fail"])) == (3, 3, 2, 0)
    for t in by["real_fail"]:
        assert t["actual"] == "fail" and _state(rule, f, t["record_key"]) is True
    for t in by["real_pass"]:
        assert t["actual"] == "pass" and _state(rule, f, t["record_key"]) is False
        assert t["field_values"]["LFA1.LAND1"] == "ZA"  # a filled judged field is preferred
    for t in by["out_of_scope"]:
        assert t["actual"] == "out_of_scope" and _state(rule, f, t["record_key"]) is None
    assert ra.build_tests(rule, f, per_side=3, seed=11) == tests  # the seed fixes the choice
    assert all(len(t["input_digest"]) == 64 for t in tests)


def test_derived_fail_only_when_no_real_fail_and_only_two_classes():
    clean = _frames(blank_every=10_000_000)  # only record 0 is blank ...
    clean.frames["LFA1"]["LFA1.LAND1"] = "ZA"  # ... and now none is
    null_rule = _r("null_check", field="LFA1.LAND1")
    tests = ra.build_tests(null_rule, clean, per_side=2, seed=1)
    derived = [t for t in tests if t["kind"] == "derived_fail"]
    assert [t["kind"] for t in tests].count("real_fail") == 0 and len(derived) == 2
    assert derived[0]["actual"] == "fail" and derived[0]["field_values"]["LFA1.LAND1"] == ""
    assert derived[0]["change_note"] == "LFA1.LAND1 was emptied"
    # the mutated record really fails the rule
    one = pd.DataFrame({"LFA1.LIFNR": ["1"], "LFA1.LAND1": [""]})
    assert run_rule(null_rule, TableFrames({"LFA1": one}, D))[1].affected_count == 1
    # another class with no failing record gets no derived test
    regex = _r("regex_check", field="LFA1.LAND1", pattern="^[A-Z]{2}$")
    assert not [t for t in ra.build_tests(regex, clean, per_side=2, seed=1) if t["kind"] == "derived_fail"]
    dom = _r("domain_value_check", field="LFA1.LAND1", allowed_values=["ZA"])
    assert ra.mutate(dom, {"LFA1.LAND1": "ZA"}) == ({"LFA1.LAND1": "<not in the list>"},
                                                    "LFA1.LAND1 was set to a value that is not in the list")
    assert ra.mutate(regex, {"LFA1.LAND1": "ZA"}) is None


def test_replay_tests_flags_a_flipped_outcome_and_a_missing_record():
    rule = _r("null_check", field="LFA1.LAND1")
    f = _frames()
    tests = [dict(t, id=str(i), expected=t["actual"]) for i, t in enumerate(ra.build_tests(rule, f, per_side=2, seed=3))]
    assert all(r["ok"] for r in ra.replay_tests(rule, f, tests))
    fixed = _frames(blank_every=10_000_000)
    fixed.frames["LFA1"]["LFA1.LAND1"] = "ZA"  # the data now has no blank: a real_fail test flips to pass
    out = ra.replay_tests(rule, fixed, tests)
    assert [r["ok"] for r in out if r["id"] in {t["id"] for t in tests if t["kind"] == "real_fail"}] == [False, False]
    gone = ra.replay_tests(rule, f, [{"id": "x", "kind": "real_fail", "record_key": "LIFNR=nope", "expected": "fail"}])
    assert gone[0]["stale"] is True and gone[0]["ok"] is False


def test_prompt_never_contains_a_test_record():
    ctx = ra.prompt_context("accounts_payable", {}, D)
    before = ra.build_prompt("Country must be filled", ctx)
    rule = _r("null_check", field="LFA1.LAND1")
    tests = ra.build_tests(rule, _frames(), per_side=3, seed=2)
    assert tests and ra.build_prompt("Country must be filled", ctx) == before  # tests change nothing the model sees
    for t in tests:
        assert t["record_key"] not in before and t["record_key"].split("=")[1] not in before
