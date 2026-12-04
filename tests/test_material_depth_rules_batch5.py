"""Material master depth rules batch 5 (MM1517-MM1536): WM-managed storage locations without a
warehouse view, storage location vs plant origin, reference consumption plant, do-not-cost on
standard-priced own production, capacity usage unit, and cross-extension deltas on valuation,
foreign trade and warehouse fields.

Each rule has a positive fixture (bad data, expected count) and a negative fixture (clean data, zero).
MM1517 skips materials whose status claims the warehouse view (MM332 owns those), so no material
is flagged twice.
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
NEW = [r for r in PACK if re.fullmatch(r"MM\d+", r["id"]) and 1517 <= int(r["id"][2:]) <= 1536]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]


def tab(name, **cols):
    return {name: pd.DataFrame({f"{name}.{k}": v for k, v in cols.items()})}


def mbew(col, good, bad):
    # M1 has the same value in both valuation areas; M2 differs. A split-valuation row (BWTAR set) is ignored.
    return tab("MBEW", MATNR=["M1", "M1", "M2", "M2", "M2"], BWKEY=["P1", "P2", "P1", "P2", "P2"],
               BWTAR=["", "", "", "", "T1"], **{col: [good, good, good, bad, bad]})


def marc(col, good, bad, **extra):
    return tab("MARC", MATNR=["M1", "M1", "M2", "M2"], WERKS=["P1", "P2", "P1", "P2"],
               **{col: [good, good, good, bad]}, **extra)


def mlgn(col, good, bad, **extra):
    return tab("MLGN", MATNR=["M1", "M1", "M2", "M2"], LGNUM=["W1", "W2", "W1", "W2"],
               **{col: [good, good, good, bad]}, **extra)


def by_country(col, good, other_country, p3):
    # P1, P2 in ZA; P3 in NA. M1 differs only across countries (fine); M2 differs inside ZA when p3 is wrong
    return {**tab("T001W", WERKS=["P1", "P2", "P3"], LAND1=["ZA", "ZA", "NA"]),
            **tab("MARC", MATNR=["M1", "M1", "M1", "M2", "M2"], WERKS=["P1", "P2", "P3", "P1", "P2"],
                  **{col: [good, good, other_country, good, p3]})}


def wm(mlgn_rows):
    # Storage location 0001 is WM-managed in warehouse W1, 0002 is not.
    # M1 status K (no S) has stock in both; M2 status KS has no MLGN at all (MM332 owns it);
    # M3 storage location row flagged for deletion.
    return {**tab("T320", WERKS=["P1"], LGORT=["0001"], LGNUM=["W1"]),
            **tab("MARA", MATNR=["M1", "M2", "M3"], VPSTA=["K", "KS", "K"]),
            **tab("MARC", MATNR=["M1", "M2", "M3"], WERKS=["P1"] * 3),
            **tab("MARD", MATNR=["M1", "M1", "M2", "M3"], WERKS=["P1"] * 4, LGORT=["0001", "0002", "0001", "0001"],
                  LVORM=[None, None, None, "X"]),
            **tab("MLGN", MATNR=[m for m, _ in mlgn_rows], LGNUM=[w for _, w in mlgn_rows])}


def herkl(m2_mard):
    return {**tab("MARC", MATNR=["M1", "M2", "M3"], WERKS=["P1"] * 3, HERKL=["JP", "JP", None]),
            **tab("MARD", MATNR=["M1", "M2", "M3"], WERKS=["P1"] * 3, LGORT=["0001"] * 3,
                  HERKL=[None, m2_mard, "CN"])}


def vrb(ref_plant):
    # M2 copies consumption from M1 in ref_plant; M1 exists in P1 only. M3 has a material but no plant (out of scope).
    return tab("MARC", MATNR=["M1", "M2", "M3"], WERKS=["P1", "P1", "P1"],
               VRBMT=[None, "M1", "M1"], VRBWK=[None, ref_plant, None])


def ncost(m1_flag):
    # M1 in-house at standard price; M2 purchased (F) with NCOST (fine); M3 in-house at moving price with NCOST (fine)
    return {**tab("MARC", MATNR=["M1", "M2", "M3"], WERKS=["P1"] * 3, BESKZ=["E", "F", "X"],
                  NCOST=[m1_flag, "X", "X"], LVORM=[None] * 3),
            **tab("MBEW", MATNR=["M1", "M2", "M3"], BWKEY=["P1"] * 3, BWTAR=[""] * 3, VPRSV=["S", "S", "V"])}


# rule id -> (bad fixture, expected flags, clean fixture)
CASES = {
    "MM1517": (wm([]), 1, wm([("M1", "W1")])),
    "MM1518": (herkl("CN"), 1, herkl("JP")),
    "MM1519": (vrb("P2"), 1, vrb("P1")),
    "MM1520": (ncost("X"), 1, ncost(None)),
    "MM1521": (tab("MLGN", MATNR=["M1", "M2"], LGNUM=["W1", "W1"], MKAPV=["2", "0"], BEZME=[None, None]), 1,
               tab("MLGN", MATNR=["M1", "M2"], LGNUM=["W1", "W1"], MKAPV=["2", "0"], BEZME=["ST", None])),
    "MM1522": (mbew("EKLAS", "7920", "7900"), 2, mbew("EKLAS", "7920", "7920")),
    "MM1523": (mbew("QKLAS", "7920", "7900"), 2, mbew("QKLAS", "7920", "7920")),
    "MM1524": (mbew("HRKFT", "PART", "ENG"), 2, mbew("HRKFT", "PART", "PART")),
    "MM1525": (mbew("HKMAT", "X", ""), 2, mbew("HKMAT", "X", "X")),
    "MM1526": (marc("ITARK", "X", ""), 2, marc("ITARK", "X", "X")),
    "MM1527": (marc("CASNR", "7732-18-5", "64-17-5"), 2, marc("CASNR", "7732-18-5", "7732-18-5")),
    "MM1528": (by_country("GPNUM", "28291000", "28292000", "28292000"), 2,
               by_country("GPNUM", "28291000", "28292000", "28291000")),
    "MM1529": (by_country("STEUC", "8429", "8430", "8430"), 2, by_country("STEUC", "8429", "8430", "8429")),
    "MM1530": (by_country("MTVER", "A1", "B1", "B1"), 2, by_country("MTVER", "A1", "B1", "A1")),
    "MM1531": (marc("HERKR", "01", "02", HERKL=["JP"] * 4), 2, marc("HERKR", "01", "02", HERKL=["JP", "JP", "JP", "CN"])),
    "MM1532": (mlgn("LHMG2", "40", "48"), 2, mlgn("LHMG2", "40", "40")),
    "MM1533": (mlgn("LHME2", "ST", "KAR"), 2, mlgn("LHME2", "ST", "ST")),
    "MM1534": (mlgn("LHMG3", "40", "48"), 2, mlgn("LHMG3", "40", "40")),
    "MM1535": (mlgn("LHME3", "ST", "KAR"), 2, mlgn("LHME3", "ST", "ST")),
    "MM1536": (mlgn("MKAPV", "2", "3", BEZME=["ST"] * 4), 2, mlgn("MKAPV", "2", "3", BEZME=["ST", "ST", "ST", "KAR"])),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="material_master")
    _, res = run_rule(dict(RULES[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][2:]) for r in NEW] == list(range(1517, 1537))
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
