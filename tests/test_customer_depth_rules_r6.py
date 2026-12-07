"""Customer master depth rules round 6 (SDCM1302-SDCM1310): the KNVH customer hierarchy (loops,
parent and node sales areas that are missing or flagged for deletion, overlapping and inverted
validity), the customer number inside its account group's number range (KNA1 -> T077D -> NRIV),
and the CVI contact link of each KNVK contact person."""

import re

import pandas as pd
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACK = yaml.safe_load(open("checks/rules/ecc/sd_customer_master.yaml"))["rules"]
RULES = {r["id"]: r for r in PACK}
FIRST, LAST = 1290, 1298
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


def kna1(*kunnr, loevm=None):
    return pd.DataFrame({"KNA1.KUNNR": list(kunnr), "KNA1.LOEVM": loevm or [""] * len(kunnr)})


def knvh(rows, **cols):
    """rows: (KUNNR, HKUNNR) in sales area 1000/10/00, hierarchy type A, open-ended from 2020."""
    n = len(rows)
    d = {"KNVH.HITYP": ["A"] * n, "KNVH.KUNNR": [r[0] for r in rows], "KNVH.VKORG": ["1000"] * n,
         "KNVH.VTWEG": ["10"] * n, "KNVH.SPART": ["00"] * n, "KNVH.DATAB": ["20200101"] * n,
         "KNVH.DATBI": ["99991231"] * n, "KNVH.HKUNNR": [r[1] for r in rows], "KNVH.HVKORG": ["1000"] * n,
         "KNVH.HVTWEG": ["10"] * n, "KNVH.HSPART": ["00"] * n}
    d.update({f"KNVH.{k}": v for k, v in cols.items()})
    return pd.DataFrame(d)


def knvv(*kunnr, loevm=None):
    n = len(kunnr)
    return pd.DataFrame({"KNVV.KUNNR": list(kunnr), "KNVV.VKORG": ["1000"] * n, "KNVV.VTWEG": ["10"] * n,
                         "KNVV.SPART": ["00"] * n, "KNVV.LOEVM": loevm or [""] * n})


def hier(rows, knvv_df, **cols):
    custs = sorted({r[0] for r in rows})
    return {"KNA1": kna1(*custs), "KNVH": knvh(rows, **cols), "KNVV": knvv_df}


def test_ids_contiguous_and_fully_enriched():
    assert [int(r["id"][4:]) for r in NEW] == list(range(FIRST, LAST + 1))
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = [r["field"], *r.get("fields", []), *r.get("applies_when", {}),
                *r.get("id_qualifiers", []), *r.get("parent_qualifiers", [])]
        cols += re.findall(r"\{([A-Z0-9_]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_hierarchy_loop_flagged():
    # A -> B -> A loops; C -> A hangs off the loop and is not in it
    assert fire("SDCM1302", hier([("A", "B"), ("B", "A"), ("C", "A")], knvv("A", "B", "C"))) == 2


def test_hierarchy_without_loop_passes():
    assert fire("SDCM1302", hier([("A", "B"), ("B", "T"), ("C", "A")], knvv("A", "B", "C", "T"))) == 0


def test_same_customer_in_other_sales_area_is_not_a_loop():
    # A in 1000 reports to B in 1000; B in 1000 reports to A in sales org 2000: a different node
    t = hier([("A", "B"), ("B", "A")], knvv("A", "B"), HVKORG=["1000", "2000"])
    assert fire("SDCM1302", t) == 0


def test_delimited_assignment_not_walked():
    t = hier([("A", "B"), ("B", "A")], knvv("A", "B"), DATBI=["99991231", "20210101"])
    assert fire("SDCM1302", t) == 0


def test_parent_missing_flagged():
    # B is not a customer at all; T exists in the sales area
    assert fire("SDCM1303", hier([("A", "B"), ("C", "T")], knvv("A", "C", "T"))) == 1


def test_parent_existing_passes_and_top_node_out_of_scope():
    assert fire("SDCM1303", hier([("A", "T"), ("T", "")], knvv("A", "T"))) == 0


def test_parent_sales_area_deleted_flagged():
    assert fire("SDCM1304", hier([("A", "T"), ("C", "U")], knvv("A", "C", "T", "U", loevm=["", "", "X", ""]))) == 1


def test_parent_sales_area_active_passes():
    assert fire("SDCM1304", hier([("A", "T")], knvv("A", "T"))) == 0


def test_node_sales_area_deleted_flagged():
    assert fire("SDCM1305", hier([("A", "T"), ("C", "T")], knvv("A", "C", "T", loevm=["X", "", ""]))) == 1


def test_node_sales_area_active_passes():
    assert fire("SDCM1305", hier([("A", "T")], knvv("A", "T"))) == 0


def test_node_without_sales_area_flagged():
    assert fire("SDCM1306", hier([("A", "T"), ("C", "T")], knvv("A", "T"))) == 1


def test_node_with_sales_area_passes():
    assert fire("SDCM1306", hier([("A", "T"), ("C", "T")], knvv("A", "C", "T"))) == 0


def test_overlapping_validity_flagged():
    t = hier([("A", "T"), ("A", "U")], knvv("A", "T", "U"), DATAB=["20200101", "20230101"],
             DATBI=["20241231", "99991231"])
    assert fire("SDCM1307", t) >= 1


def test_consecutive_validity_passes():
    t = hier([("A", "T"), ("A", "U")], knvv("A", "T", "U"), DATAB=["20200101", "20230101"],
             DATBI=["20221231", "99991231"])
    assert fire("SDCM1307", t) == 0


def test_inverted_validity_flagged():
    t = hier([("A", "T"), ("C", "T")], knvv("A", "C", "T"), DATAB=["20200101", "20230101"],
             DATBI=["99991231", "20221231"])
    assert fire("SDCM1308", t) == 1


def test_valid_dates_pass():
    assert fire("SDCM1308", hier([("A", "T")], knvv("A", "T"))) == 0


def number_range(kunnr, loevm=None):
    n = len(kunnr)
    return {
        "KNA1": pd.DataFrame({"KNA1.KUNNR": kunnr, "KNA1.KTOKD": ["0001"] * n, "KNA1.LOEVM": loevm or [""] * n}),
        "T077D": pd.DataFrame({"T077D.KTOKD": ["0001"], "T077D.NUMKR": ["01"]}),
        "NRIV": pd.DataFrame({"NRIV.OBJECT": ["DEBITOR", "KREDITOR"], "NRIV.SUBOBJECT": ["", ""],
                              "NRIV.NRRANGENR": ["01", "01"], "NRIV.TOYEAR": ["0000", "0000"],
                              "NRIV.FROMNUMBER": ["0000100000", "0000000001"],
                              "NRIV.TONUMBER": ["0000199999", "0099999999"]}),
    }


def test_customer_number_outside_range_flagged():
    # the supplier range 01 would contain 0000200001; only the DEBITOR range counts
    assert fire("SDCM1309", number_range(["0000100005", "0000200001"])) == 1


def test_customer_number_inside_range_passes():
    assert fire("SDCM1309", number_range(["0000100005", "0000199999"])) == 0


def test_deleted_customer_outside_range_skipped():
    assert fire("SDCM1309", number_range(["0000100005", "0000200001"], loevm=["", "X"])) == 0


def contacts(linked_customer):
    return {
        "KNA1": kna1("C1"),
        "KNVK": pd.DataFrame({"KNVK.PARNR": ["0000000001", "0000000002"], "KNVK.KUNNR": ["C1", ""],
                              "KNVK.LIFNR": ["", "V1"]}),
        "CVI_CUST_LINK": pd.DataFrame({"CVI_CUST_LINK.PARTNER_GUID": ["G1"],
                                       "CVI_CUST_LINK.CUSTOMER": [linked_customer]}),
        "CVI_CUST_CT_LINK": pd.DataFrame({"CVI_CUST_CT_LINK.PARTNER_GUID": ["G1"],
                                          "CVI_CUST_CT_LINK.PERSON_GUID": ["P1"],
                                          "CVI_CUST_CT_LINK.CUSTOMER_CONT": ["0000000001"]}),
    }


def test_contact_linked_under_its_customer_passes():
    assert fire("SDCM1310", contacts("C1")) == 0


def test_contact_linked_under_other_customer_flagged():
    # the link exists, but under a business partner of another customer; the vendor contact is out of scope
    assert fire("SDCM1310", contacts("C9")) == 1
