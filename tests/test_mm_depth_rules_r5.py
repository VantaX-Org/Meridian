"""Material master depth rules round 5 (MM1509-MM1516): sales and storage views of saleable
materials, warehouse, price unit, commodity code and origin deltas.

Each rule has a positive fixture (bad data, expected count) and a negative fixture (clean data, zero).
The two view-gap rules skip the records MM330/MM333 already report, so no material is flagged twice.
"""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/material_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
NEW = [r for r in PACK if re.fullmatch(r"MM\d+", r["id"]) and 1509 <= int(r["id"][2:]) <= 1516]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]


def tab(name, **cols):
    return {name: pd.DataFrame({f"{name}.{k}": v for k, v in cols.items()})}


def mbew(col, good, bad):
    # M1 has the same value in both valuation areas; M2 differs. A split-valuation row (BWTAR set) is ignored.
    return tab("MBEW", MATNR=["M1", "M1", "M2", "M2", "M2"], BWKEY=["P1", "P2", "P1", "P2", "P2"],
               BWTAR=["", "", "", "", "T1"], **{col: [good, good, good, bad, bad]})


def marc(col, good, bad):
    return tab("MARC", MATNR=["M1", "M1", "M2", "M2"], WERKS=["P1", "P2", "P1", "P2"], **{col: [good, good, good, bad]})


def mlgn(col, good, bad):
    return tab("MLGN", MATNR=["M1", "M1", "M2", "M2"], LGNUM=["W1", "W2", "W1", "W2"], **{col: [good, good, good, bad]})


def mara_mvke(mvke_matnr):
    # M1 FERT with sales data, M2 FERT without (flag), M3 HAWA with status V (MM330 owns it),
    # M4 deletion-flagged FERT, M5 raw material (out of scope)
    return {**tab("MARA", MATNR=["M1", "M2", "M3", "M4", "M5"], MTART=["FERT", "FERT", "HAWA", "FERT", "ROH"],
                  VPSTA=["KVL", "KL", "KVL", "K", "K"], LVORM=[None, None, None, "X", None]),
            **tab("MVKE", MATNR=mvke_matnr, VKORG=["S1"] * len(mvke_matnr), VTWEG=["10"] * len(mvke_matnr))}


def marc_mard(mard_matnr):
    # M1 plant with a storage location, M2 without (flag), M3 with status L (MM333 owns it), M4 raw material
    return {**tab("MARA", MATNR=["M1", "M2", "M3", "M4"], MTART=["HAWA", "FERT", "FERT", "ROH"]),
            **tab("MARC", MATNR=["M1", "M2", "M3", "M4"], WERKS=["P1"] * 4, PSTAT=["KE", "KE", "KEL", "KE"],
                  LVORM=[None] * 4),
            **tab("MARD", MATNR=mard_matnr, WERKS=["P1"] * len(mard_matnr), LGORT=["0001"] * len(mard_matnr))}


def stawn(p3):
    # P1, P2 in ZA; P3 in NA. M1 differs only across countries (fine); M2 differs inside ZA when p3 is wrong
    return {**tab("T001W", WERKS=["P1", "P2", "P3"], LAND1=["ZA", "ZA", "NA"]),
            **tab("MARC", MATNR=["M1", "M1", "M1", "M2", "M2"], WERKS=["P1", "P2", "P3", "P1", "P2"],
                  STAWN=["84295100", "84295100", "84295200", "84295100", p3])}


# rule id -> (bad fixture, expected flags, clean fixture)
CASES = {
    "MM1509": (mara_mvke(["M1"]), 1, mara_mvke(["M1", "M2"])),
    "MM1510": (marc_mard(["M1"]), 1, marc_mard(["M1", "M2"])),
    "MM1511": (mlgn("LVSME", "ST", "KAR"), 2, mlgn("LVSME", "ST", "ST")),
    "MM1512": (mlgn("LHMG1", "40", "48"), 2, mlgn("LHMG1", "40", "40")),
    "MM1513": (mlgn("LHME1", "ST", "KAR"), 2, mlgn("LHME1", "ST", "ST")),
    "MM1514": (mbew("PEINH", "1", "1000"), 2, mbew("PEINH", "1", "1")),
    "MM1515": (stawn("84295200"), 2, stawn("84295100")),
    "MM1516": (marc("HERKL", "JP", "CN"), 2, marc("HERKL", "JP", "JP")),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="material_master")
    _, res = run_rule(dict(RULES[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][2:]) for r in NEW] == list(range(1509, 1517))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = re.findall(r"`([A-Z0-9]+\.[A-Z0-9_]+)`", r.get("fail_when", "")) + [r["field"]]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        cols += list(r.get("fields") or []) + list(r.get("applies_when") or {})
        cols += [r["unique_across"]] if r.get("unique_across") else []
        cols += [f"{r['target_table']}.{f}" for f in r.get("target_fields") or []]
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_every_new_rule_has_a_fixture():
    assert {r["id"] for r in NEW} == set(CASES)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_bad_data(rid):
    bad, expected, _ = CASES[rid]
    assert fire(rid, bad) == expected


@pytest.mark.parametrize("rid", sorted(CASES))
def test_passes_clean_data(rid):
    _, _, clean = CASES[rid]
    assert fire(rid, clean) == 0
