"""Columnar engine: DuckDB over snapshot Parquet read through pyarrow's S3 filesystem, no DuckDB extension.

pyarrow.fs.S3FileSystem -> pyarrow.dataset -> duckdb ``register``. DuckDB pushes column projection and filters into
the Arrow scanner and reads row groups by range, so a stored object is never held whole in memory. No extension is
installed or downloaded (a customer box never reaches the network for one). Spec: docs/phase2/W1-foundation-spec.md
section 5.

Rules: one in-memory connection per task or request, closed in a ``finally``; results leave as Arrow batches or a
COPY file; ``.df()`` and ``.fetchall()`` only on a result bounded by ``LIMIT``; every statement is a constant string
with bound parameters, so no SQL text comes from a request.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
from typing import TYPE_CHECKING, ContextManager, Iterator

from api.services import snapshot_store

if TYPE_CHECKING:
    import duckdb
    import pyarrow as pa
    import pyarrow.fs

DEFAULT_MEMORY_CAP_MB = 1024
API_MEMORY_MB = 256  # the API process only does bounded reads
MAX_BOUNDED_ROWS = 10_000
_scratch: dict[int, str] = {}  # id(connection) -> directory of filtered copies, removed when the connection closes


def _container_limit_bytes() -> int | None:
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            raw = open(p, encoding="utf-8").read().strip()
        except OSError:
            continue
        if raw.isdigit() and int(raw) < 1 << 50:  # "max" or a huge number means no limit
            return int(raw)
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def memory_limit_mb() -> int:
    """MERIDIAN_DUCKDB_MEMORY_MB, or the smaller of 1024 MB and one eighth of the container memory limit."""
    from api.config import settings

    if settings.duckdb_memory_mb > 0:
        return settings.duckdb_memory_mb
    limit = _container_limit_bytes()
    return DEFAULT_MEMORY_CAP_MB if limit is None else max(64, min(DEFAULT_MEMORY_CAP_MB, limit // 8 // (1 << 20)))


class SlotBusy(RuntimeError):
    """No DuckDB slot became free in time; the task retries with its backoff."""


_slot_sem: tuple[int, threading.BoundedSemaphore] | None = None
_slot_lock = threading.Lock()


def _semaphore() -> threading.BoundedSemaphore:
    """Process-wide, sized by MERIDIAN_DUCKDB_SLOTS (rebuilt if the setting changes between calls, as in tests)."""
    global _slot_sem
    from api.config import settings

    n = max(1, int(settings.duckdb_slots))
    with _slot_lock:
        if _slot_sem is None or _slot_sem[0] != n:
            _slot_sem = (n, threading.BoundedSemaphore(n))
        return _slot_sem[1]


def check_slots_fit(slots: int, memory_mb: int, worker_limit_bytes: int | None) -> None:
    """Spec 13.3: ``slots * 1.5 * memory_limit`` must stay under 60% of the worker limit."""
    if worker_limit_bytes and slots * 1.5 * memory_mb * (1 << 20) > 0.6 * worker_limit_bytes:
        raise ValueError(f"{slots} DuckDB slot(s) of {memory_mb} MB do not fit 60% of a "
                         f"{worker_limit_bytes >> 20} MB worker; lower MERIDIAN_DUCKDB_SLOTS or MERIDIAN_DUCKDB_MEMORY_MB")


@contextlib.contextmanager
def _connect(memory_mb: int | None, threads: int | None) -> Iterator["duckdb.DuckDBPyConnection"]:
    import duckdb

    from api.config import settings
    from sap.rfc import require_memory

    mem = memory_mb or memory_limit_mb()
    require_memory(int(1.5 * mem * (1 << 20)), "the columnar engine")  # Arrow scan buffers sit outside DuckDB's count
    tmp = os.path.join(settings.duckdb_temp_dir, str(os.getpid()))
    os.makedirs(tmp, exist_ok=True)
    con = duckdb.connect(":memory:")
    scratch = tempfile.mkdtemp(prefix="cv-", dir=tmp)
    _scratch[id(con)] = scratch
    try:
        for stmt in ("SET autoinstall_known_extensions = false",
                     "SET autoload_known_extensions = false",
                     f"SET memory_limit = '{int(mem)}MB'",
                     f"SET threads = {int(threads or settings.duckdb_threads)}",
                     f"SET temp_directory = '{tmp.replace(chr(39), chr(39) * 2)}'",
                     f"SET max_temp_directory_size = '{int(settings.duckdb_temp_max_gb)}GB'",
                     "SET preserve_insertion_order = false",
                     "SET lock_configuration = true"):
            con.execute(stmt)
        yield con
    finally:
        _scratch.pop(id(con), None)
        con.close()
        shutil.rmtree(scratch, ignore_errors=True)


@contextlib.contextmanager
def _slotted(memory_mb: int | None, threads: int | None, timeout: float | None) -> Iterator["duckdb.DuckDBPyConnection"]:
    from api.config import settings

    check_slots_fit(max(1, int(settings.duckdb_slots)), memory_mb or memory_limit_mb(), _container_limit_bytes())
    sem = _semaphore()
    if not sem.acquire(timeout=timeout):
        raise SlotBusy("every DuckDB slot is in use")
    try:
        with _connect(memory_mb, threads) as con:
            yield con
    finally:
        sem.release()


def connect(*, memory_mb: int | None = None, threads: int | None = None, slot: bool = False,
            slot_timeout: float | None = None) -> ContextManager["duckdb.DuckDBPyConnection"]:
    """In-memory DuckDB with the limits of spec section 5.3, extensions off and the configuration locked.
    ``slot=True`` (large jobs) first takes one of MERIDIAN_DUCKDB_SLOTS process-wide slots, waiting up to
    ``slot_timeout`` seconds (forever if None) and raising ``SlotBusy``; the slot is released when the block ends,
    also on an exception. ponytail: a process-wide semaphore, not a cross-process lock; the worker runs DuckDB
    tasks in one process, a Postgres advisory lock is the upgrade if prefork children must share slots."""
    return _slotted(memory_mb, threads, slot_timeout) if slot else _connect(memory_mb, threads)


def filesystem() -> "pyarrow.fs.FileSystem":
    """The S3 filesystem of the object store. ``MERIDIAN_SNAPSHOT_FS=local:<dir>`` roots a local directory instead
    (tests and local runs), laid out as ``<dir>/<bucket>/<object key>``."""
    import pyarrow.fs as pafs

    local = os.environ.get("MERIDIAN_SNAPSHOT_FS", "")
    if local.startswith("local:"):
        return pafs.SubTreeFileSystem(local[len("local:"):], pafs.LocalFileSystem())
    from api.config import settings

    return pafs.S3FileSystem(endpoint_override=settings.minio_endpoint, access_key=settings.minio_access_key,
                             secret_key=settings.minio_secret_key, scheme="http")


def table_view(con, session, tenant_id: str, version_id: str, table: str, *, kind: str = "table",
               columns: list[str] | None = None, view: str | None = None, bare: bool = False) -> str:
    """Registers the table in the connection and returns the view name. A table with pending tombstones is read
    through a filtered copy in the connection's scratch directory, never raw. ``columns`` is advisory: DuckDB
    pushes the projection of the query into the Arrow scan, so only the selected columns are read.

    A sealed table (``kind="table"``) holds its columns as ``TABLE.FIELD``, exactly as extraction wrote them; delta
    sets and change documents hold plain field names. ``bare=True`` gives a view whose columns are the plain field
    names whatever the stored form (``MAKT.SPRAS`` is read as ``SPRAS``), for SQL written against SAP field names."""
    import pyarrow.dataset as ds

    from api.config import settings

    cur = snapshot_store.current_objects(session, tenant_id, version_id, kind).get(table)
    if cur is None:
        raise LookupError(f"no sealed {kind} object for {table} in version {version_id}")
    bucket_key = f"{settings.minio_bucket_uploads}/{cur['object_key']}"
    fs = filesystem()
    if table in snapshot_store.pending_tombstones(session, tenant_id, version_id, kind):
        from api.services import suppression

        with fs.open_input_file(bucket_key) as f:
            # ponytail: the filtered copy is made from the whole object once; row-group streaming if one outgrows RAM
            data, _counts, _ = suppression.filter_parquet(cur["object_key"], f.read())
        path = os.path.join(_scratch[id(con)], f"{len(os.listdir(_scratch[id(con)]))}.parquet")
        with open(path, "wb") as out:
            out.write(data)
        dataset = ds.dataset(path, format="parquet")
    else:
        dataset = ds.dataset(bucket_key, format="parquet", filesystem=fs)
    name = view or f"v_{kind}_{abs(hash((version_id, table))) % 10**9}"
    if not bare:
        con.register(name, dataset)
        return name
    con.register(f"{name}__stored", dataset)
    return bare_view(con, f"{name}__stored", name)


def bare_view(con, source: str, name: str) -> str:
    """A view ``name`` over ``source`` whose columns are the plain field names (``MAKT.SPRAS`` as ``SPRAS``)."""
    stored = [d[0] for d in con.execute(f"SELECT * FROM {_q(source)} LIMIT 0").description]
    con.execute(f"CREATE OR REPLACE TEMP VIEW {_q(name)} AS SELECT {bare_select(stored)} FROM {_q(source)}")
    return name


def bare_select(stored: list[str]) -> str:
    """The select list that names stored columns by their plain field name: ``"MAKT.SPRAS" AS "SPRAS"``. The first
    column wins when two stored names give the same field."""
    out: dict[str, str] = {}
    for c in stored:
        out.setdefault(c.rpartition(".")[2], c)
    return ", ".join(f"{_q(c)} AS {_q(b)}" for b, c in out.items())


def register_rows(con, view: str, batches: "pa.RecordBatchReader | pa.Table") -> str:
    con.register(view, batches)
    return view


def stream(con, sql: str, params: list | None = None, batch_rows: int = 50_000) -> Iterator["pa.RecordBatch"]:
    """Result batches, never the whole result in memory."""
    reader = con.execute(sql, params or []).fetch_record_batch(rows_per_batch=batch_rows)
    for batch in reader:
        yield batch


def copy_to(con, sql: str, params: list | None, path: str, fmt: str) -> int:
    """'parquet' or 'jsonl'; returns the rows written."""
    options = {"parquet": "FORMAT PARQUET", "jsonl": "FORMAT JSON"}.get(fmt)
    if options is None:
        raise ValueError("fmt must be 'parquet' or 'jsonl'")
    quoted = path.replace("'", "''")
    return int(con.execute(f"COPY ({sql}) TO '{quoted}' ({options})", params or []).fetchone()[0])


def _qualified(table: str, col: str) -> str:
    return col if "." in col else f"{table}.{col}"


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def record_across(session, tenant_id: str, versions: list[str], table: str, key: dict[str, str],
                  columns: list[str]) -> list[dict]:
    """One record in each snapshot, sensitive columns masked. ``key`` maps field to value (bare or ``TABLE.FIELD``);
    each result is ``{version_id, found, values}``; ``values`` is empty when the version has no such record or no
    sealed table."""
    from checks.base import MASKED
    from checks.profiling import is_sensitive

    key_cols = {_qualified(table, k): str(v).strip() for k, v in key.items()}
    want = list(dict.fromkeys(_qualified(table, c) for c in columns))
    out: list[dict] = []
    with connect(memory_mb=API_MEMORY_MB, threads=1) as con:
        for i, v in enumerate(versions):
            try:
                view = table_view(con, session, tenant_id, v, table, columns=[*key_cols, *want], view=f"rec_{i}")
            except LookupError:
                out.append({"version_id": v, "found": False, "values": {}})
                continue
            where = " AND ".join(f"trim({_q(c)}) = ?" for c in key_cols) or "true"
            sql = f"SELECT {', '.join(_q(c) for c in want) or 'NULL'} FROM {view} WHERE {where} LIMIT 1"
            row = con.execute(sql, list(key_cols.values())).fetchone()
            if row is None:
                out.append({"version_id": v, "found": False, "values": {}})
                continue
            values = {}
            for c, val in zip(want, row):
                t, _, f = c.rpartition(".")
                values[c] = MASKED if is_sensitive(t, f) and (val or "").strip() else val
            out.append({"version_id": v, "found": True, "values": values})
    return out


def delta_page(session, tenant_id: str, version_id: str, table: str, *, op: str | None, limit: int,
               after: str | None) -> list[dict]:
    """One page of a delta set in record key order: ``[{record_key, op}]``."""
    limit = max(1, min(int(limit), MAX_BOUNDED_ROWS))
    with connect(memory_mb=API_MEMORY_MB, threads=1) as con:
        view = table_view(con, session, tenant_id, version_id, table, kind="delta",
                          columns=["record_key", "op"], view="d")
        rows = con.execute(
            f"SELECT record_key, op FROM {view} WHERE (? IS NULL OR op = ?) AND (? IS NULL OR record_key > ?) "
            "ORDER BY record_key LIMIT ?", [op, op, after, after, limit]).fetchall()
    return [{"record_key": r[0], "op": r[1]} for r in rows]
