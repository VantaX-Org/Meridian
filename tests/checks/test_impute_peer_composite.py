"""impute_peer with a composite determinant (2-3 columns), single-column fallback and peer agreement."""
import pandas as pd

from api.services import fix_calibration
from checks import auto_fix

D2 = "MARA.MTART,MARA.MATKL"


def _rule(det: str, **kw) -> dict:
    step = {"op": "impute_peer", "determinant": det, **kw}
    return {"id": "T1", "check_class": "null_check", "field": "MBEW.BKLAS",
            "auto_fix": {"steps": [step], "confidence": "medium"}}


def _frame() -> pd.DataFrame:
    rows = []
    # FERT alone is mixed (60/40), but FERT+A and FERT+B are each pure: only the pair can decide
    rows += [("FERT", "A", "7920")] * 120 + [("FERT", "A", "")] * 2
    rows += [("FERT", "B", "7921")] * 80 + [("FERT", "B", "")] * 2
    # ROH+C is thin (5 peers) but ROH overall agrees, so the single column answers it
    rows += [("ROH", "C", "3000")] * 5 + [("ROH", "C", "")]
    rows += [("ROH", "D", "3000")] * 300
    # ERSA+E is disputed 50/50 while ERSA alone is 99% one value: the finer group is final
    rows += [("ERSA", "E", "5000")] * 10 + [("ERSA", "E", "5001")] * 10 + [("ERSA", "E", "")]
    rows += [("ERSA", "F", "5000")] * 2000
    return pd.DataFrame(rows, columns=["MARA.MTART", "MARA.MATKL", "MBEW.BKLAS"])


def _blank(df):
    return df["MBEW.BKLAS"] == ""


def test_composite_decides_where_single_column_is_mixed():
    df = _frame()
    sub = df[df["MARA.MTART"] == "FERT"].reset_index(drop=True)
    assert auto_fix.peer_groups(sub, "MARA.MTART", "MBEW.BKLAS", 0.95, 100) == {}  # 60/40, too weak
    g = auto_fix.peer_groups(sub, D2, "MBEW.BKLAS", 0.95, 50)
    assert g["FERT|A"]["value"] == "7920" and g["FERT|B"]["value"] == "7921"
    assert g["FERT|A"]["basis"] == "MTART,MATKL=FERT/A -> BKLAS 7920 in 120 of 120 peers"
    got = auto_fix.proposals(_rule(D2, min_support=50), sub, _blank(sub))
    assert len(got) == 4
    assert {(sub.loc[p, "MARA.MATKL"], v[0]) for p, v in got.items()} == {("A", "7920"), ("B", "7921")}


def test_thin_composite_group_falls_back_to_single_column():
    df = _frame()
    roh = df[df["MARA.MTART"] == "ROH"].reset_index(drop=True)
    got = auto_fix.proposals(_rule(D2, min_support=100), roh, _blank(roh))
    assert len(got) == 1 and next(iter(got.values()))[0] == "3000"  # ROH+C has 5 peers; ROH has 305


def test_disputed_composite_group_is_final_not_overridden_by_single():
    df = _frame()
    ersa = df[df["MARA.MTART"] == "ERSA"].reset_index(drop=True)
    assert auto_fix.proposals(_rule("MARA.MTART", min_support=100), ersa, _blank(ersa)) != {}  # single would fill
    assert auto_fix.proposals(_rule(D2, min_support=15), ersa, _blank(ersa)) == {}  # ERSA+E disagrees: held


def test_gates_stay_configurable():
    df = _frame()
    fert = df[df["MARA.MTART"] == "FERT"].reset_index(drop=True)
    assert auto_fix.peer_groups(fert, D2, "MBEW.BKLAS") == {}  # default 200-peer gate: both pairs too thin
    assert auto_fix.peer_groups(fert, D2, "MBEW.BKLAS", min_support=80) != {}


def test_agreement_share_is_reported_and_feeds_calibration_score():
    rows = [("X", "A", "1")] * 97 + [("X", "A", "2")] * 3 + [("X", "A", "")]
    df = pd.DataFrame(rows, columns=["MARA.MTART", "MARA.MATKL", "MBEW.BKLAS"])
    agree: dict[int, float] = {}
    got = auto_fix.proposals(_rule(D2, min_support=50, min_confidence=0.9), df, _blank(df), agreement=agree)
    (p,) = got
    assert agree[p] == 0.97
    assert fix_calibration.score_for("medium", agree[p]) == 0.97
    assert fix_calibration.score_for("high") == 0.9 and fix_calibration.score_for("nonsense") == 0.6
    assert fix_calibration.score_for("high", 1.7) == 1.0


def test_validation_and_columns():
    assert auto_fix.validate_auto_fix(_rule(D2)) == []
    assert auto_fix.validate_auto_fix(_rule("A.B,C.D,E.F")) == []
    assert auto_fix.validate_auto_fix(_rule("A.B,C.D,E.F,G.H"))  # more than three
    assert auto_fix.validate_auto_fix(_rule("A.B,notacolumn"))
    assert {"MARA.MTART", "MARA.MATKL"} <= set(auto_fix.columns(_rule(D2)))


def test_blank_determinant_value_gets_no_proposal():
    df = _frame()
    df.loc[df.index[0], "MARA.MATKL"] = ""
    df.loc[df.index[0], "MBEW.BKLAS"] = ""
    assert auto_fix.proposals(_rule(D2, min_support=50), df, pd.Series(df.index == 0, index=df.index)) == {}
