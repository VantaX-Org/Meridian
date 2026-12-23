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
