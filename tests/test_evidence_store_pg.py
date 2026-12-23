"""Process evidence on Postgres: erasure through the derived key column, the build task, pruning
(docs/phase2/W3-process-spec.md section 18, lane A). Skipped without MERIDIAN_TEST_DB_URL."""
from __future__ import annotations

import io
import json
import uuid
from contextlib import contextmanager

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from api.services import suppression
from sap.ddic import get_dictionary
from tests.test_subject_requests_pg import _erase, _schema, pg, world  # noqa: F401  (fixtures)

ECC = get_dictionary("ecc6")


@pg
def test_erasure_hides_change_documents(world):
    """After an erasure of a customer the CDHDR and CDPOS rows of that OBJECTID are not returned by a read, and the
    extract that already holds them is rewritten, both through the derived KUNNR column."""
    from api.services.process_evidence.store import EvidenceStore

    engine, a, b, store, sess = world
    s = EvidenceStore(a, ECC)
    hdr = s.transform_frame("CDHDR", pd.DataFrame({"CDHDR.OBJECTCLAS": ["DEBI", "DEBI", "MATERIAL"],
                                                   "CDHDR.OBJECTID": ["0000100001", "0000100002", "000000000000001"]}))
    pos = s.transform_frame("CDPOS", pd.DataFrame({
        "CDPOS.OBJECTCLAS": ["DEBI", "DEBI"], "CDPOS.OBJECTID": ["0000100001", "0000100002"], "CDPOS.CHANGENR": ["1", "2"],
        "CDPOS.TABNAME": ["KNA1", "KNA1"], "CDPOS.FNAME": ["KTOKD", "KTOKD"],
        "CDPOS.VALUE_OLD": ["a", "b"], "CDPOS.VALUE_NEW": ["c", "d"]}))
    names = {}
    for table, df in (("CDHDR", hdr), ("CDPOS", pos)):
        buf = io.BytesIO()
        df.astype("string[pyarrow]").to_parquet(buf, index=False)
        names[table] = f"staging/{a}/vEVIDENCE/{table}.parquet"
        store[names[table]] = buf.getvalue()
    _erase(sess, a, key="KUNNR=0000100001")
    for table, col in (("CDHDR", "CDHDR.OBJECTID"), ("CDPOS", "CDPOS.OBJECTID")):
        assert "0000100001" not in pd.read_parquet(io.BytesIO(store[names[table]]))[col].tolist(), table
    suppression.invalidate(a)
    kept, dropped = suppression.filter_frame(a, hdr)          # a later extraction drops them too
    assert kept["CDHDR.OBJECTID"].tolist() == ["0000100002", "000000000000001"] and sum(dropped.values()) == 1
    assert len(suppression.filter_frame(b, hdr)[0]) == 3      # another tenant is not affected


def _seed_system(owner, system_type="ecc"):
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type) VALUES (:s, :t, 'S', :ty)"),
                  {"s": sid, "t": tid, "ty": system_type})
    return tid, sid


def _seed_run(owner, tid, sid, status="done", days_ago=0, modules=None, coverage=None):
    rid, vid = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, label, status, metadata, dqs_summary) VALUES "
                       "(:v, :t, 'evidence', 'extracted', CAST(:m AS jsonb), '{}'::jsonb)"),
                  {"v": vid, "t": tid, "m": json.dumps({"purpose": "process_evidence", "system_id": sid,
                                                        "modules": modules or ["process_evidence"],
                                                        "coverage": coverage or []})})
        c.execute(text("INSERT INTO process_evidence_runs (id, tenant_id, system_id, version_id, status, evidence_date, "
                       "created_at, finished_at) VALUES (:r, :t, :s, :v, :st, current_date - :d, "
                       "now() - make_interval(days => :d), now() - make_interval(days => :d))"),
                  {"r": rid, "t": tid, "s": sid, "v": vid, "st": status, "d": days_ago})
    return rid, vid


@pytest.fixture
def owner():
    eng = create_engine(__import__("os").environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


@pg
def test_build_runs_stages_and_survives_one_failure(owner, monkeypatch):
    import workers.tasks.process_evidence as t
    from api.services import process_evidence as pe
    from workers.db import tenant_session

    tid, sid = _seed_system(owner)
    rid, vid = _seed_run(owner, tid, sid, status="extracting", modules=["process_evidence", "process_evidence_stock"],
                         coverage=[{"table": "MARD", "status": "live", "rows": 4, "complete": True}])
    released = []
    seen = []

    def ok(con, session, run):
        seen.append(run["coverage"]["MARD"]["status"])
        return {"rows": 2}

    def boom(con, session, run):
        raise RuntimeError("secret detail")

    @contextmanager
    def no_engine():
        yield None
    monkeypatch.setattr(pe, "STAGES", (("one", "x:ok"), ("two", "x:boom"), ("three", "x:ok")))
    monkeypatch.setattr(t, "resolve_stage", lambda ref: {"x:ok": ok, "x:boom": boom}[ref])
    monkeypatch.setattr("api.services.columnar.connect", no_engine)
    monkeypatch.setattr("api.services.source_design.dictionary_for", lambda *a, **k: ECC)
    monkeypatch.setattr(t, "get_sync_engine", lambda: owner)
    monkeypatch.setattr("workers.tasks.run_process_discovery.release_lock", lambda *a: released.append(a))
    out = t.build_evidence.run(tid, sid, rid, vid, "tok")
    assert out["status"] == "partial" and released == [(tid, sid, "tok")]
    assert seen == ["ok", "ok"], "the stages after the failed one still ran, with the folded coverage"
    with tenant_session(owner, tid) as s:
        run = pe.get_run(s, tid, rid)
    assert run["status"] == "partial" and run["finished_at"] is not None
    assert [run["stages"][k]["status"] for k in ("one", "two", "three")] == ["ok", "failed", "ok"]
    assert "secret detail" not in json.dumps(run["stages"])
    assert run["coverage"]["MARD"]["status"] == "ok" and run["coverage"]["BSIK"]["status"] == "not_licensed"
    # the same task for a version that was never stored fails the run with a fixed sentence
    rid2, vid2 = _seed_run(owner, tid, sid, status="extracting")
    with owner.begin() as c:
        c.execute(text("DELETE FROM analysis_versions WHERE id = :v"), {"v": vid2})
    assert t.build_evidence.run(tid, sid, rid2, vid2, "tok2")["status"] == "failed"
    with tenant_session(owner, tid) as s:
        assert pe.get_run(s, tid, rid2)["error"] == pe.ERR_EXTRACTION


@pg
def test_prune_keeps_two(owner, monkeypatch):
    from api.services import process_evidence as pe, purge
    from workers.db import tenant_session

    monkeypatch.setattr(purge, "_delete_storage", lambda targets: (0, []))
    tid, sid = _seed_system(owner)
    runs = [_seed_run(owner, tid, sid, days_ago=d) for d in (3, 2, 1)]          # oldest first
    with owner.begin() as c:
        for rid, _ in runs:
            c.execute(text("INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, "
                           "object_id) VALUES (:t, :s, :r, 'vendor', 'ap_open_item', 'V1')"), {"t": tid, "s": sid, "r": rid})
    with tenant_session(owner, tid) as s:
        assert pe.prune(s, tid, sid, 2) == 1
    with owner.connect() as c:
        left = {r[0] for r in c.execute(text("SELECT id::text FROM process_evidence_runs WHERE tenant_id = :t"), {"t": tid})}
        versions = {r[0] for r in c.execute(text("SELECT id::text FROM analysis_versions WHERE tenant_id = :t"), {"t": tid})}
        totals = {r[0] for r in c.execute(text("SELECT evidence_run_id::text FROM open_document_totals "
                                               "WHERE tenant_id = :t"), {"t": tid})}
    assert left == {runs[1][0], runs[2][0]} and versions == {runs[1][1], runs[2][1]}
    assert totals == left, "the aggregates of the pruned run went with it"
    with tenant_session(owner, tid) as s:
        assert pe.prune(s, tid, sid, 2) == 0
        assert pe.current(s, tid, sid)["id"] == runs[2][0]
