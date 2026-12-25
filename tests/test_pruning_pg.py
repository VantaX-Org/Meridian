"""Lane D on Postgres: dormant candidates built from fake evidence, the sign-off and the draft batch.

Runs with MERIDIAN_TEST_DB_URL. The evidence snapshot is faked (DuckDB frames in tests/w3d_support.py) behind the
lane A spine functions; open_document_totals rows are inserted directly, as lane C would write them.
"""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager

import duckdb
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services import process_evidence, pruning
from tests import w3d_support as w
from tests.test_config_pairing_pg import _system, _tenant, app_engine, pg  # noqa: F401


@contextmanager
def _s(app, tid):
    ses = Session(app)
    ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    try:
        yield ses
        ses.commit()
    finally:
        ses.close()


class Env:
    def __init__(self, app, tid, sid, run_id, mp):
        self.app, self.tid, self.sid, self.run_id, self.mp = app, tid, sid, run_id, mp
        self.run = w.run(id=run_id, tenant_id=tid, system_id=sid)

    def totals(self, object_id: str, kind="ap_open_item", org_key="BUKRS=1000", docs=3, obj="vendor"):
        with _s(self.app, self.tid) as ses:
            ses.execute(text(
                "INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, object_id, "
                "org_key, doc_count, row_count, by_currency) VALUES (:t, :s, :r, :o, :k, :i, :ok, :d, :d, "
                "CAST(:c AS jsonb))"),
                {"t": self.tid, "s": self.sid, "r": self.run_id, "o": obj, "k": kind, "i": object_id, "ok": org_key,
                 "d": docs, "c": json.dumps({"EUR": 10.5})})

    def build(self, **fake):
        con = duckdb.connect()
        views, masters = w.world(con, **fake)
        mod = self.mp
        mod.setattr(process_evidence, "views", lambda c, s, run, tables: {t: v for t, v in views.items() if t in tables})
        mod.setattr(process_evidence, "master_view",
                    lambda c, s, t, sy, table, cols: (masters[table], "v") if table in masters else None)
        mod.setattr(process_evidence, "current", lambda s, t, sy: {**self.run, "id": self.run_id})
        run = {**self.run, "coverage": w.coverage(fake.get("skip", ()))}
        with _s(self.app, self.tid) as ses:
            return pruning.build(con, ses, run)

    def items(self, **filt):
        with _s(self.app, self.tid) as ses:
            args = {"object": None, "level": None, "eligible": None, "status": None, "limit": 500, "after": None, **filt}
            return pruning.candidates(ses, self.tid, self.sid, **args)

    def one(self, object_id, level="record", table=None, org_key=""):
        return next(i for i in self.items()["items"] if i["object_id"] == object_id and i["level"] == level
                    and i["org_key"] == org_key and (table is None or i["table_name"] == table))


@pytest.fixture
def env(app_engine, monkeypatch):
    owner, app = app_engine
    tid = _tenant(owner)
    sid = _system(app, tid, "PRD", "ecc")
    rid = str(uuid.uuid4())
    with _s(app, tid) as ses:
        ses.execute(text("INSERT INTO process_evidence_runs (id, tenant_id, system_id, status, evidence_date, "
                         "finished_at) VALUES (:r, :t, :s, 'done', :d, now())"),
                    {"r": rid, "t": tid, "s": sid, "d": w.EVIDENCE_DATE})
    return Env(app, tid, sid, rid, monkeypatch)


def _actor():
    return pruning.Actor(user_id=str(uuid.uuid4()), label="owner@example.test")


@pg
def test_inactive_record_without_documents_is_eligible(env):
    out = env.build()
    assert out["eligible"] >= 3 and out["dormant_months"] == 24
    v1 = env.one("V1")
    assert v1["eligible"] and v1["not_checked"] == [] and v1["status"] == "candidate"
    assert env.items(eligible=True)["counts"]["eligible"] == env.items()["counts"]["eligible"]


@pg
def test_record_with_open_document_is_not_eligible(env):
    env.totals("V1", "ap_open_item", "BUKRS=1000", 3)
    env.build()
    v1 = env.one("V1")
    assert not v1["eligible"] and v1["open_documents"] == 3 and v1["blockers"]["ap_open_item"]["documents"] == 3
    assert v1["blockers"]["ap_open_item"]["by_currency"] == {"EUR": 10.5}


@pg
def test_missing_coverage_blocks_and_is_named(env):
    env.build(skip=("BSIK",))
    v1 = env.one("V1")
    assert not v1["eligible"] and "BSIK" in v1["not_checked"]
    m1 = env.one("M1")
    assert pruning.GOODS_MOVEMENTS in m1["not_checked"] and m1["gap_note"] == pruning.GOODS_MOVEMENTS_NOTE


@pg
def test_record_needs_all_extensions_eligible(env):
    env.totals("V1", "ap_open_item", "BUKRS=2000", 1)
    env.build()
    assert env.one("V1", "extension", org_key="BUKRS=1000")["eligible"]
    assert not env.one("V1", "extension", org_key="BUKRS=2000")["eligible"]
    assert not env.one("V1")["eligible"]


@pg
def test_rebuild_is_idempotent_and_supersedes_what_is_no_longer_dormant(env):
    first = env.build()
    second = env.build()
    assert first["rows"] == second["rows"] and env.items()["counts"]["total"] == first["rows"]
    # V1 gets a recent purchase order: it is no longer a candidate
    env.build(rows={"EKKO": [["4500000009", "V1", "1000", "P1", w.RECENT, "NB", "F", ""]]})
    assert not any(i["object_id"] == "V1" and i["level"] == "record" for i in env.items()["items"])


@pg
def test_approval_rechecks_open_documents(env):
    env.build()
    cid = env.one("V1")["id"]
    with _s(env.app, env.tid) as ses:
        assert pruning.propose(ses, env.tid, [cid], _actor())["proposed"] == 1
    env.totals("V1", "ap_open_item", "BUKRS=1000", 3)  # an open item appears after the proposal
    with _s(env.app, env.tid) as ses:
        out = pruning.decide(ses, env.tid, [cid], "approve", "no longer used", _actor())
    assert out["updated"] == 0 and out["skipped"][0]["open_documents"] == 3 and "3 open documents" in out["skipped"][0]["reason"]
    assert env.one("V1")["status"] == "proposed"
    with _s(env.app, env.tid) as ses:
        with pytest.raises(ValueError):
            pruning.decide(ses, env.tid, [cid], "approve", "  ", _actor())
        assert pruning.decide(ses, env.tid, [cid], "reject", "", _actor())["updated"] == 1


@pg
def test_blocked_candidate_cannot_be_proposed_and_scope_out_follows_approval(env):
    env.totals("V3", "ap_open_item", "BUKRS=1000", 1)
    env.build()
    blocked, free = env.one("V3")["id"], env.one("V1")["id"]
    with _s(env.app, env.tid) as ses:
        out = pruning.propose(ses, env.tid, [blocked, free, str(uuid.uuid4()), "not-a-uuid"], _actor())
        assert out["proposed"] == 1 and {s["reason"] for s in out["skipped"]} >= {"unknown"}
        assert pruning.decide(ses, env.tid, [free], "approve", "dormant for 7 years", _actor())["updated"] == 1
        assert ("V1", "") in pruning.scoped_out(ses, env.tid, env.sid, "vendor")
        assert pruning.scoped_out(ses, env.tid, env.sid, "material") == set()
    # an approved record that gains a blocker is superseded by the next build and leaves the scope-out
    env.totals("V1", "ap_open_item", "BUKRS=1000", 1)
    env.build()
    with _s(env.app, env.tid) as ses:
        assert ("V1", "") not in pruning.scoped_out(ses, env.tid, env.sid, "vendor")


@pg
def test_draft_batch_sets_only_deletion_flags(env):
    env.build()
    ids = [env.one("V1")["id"], env.one("V1", "extension", org_key="BUKRS=1000")["id"], env.one("M1")["id"]]
    with _s(env.app, env.tid) as ses:
        pruning.propose(ses, env.tid, ids, _actor())
        assert pruning.decide(ses, env.tid, ids, "approve", "dormant", _actor())["updated"] == 3
        out = pruning.draft_batch(ses, env.tid, ids + [env.one("V3")["id"]], _actor())
    assert out["batch_id"] and {i["field"] for i in out["items"]} == {"LFA1.LOEVM", "LFB1.LOEVM", "MARA.LVORM"}
    assert {i["proposed_value"] for i in out["items"]} == {"X"} and out["skipped"][0]["reason"].startswith("only an approved")
    with _s(env.app, env.tid) as ses:
        b = ses.execute(text("SELECT status, filter->>'source' FROM remediation_batches WHERE id = CAST(:b AS uuid)"),
                        {"b": out["batch_id"]}).one()
        its = ses.execute(text("SELECT field, proposed_value, current_value, check_id, record_key FROM remediation_items "
                               "WHERE batch_id = CAST(:b AS uuid) ORDER BY field"), {"b": out["batch_id"]}).all()
        again = pruning.draft_batch(ses, env.tid, ids, _actor())
    assert tuple(b) == ("draft", "dormant")
    assert [(r[0], r[1], r[3]) for r in its] == [("LFA1.LOEVM", "X", pruning.CHECK_ID), ("LFB1.LOEVM", "X", pruning.CHECK_ID),
                                                ("MARA.LVORM", "X", pruning.CHECK_ID)]
    assert again["batch_id"] is None and all(s["reason"] == "already in a batch" for s in again["skipped"])


@pg
def test_tenant_isolation(env, app_engine):
    env.build()
    owner, app = app_engine
    other = _tenant(owner)
    with _s(app, other) as ses:
        assert ses.execute(text("SELECT count(*) FROM dormant_candidates")).scalar() == 0
        c = ses.execute(text("SELECT count(*) FROM dormant_candidates WHERE tenant_id = CAST(:t AS uuid)"),
                        {"t": env.tid}).scalar()
        assert c == 0


@pg
def test_a_master_without_an_optional_column_skips_its_object_only(env, monkeypatch):
    """A production snapshot of KNA1 without LOEVM: the customer object is skipped and named, vendors still build."""
    master = dict(w.MASTER)
    master["KNA1"] = (["KUNNR", "ERDAT"], [["C1", w.OLD]])
    monkeypatch.setattr(w, "MASTER", master)
    out = env.build()
    assert "customer" in out["skipped"] and "LOEVM" in out["skipped"]["customer"]
    assert env.one("V1")["eligible"]
