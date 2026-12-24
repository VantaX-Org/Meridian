"""Sealed tables shaped as production holds them: one Parquet object per table, every column a string named
``TABLE.FIELD``. The real ``columnar.table_view`` reads them; only the catalogue lookup (Postgres) is faked. A reader
that asks for a plain field name without ``bare=True`` fails here with DuckDB's binder error, as it does on a server."""
from __future__ import annotations

import pyarrow as pa
import pyarrow.parquet as pq


def qualified(table: str, columns: dict[str, list]) -> pa.Table:
    return pa.table({f"{table}.{f}": pa.array([None if v is None else str(v) for v in vals], type=pa.large_string())
                     for f, vals in columns.items()})


def sealed(monkeypatch, tmp_path, tables: dict[str, dict[str, list]], *, tenant: str = "t", version: str = "v",
           catalogue: bool = True) -> dict[str, str]:
    """``tables`` is {TABLE: {FIELD: values}}; returns {TABLE: object key}. With ``catalogue`` (no Postgres) any
    tenant and version id resolve to these objects; without it the caller seals them (``seal_all``)."""
    from api.config import settings
    from api.services import snapshot_store

    root = tmp_path / "store"
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{root}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    keys = {}
    for table, columns in tables.items():
        keys[table] = f"staging/{tenant}/{version}/{table}.parquet"
        path = root / settings.minio_bucket_uploads / keys[table]
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(qualified(table, columns), path)
    if catalogue:
        objects = {table: {"object_key": key} for table, key in keys.items()}
        monkeypatch.setattr(snapshot_store, "current_objects",
                            lambda s, t, v, kind="table": dict(objects) if kind == "table" else {})
        monkeypatch.setattr(snapshot_store, "pending_tombstones", lambda s, t, v, kind="table": set())
    return keys


def seal_all(session, tmp_path, tenant: str, version: str, keys: dict[str, str]) -> str:
    """Seal the objects ``sealed(..., catalogue=False)`` wrote as the full extraction of ``version``."""
    from api.config import settings
    from api.services import snapshot_store

    root = tmp_path / "store" / settings.minio_bucket_uploads
    objects = [snapshot_store.describe(table, "table", key, (root / key).read_bytes()) for table, key in keys.items()]
    return snapshot_store.seal(session, tenant, version, objects, system_id=None, extraction_mode="full",
                               baseline_version_id=None)
