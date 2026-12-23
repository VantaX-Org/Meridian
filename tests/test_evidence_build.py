"""Pure parts of building a pack: objects per table and organisational unit, rule lines, value differences."""
import pandas as pd

from api.services import evidence
from sap.ddic import get_dictionary

D = get_dictionary("s4hana")


def test_objects_are_per_table_and_org_unit_with_hashes_and_no_values():
    load = {"KNA1": pd.DataFrame({"KUNNR": ["1", "2"], "NAME1": ["Acme", "Bolt"], "SOURCE_RECORD": ["1", "2"]}),
            "KNB1": pd.DataFrame({"KUNNR": ["1", "1", "2"], "BUKRS": ["1000", "2000", "1000"], "AKONT": ["a"] * 3,
                                  "SOURCE_RECORD": ["1", "1", "2"]})}
    objs = evidence._objects(load, D)
    assert [(o["table"], o["org_unit"], o["records"]) for o in objs] == [
        ("KNA1", "(client)", 2), ("KNB1", "1000", 2), ("KNB1", "2000", 1)]
    assert all(len(o["key_hash_total"]) == 64 and len(o["row_hash_total"]) == 64 for o in objs)
    assert "Acme" not in str(objs) and "SOURCE_RECORD" not in str(objs)
    again = evidence._objects({k: v.iloc[::-1] for k, v in load.items()}, D)
    assert again == objs  # row order does not matter


def test_rule_line_counts_an_unversioned_rule_with_an_empty_hash():
    assert evidence._rule_line({"check_id": "MM001", "rule_revision": 3, "rule_hash": "ab"}) == "MM001:3:ab"
    assert evidence._rule_line({"check_id": "MM002", "rule_revision": None, "rule_hash": None}) == "MM002::"


def test_value_differences_skip_withheld_figures():
    exp = [{"field": "NETWR", "unit": "ZAR", "sum": "10.00"}, {"field": "X", "unit": None, "sum": None}]
    assert evidence._value_diffs(exp, [{"field": "NETWR", "unit": "ZAR", "sum": "9.00"}]) == [
        {"field": "NETWR", "unit": "ZAR", "expected": "10.00", "found": "9.00"}]
    assert evidence._value_diffs(exp, [{"field": "NETWR", "unit": "ZAR", "sum": "10.00"}]) == []
