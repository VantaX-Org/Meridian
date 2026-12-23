"""Field action reads and the build against Postgres (MERIDIAN_TEST_DB_URL)."""
from __future__ import annotations

from sqlalchemy import text

from api.services.process_discovery import field_actions
from tests import w3b_support as w
from tests.w3b_support import PG, owner  # noqa: F401

pytestmark = PG


def test_reads_group_roles_and_page(owner):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        run = w.evidence_run(ses, t, s)
        w.action_row(ses, t, s, run, "MARA", "MATKL", role="BUYERS", events=3, objs=2, users=2, l5="P2P-A", l4="P2P-L4")
        w.action_row(ses, t, s, run, "MARA", "MATKL", role="PLANNERS", events=5, objs=4, users=3, l5="P2P-A", l4="P2P-L4")
        w.action_row(ses, t, s, run, "MARA", "BISMT", tcode="SE16", l5=None, l4=None)
        w.action_row(ses, t, s, run, "MARA", "KEY", action="create", tcode="MM01", l5=None, l4=None)
        (a,) = field_actions.for_l5(ses, t, s, "P2P-A")
        assert (a["events"], a["records"], a["users"], a["action"]) == (8, 4, 5, "change")
        assert [r["role_class"] for r in a["roles"]] == ["PLANNERS", "BUYERS"]  # most events first
        assert len(field_actions.for_field(ses, t, s, "MARA", "MATKL")) == 1
        page = field_actions.outside_model(ses, t, s, 1, None)
        assert len(page["items"]) == 1 and page["next"]
        rest = field_actions.outside_model(ses, t, s, 5, page["next"])
        assert rest["next"] is None and {r["tcode"] for r in page["items"] + rest["items"]} == {"MM01", "SE16"}
        by, ev = field_actions.by_l5(ses, t, s)
        assert list(by) == ["P2P-A"] and ev["run_id"] == run
        assert "USERNAME" not in repr(page)
    finally:
        ses.close()


def test_no_run_reads_empty(owner):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        assert field_actions.outside_model(ses, t, s, 10, None) == {"items": [], "next": None}
        assert field_actions.for_l5(ses, t, s, "X") == []
    finally:
        ses.close()


def test_build_writes_rows_and_is_idempotent(owner, monkeypatch):
    t, s = w.tenant_system(owner)
    ses = w.session_for(owner, t)
    try:
        run = w.evidence_run(ses, t, s)
        w.settings(monkeypatch, blast={"min_users": 1})
        w.no_model(monkeypatch)
        ev = w.Evidence(monkeypatch,
                        [w.hdr("MATERIAL", "1", "C1", "ALICE", "20251101", "MM02", "U")],
                        [w.pos("MATERIAL", "1", "C1", "MARA", "MATKL", "U")],
                        [{"BNAME": "ALICE", "USTYP": "A", "CLASS": "BUYERS"}])
        for _ in range(2):
            out = field_actions.build(ev.con, ses, {"id": run, "system_id": s, "tenant_id": t})
            assert out["rows"] == 1
        n = ses.execute(text("SELECT count(*) FROM field_actions WHERE evidence_run_id = CAST(:r AS uuid)"), {"r": run}).scalar()
        assert n == 1
        cols = {c for (c,) in ses.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'field_actions'"))}
        assert not {"username", "user_name", "bname"} & cols
    finally:
        ses.close()
