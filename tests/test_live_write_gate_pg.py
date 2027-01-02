"""The live-write gate's per-run lock and target read on a real Postgres (api/services/live_write_gate.py): two
senders of one subject never hold the lock together, the lock is released after the block, and a target edited
after the approval is refused with the row as it is now."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services import live_write_gate as gate

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture
def engine():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


def test_two_senders_of_one_subject_never_hold_the_lock_together(engine):
    key = f"t:{uuid.uuid4()}"
    with Session(engine) as a, Session(engine) as b:
        with gate.run_lock(a, key, "load"):
            with pytest.raises(gate.LiveWriteRefused) as e:
                with gate.run_lock(b, key, "load"):
                    pytest.fail("both held the lock")
            assert (e.value.status, e.value.code) == (409, "busy")
            with gate.run_lock(b, f"{key}:other"):  # another subject is not blocked
                pass
        with gate.run_lock(b, key):  # released after the block
            pass


def test_the_lock_is_released_when_the_send_raises(engine):
    key = f"t:{uuid.uuid4()}"
    with Session(engine) as a:
        with pytest.raises(RuntimeError):
            with gate.run_lock(a, key):
                raise RuntimeError("send failed")
        with gate.run_lock(a, key):
            pass


def test_the_target_is_read_now_and_a_change_voids_the_binding(engine):
    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :id)"), {"id": tid})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, environment) "
                       "VALUES (:s, :t, 'QAS', 'ecc', 'h1', '100', '00', 'QAS')"), {"s": sid, "t": tid})
    try:
        with Session(engine) as s:
            s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
            bound = gate.bound_targets(s, tid, [sid])
            assert set(bound) == {sid}
            assert gate.target_row(s, tid, "not-a-uuid") is None
            s.execute(text("UPDATE sap_systems SET host = 'h2' WHERE id = :s"), {"s": sid})
            approval = gate.Approval("approved", "approver", "abc", bound)
            refused = gate.approval_refusal(approval, starter="starter", content_sha256="abc",
                                            target=gate.target_row(s, tid, sid))
            assert refused == (409, gate.TARGET_CHANGED)
            s.rollback()
    finally:
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            c.execute(text("DELETE FROM sap_systems WHERE tenant_id = :t"), {"t": tid})
            c.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tid})


@pytest.mark.anyio
async def test_an_admin_opens_a_production_system_to_writes_and_a_steward_cannot(engine, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from api import deps as api_deps
    from api.main import app
    from tests.route_auth import patch_tenant

    tid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :id)"), {"id": tid})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, environment) "
                       "VALUES (:s, :t, 'PRD', 'ecc', 'h1', '100', '00', 'PRD')"), {"s": sid, "t": tid})
    patch_tenant(monkeypatch, tid)
    # the middleware's write-ahead row names the token's tenant, which this test does not seed; the route's own
    # audit row (write_audit, on this tenant) is what is checked below
    monkeypatch.setattr("api.middleware.audit._insert_audit_row", lambda row: None)
    path = f"/api/v1/systems/{sid}/production-writes"
    try:
        await api_deps.engine.dispose()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            steward = {"X-User-Role": "steward", "Authorization": "Bearer t"}
            admin = {"X-User-Role": "admin", "Authorization": "Bearer t"}
            assert (await c.patch(path, json={"enabled": True}, headers=steward)).status_code == 403
            r = await c.patch(path, json={"enabled": True}, headers=admin)
            assert r.status_code == 200 and r.json() == {"id": sid, "production_writes_allowed": True}
            assert (await c.patch("/api/v1/systems/not-a-uuid/production-writes", json={"enabled": True},
                                  headers=admin)).status_code == 404
            # the read names who opened it and when, for anyone who can see the system
            state = (await c.get(path, headers=steward)).json()
            assert state["production"] is True and state["production_writes_allowed"] is True
            assert [ch["enabled"] for ch in state["changes"]] == [True] and state["changes"][0]["at"]
            assert (await c.get("/api/v1/systems/not-a-uuid/production-writes", headers=admin)).status_code == 404
        with Session(engine) as s:
            s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
            row = gate.target_row(s, tid, sid)
            assert row["production_writes_allowed"] is True
            assert gate._target_refusal(gate.POLICIES["bapi_fix"], None, row) is None
            assert gate._target_refusal(gate.POLICIES["s4_load"], None, row) == gate.PRODUCTION
        with engine.begin() as c:
            audit = c.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = "
                                   "'production_writes'"), {"t": tid}).scalar()
        assert audit == 1
    finally:
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            c.execute(text("SET LOCAL app.audit_purge = 'on'"))
            c.execute(text("DELETE FROM audit_log WHERE tenant_id = :t"), {"t": tid})
            c.execute(text("DELETE FROM sap_systems WHERE tenant_id = :t"), {"t": tid})
            c.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tid})
