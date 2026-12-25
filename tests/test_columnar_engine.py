"""The pinned DuckDB reads what the pipeline writes (docs/phase2/W1-foundation-spec.md section 5). Lane A adds the
connection, view and tombstone tests to this file."""
from __future__ import annotations

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.fs as pafs
import pyarrow.parquet as pq


def test_duckdb_imports_and_reads_arrow_dataset(tmp_path):
    # string[pyarrow] columns named TABLE.FIELD, as workers/tasks/run_extraction stages them
    df = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"], "KNA1.NAME1": ["a", None, "c"]}, dtype="string[pyarrow]")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp_path / "KNA1.parquet")
    dataset = ds.dataset(str(tmp_path), format="parquet", filesystem=pafs.LocalFileSystem())

    assert duckdb.__version__.startswith("1.4.")
    con = duckdb.connect(":memory:")
    try:
        con.execute("SET autoinstall_known_extensions = false")
        con.execute("SET autoload_known_extensions = false")
        con.register("kna1", dataset)
        rows = con.execute('SELECT "KNA1.KUNNR", "KNA1.NAME1" FROM kna1 WHERE "KNA1.NAME1" IS NULL').fetchall()
        assert rows == [("2", None)]
        assert con.execute("SELECT count(*) FROM kna1").fetchone() == (3,)
    finally:
        con.close()


# ── lane A: connection limits, views, tombstones, record reads ──────────────────────────────────────────────────

import hashlib  # noqa: E402
import hmac  # noqa: E402

import pytest  # noqa: E402

from api.config import settings  # noqa: E402
from api.services import columnar, snapshot_store  # noqa: E402


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    """A local directory standing in for the object store (``<dir>/<bucket>/<object key>``) and DuckDB scratch."""
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'store'}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    return tmp_path / "store" / settings.minio_bucket_uploads


def _put(root, key, df):
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(df.astype("string[pyarrow]"), preserve_index=False), path)


def _fake_snapshot(monkeypatch, objects, pending=()):
    """The sealed catalogue the view reads, without Postgres: ``objects`` is {(kind, table): object key}."""
    monkeypatch.setattr(snapshot_store, "current_objects",
                        lambda s, t, v, kind="table": {tb: {"object_key": k} for (kd, tb), k in objects.items() if kd == kind})
    monkeypatch.setattr(snapshot_store, "pending_tombstones", lambda s, t, v, kind="table": set(pending))


def _mib(setting: str) -> float:
    value, unit = setting.split()
    return float(value) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]


def test_connect_applies_limits_and_blocks_extensions(local_store, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "duckdb_memory_mb", 300)
    monkeypatch.setattr(settings, "duckdb_threads", 2)
    monkeypatch.setattr(settings, "duckdb_temp_max_gb", 3)
    assert columnar.memory_limit_mb() == 300
    with columnar.connect() as con:
        get = lambda name: con.execute(f"SELECT current_setting('{name}')").fetchone()[0]  # noqa: E731
        assert abs(_mib(get("memory_limit")) - 300 * 1e6 / 2**20) < 5
        assert int(get("threads")) == 2
        assert get("temp_directory").startswith(str(tmp_path / "duck"))
        assert str(get("autoinstall_known_extensions")).lower() in ("false", "0")
        assert str(get("autoload_known_extensions")).lower() in ("false", "0")
        assert get("max_temp_directory_size")
        with pytest.raises(duckdb.Error):  # the configuration is locked
            con.execute("SET threads = 8")
        with pytest.raises(duckdb.Error):  # nothing is downloaded or loaded
            con.execute("LOAD httpfs")
    with pytest.raises(duckdb.ConnectionException):  # closed in the finally
        con.execute("SELECT 1")
    assert not any(p.name.startswith("cv-") for p in (tmp_path / "duck").rglob("*") if p.is_dir())  # scratch removed


def test_memory_limit_is_a_fraction_of_the_container_when_not_set(monkeypatch):
    monkeypatch.setattr(settings, "duckdb_memory_mb", 0)
    monkeypatch.setattr(columnar, "_container_limit_bytes", lambda: 4 << 30)
    assert columnar.memory_limit_mb() == 512  # one eighth of 4 GiB
    monkeypatch.setattr(columnar, "_container_limit_bytes", lambda: 64 << 30)
    assert columnar.memory_limit_mb() == 1024  # never above 1 GiB


class _CountingFile:
    def __init__(self, inner, counter):
        self._f, self._c = inner, counter
        self.closed = False

    def read(self, n=-1):
        b = self._f.read(n)
        self._c["bytes"] += len(b)
        return b

    def seek(self, pos, whence=0):
        return self._f.seek(pos, whence)

    def tell(self):
        return self._f.tell()

    def readable(self):
        return True

    def seekable(self):
        return True

    def writable(self):
        return False

    def flush(self):
        pass

    def close(self):
        self.closed = True
        self._f.close()


class _CountingHandler(pafs.FileSystemHandler):
    """Counts the bytes read from object files, so a test can see how much of a wide table a query touched."""

    def __init__(self, inner, counter):
        self._inner, self._counter = inner, counter

    def get_type_name(self):
        return "counting"

    def normalize_path(self, path):
        return path

    def get_file_info(self, paths):
        return self._inner.get_file_info(paths)

    def get_file_info_selector(self, selector):
        return self._inner.get_file_info(selector)

    def open_input_file(self, path):
        return pa.PythonFile(_CountingFile(self._inner.open_input_file(path), self._counter), mode="r")

    def open_input_stream(self, path):
        return self.open_input_file(path)

    def _read_only(self, *a, **k):
        raise NotImplementedError("read-only test filesystem")

    copy_file = create_dir = delete_dir = delete_dir_contents = delete_file = delete_root_dir_contents = _read_only
    move = open_append_stream = open_output_stream = _read_only

    def __eq__(self, other):
        return isinstance(other, _CountingHandler)

    def __ne__(self, other):
        return not self == other


def test_table_view_pushes_projection(local_store, monkeypatch):
    rows = 20_000
    wide = pd.DataFrame({f"KNA1.F{i:02d}": [f"{i:02d}-{n:07d}-" + "x" * 40 for n in range(rows)] for i in range(40)})
    wide["KNA1.KUNNR"] = [f"{n:010d}" for n in range(rows)]
    _put(local_store, "staging/t1/v1/KNA1.parquet", wide)
    size = (local_store / "staging/t1/v1/KNA1.parquet").stat().st_size
    _fake_snapshot(monkeypatch, {("table", "KNA1"): "staging/t1/v1/KNA1.parquet"})
    counter = {"bytes": 0}
    monkeypatch.setattr(columnar, "filesystem", lambda: pafs.PyFileSystem(_CountingHandler(
        pafs.SubTreeFileSystem(str(local_store.parent), pafs.LocalFileSystem()), counter)))
    with columnar.connect(memory_mb=256, threads=1) as con:
        view = columnar.table_view(con, None, "t1", "v1", "KNA1", columns=["KNA1.KUNNR", "KNA1.F03"])
        out = con.execute(f'SELECT "KNA1.KUNNR", "KNA1.F03" FROM {view} WHERE "KNA1.KUNNR" = ?', ["0000000007"]).fetchall()
    assert out == [("0000000007", "03-0000007-" + "x" * 40)]
    assert 0 < counter["bytes"] < size * 0.2, (counter["bytes"], size)  # two of 41 columns, not the table


def _suppress_pernr(monkeypatch, tenant, values):
    """The suppression list as suppression._load builds it, for key field PERNR, without a database."""
    base = hmac.new(b"secret", f"suppress:{tenant}:".encode(), hashlib.sha256)
    digests = {}
    for v in values:
        h = base.copy()
        h.update(f"PERNR={v}".encode())
        digests[h.digest()] = h.hexdigest()
    monkeypatch.setattr("api.services.suppression._load", lambda t: {"base": base, "groups": {("PERNR",): digests}})


def test_pending_tombstones_are_filtered_before_duckdb_reads(local_store, monkeypatch):
    tenant = "11111111-1111-1111-1111-111111111111"
    key = f"staging/{tenant}/v1/PA0001.parquet"
    _put(local_store, key, pd.DataFrame({"PA0001.PERNR": ["00000001", "00000002", "00000003"],
                                         "PA0001.ENAME": ["one", "two", "three"]}))
    raw = (local_store / key).read_bytes()
    _suppress_pernr(monkeypatch, tenant, ["00000002"])
    _fake_snapshot(monkeypatch, {("table", "PA0001"): key}, pending={"PA0001"})
    with columnar.connect(memory_mb=256, threads=1) as con:
        view = columnar.table_view(con, None, tenant, "v1", "PA0001")
        assert con.execute(f'SELECT "PA0001.PERNR" FROM {view} ORDER BY 1').fetchall() == [("00000001",), ("00000003",)]
    assert (local_store / key).read_bytes() == raw  # the sealed object is untouched: this was an overlay
    # without a pending tombstone the raw object is read (the compacted generation holds no such row anyway)
    _fake_snapshot(monkeypatch, {("table", "PA0001"): key}, pending=set())
    with columnar.connect(memory_mb=256, threads=1) as con:
        view = columnar.table_view(con, None, tenant, "v1", "PA0001")
        assert con.execute(f"SELECT count(*) FROM {view}").fetchone() == (3,)


def test_record_across_masks_sensitive_columns(local_store, monkeypatch):
    for v, name, land in (("v1", "Acme Ltd", "ZA"), ("v2", "Acme Holdings", "NA")):
        _put(local_store, f"staging/t1/{v}/KNA1.parquet",
             pd.DataFrame({"KNA1.KUNNR": ["0000000001", "0000000002"], "KNA1.NAME1": [name, "Other"],
                           "KNA1.LAND1": [land, "ZA"]}))
    _fake_snapshot(monkeypatch, {("table", "KNA1"): "staging/t1/v1/KNA1.parquet"})
    monkeypatch.setattr(snapshot_store, "current_objects", lambda s, t, v, kind="table": (
        {"KNA1": {"object_key": f"staging/t1/{v}/KNA1.parquet"}} if v in ("v1", "v2") else {}))
    out = columnar.record_across(None, "t1", ["v1", "v2", "v3"], "KNA1", {"KUNNR": " 0000000001"}, ["NAME1", "LAND1"])
    from checks.base import MASKED
    assert out[0] == {"version_id": "v1", "found": True, "values": {"KNA1.NAME1": MASKED, "KNA1.LAND1": "ZA"}}
    assert out[1]["values"] == {"KNA1.NAME1": MASKED, "KNA1.LAND1": "NA"}  # the value moved between snapshots
    assert out[2] == {"version_id": "v3", "found": False, "values": {}}  # a version with no sealed table
    assert columnar.record_across(None, "t1", ["v1"], "KNA1", {"KUNNR": "9"}, ["LAND1"])[0]["found"] is False


def test_delta_page_pages_by_record_key_and_op(local_store, monkeypatch):
    keys = pd.DataFrame({"KUNNR": [str(i) for i in range(1, 8)], "record_key": [f"KUNNR={i}" for i in range(1, 8)],
                         "op": ["I", "U", "D", "I", "U", "D", "I"], "hash_before": "", "hash_after": ""})
    _put(local_store, "staging/t1/_delta/v1/KNA1.parquet", keys)
    _fake_snapshot(monkeypatch, {("delta", "KNA1"): "staging/t1/_delta/v1/KNA1.parquet"})
    first = columnar.delta_page(None, "t1", "v1", "KNA1", op=None, limit=3, after=None)
    assert [r["record_key"] for r in first] == ["KUNNR=1", "KUNNR=2", "KUNNR=3"]
    nxt = columnar.delta_page(None, "t1", "v1", "KNA1", op=None, limit=3, after=first[-1]["record_key"])
    assert [r["record_key"] for r in nxt] == ["KUNNR=4", "KUNNR=5", "KUNNR=6"]
    only_i = columnar.delta_page(None, "t1", "v1", "KNA1", op="I", limit=10, after=None)
    assert [(r["record_key"], r["op"]) for r in only_i] == [("KUNNR=1", "I"), ("KUNNR=4", "I"), ("KUNNR=7", "I")]


def test_stream_and_copy_to_leave_as_batches_and_files(local_store, tmp_path):
    t = pa.table({"k": [str(i) for i in range(25)], "v": list(range(25))})
    with columnar.connect(memory_mb=256, threads=1) as con:
        columnar.register_rows(con, "rows", t)
        batches = list(columnar.stream(con, "SELECT * FROM rows WHERE v >= ? ORDER BY v", [5], batch_rows=10))
        assert sum(b.num_rows for b in batches) == 20 and all(b.num_rows <= 10 for b in batches)
        assert columnar.copy_to(con, "SELECT * FROM rows WHERE v < ?", [7], str(tmp_path / "o.parquet"), "parquet") == 7
        assert columnar.copy_to(con, "SELECT * FROM rows", None, str(tmp_path / "o.jsonl"), "jsonl") == 25
        with pytest.raises(ValueError):
            columnar.copy_to(con, "SELECT 1", None, str(tmp_path / "x"), "csv")
    assert pq.read_table(tmp_path / "o.parquet").num_rows == 7
    assert (tmp_path / "o.jsonl").read_text().count("\n") == 25


def test_snapshot_reads_use_columnar_connect():
    """``table_view`` overlays pending tombstones in the scratch directory of ``columnar.connect``: a bare
    ``duckdb.connect()`` has none and raised KeyError once an erasure was pending. Only modules that never read a
    sealed table through ``table_view`` may open DuckDB directly."""
    import pathlib

    allowed = {"api/services/columnar.py", "api/services/evidence.py"}
    root = pathlib.Path(__file__).resolve().parents[1]
    found = {str(p.relative_to(root)) for d in ("api", "workers") for p in (root / d).rglob("*.py")
             if "duckdb.connect(" in p.read_text()}
    assert found <= allowed, found - allowed


def test_full_rows_without_its_key_column_yields_nothing(local_store, monkeypatch):
    """The back-fill of a sealed table that lacks a key column reads nothing, as changed_rows does, not a binder error."""
    from api.services import record_contracts

    tenant = "11111111-1111-1111-1111-111111111111"
    key = f"staging/{tenant}/v1/KNVV.parquet"
    _put(local_store, key, pd.DataFrame({"KNVV.KUNNR": ["1"], "KNVV.VKORG": ["1000"]}))
    _fake_snapshot(monkeypatch, {("table", "KNVV"): key}, pending=set())
    with columnar.connect(memory_mb=256, threads=1) as con:
        got = list(record_contracts.full_rows(con, None, tenant, "v1", "KNVV", ["KNVV.VKORG"], ["KUNNR", "VTWEG"]))
    assert got == []
