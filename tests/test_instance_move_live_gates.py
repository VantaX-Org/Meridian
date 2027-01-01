"""A live Move to new instance run writes to the target: it needs `apply`, the live write-back flag, a
non-sandbox tenant and a second user's approval of the plan's current pre-flight. Dry runs keep trigger_sync."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import instance_move as route
from api.routes.migration import check_load_decision
from api.services.migration import instance_move as im

TENANT = uuid.uuid4()
PLAN = {"id": uuid.uuid4(), "source_system_id": "s", "target_system_id": "t", "plan": {"waves": []},
        "preflight": {"status": "completed"}, "created_by": uuid.uuid4()}


class _Db:
    async def execute(self, *_a: Any, **_k: Any) -> Any:
        class R:
            def scalar(self) -> int:
                return 0

            def mappings(self) -> list:
                return []
        return R()

    async def commit(self) -> None:
        pass

    async def rollback(self) -> None:
        pass


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    from api.config import settings

    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    state: dict[str, Any] = {"approval": None, "queued": [], "sandbox": False}

    async def _noop(*_a, **_k):
        return None

    async def _one(_db, _sql, **_p):
        return dict(PLAN)

    async def _system(_db, sid):
        return {"id": sid, "base_url": f"https://{sid}.example.test", "company_id": sid, "migration_target": True}

    async def _approval(_db, _tenant, _plan, _h=None):
        return state["approval"]

    async def _held(*_a, **_k):
        return state["sandbox"]

    monkeypatch.setattr(route, "_rls", _noop)
    monkeypatch.setattr(route, "_one", _one)
    monkeypatch.setattr(route, "_system", _system)
    monkeypatch.setattr(route, "_current_approval", _approval)
    monkeypatch.setattr(route, "write_audit", _noop)
    monkeypatch.setattr(route, "current_user_id", lambda _r: "starter")
    monkeypatch.setattr("api.services.sandbox.held_back", _held)
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    import workers.tasks.run_instance_move as w
    monkeypatch.setattr(w.run_move, "delay", lambda *a: state["queued"].append(a))

    app = FastAPI()
    app.include_router(route.router)

    async def _db():
        yield _Db()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(TENANT, "T", [])
    c = TestClient(app, raise_server_exceptions=False)
    c.state = state  # type: ignore[attr-defined]
    return c


def _start(c: TestClient, role: str, dry_run: bool):
    return c.post(f"/api/v1/migration/move/plans/{PLAN['id']}/runs", json={"dry_run": dry_run},
                  headers={"X-User-Role": role})


APPROVED = {"decision": "approved", "decided_by": "approver"}


def test_dry_run_keeps_trigger_sync_and_needs_no_approval(client):
    r = _start(client, "analyst", True)
    assert r.status_code == 200 and r.json()["dry_run"] is True and len(client.state["queued"]) == 1


def test_analyst_cannot_start_live_run(client):
    client.state["approval"] = APPROVED
    r = _start(client, "analyst", False)
    assert r.status_code == 403 and client.state["queued"] == []


def test_live_run_refused_with_flag_off(client, monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    client.state["approval"] = APPROVED
    r = _start(client, "steward", False)
    assert r.status_code == 403 and "write-back is off" in r.text and client.state["queued"] == []


def test_live_run_refused_in_sandbox(client):
    client.state["approval"] = APPROVED
    client.state["sandbox"] = True
    assert _start(client, "steward", False).status_code == 409


def test_live_run_needs_approval(client):
    r = _start(client, "steward", False)
    assert r.status_code == 409 and "approval" in r.text and client.state["queued"] == []


def test_starter_cannot_be_the_approver(client):
    client.state["approval"] = {"decision": "approved", "decided_by": "starter"}
    assert _start(client, "steward", False).status_code == 403


def test_rejected_plan_cannot_start(client):
    client.state["approval"] = {"decision": "rejected", "decided_by": "approver"}
    assert _start(client, "steward", False).status_code == 409


def test_approved_live_run_is_queued(client):
    client.state["approval"] = APPROVED
    r = _start(client, "steward", False)
    assert r.status_code == 200 and len(client.state["queued"]) == 1


def test_requester_cannot_approve_own_plan():
    me = str(uuid.uuid4())
    assert check_load_decision(me, me, False, "approved", None)[0] == 403
    assert check_load_decision(None, me, False, "approved", None)[0] == 403  # unknown preparer: refused
    assert check_load_decision(str(uuid.uuid4()), me, False, "approved", None) is None


def test_approval_route_refuses_the_plan_creator(client, monkeypatch):
    monkeypatch.setattr(route, "current_user_id", lambda _r: str(PLAN["created_by"]))
    r = client.post(f"/api/v1/migration/move/plans/{PLAN['id']}/live-approval", json={"decision": "approved"},
                    headers={"X-User-Role": "approver"})
    assert r.status_code == 403


def test_approval_route_needs_approve_permission(client):
    r = client.post(f"/api/v1/migration/move/plans/{PLAN['id']}/live-approval", json={"decision": "approved"},
                    headers={"X-User-Role": "analyst"})
    assert r.status_code == 403


def test_plan_hash_changes_with_preflight():
    a = im.plan_hash(PLAN)
    assert a == im.plan_hash(dict(PLAN))
    assert a != im.plan_hash({**PLAN, "preflight": {"status": "completed", "issues": [1]}})


def test_get_live_approval_names_the_preparer_and_the_current_decision(client):
    client.state["approval"] = {"decision": "approved", "decided_by": "approver", "decided_at": None, "comment": None}
    r = client.get(f"/api/v1/migration/move/plans/{PLAN['id']}/live-approval", headers={"X-User-Role": "viewer"})
    b = r.json()
    assert r.status_code == 200 and b["decision"] == "approved" and b["decided_by"] == "approver"
    assert b["prepared_by"] == str(PLAN["created_by"])
    client.state["approval"] = None
    assert client.get(f"/api/v1/migration/move/plans/{PLAN['id']}/live-approval",
                      headers={"X-User-Role": "viewer"}).json()["decision"] is None
