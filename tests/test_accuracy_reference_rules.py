"""Accuracy rules against a reference source: customer (SDCM1317-SDCM1322), material (MM1547-MM1551)
and Employee Central (EC1315-EC1316).

Each fixture holds one record that agrees with its reference and one that does not; the rule must flag
only the second. Every rule is an accuracy rule and names only fields the dictionaries know.
"""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

PACKS = {
    "sd_customer_master": "checks/rules/ecc/sd_customer_master.yaml",
    "material_master": "checks/rules/ecc/material_master.yaml",
    "employee_central": "checks/rules/successfactors/employee_central.yaml",
}
NEW = {
    "sd_customer_master": [f"SDCM{n}" for n in range(1317, 1323)],
    "material_master": [f"MM{n}" for n in range(1547, 1552)],
    "employee_central": ["EC1315", "EC1316"],
}
BY_ID = {
    r["id"]: (m, r)
    for m, p in PACKS.items()
    for r in yaml.safe_load(open(p))["rules"]
    if r["id"] in NEW[m]
}
S4 = get_dictionary("s4hana")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def affected(rid, tables):
    m, rule = BY_ID[rid]
    _, res = run_rule(dict(rule), TableFrames(tables, S4, module=m), {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def kna1_adrc(kna1, adrc):
    base = dict(KUNNR=["C1", "C2"], ADRNR=["A1", "A2"], LAND1=["ZA", "ZA"], ORT01=["Durban", "Durban"],
                PSTLZ=["4001", "4001"], REGIO=["KZN", "KZN"])
    ab = dict(ADDRNUMBER=["A1", "A2"], COUNTRY=["ZA", "ZA"], CITY1=["Durban", "Durban"],
              POST_CODE1=["4001", "4001"], REGION=["KZN", "KZN"])
    return {"KNA1": frame("KNA1", **{**base, **kna1}), "ADRC": frame("ADRC", **{**ab, **adrc})}


T005S = frame("T005S", LAND1=["ZA", "ZA"], BLAND=["KZN", "GP"])
T006 = frame("T006", MSEHI=["KG", "M3"])


def mara(**c):
    return {"MARA": frame("MARA", **{"MATNR": ["M1", "M2"], **c}), "T006": T006}


def marm(**c):
    return {"MARM": frame("MARM", **{"MATNR": ["M1", "M2"], "MEINS": ["EA", "EA"], **c}), "T006": T006}


def emp(**c):
    base = dict(USERID=["u1", "u2"], COMPANY=["ZA01", "ZA01"], LOCATION=["L1", "L2"],
                COUNTRY_OF_COMPANY=["ZAF", "ZAF"], IS_CURRENT=["true", "true"])
    return frame("EMPEMPLOYMENT", **{**base, **c})


CASES = {
    "SDCM1317": kna1_adrc({}, {"COUNTRY": ["ZA", "NA"]}),
    "SDCM1318": kna1_adrc({}, {"CITY1": ["Durban", "Pinetown"]}),
    "SDCM1319": kna1_adrc({}, {"POST_CODE1": ["4001", "3610"]}),
    "SDCM1320": kna1_adrc({}, {"REGION": ["KZN", "GP"]}),
    "SDCM1321": {"KNA1": frame("KNA1", KUNNR=["C1", "C2"], LAND1=["ZA", "ZA"], REGIO=["KZN", "XX"]),
                 "T005S": T005S},
    "SDCM1322": {"KNKK": frame("KNKK", KUNNR=["C1", "C2"], KKBER=["1000", "9999"]),
                 "T014": frame("T014", KKBER=["1000"])},
    "MM1547": mara(GEWEI=["KG", "XX"]),
    "MM1548": mara(VOLEH=["M3", "XX"]),
    "MM1549": marm(GEWEI=["KG", "XX"]),
    "MM1550": marm(VOLEH=["M3", "XX"]),
    "MM1551": {"MARC": frame("MARC", MATNR=["M1", "M2"], WERKS=["P1", "P1"], HERKL=["ZA", "ZA"],
                             HERKR=["KZN", "XX"]), "T005S": T005S},
    "EC1315": {"EMPEMPLOYMENT": emp(),
               "FOLOCATION": frame("FOLOCATION", EXTERNAL_CODE=["L1", "L2"], LEGAL_ENTITY=["ZA01", "NA01"],
                                   IS_CURRENT=["true", "true"])},
    "EC1316": {"EMPEMPLOYMENT": emp(),
               "PAYMENTINFO": frame("PAYMENTINFO", USERID=["u1", "u2"], JOB_COUNTRY=["ZAF", "NAM"])},
}


def test_every_new_rule_is_accuracy_with_known_fields():
    assert set(BY_ID) == {i for ids in NEW.values() for i in ids}
    for rid, (_, r) in BY_ID.items():
        assert r["dimension"] == "accuracy", rid
        assert r.get("enabled", True), rid
        cols = re.findall(r"`([A-Z0-9_]+\.[A-Z0-9_]+)`", r.get("fail_when", "")) + [r["field"]]
        cols += list(r.get("fields") or [])
        cols += [f"{r['target_table']}.{f}" for f in r.get("target_fields") or []]
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (rid, c)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_disagreeing_record(rid):
    assert affected(rid, CASES[rid]) == 1
