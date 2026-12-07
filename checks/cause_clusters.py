"""Root-cause clusters over one run's failures.

Two views, both pure pandas/numpy and deterministic:

* ``rule_clusters``: rules whose failing records overlap strongly (Jaccard at or above a threshold) are
  grouped, because they are usually one cause seen by several rules.
* ``segments``: attribute values (material group, plant, company code, sales org, creator) where failures
  concentrate. A segment's failure rate is compared with the base rate of all records; it is kept when
  its lift is at least ``min_lift``, it has at least ``min_support`` records, and the lower bound of its
  Wilson 95% interval is still above the base rate, so a small lucky segment is not reported.

Cost caps: at most ``max_rules`` rules (the largest failing sets) enter the pairwise Jaccard, so that
step is bounded by max_rules squared set intersections. Segments read at most ``max_values`` most common
values per attribute column, so that step is one groupby per column over the record frame.
"""

from __future__ import annotations

import math

import pandas as pd

SEGMENT_COLUMNS = ("MATKL", "WERKS", "BUKRS", "VKORG", "ERNAM")


def rule_clusters(failing: dict[str, set], threshold: float = 0.8, max_rules: int = 200) -> list[dict]:
    """Groups of two or more rules linked by Jaccard >= threshold (single linkage), largest first."""
    rules = sorted((r for r, s in failing.items() if s), key=lambda r: (-len(failing[r]), r))[:max_rules]
    parent = {r: r for r in rules}

    def root(r: str) -> str:
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r

    for i, a in enumerate(rules):
        sa = failing[a]
        for b in rules[i + 1:]:
            sb = failing[b]
            # sizes alone bound the Jaccard: skip pairs that cannot reach the threshold
            if min(len(sa), len(sb)) < threshold * max(len(sa), len(sb)):
                continue
            inter = len(sa & sb)
            if inter and inter / (len(sa) + len(sb) - inter) >= threshold:
                parent[root(b)] = root(a)
    groups: dict[str, list[str]] = {}
    for r in rules:
        groups.setdefault(root(r), []).append(r)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        sets = [failing[r] for r in members]
        union, common = set().union(*sets), set.intersection(*sets)
        out.append({"rules": sorted(members), "records": len(union), "shared_records": len(common),
                    "jaccard": round(len(common) / len(union), 3)})
    return sorted(out, key=lambda c: (-c["records"], c["rules"]))


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def segments(failing: dict[str, set], attrs: pd.DataFrame, columns=SEGMENT_COLUMNS, min_support: int = 20,
             min_lift: float = 2.0, max_values: int = 50) -> list[dict]:
    """Attribute values where records fail more often than the base rate. ``attrs`` is indexed by
    record key, one row per record in the population, with any of ``columns``."""
    if attrs.empty:
        return []
    bad = pd.Series(attrs.index.isin(set().union(*failing.values()) if failing else set()), index=attrs.index)
    base = float(bad.mean())
    if base == 0:
        return []
    out = []
    for col in [c for c in columns if c in attrs.columns]:
        v = attrs[col].astype("string").str.strip().fillna("")
        top = v[v != ""].value_counts().head(max_values)
        g = bad[v.isin(top.index)].groupby(v[v.isin(top.index)]).agg(["sum", "count"])
        for value, (k, n) in g.iterrows():
            if n < min_support or not k:
                continue
            rate = k / n
            lo, hi = _wilson(int(k), int(n))
            if rate / base >= min_lift and lo > base:
                out.append({"column": col, "value": str(value), "support": int(n), "failing": int(k),
                            "rate": round(rate, 4), "base_rate": round(base, 4), "lift": round(rate / base, 2),
                            "wilson_low": round(lo, 4), "wilson_high": round(hi, 4)})
    return sorted(out, key=lambda s: (-s["lift"], -s["support"], s["column"], s["value"]))
