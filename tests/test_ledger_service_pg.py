"""api/services/ledger.py against Postgres: verify, anchor, rebuild, erasure and back-fill."""
from __future__ import annotations

from sqlalchemy import text

from tests.test_ledger_support import PG, R1, R3, owner, put_ledger, q, s, session  # noqa: F401

pytestmark = PG


def _rows(owner, tid, n=3):
    return [put_ledger(owner, tid, key=f"K{i}") for i in range(n)]


def test_verify_passes_then_detects_tamper(s, owner):
    from api.services import ledger

    _rows(owner, s["tid"])
    with session(owner, s["tid"]) as ses:
        ok = ledger.verify(ses, s["tid"])
        assert ok["ok"] and ok["rows_checked"] == 3 and ok["errors"] == []
    with owner.begin() as c:  # an owner edits a row behind the guard trigger
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        c.execute(text("SET LOCAL session_replication_role = replica"))
        c.execute(text("UPDATE decision_ledger SET decision = 'waive' WHERE tenant_id = :t AND ledger_seq = 2"),
                  {"t": s["tid"]})
    with session(owner, s["tid"]) as ses:
        bad = ledger.verify(ses, s["tid"])
        assert not bad["ok"] and any("row 2" in e for e in bad["errors"])


def test_anchor_is_in_audit_chain_and_checked(s, owner):
    from api.services import audit_chain, ledger

    _rows(owner, s["tid"])
    with session(owner, s["tid"]) as ses:
        assert ledger.head(ses, s["tid"])["anchored_seq"] is None
        assert ledger.anchor(ses, s["tid"]) == 3
        ses.commit()
        assert ledger.anchor(ses, s["tid"]) is None  # nothing new since
        rows = ses.execute(text("SELECT entity_id, after_json->>'through_hash' FROM audit_log "
                                "WHERE tenant_id = :t AND action = 'ledger.anchor'"), {"t": s["tid"]}).fetchall()
        assert len(rows) == 1 and rows[0][0] == "3" and rows[0][1] == ledger.head(ses, s["tid"])["last_hash"]
        assert audit_chain.verify(ses, s["tid"])["ok"]
        v = ledger.verify(ses, s["tid"])
        assert v["ok"] and v["anchors_checked"] == 1
        assert ledger.head(ses, s["tid"])["anchored_seq"] == 3


def test_rebuild_current_equals_projection(s, owner):
    from api.services import ledger

    put_ledger(owner, s["tid"], key="A", decision="reject", input_hash=b"\x01" * 32)
    put_ledger(owner, s["tid"], key="A", decision="withdraw")
    put_ledger(owner, s["tid"], key="B", decision="waive")
    put_ledger(owner, s["tid"], key="B", decision="waive", origin="anchor", input_hash=b"\x02" * 32)
    snap = "SELECT scope, check_id, key_hash, record_key, decision, origin, input_hash, ledger_seq, ledger_id " \
           "FROM decision_current WHERE tenant_id = :t ORDER BY record_key"
    before = q(owner, s["tid"], snap, t=s["tid"])
    assert len(before) == 2
    with session(owner, s["tid"]) as ses:
        assert ledger.rebuild_current(ses, s["tid"]) == 2
        ses.commit()
    assert q(owner, s["tid"], snap, t=s["tid"]) == before


def test_erase_subject_nulls_payload_and_chain_still_verifies(s, owner):
    from api.services import ledger

    put_ledger(owner, s["tid"], key="PERSON1")
    put_ledger(owner, s["tid"], key="OTHER")
    lid = q(owner, s["tid"], "SELECT id FROM decision_ledger WHERE record_key = 'PERSON1' AND tenant_id = :t",
            t=s["tid"])[0][0]
    q(owner, s["tid"], "INSERT INTO decision_reviews (tenant_id, ledger_id, scope, module, check_id, record_key, "
                       "key_hash, kind, status, version_id) SELECT tenant_id, id, scope, module, check_id, "
                       "record_key, key_hash, 'source_edit', 'open', gen_random_uuid() FROM decision_ledger "
                       "WHERE id = :i", i=lid)
    with session(owner, s["tid"]) as ses:
        assert ledger.erase_subject(ses, s["tid"], ["PERSON1"]) == 1
        ses.commit()
        row = ses.execute(text("SELECT record_key, note, judged_values FROM decision_ledger WHERE id = :i"),
                          {"i": lid}).fetchone()
        assert tuple(row) == (None, None, None)
        for tbl in ("decision_current", "decision_reviews"):
            assert ses.execute(text(f"SELECT count(*) FROM {tbl} WHERE tenant_id = :t AND record_key = 'PERSON1'"),
                               {"t": s["tid"]}).scalar() == 0
        v = ledger.verify(ses, s["tid"])
        assert v["ok"] and v["payloads_erased"] == 1


def test_backfill_is_idempotent_and_unanchored(s, owner):
    from api.services import ledger

    # an accepted issue that predates the ledger: no event, no ledger row
    q(owner, s["tid"], "UPDATE record_issues SET status = 'accepted', resolution = 'accepted_risk' WHERE id = :i",
      i=s["issue"][f"{R3}#MM014"])
    with session(owner, s["tid"]) as ses:
        first = ledger.backfill(ses, s["tid"])
        ses.commit()
        second = ledger.backfill(ses, s["tid"])
        ses.commit()
    assert first["issues"] == 1 and second["issues"] == 0 and second["items"] == 0
    rows = q(owner, s["tid"], "SELECT decision, origin, source_table, input_hash FROM decision_ledger "
                              "WHERE record_key = :k AND tenant_id = :t", k=R3, t=s["tid"])
    assert rows == [("waive", "backfill", "backfill", None)]
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'ledger.backfill'",
             t=s["tid"])[0][0] == 1


@PG
def test_tenant_purge_removes_the_ledger(s, owner, monkeypatch):
    """A tenant purge's certificate of deletion must not leave record keys or values behind in the ledger."""
    from api.routes import retention
    from api.services.purge import Actor
    from workers.db import tenant_session

    _rows(owner, s["tid"])
    with owner.begin() as c:  # outside a purge the ledger still refuses a delete
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        try:
            c.execute(text("DELETE FROM decision_ledger WHERE tenant_id = :t"), {"t": s["tid"]})
            refused = False
        except Exception:  # noqa: BLE001
            refused = True
    assert refused
    monkeypatch.setattr(retention, "_sync_session", lambda t: tenant_session(owner, t))
    out = retention._purge_tenant(s["tid"], Actor(user_id=None, email="admin@example.test"))
    assert out["rows_by_table"].get("decision_ledger") == 3
    for table in ("decision_ledger", "decision_current", "ledger_chain_head"):
        assert q(owner, s["tid"], f"SELECT count(*) FROM {table} WHERE tenant_id = :t", t=s["tid"])[0][0] == 0
