"""Material master depth rules round 3 (MM1491-MM1497): negative MRP quantities, percentages and times.

Each fixture holds one clean row and one bad row; the rule must flag only the bad one.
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
NEW = [r for r in PACK if re.fullmatch(r"MM\d+", r["id"]) and 1491 <= int(r["id"][2:]) <= 1497]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]


def marc(**cols):
    cols = {"MATNR": ["M1", "M2"], "WERKS": ["P1", "P1"], **cols}
    return {"MARC": pd.DataFrame({f"MARC.{k}": v for k, v in cols.items()})}


CASES = {
    "MM1491": marc(KAUSF=[2.5, -1.0]),
    "MM1492": marc(AUSSS=[0.0, -5.0]),
    "MM1493": marc(EISLO=[10.0, -10.0]),
    "MM1494": marc(DZEIT=[5, 5], BEARZ=[1.0, -1.0]),
    "MM1495": marc(UEETO=[10.0, -10.0]),
    "MM1496": marc(UNETO=[5.0, -5.0]),
    "MM1497": marc(MAXLZ=[30, -30]),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="material_master")
    _, res = run_rule(dict(RULES[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][2:]) for r in NEW] == list(range(1491, 1498))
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


def test_mm1494_negative_production_time_flagged():
    assert fire("MM1494", marc(DZEIT=[0, -2], BEARZ=[0.0, 0.0])) == 1
