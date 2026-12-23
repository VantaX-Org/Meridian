"""Columnar engine budget (docs/phase2/W1-foundation-spec.md section 14): a join of 400,000 delta keys with 100,000
standing decisions inside the DuckDB memory limit and 5 seconds. Opt-in: `pytest -m perf tests/test_columnar_perf.py -s`."""
from __future__ import annotations

import resource
import sys
import time

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.config import settings
from api.services import columnar, snapshot_store

pytestmark = pytest.mark.perf

DELTA_KEYS = 400_000
DECISIONS = 100_000
BUDGET_SECONDS = 5
MEMORY_MB = 256
HEADROOM_MB = 256


def _peak_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1 << 20) if sys.platform == "darwin" else peak / 1024  # bytes on macOS, KiB on Linux


def test_join_400k_keys_within_memory_and_time(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'store'}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    rng = np.random.default_rng(11)
    ids = rng.permutation(DELTA_KEYS * 2)[:DELTA_KEYS]
    keys = [f"MATNR={i:018d}" for i in ids]
    delta = pa.table({"MATNR": [f"{i:018d}" for i in ids], "record_key": keys,
                      "op": rng.choice(["I", "U", "D"], DELTA_KEYS).tolist(),
                      "hash_before": [""] * DELTA_KEYS, "hash_after": [""] * DELTA_KEYS})
    key = "staging/t1/_delta/v1/MARA.parquet"
    path = tmp_path / "store" / settings.minio_bucket_uploads / key
    path.parent.mkdir(parents=True)
    pq.write_table(delta, path, row_group_size=50_000)
    decided = pa.table({"record_key": [f"MATNR={i:018d}" for i in rng.permutation(DELTA_KEYS * 2)[:DECISIONS]]})
    monkeypatch.setattr(snapshot_store, "current_objects", lambda s, t, v, kind="table": {"MARA": {"object_key": key}})
    monkeypatch.setattr(snapshot_store, "pending_tombstones", lambda *a, **k: set())

    before = _peak_mb()
    t0 = time.perf_counter()
    with columnar.connect(memory_mb=MEMORY_MB, threads=2) as con:
        d = columnar.table_view(con, None, "t1", "v1", "MARA", kind="delta", view="d")
        columnar.register_rows(con, "decisions", decided)
        rows = sum(b.num_rows for b in columnar.stream(
            con, f"SELECT d.record_key, d.op FROM {d} d JOIN decisions x ON x.record_key = d.record_key", batch_rows=50_000))
    took = time.perf_counter() - t0
    grew = _peak_mb() - before
    expected = len(set(keys) & set(decided.column("record_key").to_pylist()))
    print(f"\njoin rows {rows}, {took:.2f}s, peak RSS grew {grew:.0f} MB")
    assert rows == expected > 0
    assert took <= BUDGET_SECONDS
    assert grew <= MEMORY_MB + HEADROOM_MB
