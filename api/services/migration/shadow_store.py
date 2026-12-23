"""Parquet storage of shadow load predictions and actual load logs (docs/phase2/W4-programme-spec.md sections 5.4, 5.8).

migration-shadow/<tenant>/<run>/predicted.parquet and .../actual/<log_id>.parquet, in the uploads bucket and outside
staging/ (as migration-snapshots/ is). Neither file holds a field value. Reads and writes go through the Wave 1
columnar filesystem (S3, or a local directory when ``MERIDIAN_SNAPSHOT_FS=local:<dir>``), never through DuckDB's own
object store access. Files are written to a local temporary file first (to take their sha256) and copied up in chunks.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from typing import Any

PREFIX = "migration-shadow"
ACTUAL_COLUMNS = ("target_table", "target_key", "record_key", "msg_type", "msg_class", "msg_no", "msg_text",
                  "line_no")
_CHUNK = 1 << 20


def run_prefix(tenant_id: Any, run_id: Any) -> str:
    """The prefix holding everything stored for one run, with a trailing slash."""
    return f"{PREFIX}/{tenant_id}/{run_id}/"


def _bucket() -> str:
    from api.config import settings

    return settings.minio_bucket_uploads


def predicted_key(tenant_id: Any, run_id: Any) -> str:
    return f"{run_prefix(tenant_id, run_id)}predicted.parquet"


def actual_key(tenant_id: Any, run_id: Any, log_id: Any) -> str:
    return f"{run_prefix(tenant_id, run_id)}actual/{log_id}.parquet"


def _path(key: str) -> str:
    return f"{_bucket()}/{key}"


def _fs():
    from api.services import columnar

    return columnar.filesystem()


def _write(key: str, batches: Any, schema: Any = None) -> tuple[str, str, int]:
    """Arrow batches (a reader or a table) to ``key``; (key, sha256 of the stored bytes, rows)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    tmp = tempfile.mkdtemp(prefix="shadow-w-")
    try:
        local = os.path.join(tmp, "o.parquet")
        rows = 0
        if isinstance(batches, pa.Table):
            pq.write_table(batches, local)
            rows = batches.num_rows
        else:
            w = pq.ParquetWriter(local, batches.schema)
            for b in batches:
                w.write_batch(b)
                rows += b.num_rows
            w.close()
        h = hashlib.sha256()
        fs = _fs()
        fs.create_dir(os.path.dirname(_path(key)), recursive=True)
        with open(local, "rb") as src, fs.open_output_stream(_path(key)) as dst:
            while chunk := src.read(_CHUNK):
                h.update(chunk)
                dst.write(chunk)
        return key, h.hexdigest(), rows
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def write_predicted(tenant_id: str, run_id: str, rows: "pa.RecordBatchReader") -> tuple[str, str, int]:  # noqa: F821
    """object_key, sha256, rows."""
    return _write(predicted_key(tenant_id, run_id), rows)


def write_actual(tenant_id: str, run_id: str, log_id: str, rows: Any) -> tuple[str, str, int]:
    return _write(actual_key(tenant_id, run_id, log_id), rows)


def _view(con: Any, key: str, name: str) -> str:
    import pyarrow.dataset as ds

    con.register(name, ds.dataset(_path(key), format="parquet", filesystem=_fs()))
    return name


def predicted_view(con: Any, tenant_id: str, run_id: str) -> str:
    return _view(con, predicted_key(tenant_id, run_id), "shadow_predicted")


def actual_view(con: Any, tenant_id: str, run_id: str, log_ids: list[str]) -> str:
    """One view over the given logs' files (empty when none)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    fs = _fs()
    tables = []
    for lid in log_ids:
        with fs.open_input_file(_path(actual_key(tenant_id, run_id, lid))) as f:
            t = pq.read_table(f)
        tables.append(t.append_column("log_id", pa.array([str(lid)] * t.num_rows, pa.string())))
    if not tables:
        tables = [pa.table({**{c: pa.array([], pa.int64() if c == "line_no" else pa.string())
                               for c in ACTUAL_COLUMNS}, "log_id": pa.array([], pa.string())})]
    con.register("shadow_actual", pa.concat_tables(tables))
    return "shadow_actual"


def read_table(key: str) -> "pa.Table":  # noqa: F821
    import pyarrow.parquet as pq

    with _fs().open_input_file(_path(key)) as f:
        return pq.read_table(f)


def sha256_of(key: str) -> str | None:
    """sha256 of a stored object, or None when it is not there."""
    import pyarrow.fs as pafs

    fs = _fs()
    if fs.get_file_info(_path(key)).type == pafs.FileType.NotFound:
        return None
    h = hashlib.sha256()
    with fs.open_input_stream(_path(key)) as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def object_keys(tenant_id: Any, run_id: Any) -> list[str]:
    """Object keys of the run (predicted and actual files)."""
    import pyarrow.fs as pafs

    fs = _fs()
    base = _path(run_prefix(tenant_id, run_id)).rstrip("/")
    if fs.get_file_info(base).type == pafs.FileType.NotFound:
        return []
    infos = fs.get_file_info(pafs.FileSelector(base, recursive=True))
    cut = len(_bucket()) + 1  # paths come back as <bucket>/<key>
    return [i.path[cut:] for i in infos if i.type == pafs.FileType.File]


def erase_keys(tenant_id: str, run_id: str, record_keys: set[str]) -> int:
    """Remove the rows of the given record keys from predicted.parquet and every actual file of the run.
    Returns the rows removed. A subject erasure calls this (api/services/subject_requests.py)."""
    import pyarrow as pa
    import pyarrow.compute as pc

    removed = 0
    keys = pa.array(sorted(record_keys), pa.string())
    for k in object_keys(tenant_id, run_id):
        if not k.endswith(".parquet"):
            continue
        t = read_table(k)
        if "record_key" not in t.column_names:
            continue
        hit = pc.is_in(t["record_key"], value_set=keys)
        n = int(pc.sum(hit.cast(pa.int64())).as_py() or 0)
        if n:
            _write(k, t.filter(pc.invert(hit)))
            removed += n
    return removed


def delete_run(tenant_id: str, run_id: str) -> int:
    """Remove the run's prefix. Returns the objects removed."""
    import pyarrow.fs as pafs

    files = object_keys(tenant_id, run_id)
    fs = _fs()
    base = _path(run_prefix(tenant_id, run_id)).rstrip("/")
    if fs.get_file_info(base).type != pafs.FileType.NotFound:
        fs.delete_dir(base)
    return len(files)
