"""Anomaly detection mining task — finds statistical outliers in SAP data.

Uses IQR (Interquartile Range) and Z-score methods to detect anomalous
values in numeric fields, which may indicate data quality issues.

For WS13 from Meridian v3.0 spec §6.
"""

import logging
from typing import Any, Optional

import pandas as pd
import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from checks.base import reraise_soft_limit
from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.worker.mining.anomaly")

# Numeric field patterns per module (heuristic detection)
NUMERIC_FIELD_PATTERNS = [
    "AMOUNT", "QTY", "QUANTITY", "PRICE", "VALUE", "RATE", "WEIGHT",
    "VOLUME", "COUNT", "SCORE", "PCT", "PERCENT"
]


def _is_numeric_field(col_name: str) -> bool:
    """Check if column name suggests a numeric field."""
    upper = col_name.upper()
    return any(pat in upper for pat in NUMERIC_FIELD_PATTERNS)


def _detect_outliers_iqr(series: pd.Series, multiplier: float = 1.5) -> pd.Series:
    """Detect outliers using IQR method.
    
    Returns boolean Series where True = outlier.
    """
    if len(series) < 4:
        return pd.Series([False] * len(series), index=series.index)
    
    q1 = series.quantile(0.25)
    q3 = series.quantile(0.75)
    iqr = q3 - q1
    
    lower_bound = q1 - multiplier * iqr
    upper_bound = q3 + multiplier * iqr
    
    return (series < lower_bound) | (series > upper_bound)


def _detect_outliers_zscore(series: pd.Series, threshold: float = 3.0) -> pd.Series:
    """Detect outliers using Z-score method.
    
    Returns boolean Series where True = outlier.
    """
    if len(series) < 3:
        return pd.Series([False] * len(series), index=series.index)
    
    mean = series.mean()
    std = series.std()
    
    if std == 0:
        return pd.Series([False] * len(series), index=series.index)
    
    z_scores = np.abs((series - mean) / std)
    return z_scores > threshold


def _find_anomalies(df: pd.DataFrame, module: str, method: str = "iqr") -> list[dict]:
    """Find statistical anomalies in numeric fields.
    
    Args:
        df: Input dataframe
        module: SAP module name
        method: Detection method ('iqr', 'zscore', or 'both')
    
    Returns:
        List of {field, value, z_score_or_iqr, record_index, severity} dicts
    """
    # Per column: one mean/std/q1/q3, vectorised masks and severity. Entries are kept as arrays and only
    # the (at most 500) survivors of the stable severity sort are turned into dicts.
    names = ["low", "medium", "high", "critical"]
    parts: list[tuple[Any, ...]] = []  # (col, kind, labels, values, ranks, extra) in the order the old code appended

    for col in df.columns:
        if not _is_numeric_field(col):
            continue

        try:
            series = pd.to_numeric(df[col], errors="coerce")
            if series.isna().all():
                continue

            n = len(series)
            vals = series.to_numpy(dtype=float)
            labels = series.index
            mean = series.mean()
            std = series.std()
            if std == 0:
                rank_all = None
            else:
                z = np.abs(vals - mean) / std
                rank_all = np.select([z > 5, z > 4, z > 3], [3, 2, 1], default=0)

            def _rank(mask):
                return rank_all[mask] if rank_all is not None else np.zeros(int(mask.sum()), dtype=int)

            if method in ("iqr", "both") and n >= 4:
                q1 = series.quantile(0.25)
                q3 = series.quantile(0.75)
                iqr = q3 - q1
                lower = q1 - 1.5 * iqr
                upper = q3 + 1.5 * iqr
                m = (vals < lower) | (vals > upper)  # NaN compares False
                parts.append((col, "iqr", labels[m], vals[m], _rank(m),
                              {"lower": float(lower), "upper": float(upper)}))

            if method in ("zscore", "both") and n >= 3 and std != 0:
                zs = (vals - mean) / std
                m = np.abs(zs) > 3.0
                parts.append((col, "zscore", labels[m], vals[m], _rank(m), zs[m]))

        except Exception as e:
            reraise_soft_limit(e)
            logger.debug(f"Skipping column {col} for anomaly detection: {e}")
            continue

    if not parts:
        return []

    ranks = np.concatenate([p[4] for p in parts])
    order = np.argsort(ranks, kind="stable")[:500]  # Cap at 500 anomalies per module
    offsets = np.cumsum([0] + [len(p[2]) for p in parts])
    anomalies = []
    for o in order:
        k = int(np.searchsorted(offsets, o, side="right")) - 1
        col, kind, labels, vals, rk, extra = parts[k]
        i = int(o - offsets[k])
        item = {
            "field": col,
            "value": float(vals[i]),
            "detection_method": kind,
        }
        if kind == "zscore":
            item["z_score"] = float(extra[i])
        item["record_index"] = int(labels[i])
        item["severity"] = names[int(rk[i])]
        item["module"] = module
        if kind == "iqr":
            item["bounds"] = dict(extra)
        anomalies.append(item)
    return anomalies


def _record_key_of(df: pd.DataFrame, col: str, idx) -> Optional[str]:
    """The record an outlier sits on, keyed as the check engine keys it (``PERNR=00001001|SUBTY=0001``):
    the DDIC key fields of the column's table (``PA0007.EMPCT`` -> PA0007). None when the column has no
    table prefix or the frame holds none of the table's key fields, so the row is named by its position."""
    from checks.base import record_keys
    from sap.ddic import get_dictionary

    if "." not in col:
        return None
    table = col.split(".", 1)[0]
    key_cols = [f"{table}.{k}" for k in get_dictionary().keys(table) if f"{table}.{k}" in df.columns]
    if not key_cols:
        return None
    return str(record_keys(df.loc[[idx]], key_cols).iloc[0])


def _with_record_keys(df: pd.DataFrame, anomalies: list[dict]) -> list[dict]:
    """Each anomaly with its ``record_key`` (None where the record cannot be keyed)."""
    for a in anomalies:
        try:
            a["record_key"] = _record_key_of(df, a["field"], a["record_index"])
        except (KeyError, IndexError):
            a["record_key"] = None
    return anomalies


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


@celery_app.task(bind=True, name="workers.tasks.mining.anomaly.run_anomaly",
                 soft_time_limit=600, time_limit=720)
def run_anomaly(self, version_id: str, tenant_id: str, module: str, parquet_path: str, *,
                method: Optional[str] = None):
    """Detect anomalous values in numeric fields.
    
    Args:
        version_id: Analysis version ID
        tenant_id: Tenant ID for RLS
        module: SAP module to check
        parquet_path: Path to parquet file in MinIO
        method: Detection method ('iqr', 'zscore', or 'both')
    """
    logger.info(f"run_anomaly started: version_id={version_id}, tenant_id={tenant_id}, module={module}")
    
    engine = get_sync_engine()
    method = method or "both"
    
    try:
        # Load the module's records (flat upload or extraction bundle)
        from workers.dataset import load_module_frame
        df = load_module_frame(parquet_path, module)
        logger.info(f"Loaded {len(df)} records for anomaly detection")
        
        # Find anomalies
        anomalies = _with_record_keys(df, _find_anomalies(df, module, method))
        
        # Record anomalies in DB
        import json as _json
        with Session(engine) as session:
            session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})

            # data_anomalies has no unique constraint: replace this version+module's rows in one transaction
            session.execute(
                text("DELETE FROM data_anomalies WHERE tenant_id = :tid AND version_id = :vid AND module_id = :mod"),
                {"tid": tenant_id, "vid": version_id, "mod": module},
            )
            if anomalies:
                session.execute(
                    text("""
                        INSERT INTO data_anomalies (
                            id, tenant_id, version_id, module_id,
                            field_name, field_value, record_index, record_key,
                            detection_method, z_score, severity,
                            bounds_json, detected_at
                        ) VALUES (
                            gen_random_uuid(), :tid, :vid, :mod,
                            :field, :value, :record_idx, :record_key,
                            :method, :z_score, :severity,
                            CAST(:bounds AS jsonb), now()
                        )
                    """),
                    [
                        {
                            "tid": tenant_id,
                            "vid": version_id,
                            "mod": module,
                            "field": a["field"],
                            "value": a["value"],
                            "record_idx": a["record_index"],
                            "record_key": a.get("record_key"),
                            "method": a["detection_method"],
                            "z_score": a.get("z_score"),
                            "severity": a["severity"],
                            "bounds": _json.dumps(a.get("bounds", {})),
                        }
                        for a in anomalies
                    ],
                )

            session.commit()
        
        logger.info(f"run_anomaly complete: found {len(anomalies)} anomalies for {module}")
        return {
            "version_id": version_id,
            "module": module,
            "anomalies_found": len(anomalies),
            "status": "complete",
        }
        
    except Exception as e:
        logger.error(f"run_anomaly failed: {e}", exc_info=True)
        raise
