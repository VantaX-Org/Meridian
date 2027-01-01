"""Fixture contract for SuccessFactors rule depth batch 5 (pilot countries ZAF, BWA, MOZ, NAM):
EC1312-EC1313, pay scale area and pay scale type against the legal entity country.
Each fixture has one clean row and one bad row; the rule must flag only the bad one."""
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
NEW = [r for r in RULES if re.fullmatch(r"EC13(1[2-3])", r["id"])]
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]
EE = "EMPEMPLOYMENT"
FO = {"EC1312": ("FOPAYSCALEAREA", "PAY_SCALE_AREA"), "EC1313": ("FOPAYSCALETYPE", "PAY_SCALE_TYPE")}


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def tables(rid, country, fo_countries, cls=(None, None), codes=("A1", "A2")):
    """u1 and u2 work for a `country` legal entity on pay scale codes A1 / A2 of `fo_countries`."""
    fo, col = FO[rid]
    return {EE: frame(EE, USERID=["u1", "u2"], COUNTRY_OF_COMPANY=[country, country],
                      ASSIGNMENT_CLASS=list(cls), **{col: list(codes)}),
            fo: frame(fo, CODE=["A1", "A2"], COUNTRY=list(fo_countries), IS_CURRENT=["true", "true"])}


CASES = {"EC1312": tables("EC1312", "ZAF", ["ZAF", "NAM"]),
         "EC1313": tables("EC1313", "MOZ", ["MOZ", "ZAF"])}


def fire(rid, tbls, scoped_out=False):
    _, res = run_rule(dict(BY_ID[rid]), TableFrames(tbls, S4, module="employee_central"), {})
    if scoped_out and res is None:  # no row in scope: the rule does not apply
        return 0
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert len(NEW) == 2
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = re.findall(r"`([A-Z0-9]+\.[A-Z0-9_]+)`", r["fail_when"]) + [r["field"]]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        cols += list(r.get("applies_when") or {})
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_join_edges_exist():
    joins = yaml.safe_load(open("sap/dictionaries/joins.yaml"))
    edges = {(e["parent"], e["child"]) for e in joins["edges"]} if isinstance(joins, dict) else set()
    assert {(EE, "FOPAYSCALEAREA"), (EE, "FOPAYSCALETYPE")} <= edges


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_bad_row(rid):
    assert fire(rid, CASES[rid]) == 1


def test_any_country_not_a_fixed_list():
    """The rule judges every legal entity country, not a fixed list of them."""
    assert fire("EC1312", tables("EC1312", "ZMB", ["ZMB", "ZAF"])) == 1


@pytest.mark.parametrize("rid,tbls", [
    # Any country: an employee whose pay scale area is of the legal entity's own country passes.
    ("EC1312", tables("EC1312", "ZMB", ["ZMB", "ZMB"])),
    # Pay scale FO not extracted or without a country: nothing to compare, no flag.
    ("EC1313", tables("EC1313", "BWA", [None, None])),
    # Code points at no FO row: orphan checks own that, not the country rule.
    ("EC1312", tables("EC1312", "NAM", ["ZAF", "ZAF"], codes=("X9", "X8"))),
    # Global assignments are excluded.
    ("EC1313", tables("EC1313", "BWA", ["ZAF", "ZAF"], cls=("GA", "GA"))),
    # No pay scale on the employee: EC186 territory, not this rule.
    ("EC1312", tables("EC1312", "ZAF", ["NAM", "NAM"], codes=(None, None))),
])
def test_out_of_scope_rows_pass(rid, tbls):
    assert fire(rid, tbls, scoped_out=True) == 0
