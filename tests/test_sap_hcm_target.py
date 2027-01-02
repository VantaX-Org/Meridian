"""Slice P1.4: the canonical HR model to SAP HCM infotypes and OM objects (targets/sap_hcm.yaml) and back.

Synthetic people only; the action, reason, date type, ID type and wage type codes are made up for the test (Z*,
B100, A200) and stand for a project's own configuration rows. No system is called.
"""
from __future__ import annotations

import pandas as pd

from api.services.migration import history_split as hs
from api.services.migration import mapping_packs as mp
from sap.ddic import get_dictionary

OPEN = "9999-12-31"

# the project's maps (a consultant fills these from T529A/T530/T548Y): source code to canonical value
PROJECT_MAPS = {
    "employment_event.event": {"Z1": "HIRE", "Z2": "TRANSFER", "Z3": "PAYCHANGE", "Z4": "TERM"},
    "employment_event.event_reason": {"01": "NEWHIRE", "02": "REORG", "03": "MERIT", "04": "RESIGN"},
    "employment_date.date_type": {"Z1": "original_start", "Z2": "seniority"},
}
# the destination's configuration rows, as config_snapshots holds them
CONFIG = {"T512Z": [{"INFTY": "0008", "MOLGA": "99", "LGART": "B100"},
                    {"INFTY": "0014", "MOLGA": "99", "LGART": "A200"}],
          "T529A": [{"MASSN": c} for c in ("Z1", "Z2", "Z3", "Z4")]}


def _pack() -> dict:
    src = mp.shipped()["sap_hcm_infotypes"]
    return {**src, "target": "sap_hcm", "value_maps": {**src["value_maps"], **PROJECT_MAPS}}


JOB = ["person_id", "user_id", "valid_from", "valid_to", "seq", "event", "event_reason", "employment_status",
       "legal_entity", "location", "cost_centre", "department", "position", "job_code", "employee_class",
       "employment_type", "pay_group", "fte", "standard_hours", "working_days_per_week", "pay_scale_type",
       "pay_scale_area", "pay_scale_group", "pay_scale_level"]


def _job(p, frm, to, ev, why, status, dept, pos, job, cc, fte, hours, grp):
    return [p, p, frm, to, "1", ev, why, status, "1000", "L100", cc, dept, pos, job, "1", "10", "P1", fte, hours,
            "5", "01", "01", grp, "01"]


# what an SF source gives: job history with the event on each row, dates on the employment, no infotype tables
SF_SHAPED = {
    "person": (["person_id", "birth_date", "birth_country", "birth_place"],
               [["00000001", "1990-04-02", "FRA", "Lyon"], ["00000002", "1985-11-30", "DEU", "Bonn"]]),
    "person_name": (["person_id", "valid_from", "valid_to", "first_name", "last_name", "gender", "nationality"],
                    [["00000001", "2020-01-01", OPEN, "Ann", "Example", "F", "DEU"],
                     ["00000002", "2019-05-01", OPEN, "Bo", "Sample", "M", "FRA"]]),
    "national_id": (["person_id", "country", "id_type", "id_number", "is_primary"],
                    [["00000001", "DEU", "Z1", "X123", "true"]]),
    "address": (["person_id", "address_type", "valid_from", "valid_to", "address1", "city", "postal_code", "country"],
                [["00000001", "1", "2020-01-01", "2021-12-31", "1 Sample Road", "Springfield", "11111", "DEU"],
                 ["00000001", "1", "2022-01-01", OPEN, "2 Sample Road", "Springfield", "11112", "DEU"]]),
    "email": (["person_id", "email_type", "email", "is_primary"],
              [["00000001", "0010", "ann@example.invalid", "true"], ["00000002", "0010", "bo@example.invalid", "true"]]),
    "phone": (["person_id", "phone_type", "phone_number", "is_primary"], [["00000001", "0020", "0000 000", "true"]]),
    "employment": (["person_id", "user_id", "assignment_type", "hire_date", "original_start_date", "seniority_date",
                    "termination_date", "termination_reason"],
                   [["00000001", "00000001", "primary", "2020-01-01", "2018-01-01", "2019-01-01", "", ""],
                    ["00000002", "00000002", "primary", "2019-05-01", "", "", "2022-12-31", "RESIGN"]]),
    "job": (JOB, [
        _job("00000001", "2020-01-01", "2021-02-28", "HIRE", "NEWHIRE", "active", "O1", "S1", "C1", "CC10", "1.0", "40", "G1"),
        _job("00000001", "2021-03-01", "2022-05-31", "TRANSFER", "REORG", "active", "O2", "S2", "C2", "CC20", "1.0", "40", "G1"),
        _job("00000001", "2022-06-01", OPEN, "PAYCHANGE", "MERIT", "active", "O2", "S2", "C2", "CC20", "0.8", "32", "G2"),
        _job("00000002", "2019-05-01", "2022-12-31", "HIRE", "NEWHIRE", "active", "O2", "S3", "C2", "CC20", "1.0", "40", "G1"),
        _job("00000002", "2023-01-01", OPEN, "TERM", "RESIGN", "withdrawn", "O2", "S3", "C2", "CC20", "1.0", "40", "G1"),
    ]),
    "pay_recurring": (["person_id", "user_id", "valid_from", "valid_to", "seq", "pay_component", "amount", "currency"],
                      [["00000001", "00000001", "2020-01-01", "2022-05-31", "1", "B100", "5000.00", "EUR"],
                       ["00000001", "00000001", "2022-06-01", OPEN, "1", "B100", "5500.00", "EUR"],
                       ["00000001", "00000001", "2020-01-01", OPEN, "1", "A200", "100.00", "EUR"],
                       ["00000002", "00000002", "2019-05-01", "2022-12-31", "1", "B100", "4000.00", "EUR"]]),
    "org_unit": (["org_id", "org_type", "valid_from", "valid_to", "name", "short_name", "parent_id", "cost_centre"],
                 [["O1", "department", "2015-01-01", OPEN, "Head office", "HO", "", "CC10"],
                  ["O2", "department", "2015-01-01", "2020-12-31", "Sales", "SL", "O1", "CC20"],
                  ["O2", "department", "2021-01-01", OPEN, "Sales", "SL", "O3", "CC20"],
                  ["O3", "department", "2021-01-01", OPEN, "Region", "RG", "O1", ""]]),
    "position": (["position_id", "valid_from", "valid_to", "name", "job_code", "department", "parent_position_id",
                  "incumbent"],
                 [["S1", "2015-01-01", OPEN, "Head", "C1", "O1", "", ""],
                  ["S2", "2015-01-01", OPEN, "Sales lead", "C2", "O2", "S1", ""],
                  ["S3", "2015-01-01", OPEN, "Sales rep", "C2", "O2", "S2", "00000002"]]),
    "job_code": (["job_code", "valid_from", "valid_to", "name"],
                 [["C1", "2015-01-01", OPEN, "Engineer"], ["C2", "2015-01-01", OPEN, "Manager"]]),
}


def _canonical(tables: dict) -> mp.Canonical:
    c = mp.Canonical()
    for t, (cols, rows) in tables.items():
        d = pd.DataFrame(rows, columns=cols, dtype=object)
        c.append(t, d, d.map(lambda v: "source:fixture" if v else ""))
    return c


def _frame(recs: list) -> pd.DataFrame:
    return pd.DataFrame([r for _, r, _ in recs], dtype=object).fillna("")


def _norm(df: pd.DataFrame, cols: list[str], where: str = "") -> pd.DataFrame:
    df = df[df.eval(where, engine="python")] if where else df
    return df[cols].astype(object).sort_values(cols).reset_index(drop=True)


def test_every_table_and_field_is_in_the_ecc6_ddic():
    d, tmap = get_dictionary("ecc6"), mp._target_file("sap_hcm")
    for name, spec in tmap["entities"].items():
        t = d.table(spec.get("entity", name))
        assert t is not None, name
        names = set(spec["fields"]) | set(spec.get("values") or {}) | set(spec.get("lookup") or {})
        sl = spec.get("slots")
        if sl:
            names |= {f"{p}{str(i).zfill(sl['width'])}" for p in sl["fields"] for i in range(1, sl["count"] + 1)}
        assert names <= set(t.fields), (name, names - set(t.fields))
        assert set(spec.get("key") or []) <= names, name
    for key, cc in tmap["config_codes"].items():
        ent, _, f = key.partition(".")
        assert d.table(ent) is not None and (d.field(ent, f) or d.field(ent, f + "01")), key
        assert d.field(cc["table"], cc["column"]) is not None, key
    for spec in tmap["parameters_from_config"].values():
        assert d.field(spec["table"], spec["column"]) is not None
    model = mp.canonical()["tables"]
    for m in tmap["prepare"]:
        assert set(m["fields"]) <= set(model[m["to"]]["fields"])
        assert {f for f in m["fields"].values() if isinstance(f, str)} <= set(model[m["from"]]["fields"])


def test_shipped_reverse_maps_are_the_source_packs_forward_maps_inverted():
    src = mp.shipped()["sap_hcm_infotypes"]
    tmap = mp._target_file("sap_hcm")
    got = mp.target_value_maps({"source": {"type": "sap"}, "value_maps": src["value_maps"]}, tmap)
    assert {k: got[k] for k in tmap["value_maps"]} == tmap["value_maps"]
    assert mp._vm("@iso_alpha2")["DEU"] == "DE"
    # a forward map from another kind of source is not inverted; an SF pack's own maps are SF's
    assert mp.target_value_maps({"source": {"type": "sf"}, "value_maps": {"person_name.gender": {"x": "F"}}},
                                tmap)["PA0002.GESCH"] == {"M": "1", "F": "2"}


def test_sap_intervals_no_overlap_open_end_one_a_day():
    recs = [("k", {"PERNR": "1", "BEGDA": "2020-01-01", "ENDDA": "2020-12-31", "X": "a"}, {}),
            ("k", {"PERNR": "1", "BEGDA": "2020-06-01", "X": "b"}, {}),           # overlaps the first: clipped
            ("k", {"PERNR": "1", "BEGDA": "2020-06-01", "X": "c"}, {}),           # same day: the last one stays
            ("k", {"PERNR": "1", "BEGDA": "2021-01-01", "ENDDA": "2021-03-31", "X": "c"}, {}),  # equal: joined
            ("k", {"PERNR": "1", "BEGDA": "2021-06-01", "X": "d"}, {})]           # after a gap
    out, n = hs.sap_intervals(recs, ["PERNR"], 1)
    assert [(r["BEGDA"], r["ENDDA"], r["X"]) for _, r, _ in out] == [
        ("2020-01-01", "2020-05-31", "a"), ("2020-06-01", "2021-03-31", "c"), ("2021-06-01", OPEN, "d")]
    assert n == {"rows_in": 5, "same_day": 1, "clipped": 1, "joined": 1, "gaps": 1, "rows_out": 3}
    for (_, a, _), (_, b, _) in zip(out, out[1:]):
        assert a["ENDDA"] < b["BEGDA"]


def test_sf_shaped_canonical_to_infotypes():
    rows, rep = mp.to_target(_pack(), _canonical(SF_SHAPED), config=CONFIG)
    p0000 = _frame(rows["PA0000"])
    assert p0000[p0000.PERNR == "00000002"][["BEGDA", "ENDDA", "MASSN", "MASSG", "STAT2"]].values.tolist() == [
        ["20190501", "20221231", "Z1", "01", "3"], ["20230101", "99991231", "Z4", "04", "0"]]
    p0001 = _frame(rows["PA0001"])  # the termination changes nothing in IT0001: one record
    assert p0001[p0001.PERNR == "00000002"][["BEGDA", "ENDDA"]].values.tolist() == [["20190501", "99991231"]]
    p0008 = _frame(rows["PA0008"])
    one = p0008[p0008.PERNR == "00000001"]
    assert one[["BEGDA", "ENDDA", "TRFGR", "LGA01", "BET01", "WAERS"]].values.tolist() == [
        ["20200101", "20220531", "G1", "B100", "5000.00", "EUR"], ["20220601", "99991231", "G2", "B100", "5500.00", "EUR"]]
    assert "LGA02" not in one.columns or set(one["LGA02"]) == {""}  # A200 is not permitted in 0008 (T512Z)
    assert _frame(rows["PA0014"]).LGART.tolist() == ["A200"]
    p0041 = _frame(rows["PA0041"])
    assert p0041[p0041.PERNR == "00000001"][["BEGDA", "DAR01", "DAT01", "DAR02", "DAT02"]].values.tolist() == [
        ["20200101", "Z1", "20180101", "Z2", "20190101"]]
    p0105 = _frame(rows["PA0105"])
    assert sorted(p0105[p0105.PERNR == "00000001"].SUBTY) == ["0010", "0020"]
    p0002 = _frame(rows["PA0002"])
    assert p0002[p0002.PERNR == "00000001"][["GESCH", "NATIO", "GBDAT", "GBLND", "GBORT"]].values.tolist() == [
        ["2", "DE", "19900402", "FR", "Lyon"]]
    h1 = _frame(rows["HRP1001"])
    assert h1[(h1.OBJID == "O2") & (h1.RELAT == "002")][["BEGDA", "ENDDA", "SOBID"]].values.tolist() == [
        ["20150101", "20201231", "O1"], ["20210101", "99991231", "O3"]]
    assert sorted(_frame(rows["HRP1000"]).OTYPE) == ["C", "C", "O", "O", "O", "S", "S", "S"]
    # every time-constraint 1 infotype: per person, no overlap and the last record open
    for ent in ("PA0000", "PA0001", "PA0002", "PA0007", "PA0008"):
        for _, g in _frame(rows[ent]).groupby("PERNR"):
            g = g.sort_values("BEGDA")
            assert (g.ENDDA.iloc[:-1].values < g.BEGDA.iloc[1:].values).all() and g.ENDDA.iloc[-1] == "99991231", ent
    assert rep["prepared"] == {"employment_event": 5, "working_time": 5, "pay_scale": 5, "employment_date": 2}
    assert rep["unmapped_target_values"] == {}


def test_round_trip_sf_shaped_to_sap_and_back_through_the_source_pack():
    pack = _pack()
    rows, _ = mp.to_target(pack, _canonical(SF_SHAPED), config=CONFIG)
    back, report = mp.to_canonical(pack, {ent: _frame(recs) for ent, recs in rows.items()})
    assert report["unmapped_values"] == {}
    compare = {
        "person": ["person_id", "birth_date", "birth_country", "birth_place"],
        "person_name": SF_SHAPED["person_name"][0],
        "national_id": SF_SHAPED["national_id"][0],
        "address": SF_SHAPED["address"][0],
        "email": SF_SHAPED["email"][0],
        "phone": SF_SHAPED["phone"][0],
        "employment": SF_SHAPED["employment"][0],
        "job": JOB,
        "pay_recurring": SF_SHAPED["pay_recurring"][0],
        "org_unit": SF_SHAPED["org_unit"][0],
        "position": SF_SHAPED["position"][0],
        "job_code": SF_SHAPED["job_code"][0],
    }
    want = _canonical(SF_SHAPED)
    for table, cols in compare.items():
        where = "org_type == 'department'" if table == "org_unit" else ""
        got, exp = _norm(back.data[table], cols, where), _norm(want.data[table], cols, where)
        pd.testing.assert_frame_equal(got, exp, obj=table)


def test_config_codes_map_only_to_the_destinations_own_codes():
    tmap = {**mp._target_file("sap_hcm"),
            "config_codes": {"PA0000.MASSN": {"table": "T529A", "column": "MASSN",
                                              "text": {"table": "T529T", "column": "MNTXT", "code": "MASSN"}}}}
    config = {"T529A": [{"MASSN": "Z1"}, {"MASSN": "Z2"}],
              "T529T": [{"MASSN": "Z1", "MNTXT": "Hiring"}, {"MASSN": "Z2", "MNTXT": "Org. change"}]}
    vm = mp.target_value_maps({"source": {"type": "sf"}}, tmap, config)["PA0000.MASSN"]
    assert vm == {"Z1": "Z1", "Z2": "Z2", "Hiring": "Z1", "Org. change": "Z2"}
    # through to_target: a code the configuration does not hold is reported, never replaced by a guess
    sf = mp.sf_to_sf_pack()
    c = _canonical({"job": (JOB, [_job("00000009", "2020-01-01", OPEN, "Z1", "", "active", "O1", "S1", "C1",
                                       "CC10", "1.0", "40", "G1"),
                                  _job("00000009", "2021-01-01", OPEN, "ZZ", "", "active", "O1", "S1", "C1",
                                       "CC10", "1.0", "40", "G1")])})
    rows, rep = mp.to_target({**sf, "target": "sap_hcm"}, c, config={"T529A": config["T529A"]})
    assert _frame(rows["PA0000"]).MASSN.tolist() == ["Z1", "ZZ"]
    assert rep["unmapped_target_values"]["PA0000.MASSN"] == ["ZZ"]
