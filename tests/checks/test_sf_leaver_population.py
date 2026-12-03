"""SuccessFactors leaver gating: terminated/retired employees are not judged on forward-looking records,
except by rules that judge how the record was closed or read the employment status."""
import pandas as pd

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def tables():
    return {
        "EMPEMPLOYMENT": frame("EMPEMPLOYMENT", USERID=["u1", "u2", "u3"], STATUS=["A", "T", "R"]),
        "COMPINFO": frame("COMPINFO", USERID=["u1", "u2", "u3"], PAY_GROUP=[None, None, None],
                          END_DATE=[None, None, None]),
    }


def run(rule):
    _, res = run_rule(rule, TableFrames(tables(), S4, module="compensation"), {})
    assert res is not None and not res.error, res and res.error
    return res


def null_rule(field):
    return {"id": "TST1", "field": field, "check_class": "null_check", "severity": "medium",
            "dimension": "completeness", "message": "m"}


def test_leavers_skipped_on_forward_looking_field():
    res = run(null_rule("COMPINFO.PAY_GROUP"))
    assert res.affected_count == 1
    assert (res.details or {}).get("population_excluded", {}).get("leaver") == 2


def test_closure_rule_still_sees_leavers():
    assert run(null_rule("COMPINFO.END_DATE")).affected_count == 3


def test_population_all_disables_gate():
    assert run({**null_rule("COMPINFO.PAY_GROUP"), "population": "all"}).affected_count == 3
