"""A rule that reads only a parent's field, with a child only in applies_when, judges each parent once:
a material missing its division is one finding however many sales orgs it is extended to."""
import pandas as pd

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def test_material_flagged_once_across_sales_orgs():
    rule = {"id": "TST2", "field": "MARA.SPART", "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m", "applies_when": {"MVKE.VKORG": ["1000", "2000", "3000"]}}
    t = {"MARA": frame("MARA", MATNR=["m1", "m2"], SPART=[None, "01"]),
         "MVKE": frame("MVKE", MATNR=["m1", "m1", "m1", "m2"], VKORG=["1000", "2000", "3000", "1000"],
                       VTWEG=["10"] * 4)}
    _, res = run_rule(rule, TableFrames(t, ECC, module="material_master"), {})
    assert res is not None and not res.error, res and res.error
    assert res.affected_count == 1
    assert res.total_count == 2
