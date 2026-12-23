"""Sealed snapshot manifests against a real Postgres (migration 196): seal, deltas, erasure, compaction, verify, purge.

Skipped without MERIDIAN_TEST_DB_URL. Reuses the world fixture of test_subject_requests_pg (two tenants, an in-memory
object store, a staged ``staging/<tenant>/v1/PA0001.parquet`` with PERNR 00000001 and 00000002). Keys are synthetic.
"""
from __future__ import annotations

import hashlib
import io
import json
import uuid

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from api.config import settings
from api.services import columnar, delta_extraction, snapshot_store, suppression
from api.services import storage as storage_mod
from api.services import subject_requests as svc
from api.services.purge import Actor, purge_version
from tests.test_subject_requests_pg import ACTOR, _erase, _schema, pg, world  # noqa: F401
from workers.tasks import run_extraction as re_

BUCKET = settings.minio_bucket_uploads


class _Resp:
    def __init__(self, data: bytes):
        self._d = data

    def stream(self, n):
        for i in range(0, len(self._d), n):
            yield self._d[i:i + n]

    def close(self):
        pass

    def release_conn(self):
        pass


class _FakeMinio:
    def __init__(self, store):
        self.store = store

    def get_object(self, bucket, name):
        return _Resp(self.store[name])

    def list_objects(self, bucket, prefix="", recursive=False):
        return [type("O", (), {"object_name": n, "size": len(d), "is_dir": False})()
                for n, d in sorted(self.store.items()) if n.startswith(prefix)]


@pytest.fixture
def snap(world, monkeypatch, tmp_path):
    """The subject-request world plus the rest of the storage surface the snapshot code uses, and a clean-up of the
    write-once snapshot tables (a tenant delete would otherwise refuse to cascade through them)."""
    engine, a, b, store, sess = world
    monkeypatch.setattr(storage_mod, "delete_file", lambda bucket, name: store.pop(name, None))
    monkeypatch.setattr(storage_mod, "object_size", lambda bucket, name: len(store[name]) if name in store else None)
    monkeypatch.setattr(storage_mod, "delete_prefix", lambda bucket, prefix: _drop(store, prefix))
    monkeypatch.setattr(storage_mod, "get_minio_client", lambda: _FakeMinio(store))
    monkeypatch.setattr(settings, "snapshot_erasure_compact_days", -1)
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'store'}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    yield engine, a, b, store, sess
    with engine.begin() as c:
        c.execute(text("SET LOCAL app.snapshot_purge = 'on'"))
        for table in ("snapshot_events", "snapshot_objects", "snapshot_manifests"):
            c.execute(text(f"DELETE FROM {table} WHERE tenant_id IN (:a, :b)"), {"a": a, "b": b})
        c.execute(text("DELETE FROM purge_log WHERE tenant_id IN (:a, :b)"), {"a": a, "b": b})  # a tenant purge leaves its row


def _drop(store, prefix):
    names = [n for n in store if n.startswith(prefix)]
    freed = sum(len(store.pop(n)) for n in names)
    return len(names), freed


def _parquet(**cols) -> bytes:
    buf = io.BytesIO()
    pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in cols.items()}), buf)
    return buf.getvalue()


def _mirror(store, tmp_path):
    """Copy the in-memory object store to the local directory the columnar engine reads."""
    for name, data in store.items():
        p = tmp_path / "store" / BUCKET / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _version(engine, t, path, **meta) -> str:
    v = str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, label, status, metadata, dqs_summary) VALUES "
                       "(:v, :t, 'x', 'complete', CAST(:m AS jsonb), '{}'::jsonb)"),
                  {"v": v, "t": t, "m": json.dumps({"dataset_path": path, **meta})})
    return v


def _seal_v1(sess, t, store, version="v1"):
    """Seal the world's staged PA0001 table as the sealed extraction of ``version``."""
    name = f"staging/{t}/{version}/PA0001.parquet"
    o = snapshot_store.describe("PA0001", "table", name, store[name])
    vid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{t}/{version}"))
    with sess(t) as s:
        mid = snapshot_store.seal(s, t, vid, [o], system_id=None, extraction_mode="upload", baseline_version_id=None)
    return vid, mid, o


def _rows(engine, sql, **p):
    with engine.connect() as c:
        return c.execute(text(sql), p).fetchall()


@pg
def test_seal_is_idempotent(snap):
    engine, a, b, store, sess = snap
    vid, mid, o = _seal_v1(sess, a, store)
    with sess(a) as s:
        again = snapshot_store.seal(s, a, vid, [o], system_id=None, extraction_mode="upload", baseline_version_id=None)
    assert again == mid
    assert _rows(engine, "SELECT count(*) FROM snapshot_manifests WHERE tenant_id = :t", t=a)[0][0] == 1
    assert _rows(engine, "SELECT count(*) FROM snapshot_objects WHERE tenant_id = :t", t=a)[0][0] == 1
    with sess(a) as s:
        m = snapshot_store.manifest(s, a, vid)
    assert m["manifest_sha256"] == snapshot_store.manifest_digest([o]) and m["table_count"] == 1
    assert m["row_count"] == 2 and m["objects"][0]["sha256"] == o.sha256 and m["pending_tombstones"] == []
    with sess(b) as s:  # another tenant's session sees nothing
        assert snapshot_store.manifest(s, b, vid) is None


@pg
def test_extraction_seals_every_stored_table(snap):
    """What run_extraction.store hands to the manifest: the sha256 of the bytes uploaded, the rows of the frame."""
    engine, a, b, store, sess = snap
    vid = _version(engine, a, f"staging/{a}/{{v}}/")
    tables = {"KNA1": _parquet(**{"KNA1.KUNNR": ["1", "2", "3"]}), "KNB1": _parquet(**{"KNB1.KUNNR": ["1"]}),
              "/SCWM/AQUA": _parquet(**{"/SCWM/AQUA.X": ["a", "b"]})}
    sealed = []
    from workers.dataset import parquet_name
    for table, data in tables.items():
        name = f"staging/{a}/{vid}/{parquet_name(table)}"
        store[name] = data  # the upload
        sealed.append(snapshot_store.describe(table, "table", name, data))
    re_._seal(sess(a), a, vid, None, sealed, True, None, re_.jobs, f"dl-{vid}")
    got = {r[0]: r[1:] for r in _rows(engine, "SELECT o.table_name, o.sha256, o.row_count, o.object_key FROM snapshot_objects o "
                                              "JOIN snapshot_manifests m ON m.id = o.manifest_id "
                                              "WHERE m.tenant_id = :t AND m.version_id = :v", t=a, v=vid)}
    assert set(got) == set(tables)
    for table, data in tables.items():
        assert got[table][0] == hashlib.sha256(data).hexdigest()
        assert got[table][1] == pq.read_metadata(io.BytesIO(data)).num_rows
    assert got["/SCWM/AQUA"][2].endswith("%2FSCWM%2FAQUA.parquet")
    head = _rows(engine, "SELECT table_count, row_count, extraction_mode, sealed_by FROM snapshot_manifests "
                         "WHERE tenant_id = :t AND version_id = :v", t=a, v=vid)[0]
    assert head == (3, 6, "full", "extraction")


@pg
def test_delta_sets_list_inserted_updated_deleted_keys(snap, tmp_path):
    engine, a, b, store, sess = snap
    base_v, new_v = str(uuid.uuid4()), str(uuid.uuid4())
    key_cols = ["KNA1.KUNNR"]
    baseline = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"], "KNA1.NAME1": ["a", "b", "c"]})
    fresh = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "4"], "KNA1.NAME1": ["a", "B", "d"]})  # 2 updated, 3 gone, 4 new
    with sess(a) as s:
        delta_extraction.store_hashes(s, a, base_v, "customer", "KNA1", delta_extraction.row_hashes(baseline, key_cols))
        s.commit()
        change, keys = delta_extraction.track_table(s, a, new_v, "customer", "KNA1", fresh, key_cols, {}, True)
        s.commit()
    assert (change.inserted, change.updated, change.deleted) == (1, 1, 1)
    assert sorted(zip(keys.record_key, keys.op)) == [("KUNNR=2", "U"), ("KUNNR=3", "D"), ("KUNNR=4", "I")]
    delta_obj = re_.store_side_object(a, new_v, "delta", "KNA1", re_.delta_set_bytes(["KUNNR"], keys))
    table_obj = snapshot_store.describe("KNA1", "table", f"staging/{a}/{new_v}/KNA1.parquet",
                                        _parquet(**{"KNA1.KUNNR": ["1", "2", "4"]}))
    with sess(a) as s:
        snapshot_store.seal(s, a, new_v, [table_obj, delta_obj], system_id=None, extraction_mode="delta",
                            baseline_version_id=base_v)
    assert delta_obj.object_key in store
    stored = pq.read_table(io.BytesIO(store[delta_obj.object_key])).to_pylist()
    assert {(r["KUNNR"], r["record_key"], r["op"]) for r in stored} == {
        ("2", "KUNNR=2", "U"), ("3", "KUNNR=3", "D"), ("4", "KUNNR=4", "I")}
    assert hashlib.sha256(store[delta_obj.object_key]).hexdigest() == delta_obj.sha256
    _mirror(store, tmp_path)
    with sess(a) as s:
        page = columnar.delta_page(s, a, new_v, "KNA1", op=None, limit=10, after=None)
        assert snapshot_store.current_objects(s, a, new_v, "delta").keys() == {"KNA1"}
        assert snapshot_store.manifest(s, a, new_v)["baseline_version_id"] == base_v
    assert [(r["record_key"], r["op"]) for r in page] == [("KUNNR=2", "U"), ("KUNNR=3", "D"), ("KUNNR=4", "I")]


@pg
def test_delta_objects_are_not_listed_as_tables(snap, monkeypatch):
    from sap.ddic import get_dictionary
    from workers import dataset

    engine, a, b, store, sess = snap
    v = str(uuid.uuid4())
    store[f"staging/{a}/{v}/KNA1.parquet"] = _parquet(**{"KNA1.KUNNR": ["1"]})
    store[f"staging/{a}/_delta/{v}/KNA1.parquet"] = _parquet(KUNNR=["1"], record_key=["KUNNR=1"], op=["I"],
                                                             hash_before=[""], hash_after=["x"])
    store[f"staging/{a}/_delta/{v}/CDHDR.parquet"] = _parquet(OBJECTCLAS=["DEBI"])
    monkeypatch.setattr(dataset, "_client", lambda: _FakeMinio(store))
    monkeypatch.setattr(dataset, "_read", lambda client, bucket, name: store[name])
    frames, _, rows, _ = dataset.load_dataset(f"staging/{a}/{v}/", get_dictionary("s4hana"))
    assert set(frames.frames) == {"KNA1"} and rows == 1
    listed = [n for n, _ in storage_mod.list_prefix(BUCKET, f"staging/{a}/{v}/")]  # what discovery lists
    assert listed == [f"staging/{a}/{v}/KNA1.parquet"]


@pg
def test_changedocs_object_holds_only_dictionary_fields(snap):
    """The sealed CDHDR object is kind changedocs and keeps what the dictionary table holds (see the unit test for
    the field list and the missing-table case); the manifest lists it apart from the data tables."""
    engine, a, b, store, sess = snap
    from sap.change_documents import cdhdr_fields
    from sap.ddic import get_dictionary

    fields = cdhdr_fields(get_dictionary("s4hana").table("CDHDR"))
    assert fields and set(fields) <= set(get_dictionary("s4hana").table("CDHDR").fields)
    v = str(uuid.uuid4())
    obj = re_.store_side_object(a, v, "changedocs", "CDHDR", re_.changedocs_bytes(
        [pd.DataFrame({f: ["1"] for f in fields})]))
    assert set(pq.read_table(io.BytesIO(store[obj.object_key])).column_names) == set(fields)
    table = snapshot_store.describe("KNA1", "table", f"staging/{a}/{v}/KNA1.parquet", _parquet(**{"KNA1.KUNNR": ["1"]}))
    with sess(a) as s:
        snapshot_store.seal(s, a, v, [table, obj], system_id=None, extraction_mode="delta", baseline_version_id=None)
        assert set(snapshot_store.current_objects(s, a, v, "changedocs")) == {"CDHDR"}
        assert set(snapshot_store.current_objects(s, a, v, "table")) == {"KNA1"}
    assert _rows(engine, "SELECT table_count FROM snapshot_manifests WHERE tenant_id = :t AND version_id = :v",
                 t=a, v=v)[0][0] == 1  # change documents are not a data table


@pg
def test_erasure_hides_rows_at_read_and_keeps_generation_one_digest(snap, tmp_path):
    engine, a, b, store, sess = snap  # compaction is off (-1): a pure overlay
    vid, mid, o = _seal_v1(sess, a, store)
    name = o.object_key
    before = store[name]
    r = _erase(sess, a)
    assert r["complete"]
    assert store[name] == before and hashlib.sha256(store[name]).hexdigest() == o.sha256  # bytes untouched
    ev = _rows(engine, "SELECT event, table_name, detail FROM snapshot_events WHERE manifest_id = :m", m=mid)
    assert [e[0] for e in ev] == ["tombstone"] and ev[0][1] == "PA0001" and ev[0][2]["rows"] == 1
    assert "00000001" not in json.dumps(ev[0][2])  # counts only, never a key
    with sess(a) as s:
        assert snapshot_store.pending_tombstones(s, a, vid) == {"PA0001"}
    _mirror(store, tmp_path)
    suppression.invalidate(a)
    with sess(a) as s, columnar.connect(memory_mb=256, threads=1) as con:
        view = columnar.table_view(con, s, a, vid, "PA0001")
        assert con.execute(f'SELECT "PA0001.PERNR" FROM {view}').fetchall() == [("00000002",)]


@pg
def test_compaction_appends_generation_and_event(snap, monkeypatch):
    engine, a, b, store, sess = snap
    monkeypatch.setattr(settings, "snapshot_erasure_compact_days", 0)
    vid, mid, o = _seal_v1(sess, a, store)
    r = _erase(sess, a)
    assert r["complete"]
    gens = _rows(engine, "SELECT generation, sha256, reason, row_count, supersedes IS NOT NULL FROM snapshot_objects "
                         "WHERE manifest_id = :m ORDER BY generation", m=mid)
    assert [g[0] for g in gens] == [1, 2]
    assert gens[0][1] == o.sha256 and gens[0][2] is None  # generation 1 is as sealed
    assert gens[1][1] != o.sha256 and gens[1][2] == "erasure" and gens[1][3] == 1 and gens[1][4]
    assert gens[1][1] == hashlib.sha256(store[o.object_key]).hexdigest()
    assert pq.read_table(io.BytesIO(store[o.object_key])).column("PA0001.PERNR").to_pylist() == ["00000002"]
    events = [e[0] for e in _rows(engine, "SELECT event FROM snapshot_events WHERE manifest_id = :m ORDER BY created_at, id", m=mid)]
    assert events == ["tombstone", "compacted"]
    with sess(a) as s:
        assert snapshot_store.pending_tombstones(s, a, vid) == set()  # the current generation holds no such row
        assert snapshot_store.current_objects(s, a, vid)["PA0001"]["generation"] == 2
        assert snapshot_store.verify(s, a, vid)["ok"] is True  # the new generation's digest is the stored one
    # the sealed manifest digest still names the generation-1 objects
    assert _rows(engine, "SELECT manifest_sha256 FROM snapshot_manifests WHERE id = :m", m=mid)[0][0] == \
        snapshot_store.manifest_digest([o])


@pg
def test_verify_detects_a_changed_object(snap):
    engine, a, b, store, sess = snap
    vid, mid, o = _seal_v1(sess, a, store)
    with sess(a) as s:
        ok = snapshot_store.verify(s, a, vid)
    assert ok["ok"] is True and ok["objects_checked"] == 1
    store[o.object_key] = _parquet(**{"PA0001.PERNR": ["00000001"], "PA0001.SUBTY": ["0001"]})  # outside snapshot_store
    with sess(a) as s:
        bad = snapshot_store.verify(s, a, vid)
        m = snapshot_store.manifest(s, a, vid)
    assert bad["ok"] is False and bad["failed"] == ["PA0001"]
    assert [e["event"] for e in m["events"]] == ["verified", "verify_failed"] and m["last_verified"]["ok"] is False
    audit = _rows(engine, "SELECT action, entity_id FROM audit_log WHERE tenant_id = :t AND action = 'snapshot.verify_failed'", t=a)
    assert audit == [("snapshot.verify_failed", vid)]
    store.pop(o.object_key)  # a deleted object is a failure too
    with sess(a) as s:
        assert snapshot_store.verify(s, a, vid)["ok"] is False


@pg
def test_purge_keeps_manifest_and_marks_purged(snap):
    engine, a, b, store, sess = snap
    vid = _version(engine, a, f"staging/{a}/{{v}}/")
    with engine.begin() as c:
        c.execute(text("UPDATE analysis_versions SET metadata = CAST(:m AS jsonb) WHERE id = :v"),
                  {"v": vid, "m": json.dumps({"dataset_path": f"staging/{a}/{vid}/"})})
    t1 = f"staging/{a}/{vid}/KNA1.parquet"
    store[t1] = _parquet(**{"KNA1.KUNNR": ["1"]})
    delta = re_.store_side_object(a, vid, "delta", "KNA1", re_.delta_set_bytes(
        ["KUNNR"], delta_extraction.diff_keys({}, pd.Series({"KUNNR=1": "h"}))))
    with sess(a) as s:
        snapshot_store.seal(s, a, vid, [snapshot_store.describe("KNA1", "table", t1, store[t1]), delta],
                            system_id=None, extraction_mode="delta", baseline_version_id=None)
    assert any(n.startswith(f"staging/{a}/_delta/{vid}/") for n in store)
    with sess(a) as s:
        out = purge_version(s, a, vid, dry_run=False, actor=Actor(user_id=None, email="admin@example.test"))
    assert out["blocked_reason"] is None and out["storage_errors"] == []
    assert not any(n.startswith(f"staging/{a}/{vid}/") or n.startswith(f"staging/{a}/_delta/{vid}/") for n in store)
    assert _rows(engine, "SELECT count(*) FROM analysis_versions WHERE id = :v", v=vid)[0][0] == 0
    assert _rows(engine, "SELECT count(*) FROM snapshot_manifests WHERE tenant_id = :t AND version_id = :v", t=a, v=vid)[0][0] == 1
    assert _rows(engine, "SELECT count(*) FROM snapshot_objects WHERE tenant_id = :t", t=a)[0][0] == 2
    with sess(a) as s:
        m = snapshot_store.manifest(s, a, vid)
        assert m["purged"] is True and [e["event"] for e in m["events"]] == ["purged"]
        assert snapshot_store.verify(s, a, vid)["status"] == "purged"


@pg
def test_backfill_seals_an_existing_version_from_its_objects(snap):
    engine, a, b, store, sess = snap
    vid = _version(engine, a, f"staging/{a}/{{v}}/")
    with engine.begin() as c:
        c.execute(text("UPDATE analysis_versions SET metadata = CAST(:m AS jsonb) WHERE id = :v"),
                  {"v": vid, "m": json.dumps({"dataset_path": f"staging/{a}/{vid}/", "system_id": "SYS1"})})
    store[f"staging/{a}/{vid}/KNA1.parquet"] = _parquet(**{"KNA1.KUNNR": ["1", "2"]})
    with sess(a) as s:
        mid = snapshot_store.backfill(s, a, vid)
        assert mid and snapshot_store.backfill(s, a, vid) == mid  # idempotent
        m = snapshot_store.manifest(s, a, vid)
    assert m["sealed_by"] == "backfill" and m["row_count"] == 2 and m["system_id"] == "SYS1"
    assert m["objects"][0]["sha256"] == hashlib.sha256(store[f"staging/{a}/{vid}/KNA1.parquet"]).hexdigest()


@pg
def test_nightly_seals_unsealed_versions_and_verifies(snap):
    from workers.tasks import snapshots as tasks

    engine, a, b, store, sess = snap
    vid = _version(engine, a, f"staging/{a}/{{v}}/")
    with engine.begin() as c:
        c.execute(text("UPDATE analysis_versions SET metadata = CAST(:m AS jsonb) WHERE id = :v"),
                  {"v": vid, "m": json.dumps({"dataset_path": f"staging/{a}/{vid}/"})})
    store[f"staging/{a}/{vid}/KNA1.parquet"] = _parquet(**{"KNA1.KUNNR": ["1"]})
    with sess(a) as s:
        out = tasks.nightly_for_tenant(s, a)
    assert out["sealed"] == 1 and out["verified"] == 1 and out["failed"] == 0
    with sess(a) as s:
        m = snapshot_store.manifest(s, a, vid)
    assert m["sealed_by"] == "backfill" and m["last_verified"]["ok"] is True


@pg
def test_tenant_purge_removes_manifests(snap, monkeypatch):
    engine, a, b, store, sess = snap
    vid, mid, o = _seal_v1(sess, a, store)
    from api.routes import retention
    from workers.db import tenant_session
    monkeypatch.setattr(retention, "_sync_session", lambda t: tenant_session(engine, t))
    assert (BUCKET, f"rulepacks/{a}/") in retention._tenant_storage_prefixes(a)
    assert (settings.minio_bucket_reports, f"replays/{a}/") in retention._tenant_storage_prefixes(a)
    outcome = retention._purge_tenant(a, Actor(user_id=None, email="admin@example.test"))
    assert outcome["rows_by_table"].get("snapshot_manifests") == 1
    assert _rows(engine, "SELECT count(*) FROM snapshot_manifests WHERE tenant_id = :t", t=a)[0][0] == 0
