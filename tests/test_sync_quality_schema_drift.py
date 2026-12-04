"""Sync batch quality: a retyped column and a shifted numeric distribution are flagged with evidence,
and baselines from before kinds/quantiles were stored keep working."""

from __future__ import annotations

import json

import pandas as pd

from workers.tasks.ai_sync_quality import build_baseline, compute_sync_quality


def _batch(salaries, hired):
    return pd.DataFrame({"userId": [f"U{i}" for i in range(len(salaries))], "salary": salaries, "hireDate": hired})


def test_retyped_column_and_numeric_shift_are_flagged_with_evidence():
    base = build_baseline(_batch(list(range(1000, 1200)), pd.to_datetime(["2020-01-01"] * 200)))
    base = json.loads(json.dumps(base))  # stored as jsonb
    assert base["kinds"] == {"userId": "text", "salary": "number", "hireDate": "datetime"}
    assert len(base["quantiles"]["salary"]["cuts"]) == 9

    stable, flags = compute_sync_quality(_batch(list(range(1000, 1200)), pd.to_datetime(["2020-01-01"] * 200)), base)
    assert stable == 1.0 and flags == []

    score, flags = compute_sync_quality(_batch(list(range(1150, 1350)), ["01/01/2020"] * 200), base)
    by = {f["type"]: f for f in flags}
    assert by["retyped_column"]["column"] == "hireDate"
    assert (by["retyped_column"]["previous_kind"], by["retyped_column"]["kind"]) == ("datetime", "text")
    shift = by["numeric_distribution_shift"]
    assert shift["column"] == "salary" and shift["severity"] == "high" and shift["psi"] >= 0.5
    assert sum(shift["bin_counts"]) == 200 and shift["bin_counts"][-1] > 150  # most now above the old top decile
    assert score == 0.9  # retype penalised, drift informational


def test_old_baseline_without_kinds_or_quantiles_still_scores():
    old = {"row_count": 200, "columns": ["userId", "salary", "hireDate"], "null_rates": {}, "cardinality": {}}
    score, flags = compute_sync_quality(_batch(list(range(200)), ["x"] * 200), old)
    assert score == 1.0 and flags == []
