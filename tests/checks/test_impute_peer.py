"""impute_peer: a blank field is filled from the mode of its determinant group only when a mined dependency holds."""
import pandas as pd

from api.services import remediation
from checks import auto_fix


def _frame() -> pd.DataFrame:
    rows = []
    rows += [("ERSA", "3000")] * 490 + [("ERSA", "3001")] * 10 + [("ERSA", "")] * 3   # 98% agree
    rows += [("FERT", "7920")] * 300 + [("FERT", "")] * 2                               # 100% agree
    rows += [("HALB", "7900")] * 120 + [("HALB", "7910")] * 120 + [("HALB", "")] * 2    # peers disagree
    rows += [("ROH", "3000")] * 50 + [("ROH", "")] * 1                                  # too few peers
    rows += [("ERSA", "3100")]                                                           # filled, never touched
    return pd.DataFrame(rows, columns=["MARA.MTART", "MBEW.BKLAS"])


RULE = {"check_class": "null_check", "field": "MBEW.BKLAS",
        "auto_fix": {"steps": [{"op": "impute_peer", "determinant": "MARA.MTART"}], "confidence": "medium"}}


def test_strong_groups_filled_with_basis_and_weak_groups_held():
    df = _frame()
    groups = auto_fix.peer_groups(df, "MARA.MTART", "MBEW.BKLAS", min_confidence=0.5)  # overall 0.5+ here
    assert set(groups) == {"ERSA", "FERT"}
    assert groups["ERSA"]["basis"] == "MTART=ERSA -> BKLAS 3000 in 490 of 501 peers"
    blank = df["MBEW.BKLAS"].str.strip() == ""
    basis: dict[int, str] = {}
    rule = {**RULE, "auto_fix": {**RULE["auto_fix"], "steps": [{"op": "impute_peer", "determinant": "MARA.MTART",
                                                                  "min_confidence": 0.5}]}}
    got = auto_fix.proposals(rule, df, blank, basis=basis)
    filled = {df.loc[p, "MARA.MTART"]: v for p, v in got.items()}
    assert filled == {"ERSA": ("3000", "medium"), "FERT": ("7920", "medium")}  # overall strength caps the label
    assert len(got) == 5 and set(basis) == set(got)
    assert all("peers" in b for b in basis.values())
    held = df.index[blank & df["MARA.MTART"].isin(["HALB", "ROH"])]
    assert not set(held) & set(got)


def test_high_only_when_group_and_dependency_both_hold_at_99():
    df = _frame()
    fert = df[df["MARA.MTART"] == "FERT"].reset_index(drop=True)
    got = auto_fix.proposals(RULE, fert, fert["MBEW.BKLAS"] == "")
    assert set(got.values()) == {("7920", "high")}


def test_weak_overall_dependency_proposes_nothing():
    df = _frame()
    assert auto_fix.peer_groups(df, "MARA.MTART", "MBEW.BKLAS") == {}  # HALB drags the overall below 95%
    blank = df["MBEW.BKLAS"].str.strip() == ""
    assert auto_fix.proposals(RULE, df, blank) == {}


def test_filled_value_never_overwritten_and_single_record_holds():
    df = _frame()
    everything = pd.Series(True, index=df.index)
    rule = {**RULE, "auto_fix": {**RULE["auto_fix"], "steps": [{"op": "impute_peer", "determinant": "MARA.MTART",
                                                                  "min_confidence": 0.5}]}}
    got = auto_fix.proposals(rule, df, everything)
    assert all(df.loc[p, "MBEW.BKLAS"].strip() == "" for p in got)
    assert auto_fix.propose(RULE, {"MARA.MTART": "ERSA", "MBEW.BKLAS": ""}) is None  # no peers, no guess


def test_validation():
    assert auto_fix.validate_auto_fix(RULE) == []
    bad = {**RULE, "auto_fix": {"steps": [{"op": "impute_peer", "determinant": "MTART", "min_confidence": 0.3}]}}
    assert len(auto_fix.validate_auto_fix(bad)) >= 2
    assert "MARA.MTART" in auto_fix.columns(RULE)


def test_remediation_gives_blank_rule_a_peer_fix():
    rule = {"check_class": "null_check", "field": "MBEW.BKLAS"}
    got = remediation.with_peer_fix(rule, "MARA.MTART")
    assert got["auto_fix"]["steps"][0] == {"op": "impute_peer", "determinant": "MARA.MTART"}
    assert remediation.with_peer_fix(rule, None) is rule
    assert remediation.with_peer_fix({**rule, "check_class": "regex_check"}, "MARA.MTART")["check_class"] == "regex_check"
    assert remediation.with_peer_fix(RULE, "MARA.MTART") is RULE  # its own fix wins
