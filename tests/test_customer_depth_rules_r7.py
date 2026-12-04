"""Customer master depth rules round 7 (SDCM1299-SDCM1304): KNVH field depth. Copy routine and
hierarchy assignment numbers (NUMC), the rebate and pricing flags (XFELD), and the extension delta
between a current hierarchy node's flags and the same flags on its sales area (KNVV)."""

import re

import pandas as pd
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/sd_customer_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
FIRST, LAST = 1299, 1304
NEW = [r for r in PACK if re.fullmatch(r"SDCM\d+", r["id"]) and FIRST <= int(r["id"][4:]) <= LAST]
S4 = get_dictionary("s4hana")
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message", "why_it_matters",
             "rule_authority", "sap_impact", "fix_map", "record_fix_template"]


def fire(rid, tables):
    _, res = run_rule(dict(RULES[rid]), TableFrames(tables, S4, module="sd_customer_master"), {})
    if res is None:
        return 0
    assert not res.error, (rid, res.error)
    return res.affected_count


def tables(knvh_cols, knvv_cols=None, kunnr=("A",), datbi="99991231", knvv_rows=None):
    n = len(kunnr)
    h = {"KNVH.HITYP": ["A"] * n, "KNVH.KUNNR": list(kunnr), "KNVH.VKORG": ["1000"] * n,
         "KNVH.VTWEG": ["10"] * n, "KNVH.SPART": ["00"] * n, "KNVH.DATAB": ["20200101"] * n,
         "KNVH.DATBI": [datbi] * n, "KNVH.HKUNNR": ["T"] * n, "KNVH.HVKORG": ["1000"] * n,
         "KNVH.HVTWEG": ["10"] * n, "KNVH.HSPART": ["00"] * n}
    h.update({f"KNVH.{k}": v for k, v in knvh_cols.items()})
    rows = list(kunnr) if knvv_rows is None else list(knvv_rows)
    m = len(rows)
    v = {"KNVV.KUNNR": rows, "KNVV.VKORG": ["1000"] * m, "KNVV.VTWEG": ["10"] * m,
         "KNVV.SPART": ["00"] * m, "KNVV.LOEVM": [""] * m}
    v.update({f"KNVV.{k}": val for k, val in (knvv_cols or {}).items()})
    return {"KNA1": pd.DataFrame({"KNA1.KUNNR": list(kunnr), "KNA1.LOEVM": [""] * n}),
            "KNVH": pd.DataFrame(h), "KNVV": pd.DataFrame(v)}


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][4:]) for r in NEW] == list(range(FIRST, LAST + 1))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = [r["field"], *r.get("fields", []), *r.get("applies_when", {})]
        cols += re.findall(r"\{([A-Z0-9_]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_grpno_non_numeric_flagged():
    assert fire("SDCM1299", tables({"GRPNO": ["1A", "001"]}, kunnr=("A", "B"))) == 1


def test_grpno_numeric_passes():
    assert fire("SDCM1299", tables({"GRPNO": ["000", "1"]}, kunnr=("A", "B"))) == 0


def test_hzuor_non_numeric_flagged():
    assert fire("SDCM1300", tables({"HZUOR": ["X1", "01"]}, kunnr=("A", "B"))) == 1


def test_hzuor_numeric_passes():
    assert fire("SDCM1300", tables({"HZUOR": ["00", "01"]}, kunnr=("A", "B"))) == 0


def test_bokre_bad_flag_flagged():
    assert fire("SDCM1301", tables({"BOKRE": ["x", "X"]}, kunnr=("A", "B"))) == 1


def test_bokre_valid_flags_pass():
    assert fire("SDCM1301", tables({"BOKRE": ["", "X"]}, kunnr=("A", "B"))) == 0


def test_prfre_bad_flag_flagged():
    assert fire("SDCM1302", tables({"PRFRE": ["1", "X"]}, kunnr=("A", "B"))) == 1


def test_prfre_valid_flags_pass():
    assert fire("SDCM1302", tables({"PRFRE": ["", "X"]}, kunnr=("A", "B"))) == 0


def test_prfre_delta_to_sales_area_flagged():
    # A: node X, sales area blank (delta); B: both X
    assert fire("SDCM1303", tables({"PRFRE": ["X", "X"]}, {"PRFRE": ["", "X"]}, kunnr=("A", "B"))) == 1


def test_prfre_same_as_sales_area_passes():
    assert fire("SDCM1303", tables({"PRFRE": ["X", ""]}, {"PRFRE": ["X", ""]}, kunnr=("A", "B"))) == 0


def test_prfre_delta_skips_node_without_sales_area():
    # missing KNVV row is SDCM1294's finding; never flagged twice
    assert fire("SDCM1303", tables({"PRFRE": ["X"]}, {"PRFRE": []}, knvv_rows=[])) == 0


def test_prfre_delta_skips_delimited_assignment():
    assert fire("SDCM1303", tables({"PRFRE": ["X"]}, {"PRFRE": [""]}, datbi="20231231")) == 0


def test_bokre_delta_to_sales_area_flagged():
    assert fire("SDCM1304", tables({"BOKRE": ["", "X"]}, {"BOKRE": ["X", "X"]}, kunnr=("A", "B"))) == 1


def test_bokre_same_as_sales_area_passes():
    assert fire("SDCM1304", tables({"BOKRE": ["X", ""]}, {"BOKRE": ["X", ""]}, kunnr=("A", "B"))) == 0


def test_bokre_delta_skips_deleted_sales_area():
    t = tables({"BOKRE": ["X"]}, {"BOKRE": [""]})
    t["KNVV"]["KNVV.LOEVM"] = ["X"]
    assert fire("SDCM1304", t) == 0
