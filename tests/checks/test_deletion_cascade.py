"""A parent's deletion flag reaches its child tables: a credit segment of a customer flagged for deletion,
or the storage-type data under a warehouse view flagged for deletion, is not judged."""
import pandas as pd

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def run(rule, tables, module):
    _, res = run_rule(rule, TableFrames(tables, ECC, module=module), {})
    assert res is not None and not res.error, res and res.error
    return res


def null_rule(field):
    return {"id": "TST1", "field": field, "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m"}


def test_deleted_customer_skips_credit_segment():
    t = {"KNA1": frame("KNA1", KUNNR=["c1", "c2", "c3"], LOEVM=[None, "X", None]),
         "KNKK": frame("KNKK", KUNNR=["c1", "c2", "c3"], KKBER=["1000"] * 3, CTLPC=[None] * 3)}
    res = run(null_rule("KNKK.CTLPC"), t, "sd_customer_master")
    assert res.affected_count == 2
    assert res.details["population_excluded"]["deleted"] == 1


def test_deleted_warehouse_view_skips_storage_types():
    t = {"MARA": frame("MARA", MATNR=["m1", "m2"], LVORM=[None, None]),
         "MLGN": frame("MLGN", MATNR=["m1", "m2"], LGNUM=["W1", "W1"], LVORM=[None, "X"]),
         "MLGT": frame("MLGT", MATNR=["m1", "m2"], LGNUM=["W1", "W1"], LGTYP=["001", "001"], LGPLA=[None, None])}
    res = run(null_rule("MLGT.LGPLA"), t, "material_master")
    assert res.affected_count == 1
    assert res.details["population_excluded"]["deleted"] == 1
