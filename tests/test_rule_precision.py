"""Rule identity and precision, the parts that need no database (docs/phase2/W2-semantic-spec.md section 16, lane A)."""
from __future__ import annotations

import math

import pandas as pd
import pytest

from api.services import fix_calibration, rule_precision as rp
from checks.base import CheckResult
from checks.lifecycle import for_scoring
from checks.runner import logic_hash, run_checks


def test_interval_reuses_wilson():
    for k, n in ((3, 10), (40, 100), (0, 5), (5, 5)):
        lo, hi = rp.interval(k, n, 0.95)
        elo, ehi = fix_calibration.wilson(k, n, 1.96)
        assert math.isclose(lo, elo, abs_tol=1e-6) and math.isclose(hi, ehi, abs_tol=1e-6)
    assert rp.interval(0, 0, 0.95) == (0, 1)


def test_z_of_levels():
    assert rp.z_of(0.95) == 1.96
    assert rp.z_of(0.99) == 2.576
    assert rp.z_of(0.8) < rp.z_of(0.95) < rp.z_of(0.99)


def test_classes_follow_the_ledger_vocabulary():
    assert set(rp.REAL) == {"accept", "fix_value", "waive"} and rp.FALSE_POSITIVE == ("reject",)


def test_logic_hash_ignores_key_order_and_runner_keys():
    a = {"id": "R1", "severity": "high", "fields": ["MARA.MATNR"]}
    b = {"fields": ["MARA.MATNR"], "severity": "high", "id": "R1", "_skip": "x"}
    assert logic_hash(a) == logic_hash(b)
    assert logic_hash(a) != logic_hash({**a, "severity": "low"})


def test_runner_result_carries_rule_hash_and_details_key():
    df = pd.DataFrame({"MARA.MATNR": ["000000000000000001", "000000000000000002"], "MARA.MTART": ["FERT", ""],
                       "MARA.MEINS": ["EA", "XX"]})
    results = run_checks("material_master", df, "t")
    assert results and all(r.rule_hash and r.rule_hash == r.details["rule_hash"] for r in results)


def _res(cid: str, affected: int = 0) -> CheckResult:
    return CheckResult(check_id=cid, module="m", field="T.F", severity="critical", dimension="validity",
                       passed=not affected, affected_count=affected, total_count=10,
                       pass_rate=100.0 - affected * 10, message="", details={})


def test_for_scoring_drops_advisory_and_marks_it():
    keep, adv = _res("A"), _res("B", 5)
    out = for_scoring([keep, adv], set(), {}, {"B"})
    assert out == [keep] and adv.details["advisory"] is True
    stamped = _res("C", 1)
    stamped.details = {"advisory": {"since": "2026-12-01", "precision": 0.4, "floor": 0.8}}
    for_scoring([stamped], set(), {}, {"C"})
    assert stamped.details["advisory"]["floor"] == 0.8  # the worker's detail is kept
    assert for_scoring([_res("D")], set(), {}) != []  # no advisory set: unchanged behaviour
