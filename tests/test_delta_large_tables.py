"""A delta never holds a large table in memory: a table SAP counts above STREAM_ROWS is streamed in full and compared
in DuckDB, with the same change set as the in-memory merge; the baseline of a smaller table is loaded with only the
read columns, behind the memory guard; the key merge is vectorised and keeps its results. No database."""
from __future__ import annotations

import io
from collections.abc import Iterator
from types import SimpleNamespace

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.services import connectivity_manager as cm
from api.services import delta_extraction as dx
from tests import test_replay_support as sup


def _old_merge_by_key(baseline: pd.DataFrame, fresh: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """The row-by-row merge this replaced, kept to prove the results did not move."""
    k_old = baseline[keys].astype(str).agg("|".join, axis=1)
    k_new = set(fresh[keys].astype(str).agg("|".join, axis=1)) if len(fresh) else set()
    return pd.concat([baseline[~k_old.isin(k_new)], fresh], ignore_index=True)


@pytest.mark.parametrize("fresh", [
    pd.DataFrame({"BUKRS": ["1000", "2000"], "BELNR": ["2", "9"], "X": ["new", "new"]}),
    pd.DataFrame(columns=["BUKRS", "BELNR", "X"]),
])
def test_vectorised_merge_matches_the_row_merge(fresh):
    base = pd.DataFrame({"BUKRS": ["1000", "1000", "2000"], "BELNR": ["1", "2", "2"], "X": ["a", "b", "c"]})
    got, old = dx.merge_by_key(base, fresh, ["BUKRS", "BELNR"]), _old_merge_by_key(base, fresh, ["BUKRS", "BELNR"])
    pd.testing.assert_frame_equal(got, old)
    assert len(dx.merge_by_key(base, fresh, ["BELNR"])) == len(_old_merge_by_key(base, fresh, ["BELNR"]))


def _bundle(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.astype("string[pyarrow]").to_parquet(buf, index=False)
    return buf.getvalue()


def test_baseline_load_reads_only_the_needed_columns(monkeypatch):
    from api.services import storage
    from workers.tasks.run_extraction import baseline_loader

    data = _bundle(pd.DataFrame({"MARA.MATNR": ["M1", "M2"], "MARA.LAEDA": ["20260101", None],
                                 "MARA.WIDE": ["x" * 50, "y" * 50]}))
    monkeypatch.setattr(storage, "download_file", lambda bucket, key: data)
    read = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda src, columns=None, **k: read.append(columns) or real(src, columns=columns, **k))
    df = baseline_loader("staging/t/v/")("MARA", ["MATNR", "LAEDA"])
    assert read == [["MARA.MATNR", "MARA.LAEDA"]]  # WIDE never decoded
    assert list(df.columns) == ["MATNR", "LAEDA"] and list(df["LAEDA"]) == ["20260101", ""]
    assert all(str(t) == "string" and t.storage == "pyarrow" for t in df.dtypes)
    assert baseline_loader("p/")("MARA", ["MATNR", "MTART"]) is None  # a column the baseline lacks: read in full


def test_baseline_load_is_refused_without_the_memory(monkeypatch):
    import sap.rfc
    from api.services import storage
    from workers.tasks.run_extraction import baseline_loader

    monkeypatch.setattr(storage, "download_file", lambda bucket, key: _bundle(pd.DataFrame({"MARA.MATNR": ["M1"] * 1000})))
    monkeypatch.setattr(sap.rfc, "available_memory_bytes", lambda: 100)
    assert baseline_loader("p/")("MARA", ["MATNR"]) is None  # read in full instead of risking an OOM kill


class _Big:
    """A connector whose MARA and MARC SAP counts above the (patched) STREAM_ROWS; a whole read of either fails."""

    rows = [f"M{i:04d}" for i in range(500)]

    def count_rows(self, tables: list[str]) -> dict[str, int]:
        return {"MARA": len(self.rows), "MARC": len(self.rows)}

    def read_table_chunks(self, table: str, fields: list[str], key_fields: list[str], **kw) -> Iterator[pd.DataFrame]:
        for part in (self.rows[:300], self.rows[300:]):
            yield pd.DataFrame({f: part for f in fields})

    def read_table_full(self, table: str, fields: list[str], key_fields: list[str], **kw) -> pd.DataFrame:
        assert table not in ("MARA", "MARC"), f"{table} must not be read whole"
        return pd.DataFrame(columns=fields)

    def read_table(self, *a, **kw) -> pd.DataFrame:
        return pd.DataFrame()

    def close(self) -> None:
        pass


def test_a_delta_streams_a_large_table_whatever_its_delta_path(monkeypatch):
    from api.services.source_design import dictionary_for
    from sap.rfc import RFCConnector

    class Conn(_Big, RFCConnector):
        pass

    mgr = cm.ConnectivityManager.__new__(cm.ConnectivityManager)
    mgr.session = None
    base = dictionary_for(None, None, "ecc")
    monkeypatch.setattr("api.services.source_design.dictionary_for", lambda *a: base)
    monkeypatch.setattr(cm, "STREAM_ROWS", 100)
    monkeypatch.setattr(mgr, "_load_system", lambda i: SimpleNamespace(system_type="ecc"), raising=False)
    monkeypatch.setattr(mgr, "_build_connection_params", lambda r: {}, raising=False)
    monkeypatch.setattr(mgr, "_get_connector", lambda *a: Conn(parallel=1), raising=False)
    monkeypatch.setattr("checks.field_status_rules.load_config", lambda *a: {})
    loaded: list[str] = []
    # the previous run left hashes (by_change_date): before, that alone stopped every table from streaming
    req = cm.DeltaRequest("20261001", lambda t, cols: loaded.append(t), by_change_date=True)
    got: dict[str, tuple] = {}

    def sink(table: str, df, entry: dict) -> None:
        got[table] = (isinstance(df, pd.DataFrame), pd.concat([df] if isinstance(df, pd.DataFrame) else list(df)), entry)

    mgr.extract("sys", ["material_master"], sink=sink, delta=req)
    for table in ("MARA", "MARC"):  # MARA has a change-date field (LAEDA) and change documents; MARC neither
        whole, df, entry = got[table]
        assert not whole and len(df) == len(_Big.rows) and "delta" not in entry, table
    assert "MARA" not in loaded and "MARC" not in loaded  # no baseline decoded for a streamed table


BASE = pd.DataFrame({"MATNR": ["M1", "M2", "M3"], "LAEDA": ["20260101"] * 3, "MATKL": ["A", "B", "C"]})
NOW = pd.DataFrame({"MATNR": ["M1", "M2", "M3", "M5"], "LAEDA": ["20260101", "20261020", "20260101", "20261021"],
                    "MATKL": ["A", "BB", "C", "E"]})  # M2 changed, M5 new


def _framed(df: pd.DataFrame) -> pd.DataFrame:
    return df.rename(columns=lambda c: f"MARA.{c}")


def test_the_streamed_table_gets_the_same_delta_as_the_in_memory_merge(monkeypatch, tmp_path):
    from api.config import settings
    from api.services import columnar

    # in memory: the baseline merged with the rows changed since the baseline, compared by row hash
    class Changed:
        def read_table_full(self, table, cols, keys, where=None, max_rows=0, on_progress=None):
            return NOW[NOW["LAEDA"] >= "20261001"][cols].reset_index(drop=True)
    req = cm.DeltaRequest("20261001", lambda t, cols: BASE[cols], by_change_date=True)
    merged, info = cm.ConnectivityManager._date_delta_read(Changed(), "MARA", list(NOW.columns), ["MATNR"], None, req,
                                                           len(NOW), 1000)
    assert info["mode"] == "change_date"
    prev = dx.row_hashes(_framed(BASE), ["MARA.MATNR"]).to_dict()
    cur = dx.row_hashes(_framed(merged), ["MARA.MATNR"])
    in_memory = dx.diff_keys(prev, cur)

    # streamed: SAP's whole table in chunks, stored, then compared with the baseline's sealed copy in DuckDB
    class Chunks:
        def read_table_chunks(self, table, cols, keys, where=None, max_rows=0, on_progress=None):
            yield NOW.iloc[:2][cols]
            yield NOW.iloc[2:][cols]
    entry = {"rows": 0, "source_rows": len(NOW)}
    streamed = pd.concat(cm.ConnectivityManager._stream_table(
        cm.ConnectivityManager.__new__(cm.ConnectivityManager), Chunks(), "MARA", list(NOW.columns), ["MATNR"], None,
        1000, lambda *a: None, entry, 0.0), ignore_index=True)
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    key = "staging/t1/v2/MARA.parquet"
    path = tmp_path / settings.minio_bucket_uploads / key
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pandas(streamed.astype("string[pyarrow]"), preserve_index=False), path)
    store = sup.fake_object_store(monkeypatch)
    sealed = pa.Table.from_pandas(_framed(BASE), preserve_index=False)
    monkeypatch.setattr(columnar, "table_view", sup.FakeColumnar({("table", "MARA"): sealed}).table_view)
    monkeypatch.setattr(settings, "delta_columnar", True)
    got = dx.diff_columnar(None, "t1", "v2", "v1", "MARA", ["MATNR"], new_object_key=key)

    counts = {op: int((in_memory["op"] == op).sum()) for op in "IUD"}
    assert (got["inserted"], got["updated"], got["deleted"]) == (counts["I"], counts["U"], counts["D"]) == (1, 1, 0)
    out = pq.read_table(io.BytesIO(store.objects[got["object"].object_key])).to_pandas()
    assert dict(zip(out["record_key"], out["op"])) == dict(zip(in_memory["record_key"], in_memory["op"]))
