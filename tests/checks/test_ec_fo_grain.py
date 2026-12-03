"""Employee Central foundation-object rules run at their own FO grain, and EC007/EC044 skip pre-hires.

The eight FO tables are cardinality-one children of EMPEMPLOYMENT in joins.yaml, so a rule reading
one FO table without `grain:` was evaluated per employee: an employee with a blank or unknown
department failed "FODEPARTMENT.EXTERNAL_CODE is blank", and every uniqueness rule flagged nearly
every employee as a duplicate. The employee-side reference rules own the unknown-FK finding.
"""

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames, tables_of
from checks.runner import _find_module_yaml, rule_columns, run_rule

FO = ("FOCOMPANY", "FODEPARTMENT", "FOEVENTREASON", "FOLOCATION", "FOJOBCODE", "FODIVISION",
      "FOBUSINESSUNIT", "FOCOSTCENTER")
RULES = {r["id"]: r for r in yaml.safe_load(_find_module_yaml("employee_central").read_text())["rules"]}
NOW = pd.Timestamp("2026-12-03")


def _rule(rid: str) -> dict:
    return {**RULES[rid], "module": "employee_central"}


def _single_fo(rule: dict) -> str | None:
    t = set(tables_of(rule_columns(rule)))
    return next(iter(t)) if len(t) == 1 and next(iter(t)) in FO else None


FO_RULES = sorted(rid for rid, r in RULES.items() if _single_fo(r))


@pytest.mark.parametrize("rid", FO_RULES)
def test_single_fo_rule_resolves_to_its_own_table(rid: str) -> None:
    rule = RULES[rid]
    frames = TableFrames({t: pd.DataFrame() for t in ("EMPEMPLOYMENT", "EMPJOBHIST", *FO)},
                         module="employee_central")
    assert frames.grain_for(rule_columns(rule), rule.get("grain")) == _single_fo(rule), rid


def test_all_fo_rules_found() -> None:
    assert len(FO_RULES) >= 45


def test_ec334_counts_locations_not_employees() -> None:
    emp = pd.DataFrame({"EMPEMPLOYMENT.USERID": ["u1", "u2", "u3"],
                        "EMPEMPLOYMENT.LOCATION": ["L1", "", "GHOST"]})
    loc = pd.DataFrame({"FOLOCATION.EXTERNAL_CODE": ["L1", ""],
                        "FOLOCATION.EFFECTIVE_START_DATE": ["2020-01-01", "2020-01-01"]})
    _, r = run_rule(_rule("EC334"), TableFrames({"EMPEMPLOYMENT": emp, "FOLOCATION": loc},
                                                module="employee_central"), as_of=NOW)
    # two location rows, one with a blank code; employees u2/u3 do not count here
    assert (r.total_count, r.affected_count) == (2, 1)


def test_ec336_uniqueness_on_location_rows() -> None:
    emp = pd.DataFrame({"EMPEMPLOYMENT.USERID": ["u1", "u2", "u3"],
                        "EMPEMPLOYMENT.LOCATION": ["L1", "L1", "L2"]})
    loc = pd.DataFrame({"FOLOCATION.EXTERNAL_CODE": ["L1", "L2"],
                        "FOLOCATION.EFFECTIVE_START_DATE": ["2020-01-01", "2020-01-01"]})
    _, r = run_rule(_rule("EC336"), TableFrames({"EMPEMPLOYMENT": emp, "FOLOCATION": loc},
                                                module="employee_central"), as_of=NOW)
    # many employees sharing one location is not a duplicate location
    assert r is None or r.affected_count == 0


@pytest.mark.parametrize("rid,col", [("EC007", "COMPANY"), ("EC044", "STATUS")])
def test_job_fields_skip_future_starts(rid: str, col: str) -> None:
    emp = pd.DataFrame({"EMPEMPLOYMENT.USERID": ["past", "today", "future", "nostart"],
                        "EMPEMPLOYMENT.START_DATE": ["2019-05-01", "2026-12-03", "2027-01-15", ""],
                        f"EMPEMPLOYMENT.{col}": ["", "", "", ""]})
    _, r = run_rule(_rule(rid), TableFrames({"EMPEMPLOYMENT": emp}, module="employee_central"), as_of=NOW)
    # pre-hire has no job record in force yet; a blank start date is EC006's finding
    assert (r.total_count, r.affected_count) == (2, 2)
