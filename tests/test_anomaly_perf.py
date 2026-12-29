"""Pins the vectorised _find_anomalies to the original per-outlier implementation, plus a timing guard."""
import time

import numpy as np
import pandas as pd

import workers.celery_app  # noqa: F401
import workers.tasks.mining.anomaly as A
from workers.tasks.mining.anomaly import _find_anomalies, _is_numeric_field
from typing import Optional


# --- frozen copy of the pre-optimisation implementation -------------------------------------
def _legacy_find_anomalies(df: pd.DataFrame, module: str, method: str = "iqr") -> list[dict]:
    """Find statistical anomalies in numeric fields.
    
    Args:
        df: Input dataframe
        module: SAP module name
        method: Detection method ('iqr', 'zscore', or 'both')
    
    Returns:
        List of {field, value, z_score_or_iqr, record_index, severity} dicts
    """
    anomalies = []
    
    for col in df.columns:
        if not _is_numeric_field(col):
            continue
        
        try:
            series = pd.to_numeric(df[col], errors="coerce")
            if series.isna().all():
                continue
            
            # Detect outliers
            if method in ("iqr", "both"):
                outliers_iqr = A._detect_outliers_iqr(series)
                for idx in series[outliers_iqr].index:
                    val = series[idx]
                    if pd.isna(val):
                        continue
                    q1 = series.quantile(0.25)
                    q3 = series.quantile(0.75)
                    iqr = q3 - q1
                    anomalies.append({
                        "field": col,
                        "value": float(val),
                        "detection_method": "iqr",
                        "record_index": int(idx),
                        "severity": _compute_severity(val, series),
                        "module": module,
                        "bounds": {
                            "lower": float(q1 - 1.5 * iqr),
                            "upper": float(q3 + 1.5 * iqr),
                        },
                    })
            
            if method in ("zscore", "both"):
                outliers_zs = A._detect_outliers_zscore(series)
                for idx in series[outliers_zs].index:
                    val = series[idx]
                    if pd.isna(val):
                        continue
                    mean = series.mean()
                    std = series.std()
                    z_score = (val - mean) / std if std > 0 else 0
                    anomalies.append({
                        "field": col,
                        "value": float(val),
                        "detection_method": "zscore",
                        "z_score": float(z_score),
                        "record_index": int(idx),
                        "severity": _compute_severity(val, series),
                        "module": module,
                    })
                    
        except Exception as e:
            logger.debug(f"Skipping column {col} for anomaly detection: {e}")
            continue
    
    # Sort by severity
    anomalies.sort(key=lambda x: (["low", "medium", "high", "critical"].index(x["severity"])))
    
    return anomalies[:500]  # Cap at 500 anomalies per module


def _compute_severity(value: float, series: pd.Series) -> str:
    """Compute severity based on distance from typical values."""
    mean = series.mean()
    std = series.std()
    
    if std == 0:
        return "low"
    
    z = abs(value - mean) / std
    
    if z > 5:
        return "critical"
    elif z > 4:
        return "high"
    elif z > 3:
        return "medium"
    else:
        return "low"




import logging
logger = logging.getLogger(__name__)


def _frame(n, seed=1, step=37):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({
        "T.AMOUNT": rng.normal(100, 10, n),
        "T.QTY": rng.integers(1, 50, n).astype(float),
        "T.PRICE": rng.lognormal(3, 1, n),
        "T.NAME": ["x"] * n,
    })
    df.loc[::step, "T.AMOUNT"] = 1e4  # heavy outliers
    df.loc[5, "T.QTY"] = np.nan
    return df


def test_matches_legacy_small():
    for method in ("iqr", "zscore", "both"):
        df = _frame(400)
        assert _find_anomalies(df, "M", method) == _legacy_find_anomalies(df, "M", method)


def test_matches_legacy_capped_and_degenerate():
    df = _frame(3000, step=5)  # more than 500 outliers: cap + severity ordering must agree
    assert len(_legacy_find_anomalies(df, "M", "both")) == 500
    assert _find_anomalies(df, "M", "both") == _legacy_find_anomalies(df, "M", "both")
    for const in (pd.DataFrame({"T.AMOUNT": [5.0] * 10}), pd.DataFrame({"T.QTY": [1.0, 2.0, 30.0]})):  # std 0 / short
        assert _find_anomalies(const, "M", "both") == _legacy_find_anomalies(const, "M", "both")


def test_large_frame_is_fast():
    df = _frame(300_000)
    t = time.perf_counter()
    out = _find_anomalies(df, "M", "both")
    assert time.perf_counter() - t < 5
    assert len(out) == 500
