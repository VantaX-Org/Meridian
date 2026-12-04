"""Customer master depth rules round 5 (SDCM1295-SDCM1301): sales area without a company code
record in its owning company code (KNVV -> TVKO -> KNB1), repeated partner rows, and
wrong-purpose names and search terms on customers that are neither blocked nor deleted."""

import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/sd_customer_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
FIRST, LAST = 1295, 1301
NEW = [r for r in PACK if re.fullmatch(r"SDCM\d+", r["id"]) and FIRST <= int(r["id"][4:]) <= LAST]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message", "why_it_matters",
             "rule_authority", "sap_impact", "fix_map", "record_fix_template"]
TEXT = {"SDCM1297": "NAME1", "SDCM1298": "NAME2", "SDCM1299": "NAME3", "SDCM1300": "NAME4",
        "SDCM1301": "SORTL"}


def fire(rid, tables):
    _, res = run_rule(dict(RULES[rid]), TableFrames(tables, S4, module="sd_customer_master"), {})
    if res is None:
        return 0
    assert not res.error, (rid, res.error)
    return res.affected_count


def sales_area(kvkorg, loevm=""):
    return {
        "KNVV": pd.DataFrame({"KNVV.KUNNR": ["C1", "C2"], "KNVV.VKORG": kvkorg,
                              "KNVV.LOEVM": [loevm, loevm]}),
        "TVKO": pd.DataFrame({"TVKO.VKORG": ["1000", "2000"], "TVKO.BUKRS": ["1000", "2000"]}),
        "KNB1": pd.DataFrame({"KNB1.KUNNR": ["C1", "C2"], "KNB1.BUKRS": ["1000", "9999"],
                              "KNB1.LOEVM": ["", ""]}),
    }


def kna1(field, bad, **extra):
    d = {"KNA1.KUNNR": ["C1", "C2"], f"KNA1.{field}": ["ACME LTD", bad],
         "KNA1.LOEVM": ["", ""], "KNA1.SPERR": ["", ""]}
    d.update({f"KNA1.{k}": v for k, v in extra.items()})
    return {"KNA1": pd.DataFrame(d)}


def knvp(partners):
    n = len(partners)
    return {"KNVP": pd.DataFrame({"KNVP.KUNNR": ["C1"] * n, "KNVP.VKORG": ["1000"] * n,
                                  "KNVP.VTWEG": ["10"] * n, "KNVP.SPART": ["00"] * n,
                                  "KNVP.PARVW": ["WE"] * n, "KNVP.PARZA": ["000", "001", "002"][:n],
                                  "KNVP.KUNN2": partners})}


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][4:]) for r in NEW] == list(range(FIRST, LAST + 1))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = [r["field"], *r.get("fields", []), *r.get("applies_when", {})]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_sales_area_without_company_code_flagged():
    # C2 sits in sales org 2000 (company code 2000) but only holds KNB1 for 9999
    assert fire("SDCM1295", sales_area(["1000", "2000"])) == 1


def test_sales_area_with_company_code_passes():
    t = sales_area(["1000", "2000"])
    t["KNB1"] = t["KNB1"].assign(**{"KNB1.BUKRS": ["1000", "2000"]})
    assert fire("SDCM1295", t) == 0


def test_sales_area_flagged_for_deletion_skipped():
    assert fire("SDCM1295", sales_area(["1000", "2000"], loevm="X")) == 0


def test_repeated_partner_flagged_both_rows():
    assert fire("SDCM1296", knvp(["C5", "C5", "C6"])) == 2


def test_distinct_partners_pass():
    assert fire("SDCM1296", knvp(["C5", "C6", "C7"])) == 0


@pytest.mark.parametrize("rid,field", sorted(TEXT.items()))
def test_wrong_purpose_text_flagged(rid, field):
    assert fire(rid, kna1(field, "OLD CUSTOMER - DO NOT USE")) == 1


@pytest.mark.parametrize("rid,field", sorted(TEXT.items()))
def test_clean_text_passes(rid, field):
    assert fire(rid, kna1(field, "USEFUL TRADING CC")) == 0


@pytest.mark.parametrize("rid,field", sorted(TEXT.items()))
def test_already_blocked_or_deleted_skipped(rid, field):
    assert fire(rid, kna1(field, "OBSOLETE", SPERR=["", "X"])) == 0
    assert fire(rid, kna1(field, "OBSOLETE", LOEVM=["", "X"])) == 0
