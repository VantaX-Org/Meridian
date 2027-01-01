"""Slice L4: source intervals to effective-dated rows (history_split), through the shipped SAP HCM pack.
Synthetic PERNRs, codes and dates only; no system is contacted."""
import copy

import pandas as pd

from api.services.migration import history_split as hs
from api.services.migration import mapping_packs as mp

OPEN = "99991231"


def _pack(**history) -> dict:
    pack = copy.deepcopy(mp.shipped()["sap_hcm_infotypes"])
    pack["value_maps"]["employment_event.event_reason"] = {"01": "HIRE", "02": "XFER", "10": "LEAVE", "11": "REHIRE"}
    pack["history"].update(history)
    return pack


def _frame(cols: str, rows: list[str]) -> pd.DataFrame:
    return pd.DataFrame([r.split(",") for r in rows], columns=cols.split(","))


def _sources(pa0000: list[str], pa0001: list[str], pa0007=(), pa0008=()) -> dict:
    return {"PA0000": _frame("PERNR,BEGDA,ENDDA,MASSN,MASSG,STAT2", pa0000),
            "PA0001": _frame("PERNR,BEGDA,ENDDA,BUKRS,WERKS,ORGEH,PLANS", pa0001),
            "PA0007": _frame("PERNR,BEGDA,ENDDA,EMPCT", list(pa0007)),
            "PA0008": _frame("PERNR,BEGDA,ENDDA,TRFGR,WAERS", list(pa0008))}


def _job(res) -> list[tuple]:
    j = res["canonical"].data["job"].sort_values(["user_id", "valid_from", "seq"])
    return list(j[["user_id", "valid_from", "valid_to", "seq", "event_reason", "location", "fte"]]
                .itertuples(index=False, name=None))


def _no_gap_no_overlap(rows: list[tuple]) -> None:
    by: dict[str, list] = {}
    for u, f, t, *_ in rows:
        by.setdefault(u, []).append((f, t))
    for spans in by.values():
        days = sorted(set(spans))
        for (f, t), (nf, _) in zip(days, days[1:]):
            assert f <= t and hs._day(t, 1) == nf
        assert days[-1][1] == hs.OPEN_END


def test_overlapping_intervals_give_the_right_slice_count():
    # B sits inside A: A, then B, then A again from the day after B ends
    spans = [("A", "2020-01-01", "2020-12-31"), ("B", "2020-06-01", "2020-08-31")]
    assert hs.slices(spans) == [("A", "2020-01-01", 1), ("B", "2020-06-01", 1), ("A", "2020-09-01", 1)]
    # a date another source starts adds a row carrying the one in force; one before the first span does not
    assert hs.slices(spans, {"2020-03-01": 1, "2019-01-01": 1}) == [
        ("A", "2020-01-01", 1), ("A", "2020-03-01", 1), ("B", "2020-06-01", 1), ("A", "2020-09-01", 1)]


def test_pa0001_pa0007_pa0008_dates_each_open_a_row_with_values_carried():
    res = mp.apply(_pack(), _sources(
        ["1,20200101,99991231,01,01,3"],
        ["1,20200101,20201231,C1,L1,O1,S1", "1,20210101,99991231,C1,L2,O1,S1"],
        ["1,20200101,20200630,100", "1,20200701,99991231,50"],
        ["1,20200101,20200930,G1,EUR", "1,20201001,99991231,G2,EUR"]))
    rows = _job(res)
    assert [(f, loc, fte) for _, f, _, _, _, loc, fte in rows] == [
        ("2020-01-01", "L1", "100"), ("2020-07-01", "L1", "50"), ("2020-10-01", "L1", "50"),
        ("2021-01-01", "L2", "50")]
    # the hire opens the first row; a row no action opens carries no event reason
    assert [r[4] for r in rows] == ["HIRE", "", "", ""]
    _no_gap_no_overlap(rows)
    comp = res["canonical"].data["compensation"]
    assert sorted(comp["valid_from"]) == ["2020-01-01", "2020-07-01", "2020-10-01", "2021-01-01"]
    assert res["report"]["history"]["split"]["job"] == {"rows_in": 2, "rows_out": 4, "same_day": 0}
    assert res["report"]["history"]["without_event_reason"] == 6


def test_change_reason_names_the_reason_of_a_row_only_a_pay_change_opens():
    res = mp.apply(_pack(change_reason={"pay_scale": "PAYCHG"}), _sources(
        ["1,20200101,99991231,01,01,3"], ["1,20200101,99991231,C1,L1,O1,S1"], (),
        ["1,20200101,20200930,G1,EUR", "1,20201001,99991231,G2,EUR"]))
    assert [r[4] for r in _job(res)] == ["HIRE", "PAYCHG"]


def test_same_day_change_gets_seq_2_and_its_own_reason():
    res = mp.apply(_pack(), _sources(
        ["1,20200101,20200101,01,01,3", "1,20200101,99991231,02,02,3"], ["1,20200101,99991231,C1,L1,O1,S1"]))
    rows = _job(res)
    assert [(f, seq, reason) for _, f, _, seq, reason, _, _ in rows] == [
        ("2020-01-01", "1", "HIRE"), ("2020-01-01", "2", "XFER")]
    assert res["report"]["history"]["split"]["job"]["same_day"] == 1
    target, _ = mp.to_target(_pack(), res["canonical"])
    assert sorted((r["startDate"], r["seqNumber"]) for _, r, _ in target["EmpJob"]) == [
        ("2020-01-01", "1"), ("2020-01-01", "2")]


def test_rehire_keeps_the_leave_in_the_job_history_and_no_termination():
    res = mp.apply(_pack(), _sources(
        ["1,20180101,20191231,01,01,3", "1,20200101,20201231,10,10,0", "1,20210101,99991231,11,11,3",
         "2,20180101,20191231,01,01,3", "2,20200101,99991231,10,10,0"],
        ["1,20180101,99991231,C1,L1,O1,S1", "2,20180101,99991231,C1,L1,O1,S1"]))
    rows = _job(res)
    assert [(u, f, r) for u, f, _, _, r, _, _ in rows] == [
        ("1", "2018-01-01", "HIRE"), ("1", "2020-01-01", "LEAVE"), ("1", "2021-01-01", "REHIRE"),
        ("2", "2018-01-01", "HIRE"), ("2", "2020-01-01", "LEAVE")]
    _no_gap_no_overlap(rows)
    emp = res["canonical"].data["employment"].set_index("person_id")
    assert emp.loc["1", "termination_date"] == "" and emp.loc["2", "termination_date"] == "2019-12-31"
    assert res["report"]["history"]["rehires"] == 1
    target, _ = mp.to_target(_pack(), res["canonical"])
    assert [r["userId"] for _, r, _ in target["EmpEmploymentTermination"]] == ["2"]


def test_org_object_is_cut_at_relation_changes():
    pack = _pack()
    src = {"HRP1000": _frame("OTYPE,OBJID,BEGDA,ENDDA,STEXT,SHORT", ["S,50,20100101,99991231,Pos,P"]),
           "HRP1001": _frame("OTYPE,OBJID,RSIGN,RELAT,BEGDA,ENDDA,SOBID",
                             ["S,50,A,003,20100101,20151231,O1", "S,50,A,003,20160101,99991231,O2"])}
    pos = mp.apply(pack, src)["canonical"].data["position"]
    assert list(pos[["valid_from", "valid_to", "department"]].itertuples(index=False, name=None)) == [
        ("2010-01-01", "2015-12-31", "O1"), ("2016-01-01", "9999-12-31", "O2")]


def test_effective_dated_rows_round_trip_through_intervals():
    # SF-shaped history: a same-day change and a gap-free chain; collapse then rebuild gives the same keys
    rows = pd.DataFrame({"userId": ["u1", "u1", "u1", "u2"], "startDate": ["2020-01-01", "2020-01-01", "2021-05-01",
                                                                           "2019-01-01"],
                         "seqNumber": ["2", "1", "1", "1"], "location": ["B", "A", "C", "A"]})
    iv = hs.collapse(rows, "userId", "startDate", "seqNumber")
    back = []
    for u, g in iv.groupby("userId"):
        for i, d, seq in hs.slices([(i, r["valid_from"], r["valid_to"]) for i, r in g.iterrows()]):
            back.append((u, d, str(seq), iv.loc[i, "location"]))
    assert sorted(back) == sorted(rows.itertuples(index=False, name=None))


def test_sf_source_is_not_split():
    assert hs.split(mp.Canonical(), mp.shipped()["sf_to_sf"]) == {}
