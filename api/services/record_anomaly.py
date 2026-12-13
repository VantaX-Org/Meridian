"""Record-level multivariate anomaly detection over an extracted table (parquet), with per-field explanation.

The univariate profile checks (checks/anomaly.py: MAD, PSI) see one column at a time. A record can be ordinary in every
column and still be an outlier in combination (a plant that never goes with that material type, a price far outside
its group). This scores each record with an isolation forest over:

* numeric columns, robust-scaled (median / MAD);
* categorical columns as rarity, -log(frequency of the value), so a rare code is a large number;
* a missing flag for columns that have both blanks and values.

Deterministic (fixed seed, no sampling randomness beyond it). No new dependency: scikit-learn, numpy and pandas are
already in requirements.txt. Explainability: for each flagged record, the fields whose own robust z score is largest,
as a share of the record's total. The output carries field names, directions and the record key only, never a field
value, so it can feed the LLM or a dashboard as aggregates. Tenant isolation is the caller's: this takes a table
already read for one tenant and one object, and runs no query.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from checks.base import is_blank, record_keys

CONTAMINATION = 0.01  # share of records flagged at most
MIN_ROWS = 50
FIT_ROWS = 50_000  # the forest is fitted on a deterministic sample; every row is scored
MAX_CATEGORICAL_DISTINCT_SHARE = 0.5  # above this a column is an identifier, not a category
TOP_FIELDS = 3
SEED = 20260101


def build_features(df: pd.DataFrame, exclude: tuple[str, ...] = ()) -> tuple[pd.DataFrame, dict[str, str]]:
    """Numeric feature frame (one column per feature, same index as df) and the kind of each source field."""
    feats: dict[str, pd.Series] = {}
    kinds: dict[str, str] = {}
    n = len(df)
    for col in df.columns:
        if col in exclude:
            continue
        s = df[col]
        blank = is_blank(s).to_numpy()
        present = ~blank
        if present.sum() == 0:
            continue
        num = pd.to_numeric(s.where(present), errors="coerce")
        if num.notna().sum() >= 0.9 * present.sum() and num[present].nunique() > 20:
            kinds[col] = "numeric"
            x = num.astype(float)
            feats[col] = x.fillna(float(x.median()))
        else:
            vals = s.astype("string").str.strip().where(present)
            distinct = vals.nunique()
            if distinct < 2 or distinct > MAX_CATEGORICAL_DISTINCT_SHARE * present.sum():
                continue  # constant, or an identifier
            kinds[col] = "categorical"
            freq = vals.map(vals.value_counts(normalize=True)).astype(float)
            feats[col] = (-np.log(freq)).fillna(0.0)
        share = blank.mean()
        if 0 < share < 1 and n:
            feats[col + "::missing"] = pd.Series(blank.astype(float), index=df.index)
            kinds[col + "::missing"] = "missing"
    return pd.DataFrame(feats, index=df.index), kinds


def _robust_z(x: pd.DataFrame) -> pd.DataFrame:
    med = x.median()
    mad = (x - med).abs().median() * 1.4826
    std = x.std(ddof=0)
    scale = mad.where(mad > 1e-12, std).where(lambda v: v > 1e-12, 1.0)
    return (x - med) / scale


def detect(df: pd.DataFrame, key_cols: Optional[list[str]] = None, contamination: float = CONTAMINATION,
           max_flagged: int = 200) -> dict[str, Any]:
    """Anomalous records of one object's table. ``available`` False with a reason when the table is too small or has
    no usable columns. Flagged records are the highest isolation scores, at most ``contamination`` of the rows and
    ``max_flagged``, each with the fields that drove it."""
    n = len(df)
    if n < MIN_ROWS:
        return {"available": False, "reason": "too_few_rows", "rows": n}
    keycols = [c for c in (key_cols or []) if c in df.columns]
    X, kinds = build_features(df, exclude=tuple(keycols))
    if X.shape[1] == 0:
        return {"available": False, "reason": "no_usable_columns", "rows": n}
    Z = _robust_z(X)
    Zv = Z.to_numpy(float)
    fit_idx = np.arange(n) if n <= FIT_ROWS else np.random.RandomState(SEED).choice(n, FIT_ROWS, replace=False)
    forest = IsolationForest(n_estimators=100, max_samples=min(256, len(fit_idx)), random_state=SEED, n_jobs=1)
    forest.fit(np.clip(Zv[fit_idx], -50, 50))
    risk = -forest.score_samples(np.clip(Zv, -50, 50))  # higher = more isolated
    k = min(max_flagged, max(1, math.ceil(contamination * n)))
    order = np.argsort(-risk, kind="stable")[:k]
    keys = record_keys(df, keycols).to_numpy()
    flagged = []
    for i in order:
        zi = np.abs(Zv[i])
        # a feature explains a record only when it is itself unusual (|z| > 3) or, failing that, is the largest
        top = np.argsort(-zi, kind="stable")[:TOP_FIELDS]
        tot = float(zi[top].sum()) or 1.0
        fields = [{"field": X.columns[j].split("::")[0], "kind": kinds[X.columns[j]],
                   "direction": "high" if Zv[i, j] > 0 else "low", "share": round(float(zi[j]) / tot, 3),
                   "z": round(float(min(zi[j], 99)), 1)}
                  for j in top if zi[j] > 0]
        flagged.append({"record_key": str(keys[i]), "risk": round(float(risk[i]), 4), "fields": fields})
    drivers: dict[str, int] = {}
    for f in flagged:
        for fld in f["fields"][:1]:
            drivers[fld["field"]] = drivers.get(fld["field"], 0) + 1
    return {"available": True, "rows": n, "features": int(X.shape[1]), "flagged": flagged,
            "flagged_count": len(flagged), "top_drivers": sorted(drivers.items(), key=lambda kv: (-kv[1], kv[0])),
            "method": "Isolation forest (100 trees, fixed seed) over robust-scaled numeric columns, categorical "
                      "rarity (-log frequency) and missing flags; explained by each field's robust z score."}


def detect_objects(tables: Mapping[str, pd.DataFrame], key_cols: Optional[Mapping[str, list[str]]] = None,
                   **kw: Any) -> dict[str, dict]:
    """Per-object results, in a stable order. One object failing never stops the others."""
    out: dict[str, dict] = {}
    for name in sorted(tables):
        try:
            out[name] = detect(tables[name], (key_cols or {}).get(name), **kw)
        except Exception as e:  # noqa: BLE001 - a bad table must not hide the rest
            out[name] = {"available": False, "reason": f"error: {type(e).__name__}"}
    return out


def detect_parquet(path: str, key_cols: Optional[list[str]] = None, **kw: Any) -> dict[str, Any]:
    """Convenience: read one extracted parquet file and detect. The caller has already resolved the tenant's path."""
    return detect(pd.read_parquet(path), key_cols, **kw)
