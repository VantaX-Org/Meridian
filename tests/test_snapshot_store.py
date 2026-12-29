"""Snapshot digests, delta sets and change documents without a database (docs/phase2/W1-foundation-spec.md section 4).
The sealed manifest against Postgres is in tests/test_snapshot_store_pg.py."""
from __future__ import annotations

import hashlib
import io

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from api.services import delta_extraction, snapshot_store
from api.services.snapshot_store import SealedObject


def _obj(table="KNA1", sha="a" * 64, rows=3, sh="s1", kind="table"):
    return SealedObject(kind, table, f"staging/t/v/{table}.parquet", rows, 10, sha, sh)


def test_schema_hash_is_stable_and_order_sensitive():
    base = pa.schema([("KNA1.KUNNR", pa.string()), ("KNA1.NAME1", pa.string())])
    same = pa.schema([("KNA1.KUNNR", pa.string()), ("KNA1.NAME1", pa.string())])
    assert snapshot_store.schema_hash(base) == snapshot_store.schema_hash(same)
    assert len(snapshot_store.schema_hash(base)) == 64
    renamed = pa.schema([("KNA1.KUNNR", pa.string()), ("KNA1.NAME2", pa.string())])
    retyped = pa.schema([("KNA1.KUNNR", pa.string()), ("KNA1.NAME1", pa.large_string())])
    reordered = pa.schema([("KNA1.NAME1", pa.string()), ("KNA1.KUNNR", pa.string())])
    assert len({snapshot_store.schema_hash(s) for s in (base, renamed, retyped, reordered)}) == 4


def test_manifest_digest_is_order_independent():
    a, b, c = _obj("KNA1"), _obj("KNB1", "b" * 64), _obj("KNVV", "c" * 64, kind="delta")
    d = snapshot_store.manifest_digest([a, b, c])
    assert d == snapshot_store.manifest_digest([c, a, b]) == snapshot_store.manifest_digest(iter([b, c, a]))
    assert d != snapshot_store.manifest_digest([a, _obj("KNB1", "d" * 64), c])  # one changed sha256
    assert d != snapshot_store.manifest_digest([a, _obj("KNB1", "b" * 64, rows=4), c])
    assert d != snapshot_store.manifest_digest([a, b])


def test_describe_digests_the_exact_bytes_handed_to_storage():
    buf = io.BytesIO()
    df = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"]}, dtype="string[pyarrow]")
    df.to_parquet(buf, index=False)
    data = buf.getvalue()
    o = snapshot_store.describe("KNA1", "table", "staging/t/v/KNA1.parquet", data)
    assert (o.row_count, o.bytes, o.sha256) == (3, len(data), hashlib.sha256(data).hexdigest())
    assert o.schema_hash == snapshot_store.schema_hash(pq.read_schema(io.BytesIO(data)))


def test_delta_prefix_and_table_names():
    assert snapshot_store.delta_prefix("t1", "v1") == "staging/t1/_delta/v1/"
    assert snapshot_store.table_of_object("staging/t/v/%2FSCWM%2FAQUA.parquet") == "/SCWM/AQUA"
    assert snapshot_store.object_name("staging/t/v/", "/SCWM/AQUA") == "staging/t/v/%2FSCWM%2FAQUA.parquet"


def test_diff_keys_lists_exactly_the_changed_keys():
    previous = {"KUNNR=1": "h1", "KUNNR=2": "h2", "KUNNR=3": "h3"}
    current = pd.Series({"KUNNR=1": "h1", "KUNNR=2": "h2x", "KUNNR=4": "h4"})
    out = delta_extraction.diff_keys(previous, current)
    assert out.to_dict("records") == [
        {"record_key": "KUNNR=2", "op": "U", "hash_before": "h2", "hash_after": "h2x"},
        {"record_key": "KUNNR=3", "op": "D", "hash_before": "h3", "hash_after": ""},
        {"record_key": "KUNNR=4", "op": "I", "hash_before": "", "hash_after": "h4"}]
    # the counts of diff() and the keys of diff_keys() agree
    ins, upd, dele, same = delta_extraction.diff(previous, current)
    assert (ins, upd, dele, same) == (1, 1, 1, 1) and len(out) == ins + upd + dele
    assert delta_extraction.diff_keys(previous, pd.Series(previous)).empty
    assert list(delta_extraction.diff_keys({}, pd.Series(dtype=object)).columns) == [
        "record_key", "op", "hash_before", "hash_after"]


def test_delta_set_holds_key_columns_then_record_key_op_and_hashes():
    from workers.tasks.run_extraction import delta_set_bytes

    keys = delta_extraction.diff_keys({"BUKRS=1000|KUNNR=2": "x", "BUKRS=1000|KUNNR=3": "y"},
                                      pd.Series({"BUKRS=1000|KUNNR=2": "z", "BUKRS=2000|KUNNR=9": "n"}))
    t = pq.read_table(io.BytesIO(delta_set_bytes(["BUKRS", "KUNNR"], keys)))
    assert t.column_names == ["BUKRS", "KUNNR", "record_key", "op", "hash_before", "hash_after"]
    assert all(str(f.type) in ("string", "large_string") for f in t.schema)
    rows = {r["record_key"]: r for r in t.to_pylist()}
    assert set(rows) == {"BUKRS=1000|KUNNR=2", "BUKRS=1000|KUNNR=3", "BUKRS=2000|KUNNR=9"}
    assert (rows["BUKRS=1000|KUNNR=3"]["op"], rows["BUKRS=1000|KUNNR=3"]["KUNNR"]) == ("D", "3")  # parsed back
    assert (rows["BUKRS=2000|KUNNR=9"]["op"], rows["BUKRS=2000|KUNNR=9"]["BUKRS"]) == ("I", "2000")
    assert rows["BUKRS=1000|KUNNR=2"]["op"] == "U"


def test_store_side_object_digests_what_it_stored(monkeypatch):
    from workers.tasks import run_extraction as re_

    stored: dict[str, bytes] = {}
    monkeypatch.setattr("api.services.storage.upload_file", lambda bucket, name, data, *a, **k: stored.__setitem__(name, data))
    monkeypatch.setattr("api.services.suppression.filter_parquet", lambda name, data: (data, {}, None))
    monkeypatch.setattr("api.services.suppression.record_dropped", lambda *a, **k: None)
    keys = delta_extraction.diff_keys({}, pd.Series({"KUNNR=1": "h"}))
    o = re_.store_side_object("t1", "v1", "delta", "KNA1", re_.delta_set_bytes(["KUNNR"], keys))
    assert o.object_key == "staging/t1/_delta/v1/KNA1.parquet" and o.kind == "delta"
    assert o.sha256 == hashlib.sha256(stored[o.object_key]).hexdigest() and o.row_count == 1
    # a delta object sits outside the version prefix, so no reader lists it as a table
    assert not o.object_key.startswith("staging/t1/v1/")


def test_changedocs_object_holds_only_dictionary_fields(monkeypatch):
    """The CDHDR request names only fields the dictionary table holds; a missing table gives no object."""
    from api.services.connectivity_manager import ConnectivityManager, DeltaRequest
    from sap.change_documents import DELTA_CDHDR_FIELDS as CDHDR_FIELDS, cdhdr_fields
    from sap.ddic import Dictionary, Field, Table
    from workers.tasks.run_extraction import changedocs_bytes

    def table(fields):
        return Table(name="CDHDR", description="", fields={f: Field("CDHDR", f, False, "CHAR", 10) for f in fields},
                     keys=("OBJECTCLAS", "OBJECTID", "CHANGENR"))

    assert "UTIME" in CDHDR_FIELDS
    without_utime = [f for f in CDHDR_FIELDS if f != "UTIME"] + ["MANDANT"]
    assert cdhdr_fields(table(without_utime)) == [f for f in CDHDR_FIELDS if f != "UTIME"]

    asked: list[list[str]] = []

    class Conn:
        def read_table_full(self, name, cols, keys, where=None, **_):
            asked.append(list(cols))
            return pd.DataFrame({c: ["MATERIAL" if c == "OBJECTCLAS" else "1"] for c in cols})

    class Plan:
        fields = set()

    d = Dictionary(release="t", tables={"CDHDR": table(without_utime), "MARA": Table(
        name="MARA", description="", fields={"MATNR": Field("MARA", "MATNR", True, "CHAR", 18)}, keys=("MATNR",))})
    req = DeltaRequest("20261201", lambda t, cols: None)
    changed, _ = ConnectivityManager._delta_keys(Conn(), d, {"MARA": Plan()}, req, [])
    assert asked == [[f for f in CDHDR_FIELDS if f != "UTIME"]] and changed["MATERIAL"] == {"1"}
    stored = pq.read_table(io.BytesIO(changedocs_bytes(req.changedocs)))
    assert set(stored.column_names) <= set(without_utime) and "UTIME" not in stored.column_names

    # a dictionary without CDHDR: nothing is requested, nothing is kept, no object
    asked.clear()
    req2 = DeltaRequest("20261201", lambda t, cols: None)
    cov: list = []
    out = ConnectivityManager._delta_keys(Conn(), Dictionary(release="t", tables={"MARA": d.tables["MARA"]}), {"MARA": Plan()}, req2, cov)
    assert out == ({}, {}) and asked == [] and changedocs_bytes(req2.changedocs) is None


def _sealed_by_extraction(monkeypatch, prior=None, stored=None):
    """Run a fake extraction (the harness of test_extraction_resume) and return what it handed to snapshot_store.seal."""
    from tests.test_extraction_resume import _harness, _run
    from tests.test_jobs import redis  # noqa: F401

    stored = {} if stored is None else stored
    calls: list = []
    _harness(monkeypatch, prior or {}, [], stored)
    monkeypatch.setattr(snapshot_store, "seal", lambda session, t, v, objs, **kw: calls.append((t, v, objs, kw)) or "m1")
    assert _run()["status"] == "success"
    return calls, stored


def test_extraction_seals_every_stored_table(monkeypatch):
    calls, stored = _sealed_by_extraction(monkeypatch)
    (tenant, version, objects, kw), = calls
    assert version == "ver-1" and kw["extraction_mode"] == "full" and kw["baseline_version_id"] is None
    assert {o.table: o for o in objects}.keys() == {"MARA", "MAKT"}
    for o in objects:
        assert o.kind == "table" and o.object_key == f"staging/tenant/ver-1/{o.table}.parquet"
        assert o.sha256 == hashlib.sha256(stored[o.object_key]).hexdigest() and o.bytes == len(stored[o.object_key])
        assert o.row_count == {"MARA": 3, "MAKT": 2}[o.table]
        assert o.schema_hash == snapshot_store.schema_hash(pq.read_schema(io.BytesIO(stored[o.object_key])))


def test_a_resumed_table_is_hashed_from_the_bytes_read_back(monkeypatch):
    mara = "staging/tenant/ver-1/MARA.parquet"
    buf = io.BytesIO()
    pd.DataFrame({"MARA.MATNR": ["1", "2", "3"]}).to_parquet(buf, index=False)
    stored = {mara: buf.getvalue()}
    prior = {"status": "queued", "version_id": "ver-1",
             "checkpoint": {"MARA": {"rows": 3, "path": mara, "entry": {"table": "MARA", "status": "live",
                                                                     "purpose": "data", "rows": 3}}}}
    calls, stored = _sealed_by_extraction(monkeypatch, prior, stored)
    objects = {o.table: o for o in calls[0][2]}
    assert objects["MARA"].sha256 == hashlib.sha256(stored[mara]).hexdigest() and objects["MARA"].row_count == 3


def test_a_failed_seal_leaves_the_version_usable(monkeypatch):
    from tests.test_extraction_resume import _harness, _run

    _harness(monkeypatch, {}, [], {})
    monkeypatch.setattr(snapshot_store, "seal", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    assert _run()["status"] == "success"  # logged and retried by the nightly back-fill, never fatal


def test_the_flag_turns_sealing_off(monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "snapshot_manifest", False)
    calls, _ = _sealed_by_extraction(monkeypatch)
    assert calls == []
