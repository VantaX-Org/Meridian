"""The columnar delta of a table above the hash limit (docs/phase2/W5-scale-aletheia-spec.md section 7.1). Needs no
database: the baseline's sealed table is faked under real DuckDB, the new object is a real Parquet file under a local
snapshot filesystem, and the object store is a dict (the file name keeps the spec's name; the PG-bound parts are
exercised in tests/test_record_contracts_pg.py)."""
from __future__ import annotations

import io

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.services import delta_extraction as de
from api.services import snapshot_store
from tests import test_replay_support as sup

KEYS = ["MATNR"]
BASE = pd.DataFrame({"MARA.MATNR": ["M1", "M2", "M3", "M4"], "MARA.MATKL": ["A", "B", "C", "D"],
                     "MARA.MTART": ["FERT", "FERT", "HALB", "HALB"]})
NEW = pd.DataFrame({"MARA.MATNR": ["M1", "M2", "M3", "M5"], "MARA.MATKL": ["A", "BB", "C", "E"],  # M2 updated, M4 gone, M5 new
                    "MARA.MTART": ["FERT", "FERT", "HALB", "HALB"]})


@pytest.fixture
def world(monkeypatch, tmp_path):
    from api.config import settings

    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    key = "staging/t1/v2/MARA.parquet"
    path = tmp_path / settings.minio_bucket_uploads / key
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pandas(NEW, preserve_index=False), path)
    store = sup.fake_object_store(monkeypatch)
    sup.fake_snapshot(monkeypatch, {("table", "MARA"): pa.Table.from_pandas(BASE, preserve_index=False)})
    from api.services import columnar
    monkeypatch.setattr(columnar, "table_view", sup.FakeColumnar({("table", "MARA"): pa.Table.from_pandas(BASE, preserve_index=False)}).table_view)
    return store, key


def test_matches_the_hash_delta_on_a_small_table(world):
    store, key = world
    got = de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)
    assert (got["inserted"], got["updated"], got["deleted"]) == (1, 1, 1)
    out = pq.read_table(io.BytesIO(store.objects[got["object"].object_key])).to_pandas()
    keys = de.diff_keys(de.row_hashes(BASE, ["MARA.MATNR"]).to_dict(), de.row_hashes(NEW, ["MARA.MATNR"]))
    assert dict(zip(out["record_key"], out["op"])) == dict(zip(keys["record_key"], keys["op"]))
    assert list(out["MATNR"]) == ["M2", "M4", "M5"]  # in record key order, bare key column


def test_object_is_sealed_in_the_manifest_with_the_wave_1_schema(world):
    from workers.tasks.run_extraction import delta_set_bytes

    store, key = world
    got = de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)
    obj = got["object"]
    keys = de.diff_keys(de.row_hashes(BASE, ["MARA.MATNR"]).to_dict(), de.row_hashes(NEW, ["MARA.MATNR"]))
    wave1 = snapshot_store.describe("MARA", "delta", "x", delta_set_bytes(KEYS, keys))
    assert (obj.kind, obj.table, obj.row_count) == ("delta", "MARA", 3)
    assert obj.schema_hash == wave1.schema_hash  # the same columns and types as Wave 1 writes
    assert obj.sha256 == __import__("hashlib").sha256(store.objects[obj.object_key]).hexdigest()
    assert obj.object_key == f"{snapshot_store.delta_prefix('t1', 'v2')}MARA.parquet"
    assert snapshot_store.manifest_digest([obj])  # it can be sealed with the rest


def test_an_unchanged_table_still_gets_an_empty_delta_set(world, monkeypatch):
    store, key = world
    from api.services import columnar
    monkeypatch.setattr(columnar, "table_view", sup.FakeColumnar({("table", "MARA"): pa.Table.from_pandas(NEW, preserve_index=False)}).table_view)
    got = de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)
    assert (got["inserted"], got["updated"], got["deleted"], got["object"].row_count) == (0, 0, 0, 0)  # compared, nothing moved


def test_table_above_the_ceiling_is_reported_not_compared(world, monkeypatch):
    from api.config import settings

    store, key = world
    monkeypatch.setattr(settings, "delta_columnar_max_rows", 3)
    got = de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)
    assert got["inserted"] is None and got["object"] is None and "ceiling" in got["reason"] and not store.uploads
    monkeypatch.setattr(settings, "delta_columnar_max_rows", 200_000_000)
    monkeypatch.setattr(settings, "delta_columnar", False)
    assert de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)["object"] is None


def test_a_baseline_without_the_table_or_a_key_is_not_compared(world, monkeypatch):
    store, key = world
    from api.services import columnar

    def missing(*a, **k):
        raise LookupError("no sealed table object")
    monkeypatch.setattr(columnar, "table_view", missing)
    assert "no sealed copy" in de.diff_columnar(None, "t1", "v2", "v1", "MARA", KEYS, new_object_key=key)["reason"]
    assert de.diff_columnar(None, "t1", "v2", "v1", "MARA", [], new_object_key=key)["reason"] == "the table has no key"


def test_the_change_log_names_the_method(monkeypatch):
    sent = []

    class S:
        def execute(self, stmt, params=None):
            sent.append(params)
    de.record_changes(S(), "t", "v", [de.TableChange("MARA", "full", 5, 5, 1, 1, 1, 2, 0.5, method="columnar")])
    assert sent[0]["method"] == "columnar"
