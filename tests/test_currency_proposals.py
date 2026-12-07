"""The Fix screen's proposals for SuccessFactors pay currency (COMPINFO.CURRENCY): a blank or mismatched currency is
proposed from the legal entity's currency, a wrong one from the company country, each with its basis; a record with
nothing to derive from gets no proposal."""
import pandas as pd
import pytest
import yaml

from checks import auto_fix
from checks.frames import TableFrames
from checks.runner import run_rule

RULES = {r["id"]: r for r in yaml.safe_load(open("checks/rules/successfactors/compensation.yaml"))["rules"]}


def frames(currency, company_currency, country=("ZAF", "NAM", "BWA")):
    users = ["u1", "u2", "u3"]
    return TableFrames({
        "COMPINFO": pd.DataFrame({"COMPINFO.USERID": users, "COMPINFO.CURRENCY": list(currency)}),
        "EMPEMPLOYMENT": pd.DataFrame({"EMPEMPLOYMENT.USERID": users, "EMPEMPLOYMENT.COMPANY": ["C1", "C2", "C3"],
                                       "EMPEMPLOYMENT.COUNTRY_OF_COMPANY": list(country),
                                       "EMPEMPLOYMENT.ASSIGNMENT_CLASS": [None] * 3}),
        "FOCOMPANY": pd.DataFrame({"FOCOMPANY.EXTERNAL_CODE": ["C1", "C2", "C3"],
                                   "FOCOMPANY.CURRENCY": list(company_currency)}),
    })


def proposed(rule_id, f):
    result = run_rule(RULES[rule_id], f)[1]
    return {x["record_key"]: (x["proposed_value"], x["fix_instruction"]) for x in result.record_fixes or []
            if x["proposed_value"]}


@pytest.mark.parametrize("rule_id,data,want", [
    # blank currency: the legal entity's currency; u3's company has none, so no proposal
    ("COMP003", frames([None, "", None], ["ZAR", "NAD", None]),
     {"u1": ("ZAR", "Taken from FOCOMPANY.CURRENCY (ZAR)"), "u2": ("NAD", "Taken from FOCOMPANY.CURRENCY (NAD)")}),
    # implicit fix of an `A` != `B` cross-field rule: copy the other column
    ("COMP024", frames(["USD", "NAD", "EUR"], ["ZAR", "NAD", "BWP"]),
     {"u1": ("ZAR", "Taken from FOCOMPANY.CURRENCY (ZAR)"), "u3": ("BWP", "Taken from FOCOMPANY.CURRENCY (BWP)")}),
    # no legal entity currency: the company country's currency
    ("COMP263", frames(["USD", "ZAR", "EUR"], [None, None, None], ("ZAF", "NAM", "MOZ")),
     {"u1": ("ZAR", "Derived from EMPEMPLOYMENT.COUNTRY_OF_COMPANY (ZAF): ZAR"),
      "u2": ("NAD", "Derived from EMPEMPLOYMENT.COUNTRY_OF_COMPANY (NAM): NAD"),
      "u3": ("MZN", "Derived from EMPEMPLOYMENT.COUNTRY_OF_COMPANY (MOZ): MZN")}),
])
def test_currency_is_proposed_with_its_basis(rule_id, data, want):
    assert auto_fix.validate_auto_fix(RULES[rule_id]) == []
    got = proposed(rule_id, data)
    assert {k.split("=")[-1]: v for k, (v, _) in got.items()} == {k: v for k, (v, _) in want.items()}
    for k, (_, why) in got.items():
        assert why.startswith(want[k.split("=")[-1]][1])
