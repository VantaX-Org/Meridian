"""One golden pair per check class: a frame the rule passes and a frame it fails.

Every class in checks.runner.REGISTRY needs a row here, so a new class cannot
ship without one passing and one failing example (test_every_class_has_a_golden).
Rules are evaluated through ``REGISTRY[class](rule).run(df)``, the same entry the
runner uses once its context (reference sets, target totals) is resolved; classes
that need that context get it injected as the private ``_`` keys the runner sets.
"""
from __future__ import annotations

import pandas as pd
import pyarrow as pa
import pytest

from checks.runner import REGISTRY


def _large(*keys):
    return pa.array(list(keys), pa.large_string())


def _df(**cols):
    return pd.DataFrame({k: list(v) for k, v in cols.items()})


BASE = {"severity": "medium", "dimension": "validity", "message": "golden"}

# class -> (rule, passing frame, failing frame, expected failing rows in the failing frame)
GOLDEN = {
    "null_check": (
        {"field": "T.A"}, _df(**{"T.A": ["x", "y"]}), _df(**{"T.A": ["x", ""]}), 1),
    "regex_check": (
        {"field": "T.A", "pattern": "^[0-9]{3}$"}, _df(**{"T.A": ["123", "456"]}), _df(**{"T.A": ["123", "12x"]}), 1),
    "domain_value_check": (
        {"field": "T.A", "allowed_values": ["A", "B"]}, _df(**{"T.A": ["A", "B"]}), _df(**{"T.A": ["A", "Z"]}), 1),
    "cross_field_check": (
        {"field": "T.A", "fields": ["T.A", "T.B"], "fail_when": "`T.A` > `T.B`"},
        _df(**{"T.A": [1, 2], "T.B": [3, 4]}), _df(**{"T.A": [1, 9], "T.B": [3, 4]}), 1),
    "uniqueness_check": (
        {"field": "T.A", "fields": ["T.A"]}, _df(**{"T.A": ["a", "b"]}), _df(**{"T.A": ["a", "a", "b"]}), 2),
    "format_check": (
        {"field": "T.A", "format": "luhn"}, _df(**{"T.A": ["79927398713"]}), _df(**{"T.A": ["79927398710"]}), 1),
    "char_set_check": (
        {"field": "T.A", "allowed_chars": ["ABC"]}, _df(**{"T.A": ["AB", "C"]}), _df(**{"T.A": ["AB", "AZ"]}), 1),
    "dependency_check": (
        {"field": "T.B", "determinant": "T.A", "allowed": {"1": ["x"], "2": ["y"]}},
        _df(**{"T.A": ["1", "2"], "T.B": ["x", "y"]}), _df(**{"T.A": ["1", "2"], "T.B": ["x", "x"]}), 1),
    "group_range_check": (
        {"field": "T.V", "group_by": "T.G", "ranges": {"g": [1, 10]}},
        _df(**{"T.G": ["g", "g"], "T.V": ["2", "9"]}), _df(**{"T.G": ["g", "g"], "T.V": ["2", "99"]}), 1),
    "field_status_check": (
        {"field": "T.F", "group_field": "T.G", "groups": ["A"], "kind": "required"},
        _df(**{"T.G": ["A", "B"], "T.F": ["v", ""]}), _df(**{"T.G": ["A", "B"], "T.F": ["", ""]}), 1),
    "hierarchy_check": (
        {"field": "T.P", "id_field": "T.I"},
        _df(**{"T.I": ["a", "b"], "T.P": ["b", ""]}), _df(**{"T.I": ["a", "b"], "T.P": ["b", "a"]}), 2),
    "interval_check": (
        {"field": "T.S", "group_by": ["T.G"], "start": "T.S", "end": "T.E"},
        _df(**{"T.G": ["1", "1"], "T.S": ["20200101", "20210101"], "T.E": ["20201231", "99991231"]}),
        _df(**{"T.G": ["1", "1"], "T.S": ["20200101", "20200601"], "T.E": ["20201231", "99991231"]}), 1),
    "balance_check": (
        {"field": "T.AMT", "group_by": ["T.DOC"], "amount": "T.AMT", "sign_field": "T.SH"},
        _df(**{"T.DOC": ["1", "1"], "T.AMT": ["10", "10"], "T.SH": ["S", "H"]}),
        _df(**{"T.DOC": ["1", "1"], "T.AMT": ["10", "7"], "T.SH": ["S", "H"]}), 1),
    "aggregate_check": (
        {"field": "T.Q", "group_by": ["T.PO"], "amount": "T.Q", "split_field": "T.K",
         "left_values": ["1"], "right_values": ["2"], "compare": "unequal"},
        _df(**{"T.PO": ["1", "1"], "T.Q": ["5", "5"], "T.K": ["1", "2"]}),
        _df(**{"T.PO": ["1", "1"], "T.Q": ["5", "3"], "T.K": ["1", "2"]}), 1),
    "count_per_parent_check": (
        {"field": "T.F", "parent_keys": ["T.P"], "count_when": {"T.F": ["X"]}, "max": 1},
        _df(**{"T.P": ["1", "2"], "T.F": ["X", "X"]}), _df(**{"T.P": ["1", "1"], "T.F": ["X", "X"]}), 2),
    "exists_check": (
        {"field": "T.A", "fields": ["T.A"], "target_table": "U", "target_fields": ["K"], "_target_values": _large("a", "b")},
        _df(**{"T.A": ["a", "b"]}), _df(**{"T.A": ["a", "zzz"]}), 1),
    "all_children_check": (
        {"field": "T.F", "group_keys": {"C.K": "T.K"}, "_child_total": {"1": 2}, "_child_match": {"1": 2}},
        _df(**{"T.K": ["1"], "T.F": ["X"]}), _df(**{"T.K": ["1"], "T.F": [""]}), 1),
    "group_sum_check": (
        {"field": "T.TOT", "amount": "C.AMT", "group_keys": {"C.K": "T.K"}, "compare": "<=", "_child_sums": {"1": 100.0}},
        _df(**{"T.K": ["1"], "T.TOT": ["150"]}), _df(**{"T.K": ["1"], "T.TOT": ["50"]}), 1),
    "reconciliation_check": (
        {"field": "T.AMT", "target_table": "U", "target_field": "AMT", "_target_total": 30.0},
        _df(**{"T.AMT": ["10", "20"]}), _df(**{"T.AMT": ["10", "25"]}), 2),
    "contact_check": (
        {"field": "T.M", "kind": "email"}, _df(**{"T.M": ["a@b.com"]}), _df(**{"T.M": ["not-an-email"]}), 1),
    "country_format_check": (
        {"field": "T.Z", "country_field": "T.C", "family": "format", "specs": {"ZA": [4, "4"]}},
        _df(**{"T.C": ["ZA"], "T.Z": ["2000"]}), _df(**{"T.C": ["ZA"], "T.Z": ["20"]}), 1),
    "field_fitness_check": (
        {"field": "T.A", "family": "tr_mandatory", "basis": "golden"},
        _df(**{"T.A": ["x", "y"]}), _df(**{"T.A": ["x", ""]}), 1),
    "value_placement_check": (
        {"field": "T.A", "family": "placeholder", "kind": "name"},
        _df(**{"T.A": ["Acme Ltd"]}), _df(**{"T.A": ["TEST"]}), 1),
    "extension_delta": (
        {"field": "T.V", "record_key": ["T.M"], "org_keys": ["T.W"], "mode": "must_match"},
        _df(**{"T.M": ["m", "m"], "T.W": ["1", "2"], "T.V": ["a", "a"]}),
        _df(**{"T.M": ["m", "m", "m"], "T.W": ["1", "2", "3"], "T.V": ["a", "a", "b"]}), 1),
    "similarity_check": (
        {"field": "T.N", "block_by": ["T.C"]},
        _df(**{"T.N": ["ACME ENGINEERING", "GLOBEX TRADING"], "T.C": ["1", "1"]}),
        _df(**{"T.N": ["ACME ENGINEERING", "ACME ENGINERING"], "T.C": ["1", "1"]}), 2),
}
# classes whose golden needs the reference set the runner resolves
GOLDEN["referential_check"] = (
    {"field": "T.A", "reference_table": "R", "reference_field": "K", "reference_values": ["A", "B"]},
    _df(**{"T.A": ["A", "B"]}), _df(**{"T.A": ["A", "Q"]}), 1)
GOLDEN["freshness_check"] = (
    {"field": "T.D", "max_age_hours": 24, "_as_of": "2026-01-10T00:00:00+00:00"},
    _df(**{"T.D": ["2026-01-09T12:00:00+00:00"]}), _df(**{"T.D": ["2025-12-01T00:00:00+00:00"]}), 1)


def test_every_class_has_a_golden():
    assert set(GOLDEN) == set(REGISTRY), (set(REGISTRY) ^ set(GOLDEN))


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden(name):
    rule, passing, failing, expected = GOLDEN[name]
    rule = {"id": f"G-{name}", "check_class": name, **BASE, **rule}
    ok = REGISTRY[name](dict(rule)).run(passing)
    assert ok is not None and ok.passed is True and ok.affected_count == 0, (name, ok)
    bad = REGISTRY[name](dict(rule)).run(failing)
    assert bad is not None and bad.passed is False, (name, bad)
    assert bad.affected_count == expected, (name, bad.affected_count)
