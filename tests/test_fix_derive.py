"""Fixes derived from a rule's type and source (api/services/fix_derive.py), drafted exactly as the engine runs the
rule (fix_drafter.draft_rule), verified on the corrected records, and never picking a value of their own."""

import json

import pandas as pd
import pyarrow as pa

from api.services import fix_derive as fx
from api.services import fix_drafter as fd
from checks import auto_fix
from checks.frames import TableFrames
from checks.runner import module_rules, run_rule
from sap.ddic import get_dictionary

HEAD_OFFICE = {"id": "T_HO", "field": "LFB1.LNRZE", "check_class": "exists_check", "target_table": "LFA1",
               "target_fields": ["LIFNR"], "severity": "high", "dimension": "consistency", "message": "x"}
SF_DATE = {"id": "T_DT", "field": "MCH1.LAEDA", "check_class": "domain_value_check", "format": "date",
           "severity": "low", "dimension": "validity", "message": "x"}
MTART = {"id": "T_MT", "check_class": "domain_value_check", "field": "MARA.MTART", "severity": "medium",
         "dimension": "validity", "message": "x"}


def test_classify_by_type_and_source():
    assert fx.classify(HEAD_OFFICE) == ("snap_target_keys", None)
    assert fx.classify({**HEAD_OFFICE, "negate": True}) == (None, "reference_needs_person")
    assert fx.classify({**HEAD_OFFICE, "fields": ["A.B", "A.C"]}) == (None, "reference_needs_person")
    assert fx.classify(SF_DATE) == ("date_dats", None)
    assert fx.classify({**SF_DATE, "format": "email"}) == (None, "no_value_list")
    assert fx.classify({"check_class": "referential_check", "field": "A.B"}) == ("snap_check_table", None)
    assert fx.classify({"check_class": "referential_check", "field": "A.B", "multi_value": "chars"}) == (None, "multi_value")
    assert fx.classify({"check_class": "null_check", "field": "A.B"}) == (None, "blank_needs_person")
    assert fx.classify({"check_class": "uniqueness_check", "field": "A.B"}) == (None, "duplicate_needs_merge")
    assert fx.classify({"check_class": "null_check", "field": "A.B", "fix_value": "X"})[0] == "explicit"
    # a shipped rule whose source is a DATS 8 field (checks/rule_sources.generated.json)
    batch = {r["id"]: r for r in module_rules("batch_management")}["BATCH045"]
    assert fx.classify(batch)[0] == "date_dats" and fx.basis(batch, "date_dats")["target"] == "DATS 8"
    # a shipped existence rule: the target is the table it names
    ap = {r["id"]: r for r in module_rules("accounts_payable")}["AP084"]
    assert fx.classify(ap)[0] == "snap_target_keys" and fx.basis(ap, "snap_target_keys")["target"] == "LFA1.LIFNR"


def test_coverage_counts_add_up():
    rules = module_rules("accounts_payable")
    c = fx.coverage(rules)
    assert c["executable"] == c["explicit"] + c["implicit"] + c["derived"]
    assert c["executable"] + sum(c["no_fix"].values()) == c["rules"] == len(rules)
    assert c["derived"] > 0 and c["by_kind"]["snap_target_keys"] > 0
    row = next(m for m in fd.coverage() if m["module"] == "accounts_payable")
    assert row["executable"] == c["executable"] and row["with_fix"] <= row["executable"]


def test_snap_source_resolves_at_run_time_and_is_never_stored():
    rule = {**HEAD_OFFICE, "_target_values": pa.array(["0000100001", "0000100002"], pa.large_string()),
            "auto_fix": {"steps": [{"op": "snap_source"}], "confidence": "high"}}
    assert auto_fix.propose(rule, {"LFB1.LNRZE": "100001"}) == ("0000100001", "high")
    assert auto_fix.propose(rule, {"LFB1.LNRZE": "999"}) is None  # no key it could be: no value is made up
    assert auto_fix.propose({**rule, "_target_values": None}, {"LFB1.LNRZE": "100001"}) is None
    assert auto_fix.validate_auto_fix(rule) == []
    assert auto_fix.validate_auto_fix({"id": "R", "field": "A.B", "check_class": "regex_check",
                                       "auto_fix": {"steps": [{"op": "snap_source"}], "confidence": "low"}})


def _frames(tables: dict) -> TableFrames:
    return TableFrames(tables, get_dictionary("ecc"), module="accounts_payable")


def test_draft_rule_snaps_onto_the_target_keys_and_verifies():
    lfa1 = pd.DataFrame({"LFA1.LIFNR": ["0000100001", "0000100002", "0000100003"], "LFA1.LOEVM": ["", "", ""]})
    lfb1 = pd.DataFrame({"LFB1.LIFNR": ["0000100002", "0000100003", "0000100004"], "LFB1.BUKRS": ["1000"] * 3,
                         "LFB1.LNRZE": ["100001", "0000100001", "777"]})
    doc = fd.draft_rule(HEAD_OFFICE, _frames({"LFA1": lfa1, "LFB1": lfb1}), None, "t1")
    assert doc["status"] == "pending" and doc["source"] == "derived" and doc["kind"] == "snap_target_keys"
    assert doc["steps"] == [{"op": "snap_source"}]  # the key list stays in the target table, not in the draft
    assert doc["verification"] == {"failing": 2, "fixed": 1, "rejected": 0, "still_failing": 1, "touched_passing": 0,
                                   "broken": 0}
    assert doc["confidence"] == "medium"  # one of two failing records fixed
    assert doc["basis"] == {"kind": "snap_target_keys", "object": "LFB1.LNRZE", "target": "LFA1.LIFNR"}
    assert "100001" not in json.dumps(doc["shape"])  # the shape holds masks and counts only
    # the approved draft, merged as the rule's auto_fix, proposes the same value through the engine
    _, res = run_rule({**HEAD_OFFICE, "auto_fix": {"steps": doc["steps"], "confidence": doc["confidence"]}},
                      _frames({"LFA1": lfa1, "LFB1": lfb1}))
    assert [f["proposed_value"] for f in res.record_fixes or []] == ["0000100001"]


def test_draft_rule_rewrites_an_odata_date_as_dats():
    mch1 = pd.DataFrame({"MCH1.MATNR": ["M1", "M2", "M3"], "MCH1.CHARG": ["B1", "B2", "B3"],
                         "MCH1.LAEDA": ["20240131", "/Date(1706659200000)/", "garbage"]})
    doc = fd.draft_rule(SF_DATE, TableFrames({"MCH1": mch1}, get_dictionary("ecc"), module="batch_management"),
                        None, "t1")
    assert doc["status"] == "pending" and doc["kind"] == "date_dats"
    assert doc["steps"] == [{"op": "date_format", "to": "%Y%m%d"}]
    assert doc["verification"]["fixed"] == 1 and doc["verification"]["broken"] == 0


def test_draft_rule_uses_the_live_check_table_and_says_why_when_nothing_can_fix():
    mara = pd.DataFrame({"MARA.MATNR": ["1", "2", "3"], "MARA.MTART": ["FERT", "fert ", "QQQQ"]})
    frames = TableFrames({"MARA": mara}, get_dictionary("ecc"), module="material_master")
    doc = fd.draft_rule(MTART, frames, {"T134.MTART": {"FERT", "HALB"}}, "t1")
    assert doc["status"] == "pending" and doc["kind"] == "snap_check_table" and doc["verification"]["fixed"] == 1
    blank = {"id": "T_NL", "check_class": "null_check", "field": "MARA.MTART", "severity": "high",
             "dimension": "completeness", "message": "x"}
    mara2 = pd.DataFrame({"MARA.MATNR": ["1", "2"], "MARA.MTART": ["", "FERT"]})
    none = fd.draft_rule(blank, TableFrames({"MARA": mara2}, get_dictionary("ecc"), module="material_master"), None, "t1")
    assert none["status"] == "none" and none["reason"] == "blank_needs_person" and none["steps"] == []
    assert fd.draft_rule({**MTART, "fix_value": "FERT"}, frames, None, "t1")["reason"] == "has_fix"
