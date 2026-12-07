"""Customer master depth rules round 3 (SDCM1248-SDCM1251): payment method list repeats,
negative shipping tolerances, customer as its own head office.

Each fixture holds one clean row and one bad row; the rule must flag only the bad one.
"""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/sd_customer_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
NEW = [r for r in PACK if re.fullmatch(r"SDCM\d+", r["id"]) and 1248 <= int(r["id"][4:]) <= 1251]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]


def knb1(**cols):
    cols = {"KUNNR": ["C1", "C2"], "BUKRS": ["1000", "1000"], **cols}
    return {"KNB1": pd.DataFrame({f"KNB1.{k}": v for k, v in cols.items()})}


def knvv(**cols):
    cols = {"KUNNR": ["C1", "C2"], "VKORG": ["1000", "1000"], "VTWEG": ["10", "10"],
            "SPART": ["00", "00"], **cols}
    return {"KNVV": pd.DataFrame({f"KNVV.{k}": v for k, v in cols.items()})}


CASES = {
    "SDCM1248": knb1(ZWELS=["CTU", "CTC"]),
    "SDCM1249": knvv(UEBTO=[10.0, -10.0]),
    "SDCM1250": knvv(ANTLF=[3, -1]),
    "SDCM1251": knb1(KNRZE=["C9", "C2"]),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="sd_customer_master")
    _, res = run_rule(dict(RULES[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][4:]) for r in NEW] == list(range(1248, 1252))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = re.findall(r"`([A-Z0-9]+\.[A-Z0-9_]+)`", r.get("fail_when", "")) + [r["field"]]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_every_new_rule_has_a_fixture():
    assert {r["id"] for r in NEW} == set(CASES)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_bad_row(rid):
    assert fire(rid, CASES[rid]) == 1


@pytest.mark.parametrize("zwels,bad", [("C", False), ("CTUE", False), ("CC", True), ("ACTA", True)])
def test_sdcm1248_repeats(zwels, bad):
    assert fire("SDCM1248", knb1(ZWELS=["C", zwels])) == int(bad)


def test_sdcm1251_no_head_office_not_flagged():
    assert fire("SDCM1251", knb1(KNRZE=[None, None])) == 0
