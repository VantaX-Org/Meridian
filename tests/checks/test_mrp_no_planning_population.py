"""Materials on an MRP type whose procedure is "no planning" (read from T438A, so customer Z-types count too)
are not judged on MRP planning parameters, but still are on everything else."""
import pandas as pd

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc6")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def tables(with_t438a=True):
    t = {"MARC": frame("MARC", MATNR=["m1", "m2", "m3"], WERKS=["P1"] * 3, DISMM=["PD", "Z1", "ND"],
                       DISPO=[None] * 3, EKGRP=[None] * 3, LVORM=[None] * 3)}
    if with_t438a:
        t["T438A"] = frame("T438A", DISMM=["PD", "Z1", "ND"], DISVF=["M", "N", "N"])
    return t


def run(field, **kw):
    rule = {"id": "TST1", "field": field, "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m"}
    _, res = run_rule(rule, TableFrames(tables(**kw), ECC, module="material_master"), {})
    assert res is not None and not res.error, res and res.error
    return res


def test_no_planning_types_skipped_on_mrp_fields():
    res = run("MARC.DISPO")
    assert res.affected_count == 1
    assert res.details["population_excluded"].get("no_planning") == 2


def test_no_planning_still_judged_on_other_fields():
    res = run("MARC.EKGRP")
    assert res.affected_count == 3


def test_missing_t438a_is_unverified_not_excluded():
    res = run("MARC.DISPO", with_t438a=False)
    assert res.affected_count == 3


def test_mrp_area_segment_uses_its_own_mrp_type():
    t = {"MDMA": frame("MDMA", MATNR=["m1", "m2"], BERID=["A1", "A2"], DISMM=["PD", "Z1"], DISPO=[None, None]),
         "T438A": frame("T438A", DISMM=["PD", "Z1"], DISVF=["M", "N"])}
    rule = {"id": "TST2", "field": "MDMA.DISPO", "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m"}
    _, res = run_rule(rule, TableFrames(t, ECC, module="material_master"), {})
    assert res is not None and not res.error, res and res.error
    assert res.affected_count == 1
    assert res.details["population_excluded"].get("no_planning") == 1
