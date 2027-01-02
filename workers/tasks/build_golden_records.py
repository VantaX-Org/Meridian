"""Golden-record build task.

Registers the records in an uploaded analysis version as ``master_records`` so
the Golden Records workbench reflects the customer's real, uploaded data.

Fanned out from ``run_checks`` per module — the same way dedup / cleaning are.
For each module it locates the object-key column (PARTNER, MATNR, LIFNR, ...),
groups the uploaded parquet by that key, and feeds each object to
``golden_record_engine.process_sync_batch`` — the existing deterministic
survivorship engine, which writes ``master_records`` + ``master_record_history``.

Operates only on uploaded rows — no seed data.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.tls import async_connect_args
from workers.celery_app import celery_app

logger = logging.getLogger("meridian.worker.golden_records")

# Object-key column candidates, in priority order. Mirrors the identifier
# detection used by run_checks' column-pruning and the dedup miner.
_KEY_CANDIDATES = (
    "PARTNER", "MATNR", "LIFNR", "KUNNR", "USERID",
    "EQUNR", "ANLN1", "EBELN", "VBELN",
)


def _bare(col: str) -> str:
    """Reduce a ``TABLE.FIELD`` / ``TABLE_FIELD`` column name to its bare field."""
    return str(col).split(".")[-1].rsplit("_", 1)[-1].upper()


def _find_key_column(df: pd.DataFrame) -> str | None:
    """Locate the object-key column for a module's uploaded data, or None."""
    bare = {c: _bare(c) for c in df.columns}
    for candidate in _KEY_CANDIDATES:
        for col, b in bare.items():
            if b == candidate:
                return col
    return None


def _clean_value(v):
    """Convert a pandas/numpy cell value to a JSON-friendly Python native."""
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):  # numpy scalar
        try:
            return v.item()
        except Exception:
            return str(v)
    return v


def _rows_to_incoming(group: pd.DataFrame, source_system: str, system_id: str | None = None,
                      system_name: str | None = None, origin: str | None = None) -> list[dict]:
    """Turn the upload rows for one object key into engine ``incoming_records``.

    ``system_id`` / ``system_name``: the connected system the run came from (an extraction, or an
    upload attached to a system), so every value is tagged with it for trusted-system survivorship.
    ``origin``: "upload" for a hand-made file. Such values never rank as their attached system in
    trusted-system survivorship and never make that system a golden write-back target.
    """
    extracted = datetime.now(timezone.utc).isoformat()
    records: list[dict] = []
    for _, row in group.iterrows():
        fields = {
            str(col): _clean_value(val)
            for col, val in row.items()
            if not str(col).startswith("_")
        }
        records.append(
            {
                "source_system": source_system,
                "extracted_at": extracted,
                "fields": fields,
                "confidence": 1.0,
                **({"source_system_id": system_id} if system_id else {}),
                **({"source_system_name": system_name} if system_name else {}),
                **({"origin": origin} if origin else {}),
            }
        )
    return records


async def _run_system(db, version_id: str, tenant_id: str) -> tuple[str | None, str | None]:
    """The connected system of a run (metadata.system_id, set by extraction and by an upload attached to
    a system) and its name; ``(None, None)`` for an upload attached to no system."""
    row = (await db.execute(text("""
        SELECT s.id::text, s.name FROM analysis_versions v
          JOIN sap_systems s ON s.tenant_id = v.tenant_id AND s.id::text = v.metadata->>'system_id'
         WHERE v.id = CAST(:v AS uuid) AND v.tenant_id = CAST(:t AS uuid)
    """), {"v": str(version_id), "t": str(tenant_id)})).first()
    return (row[0], row[1]) if row else (None, None)


# A run is a file upload unless a connector wrote it: upload.py stores upload_path and no "source";
# extraction, sync and RFC runs set metadata.source. Unknown runs count as uploads (fail closed).
UPLOAD_RUN_SQL = ("(v.metadata->>'upload_path' IS NOT NULL OR v.metadata->>'source' IS NULL "
                  "OR v.metadata->>'source' = 'upload')")


async def _run_origin(db, version_id: str, tenant_id: str) -> str | None:
    """"upload" when the run is a file upload (attached to a system or not), else None."""
    row = (await db.execute(text(f"""
        SELECT {UPLOAD_RUN_SQL} FROM analysis_versions v
         WHERE v.id = CAST(:v AS uuid) AND v.tenant_id = CAST(:t AS uuid)
    """), {"v": str(version_id), "t": str(tenant_id)})).first()
    return "upload" if row is None or row[0] else None


async def _master_key(db, tenant_id: str, module: str, key: str, system_id: str) -> str:
    """Plain key unless another system already owns it; then the system-qualified key (golden_keys)."""
    from api.services.golden_keys import pick_key, qualify

    rows = (await db.execute(text(
        "SELECT sap_object_key, source_contributions FROM master_records "
        "WHERE tenant_id = CAST(:t AS uuid) AND domain = :d AND sap_object_key IN (:k, :q)"),
        {"t": tenant_id, "d": module, "k": key, "q": qualify(key, system_id)})).all()
    return pick_key(key, system_id, {r[0]: r[1] for r in rows})


async def _build_for_module(
    version_id: str,
    tenant_id: str,
    module: str,
    df: pd.DataFrame,
    key_col: str,
) -> int:
    """Feed each object key's rows to the survivorship engine. Returns count."""
    from api.services.golden_record_engine import ai_survivorship_enabled, process_sync_batch

    url = os.getenv("DATABASE_URL") or os.getenv("DATABASE_URL_SYNC", "")
    if not url:
        raise RuntimeError("DATABASE_URL not configured")
    # process_sync_batch needs an async session — ensure an asyncpg URL.
    if "+asyncpg" not in url and url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)

    engine = create_async_engine(url, pool_pre_ping=True, connect_args=async_connect_args())
    maker = async_sessionmaker(engine, expire_on_commit=False)
    source_system = f"upload:{str(version_id)[:8]}"
    use_ai = ai_survivorship_enabled(context=f"golden records {module}")  # decided once per module run
    built = 0
    try:
        async with maker() as db:
            # Commit the RLS GUC in its own transaction so it survives the
            # engine's per-object internal commits/rollbacks.
            # asyncpg cannot bind a parameter into SET; set_config takes one
            await db.execute(
                text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant_id)}
            )
            await db.commit()
            system_id, system_name = await _run_system(db, version_id, tenant_id)
            origin = await _run_origin(db, version_id, tenant_id)

            for key_value, group in df.groupby(key_col, sort=False):
                key_str = str(key_value).strip()
                if not key_str or key_str.lower() in ("nan", "none", "nat"):
                    continue
                incoming = _rows_to_incoming(group, source_system, system_id, system_name, origin)
                if system_id:
                    key_str = await _master_key(db, str(tenant_id), module, key_str, system_id)
                # process_sync_batch swallows its own errors and returns None,
                # so one bad object never aborts the rest of the module.
                record_id = await process_sync_batch(
                    db, str(tenant_id), module, key_str, incoming, use_ai=use_ai
                )
                if record_id:
                    built += 1
    finally:
        await engine.dispose()
    return built


@celery_app.task(
    bind=True,
    name="workers.tasks.build_golden_records.build_golden_records",
    # One object at a time (~40/s): a 300k-material master needs about 2.5 hours.
    soft_time_limit=4 * 3600,
    time_limit=4 * 3600 + 300,
)
def build_golden_records(
    self, version_id: str, tenant_id: str, module: str, parquet_path: str
) -> dict:
    """Build ``master_records`` for one module of an uploaded analysis version."""
    logger.info(
        "build_golden_records started: version=%s tenant=%s module=%s",
        version_id, tenant_id, module,
    )
    from workers.dataset import load_module_frame

    # upload (one parquet) or live extraction (per-table bundle): one row per business object
    df = load_module_frame(parquet_path, module)

    key_col = _find_key_column(df)
    if not key_col:
        logger.info(
            "build_golden_records: no object-key column for module=%s — "
            "nothing matched %s; skipping",
            module, ", ".join(_KEY_CANDIDATES),
        )
        return {
            "version_id": version_id,
            "module": module,
            "records": 0,
            "status": "skipped_no_key",
        }

    built = asyncio.run(
        _build_for_module(version_id, tenant_id, module, df, key_col)
    )
    logger.info(
        "build_golden_records complete: module=%s key_col=%s master_records=%d",
        module, key_col, built,
    )
    return {
        "version_id": version_id,
        "module": module,
        "key_column": key_col,
        "records": built,
        "status": "complete",
    }
