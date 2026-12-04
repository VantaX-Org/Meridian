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
        "EMPEMPLOYMENT": frame("EMPEMPLOYMENT", USERID=["u1", "u2", "u3", "u4"], STATUS=["A", "T", "R", "A"],
                                  IS_CONTINGENT_WORKER=["false", "false", "false", "true"]),
        "COMPINFO": frame("COMPINFO", USERID=["u1", "u2", "u3", "u4"], PAY_GROUP=[None] * 4,
                          END_DATE=[None] * 4),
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
    assert res.details["population_excluded"].get("contingent") == 1


def test_closure_rule_still_sees_leavers():
    assert run(null_rule("COMPINFO.END_DATE")).affected_count == 3  # contingent row still excluded: it does not read the flag


def test_contingent_rule_reads_flag_ungated():
    res = run(null_rule("EMPEMPLOYMENT.IS_CONTINGENT_WORKER"))
    assert "contingent" not in (res.details or {}).get("population_excluded", {})


def test_population_all_disables_gate():
    assert run({**null_rule("COMPINFO.PAY_GROUP"), "population": "all"}).affected_count == 4
