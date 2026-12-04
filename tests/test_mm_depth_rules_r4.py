"""Material master depth rules round 4 (MM1498-MM1508): extension deltas, batch flags, S/4 readiness.

Each rule has a positive fixture (bad data, expected count) and a negative fixture (clean data, zero).
Extension-delta rules flag every member of a material whose extensions disagree.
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
NEW = [r for r in PACK if re.fullmatch(r"MM\d+", r["id"]) and 1498 <= int(r["id"][2:]) <= 1508]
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


def mvke(col, good, bad):
    return tab("MVKE", MATNR=["M1", "M1", "M2", "M2"], VKORG=["S1", "S2", "S1", "S2"], VTWEG=["10"] * 4,
               **{col: [good, good, good, bad]})


def mvke_mara(mvke_col, mvke_vals, mara_col, mara_vals):
    return {**tab("MVKE", MATNR=["M1", "M2"], VKORG=["S1", "S1"], VTWEG=["10", "10"], **{mvke_col: mvke_vals}),
            **tab("MARA", MATNR=["M1", "M2"], **{mara_col: mara_vals})}


def mard_mdma(diskz, mdma_matnr):
    return {**tab("MARD", MATNR=["M1", "M2", "M3"], WERKS=["P1"] * 3, LGORT=["0001"] * 3, DISKZ=diskz),
            **tab("MDMA", MATNR=mdma_matnr, WERKS=["P1"] * len(mdma_matnr), BERID=["A1"] * len(mdma_matnr))}


# rule id -> (bad fixture, expected flags, clean fixture)
CASES = {
    "MM1498": (mbew("BKLAS", "3000", "7920"), 2, mbew("BKLAS", "3000", "3000")),
    "MM1499": (mbew("VPRSV", "S", "V"), 2, mbew("VPRSV", "S", "S")),
    "MM1500": (marc("SERNP", "Z001", "Z002"), 2, marc("SERNP", "Z001", "Z001")),
    "MM1501": (marc("LADGR", "0001", "0002"), 2, marc("LADGR", "0001", "0001")),
    "MM1502": (mvke("MTPOS", "NORM", "BANS"), 2, mvke("MTPOS", "NORM", "NORM")),
    "MM1503": (mvke("KTGRM", "01", "02"), 2, mvke("KTGRM", "01", "01")),
    "MM1504": (mvke_mara("PRODH", ["H1", "H2"], "PRDHA", ["H1", "H1"]), 1,
               mvke_mara("PRODH", ["H1", None], "PRDHA", ["H1", "H1"])),
    "MM1505": (mvke_mara("VMSTA", ["Z1", "Z2"], "MSTAV", ["Z1", "Z1"]), 1,
               mvke_mara("VMSTA", ["Z1", "Z2"], "MSTAV", ["Z1", None])),
    "MM1506": (tab("MARC", MATNR=["M1", "M2"], WERKS=["P1", "P1"], XCHPF=["X", "X"], XCHAR=["X", None]), 1,
               tab("MARC", MATNR=["M1", "M2"], WERKS=["P1", "P1"], XCHPF=["X", None], XCHAR=["X", None])),
    "MM1507": (tab("MARC", MATNR=["M1", "M2"], WERKS=["P1", "P1"], XCHPF=["X", None], XCHAR=["X", "X"]), 1,
               tab("MARC", MATNR=["M1", "M2"], WERKS=["P1", "P1"], XCHPF=["X", None], XCHAR=["X", None])),
    # M1 storage-location MRP with an MRP area (handled), M2 without (flag), M3 not storage-location planned
    "MM1508": (mard_mdma(["1", "2", None], ["M1"]), 1, mard_mdma(["1", "2", None], ["M1", "M2"])),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="material_master")
    _, res = run_rule(dict(RULES[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][2:]) for r in NEW] == list(range(1498, 1509))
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
