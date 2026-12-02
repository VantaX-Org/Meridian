"""Every column a licensed object's rules read is extracted.

ABAP objects: each rule column (and exists_check target column, unless the rule is cross_object and so
fed by the other object's extract) is in the extraction plan. SuccessFactors objects: the connector reads
every mapped property of a table a rule touches, so each rule column must exist in the canonical
dictionary with a source property. Auto-fix guard, copy and lookup columns, and the reference table a
lookup reads (LFM1.PLIFZ for MARC.PLIFZ), count as rule columns: a fix with nothing to read proposes nothing.
"""

import pytest

from checks import auto_fix
from checks.runner import extract_target_columns, module_rules, rule_columns
from sap.ddic import dictionary_for_system, get_dictionary
from sap.extraction_plan import plan_modules

ABAP = ["material_master", "sd_customer_master", "business_partner"]
SF = ["employee_central", "compensation", "benefits", "payroll_integration", "performance_goals",
      "succession_planning", "recruiting_onboarding", "learning_management", "time_attendance"]


def _cols(rule: dict) -> list[str]:
    cols = rule_columns(rule) + extract_target_columns(rule) + auto_fix.columns(rule) + auto_fix.reference_columns(rule)
    return [c for c in cols if "." in c]


@pytest.mark.parametrize("module", ABAP)
def test_abap_rule_columns_are_planned(module: str) -> None:
    d = get_dictionary("ecc6")
    plan = plan_modules([module], d, include_disabled=True)
    have = {f"{t}.{c}" for t, p in plan.items() for c in p.columns()}
    missing = sorted({f"{r['id']}:{c}" for r in module_rules(module) for c in _cols(r)
                      if d.table(c.split(".")[0]) is not None and c not in have})
    assert not missing, missing


@pytest.mark.parametrize("module", SF)
def test_sf_rule_columns_have_a_source(module: str) -> None:
    d = dictionary_for_system("successfactors")
    missing = []
    for r in module_rules(module):
        for c in _cols(r):
            table, field = c.split(".", 1)
            t = d.table(table)
            f = t.fields.get(field) if t else None
            if f is None or (t.provenance.startswith("canonical:successfactors") and not f.source):
                missing.append(f"{r['id']}:{c}")
    assert not missing, missing
