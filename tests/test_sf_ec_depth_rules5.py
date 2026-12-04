"""Fixture contract for EC1283-EC1294: job title quality, audit dates, leaver end dates,
termination and leave status lifecycle, hire date order.
Every fixture has one clean row and one bad row; the rule must flag only the bad one."""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")
RULES = yaml.safe_load(open("checks/rules/successfactors/employee_central.yaml"))["rules"]
BY_ID = {r["id"]: r for r in RULES}
NEW = [r for r in RULES if re.fullmatch(r"EC\d+", r["id"]) and 1283 <= int(r["id"][2:]) <= 1294]
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]
EE = "EMPEMPLOYMENT"
FUT, PAST, OLD = "20990101", "20200101", "19900101"
T, F = "true", "false"


def case(**cols):
    """Two-row frame: row 0 is clean, row 1 is bad."""
    cols.setdefault("USERID", ["k1", "k2"])
    return {EE: pd.DataFrame({f"{EE}.{k}": v for k, v in cols.items()})}


CASES = {
    "EC1283": case(JOB_TITLE=["Field Service Technician", " fst01 "], JOB_CODE=["FST01", "FST01"]),
    "EC1284": case(JOB_TITLE=["Field Service Technician", "Field  Service Technician "]),
    "EC1285": case(CREATED_DATE=[OLD, PAST], LAST_MODIFIED=[PAST, OLD]),
    "EC1286": case(SALARY_END_DATE=[PAST, PAST], ELIGIBLE_FOR_SAL_CONTINUATION=[T, F]),
    # Clean row: a leaver (status T) may carry the end date; bad row: active with no termination.
    "EC1287": case(SALARY_END_DATE=[PAST, PAST], STATUS=["T", "A"], TERMINATION_DATE=[None, None]),
    "EC1288": case(BENEFITS_END_DATE=[PAST, PAST], STATUS=["A", "A"], TERMINATION_DATE=[FUT, None]),
    "EC1289": case(STOCK_END_DATE=[PAST, PAST], STATUS=["R", "U"], TERMINATION_DATE=[None, None]),
    "EC1290": case(TERMINATION_DATE=[PAST, PAST], STATUS=["T", "A"]),
    "EC1291": case(STATUS=["T", "T"], TERMINATION_DATE=[None, None], LAST_DATE_WORKED=[PAST, None]),
    "EC1292": case(STATUS=["U", "U"], LEAVE_OF_ABSENCE_RETURN_DATE=[FUT, PAST]),
    "EC1293": case(STATUS=["A", "A"], LEAVE_OF_ABSENCE_START_DATE=[PAST, PAST],
                   LEAVE_OF_ABSENCE_RETURN_DATE=[PAST, None]),
    "EC1294": case(HIRE_DATE=[PAST, OLD], ORIGINAL_START_DATE=[OLD, PAST]),
}


def fire(rid, tables):
    frames = TableFrames(tables, S4, module="employee_central")
    _, res = run_rule(dict(BY_ID[rid]), frames, {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert "EC1282" in BY_ID
    assert [int(r["id"][2:]) for r in NEW] == list(range(1283, 1295))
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


@pytest.mark.parametrize("title,bad", [("Engineer", False), ("Senior Field Engineer", False),
                                       (" Engineer", False), ("Engineer ", False), ("Senior  Engineer", True),
                                       ("Eng\tineer", True), ("x" * 255, False), ("x" * 256, True)])
def test_ec1284_title_shape(title, bad):
    # The regex check strips the value first, so edge spaces are not a finding.
    assert fire("EC1284", case(JOB_TITLE=["Engineer", title])) == int(bad)


def test_ec1290_future_termination_not_flagged():
    # Termination scheduled in the future: still active is correct.
    assert fire("EC1290", case(TERMINATION_DATE=[FUT, FUT], STATUS=["A", "U"])) == 0
