"""Every TABLE.FIELD an enabled rule reads (exists targets and auto-fix columns included) is pulled by the extraction of its module.

ABAP systems (ECC, S/4HANA on premise, EWM) are extracted from ``sap.extraction_plan.plan_modules``
(api/services/connectivity_manager.py ``extract_modules``), so that plan is what is checked here, per
system type against the SAP-standard dictionary of its release. A column missing from the plan means
the rule reports not_evaluable on every run, however clean the data.
"""

from __future__ import annotations

import pytest

from checks.frames import _MOVED
from checks import auto_fix
from checks.runner import extract_target_columns, module_rules, rule_columns
from sap.ddic import Dictionary, dictionary_for_system
from sap.extraction_plan import ABAP_SYSTEM_TYPES, MODULES_BY_SYSTEM, ORG_CONTEXT, TablePlan, plan_modules

# Columns enabled rules read that are not fields of any SAP table, so no extraction can pull them.
# FLEET_MASTER is a canonical view (sap/dictionaries/canonical/fleet.yaml): odometer readings, service
# dates and customer extensions with no plain DDIC field. It is filled from an uploaded fleet sheet
# (checks/rules/warehouse/column_map.yaml), never from SAP. Rules FLEET005-008, 013, 014, 016, 018,
# 021, 022, 036, 037, 039, 050 read it.
KNOWN_NOT_IN_DDIC: frozenset[str] = frozenset({
    "FLEET_MASTER.CURRENT_KM", "FLEET_MASTER.DRIVER_ID", "FLEET_MASTER.EQUNR",
    "FLEET_MASTER.INSURANCE_EXPIRY", "FLEET_MASTER.LAST_SERVICE_DATE",
    "FLEET_MASTER.NEXT_SERVICE_DUE", "FLEET_MASTER.SERVICE_KM",
})

CASES = [(st, m) for st in ABAP_SYSTEM_TYPES for m in MODULES_BY_SYSTEM[st]]


def _planned(plans: dict[str, TablePlan], col: str) -> bool:
    t, f = col.split(".", 1)
    return t in plans and f in plans[t].columns()


def _rules(module: str) -> list[dict]:
    try:
        return [r for r in module_rules(module) if r.get("enabled", True)]
    except FileNotFoundError:
        pytest.skip(f"{module} has no rule pack")


@pytest.mark.parametrize(("system_type", "module"), CASES)
def test_every_enabled_rule_column_is_extracted(system_type: str, module: str) -> None:
    d: Dictionary = dictionary_for_system(system_type)
    plans = plan_modules([module], d, system_type=system_type)
    missing: dict[str, set[str]] = {}
    for rule in _rules(module):
        cols = rule_columns(rule) + extract_target_columns(rule) + auto_fix.columns(rule) + auto_fix.reference_columns(rule)
        for col in cols:
            if "." not in col or col in KNOWN_NOT_IN_DDIC or _planned(plans, col):
                continue
            # an S/4 field read on ECC from its ECC home (VBAK.GBSTK -> VBUK.GBSTK), checks/frames.py
            if d.field(*col.split(".", 1)) is None and col in _MOVED and _planned(plans, _MOVED[col]):
                continue
            missing.setdefault(col, set()).add(str(rule.get("id") or rule.get("check_id")))
    assert not missing, {c: sorted(ids) for c, ids in sorted(missing.items())}


@pytest.mark.parametrize(("system_type", "module"), CASES)
def test_every_org_key_reaches_its_company_code(system_type: str, module: str) -> None:
    """A plant, valuation area, sales or purchasing org read brings T001W/T001K/TVKO/T024E, and
    through them T001: without the whole chain no record can be sliced by company code."""
    d = dictionary_for_system(system_type)
    _rules(module)
    plans = plan_modules([module], d, system_type=system_type)
    gaps = []
    for t, p in plans.items():
        for key, (ot, cols) in ORG_CONTEXT.items():
            if key in p.columns() and ot != t and d.table(ot) is not None:
                want = {c for c in cols if d.field(ot, c) is not None}
                have = set(plans[ot].columns()) if ot in plans else set()
                if not want <= have:
                    gaps.append(f"{t}.{key} -> {ot} missing {sorted(want - have)}")
    assert not gaps, gaps


@pytest.mark.parametrize("system_type", ABAP_SYSTEM_TYPES)
def test_known_not_in_ddic_list_is_still_true(system_type: str) -> None:
    """A column listed above that a SAP dictionary does gain must leave the list and be extracted."""
    d = dictionary_for_system(system_type)
    real = [c for c in KNOWN_NOT_IN_DDIC
            if (t := d.table(c.split(".")[0])) is not None and t.category != "VIEW" and d.field(*c.split(".", 1))]
    assert not real, real
