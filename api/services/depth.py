"""Depth read models for the object screens: where rules fail (rule by plant or country), the country split of failing
records into auto-fixable and needs-a-person, and the paired run's waterfall and plant by dimension heatmap.

The SQL lives in api/routes/depth.py; the pure shaping lives here so it tests without a database. Nothing is invented:
a column with no stored basis (no plant in the keys, no resolvable country) is reported through `reason`."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

MAX_RULES = 15
MAX_COLUMNS = 8
UNKNOWN_COUNTRY = "country unknown"


def plant_of(record_key: str) -> str | None:
    """The WERKS value of a plant-level record key (MATNR=1|WERKS=1000), else None."""
    for part in (record_key or "").split("|"):
        k, _, v = part.partition("=")
        if k == "WERKS" and v:
            return v
    return None


def country_of(context: Any) -> str:
    from checks.record_context import resolve

    return resolve(context).get("country") or UNKNOWN_COUNTRY


def shape_heatmap(by: str, run_id: str, counts: Iterable[tuple[str, str, int]], rules: dict[str, dict[str, Any]],
                  labels: dict[str, str] | None = None, sampled: bool = False, reason: str | None = None) -> dict[str, Any]:
    """counts: (check_id, column key, failing records). rules: check_id -> {severity, field, records}.
    Keeps the largest rules and columns, cells are failing-record counts, `worst` is each rule's biggest column."""
    cell: dict[str, Counter] = defaultdict(Counter)
    col_total: Counter = Counter()
    for check, key, n in counts:
        cell[check][key] += n
        col_total[key] += n
    cols = [k for k, _ in sorted(col_total.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_COLUMNS]]
    top = sorted(cell, key=lambda c: (-sum(cell[c].values()), c))[:MAX_RULES]
    labels = labels or {}
    rows = []
    for c in top:
        r = rules.get(c, {})
        worst = max(cell[c].items(), key=lambda kv: (kv[1], kv[0])) if cell[c] else None
        rows.append({"check_id": c, "severity": r.get("severity"), "field": r.get("field"),
                     "failing": int(r.get("records") or sum(cell[c].values())),
                     "worst": {"key": worst[0], "records": worst[1]} if worst else None,
                     "cells": {k: cell[c].get(k, 0) for k in cols}})
    if not rows and reason is None:
        reason = ("No failing record of this run carries a plant in its key." if by == "plant"
                  else "No failing record of this run resolves to a country.")
    return {"by": by, "run_id": run_id, "sampled": sampled, "truncated": len(col_total) > len(cols) or len(cell) > len(top),
            "columns": [{"key": k, "label": labels.get(k, k), "records": col_total[k]} for k in cols],
            "rows": rows, "reason": reason}


def shape_stack(rows: Iterable[tuple[str, int, int]], sampled: bool = False) -> dict[str, Any]:
    """rows: (country, auto-fixable records, records needing a person). Largest country first."""
    items: list[dict[str, Any]] = sorted(({"country": c, "auto": a, "manual": m} for c, a, m in rows), key=lambda x: (-(x["auto"] + x["manual"]), x["country"]))
    known = [i for i in items if i["country"] != UNKNOWN_COUNTRY]
    reason = None if known else "No failing record of this run resolves to a country, so there is no split to draw."
    return {"countries": items[:12], "auto": sum(i["auto"] for i in items), "manual": sum(i["manual"] for i in items),
            "sampled": sampled, "reason": reason}


def shape_waterfall(source: float | None, projected: float | None, actual: float | None,
                    reasons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Net steps source -> projected -> actual. A reason carries a pass-rate change, not score points, so the steps are
    the net moves between the three scores plus the largest reasons as labels; no points are split across reasons."""
    steps: list[dict[str, Any]] = []
    if source is not None:
        steps.append({"kind": "total", "label": "source", "value": source})
    if source is not None and projected is not None:
        steps.append({"kind": "delta", "label": "mapping", "value": round(projected - source, 1)})
    if projected is not None:
        steps.append({"kind": "total", "label": "projected", "value": projected})
    if projected is not None and actual is not None:
        steps.append({"kind": "delta", "label": "load", "value": round(actual - projected, 1)})
    if actual is not None:
        steps.append({"kind": "total", "label": "actual", "value": actual})
    return steps
