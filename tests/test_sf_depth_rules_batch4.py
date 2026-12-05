"""Fixture contract for SuccessFactors rule depth batch 4 (Komatsu countries ZAF, BWA, MOZ, NAM):
EC1308-EC1311, COMP263-COMP264, REC100.
Each fixture has one clean row and one bad row; the rule must flag only the bad one."""
import re

import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary

S4 = get_dictionary("s4hana")
SF = "checks/rules/successfactors/"
FILES = {"employee_central": ("EC", 1308, 1311), "compensation": ("COMP", 263, 264),
         "recruiting_onboarding": ("REC", 100, 100)}
BY_ID, MODULE, NEW = {}, {}, []
for mod, (pfx, lo, hi) in FILES.items():
    for r in yaml.safe_load(open(f"{SF}{mod}.yaml"))["rules"]:
        BY_ID[r["id"]] = r
        MODULE[r["id"]] = mod
        m = re.fullmatch(rf"{pfx}(\d+)", r["id"])
        if m and lo <= int(m.group(1)) <= hi:
            NEW.append(r)
MANDATORY = ["id", "field", "check_class", "severity", "dimension", "message",
             "why_it_matters", "rule_authority", "sap_impact", "fix_map", "record_fix_template"]
PI, WP, EE, FC, CI, NR, JR = ("PERINFO", "EMPWORKPERMIT", "EMPEMPLOYMENT", "FOCOMPANY", "COMPINFO",
                              "PAYCOMPNONREC", "JOBREQUISITION")


def frame(table, **cols):
    return pd.DataFrame({f"{table}.{k}": v for k, v in cols.items()})


def permit(country, nat, permits, second=(None, None), status=("A", "A")):
    """u1 holds a permit for `country`; u2 holds `permits[1]` (None = no permit at all)."""
    rows = [(u, c) for u, c in zip(["u1", "u2"], permits) if c]
    return {EE: frame(EE, USERID=["u1", "u2"], PERSON_ID=["p1", "p2"], COUNTRY_OF_COMPANY=[country, country],
                      STATUS=list(status)),
            PI: frame(PI, PERSON_ID=["p1", "p2"], NATIONALITY=list(nat), SECOND_NATIONALITY=list(second),
                      THIRD_NATIONALITY=[None, None]),
            WP: frame(WP, USERID=[u for u, _ in rows], COUNTRY=[c for _, c in rows])}


def pay(table, country, currencies, company_currency=(None, None), cls=(None, None)):
    return {table: frame(table, USERID=["u1", "u2"], CURRENCY=list(currencies)),
            EE: frame(EE, USERID=["u1", "u2"], COMPANY=["C1", "C2"], COUNTRY_OF_COMPANY=[country, country],
                      ASSIGNMENT_CLASS=list(cls)),
            FC: frame(FC, EXTERNAL_CODE=["C1", "C2"], CURRENCY=list(company_currency))}


def req(countries, currencies):
    return {JR: frame(JR, JOB_REQ_ID=["r1", "r2"], COUNTRY=list(countries), CURRENCY=list(currencies))}


CASES = {
    "EC1308": permit("ZAF", ["ZWE", "ZWE"], ["ZAF", "BWA"]),
    "EC1309": permit("BWA", ["ZAF", "ZAF"], ["BWA", None]),
    "EC1310": permit("MOZ", ["PRT", "PRT"], ["MOZ", "ZAF"]),
    "EC1311": permit("NAM", ["ZAF", "ZAF"], ["NAM", None]),
    "COMP263": pay(CI, "ZAF", ["ZAR", "USD"]),
    "COMP264": pay(NR, "NAM", ["NAD", "ZAR"]),
    "REC100": req(["MOZ", "BWA"], ["MZN", "ZAR"]),
}


def fire(rid, tables, scoped_out=False):
    frames = TableFrames(tables, S4, module=MODULE[rid])
    _, res = run_rule(dict(BY_ID[rid]), frames, {})
    if scoped_out and res is None:  # no row in scope: the rule does not apply
        return 0
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_contiguous_and_fully_enriched():
    assert len(NEW) == 7
    for r in NEW:
        for k in MANDATORY:
            assert r.get(k), (r["id"], k)
        assert "__other__" in r["fix_map"], r["id"]
        cols = re.findall(r"`([A-Z0-9]+\.[A-Z0-9_]+)`", r.get("fail_when", "")) + [r["field"]]
        cols += re.findall(r"\{([A-Z0-9]+\.[A-Z0-9_]+)\}", r["record_fix_template"])
        cols += list(r.get("applies_when") or {}) + list(r.get("fields") or [])
        cols += [f"{r['target_table']}.{f}" for f in r.get("target_fields") or []]
        for c in cols:
            assert S4.field(*c.split(".")) is not None, (r["id"], c)


def test_fix_messages_never_echo_personal_identifiers():
    for r in NEW:
        assert not re.search(r"NATIONAL|DOCUMENT_NUMBER|PERSON_ID|NAME", r["record_fix_template"]), r["id"]


def test_every_new_rule_has_a_fixture():
    assert {r["id"] for r in NEW} == set(CASES)


@pytest.mark.parametrize("rid", sorted(CASES))
def test_flags_only_the_bad_row(rid):
    assert fire(rid, CASES[rid]) == 1


@pytest.mark.parametrize("rid,tables", [
    # Citizens of the country need no permit: primary or second nationality.
    ("EC1308", permit("ZAF", ["ZAF", "ZWE"], [None, None], second=(None, "ZAF"))),
    # Terminated employees are out of scope.
    ("EC1309", permit("BWA", ["ZAF", "ZAF"], [None, None], status=("T", "T"))),
    # Another country is out of scope for a country rule.
    ("EC1311", permit("ZMB", ["ZAF", "ZAF"], [None, None])),
    # Legal entity currency maintained: COMP024/COMP084 own the comparison.
    ("COMP263", pay(CI, "ZAF", ["USD", "USD"], company_currency=("ZAR", "ZAR"))),
    ("COMP264", pay(NR, "NAM", ["ZAR", "ZAR"], company_currency=("NAD", "NAD"))),
    # Global assignments are paid in the host currency by design.
    ("COMP263", pay(CI, "BWA", ["ZAR", "USD"], cls=("GA", "GA"))),
    # Malformed codes belong to the ISO regex rules (COMP004, REC083), not here.
    ("REC100", req(["ZAF", "ZAF"], ["zar", "R"])),
    # ZMB is not in scope.
    ("REC100", req(["ZMB", "ZMB"], ["USD", "ZAR"])),
])
def test_out_of_scope_rows_pass(rid, tables):
    assert fire(rid, tables, scoped_out=True) == 0
