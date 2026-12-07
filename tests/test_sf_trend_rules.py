"""SUC102-SUC113 TrendData (overall performance / potential) rules, the two canonical tables and their extraction
targets. Each fixture holds one failing and the rest passing rows, so every rule must flag exactly 1. Synthetic values only."""
import pandas as pd
import pytest
import yaml

from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary
from sap.extraction_registry import SF_EXTRACTIONS

RULES = {r["id"]: r for r in yaml.safe_load(open("checks/rules/successfactors/succession_planning.yaml"))["rules"]}
S4 = get_dictionary("s4hana")
MANDATORY = ["field", "check_class", "severity", "dimension", "message", "why_it_matters", "rule_authority",
             "sap_impact", "fix_map", "record_fix_template"]
TABLES = {"TRENDDATAPERF": "TrendData_SysOverallPerformance", "TRENDDATAPOT": "TrendData_SysOverallPotential"}
IDS = [f"SUC{n}" for n in range(102, 114)]


def rows(t, **over):
    base = dict(USERID=["U001", "U002", "U003", "U004"], MIN=["1"] * 4, MAX=["5"] * 4, RATING=["2", "3", "4", "5"],
                LABEL=["Low", "Mid", "High", "Top"])
    base.update(over)
    return pd.DataFrame({f"{t}.{k}": v for k, v in base.items()})


# per rule: the one bad row is the first; the others are clean
BAD = {
    0: dict(RATING=["6", "3", "4", "5"]),                      # range
    1: dict(RATING=[None, "3", "4", "5"]),                     # rating missing
    2: dict(MIN=[None, "1", "1", "1"]),                        # min missing
    3: dict(MAX=[None, "5", "5", "5"]),                        # max missing
    4: dict(MIN=["0", "1", "1", "1"], MAX=["3", "5", "5", "5"], RATING=["2", "3", "4", "5"]),  # scale
    5: dict(RATING=["3", "3", "4", "5"], LABEL=["Odd", "Mid", "High", "Top"]),  # label drift: rating 3 twice
}


def fire(rid, tables):
    _, res = run_rule(dict(RULES[rid]), TableFrames(tables, S4, module="succession_planning"), {})
    assert res is not None and not res.error, (rid, res and res.error)
    return res.affected_count


def test_ids_present_enriched_and_grounded():
    assert all(i in RULES for i in IDS)
    for i in IDS:
        for k in MANDATORY:
            assert RULES[i].get(k), (i, k)
        assert S4.field(*RULES[i]["field"].split(".")) is not None, i


@pytest.mark.parametrize("i", range(12))
def test_rule_flags_the_bad_record_only(i):
    t, case = list(TABLES)[i // 6], i % 6
    over = dict(BAD[case])
    if case == 5:  # label drift needs a repeated rating whose majority label wins
        over = dict(RATING=["3", "3", "3", "5"], LABEL=["Odd", "Mid", "Mid", "Top"])
    assert fire(IDS[i], {t: rows(t, **over)}) == 1


def test_tables_and_targets_cover_the_verified_properties():
    props = {"userId", "startDate", "endDate", "rating", "min", "max", "label", "name", "description"}
    targets = {x.source: x for xs in SF_EXTRACTIONS.values() for x in xs}
    for t, entity in TABLES.items():
        assert set(targets[entity].fields) == props and not targets[entity].from_date
        assert {S4.field(t, f).source for f in ("RATING", "MIN", "MAX", "LABEL")} == {
            f"{entity}.{p}" for p in ("rating", "min", "max", "label")}
