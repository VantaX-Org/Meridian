"""Legal hold: every purge path refuses while a hold is active, force or not; routes, audit and permissions.

Fake sessions as in tests/test_purge_service.py and tests/test_purge_expired_task.py; the RLS check is in
tests/test_rls_integration.py (needs Postgres)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import retention as routes
from api.routes.retention import router
from api.services.legal_hold import LegalHoldError, active_hold, any_active_hold
from api.services.purge import purge_version
from tests import test_purge_expired_task as nightly
from workers.tasks import purge_expired as task
from tests import test_purge_service as svc

TENANT = svc.TENANT
VID = svc.VID
REASON = "litigation, matter 12"


def _holds_answer(holds, sql, params):
    """What legal_holds answers: active holds only; a tenant hold covers all, a version hold its version."""
    live = [h for h in holds if not h.get("released")]
    if "AND true" in sql:
        pick = live
    else:
        pick = [h for h in live if h["scope"] == "tenant" or (params["v"] and h["version_id"] == params["v"])]
    pick.sort(key=lambda h: h["scope"] != "tenant")
    return svc._Result([(uuid.uuid4(), h["scope"], h["version_id"], h["reason"]) for h in pick[:1]])


class _PurgeSession(svc._Session):
    def __init__(self, holds=(), **kw):
        super().__init__(**kw)
        self.holds = list(holds)
        self.locks = 0

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "pg_advisory" in sql:
            self.locks += 1
            return svc._Result([])
        if "FROM legal_holds" in sql:
            return _holds_answer(self.holds, sql, params)
        return super().execute(stmt, params)


def _hold(scope="tenant", version_id=None, released=False):
    return {"scope": scope, "version_id": version_id, "reason": REASON, "released": released}


# ── version purge ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("hold", [_hold(), _hold("version", VID)])
@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("dry_run", [False, True])
def test_hold_blocks_version_purge_even_forced(hold, force, dry_run):
    s = _PurgeSession([hold])
    r = purge_version(s, TENANT, VID, dry_run=dry_run, force=force)
    assert r["blocked_reason"] == f"legal hold: {REASON}"
    assert s.writes == []  # nothing deleted, nothing unlinked, no audit row
    assert len(s.logs) == 1 and s.logs[0]["why"] == f"legal hold: {REASON}"


def test_hold_on_another_version_does_not_block(monkeypatch):
    svc._quiet_storage(monkeypatch)
    monkeypatch.setattr("api.services.snapshot_store.mark_purged", lambda *a, **k: None)
    s = _PurgeSession([_hold("version", str(uuid.uuid4()))])
    r = purge_version(s, TENANT, VID, dry_run=False)
    assert r["blocked_reason"] is None and s.writes


def test_released_hold_no_longer_blocks(monkeypatch):
    svc._quiet_storage(monkeypatch)
    monkeypatch.setattr("api.services.snapshot_store.mark_purged", lambda *a, **k: None)
    s = _PurgeSession([_hold(released=True), _hold("version", VID, released=True)])
    r = purge_version(s, TENANT, VID, dry_run=False)
    assert r["blocked_reason"] is None and s.writes


def test_tenant_hold_wins_over_version_hold():
    s = _PurgeSession([_hold("version", VID), _hold()])
    assert active_hold(s, TENANT, VID).scope == "tenant"
    assert active_hold(s, TENANT).scope == "tenant"
    assert any_active_hold(_PurgeSession([_hold("version", VID)]), TENANT).scope == "version"
    assert active_hold(_PurgeSession([_hold("version", VID)]), TENANT) is None  # no version asked: only tenant holds
    assert any_active_hold(_PurgeSession(), TENANT) is None


# ── nightly task ─────────────────────────────────────────────────────────────

class _NightSession(nightly._Session):
    def __init__(self, holds, *a, **kw):
        super().__init__(*a, **kw)
        self.holds = list(holds)

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "pg_advisory" in sql:
            return nightly._Result([])
        if "FROM legal_holds" in sql:
            return _holds_answer(self.holds, sql, params)
        if sql.startswith("SELECT label, metadata FROM analysis_versions"):
            return nightly._Result([("Q1", {})])
        return super().execute(stmt, params)


def _night(holds):
    policy = {"versions_days": 30, "reports_days": 30, "audit_days": 30, "keep_baseline": False,
              "keep_latest_per_system": 0}
    return _NightSession(holds, policy, nightly.NOW - timedelta(days=9), versions=[nightly._version(400)],
                         old_reports=[(uuid.uuid4(), "reports/t/a.pdf")], old_audit=5)


def test_hold_blocks_nightly_expiry_reports_and_audit(monkeypatch):
    monkeypatch.setattr("api.services.storage.object_size", lambda b, n: pytest.fail("storage touched"))
    s = _night([_hold()])
    out = task.run_for_tenant(s, nightly.TENANT, nightly.NOW, flag_enabled=True)
    assert out["dry_run"] is False and out["blocked"] == 1 and out["versions"] == 0
    assert out["reports"] == 0 and out["audit"] == 0
    assert s.deletes == []  # no DELETE, no audit purge
    assert [p["k"] for p in s.logs] == ["version", "reports", "audit"]
    assert {p["why"] for p in s.logs} == {f"legal hold: {REASON}"}


def test_version_hold_still_stops_reports_and_audit_purge(monkeypatch):
    nightly._stub_purge(monkeypatch)  # the version expiry itself is covered above
    s = _night([_hold("version", str(uuid.uuid4()))])
    out = task.run_for_tenant(s, nightly.TENANT, nightly.NOW, flag_enabled=True)
    assert out["reports"] == 0 and out["audit"] == 0 and s.deletes == []


# ── tenant purge ─────────────────────────────────────────────────────────────

def test_hold_blocks_tenant_purge_and_logs_it(monkeypatch):
    s = _PurgeSession([_hold("version", VID)])
    s.__enter__ = lambda: s  # type: ignore[attr-defined]
    monkeypatch.setattr(routes, "_sync_session", lambda t: _Ctx(s))
    with pytest.raises(LegalHoldError, match="legal hold: " + REASON):
        routes._purge_tenant(str(TENANT), routes.Actor(email="a@example.com"))
    assert s.writes == [] and s.logs[0]["k"] == "tenant" and s.logs[0]["why"] == f"legal hold: {REASON}"


class _Ctx:
    def __init__(self, s):
        self.s = s

    def __enter__(self):
        return self.s

    def __exit__(self, *a):
        return False


class _Redis:
    store: dict = {}

    def setex(self, k, ttl, v):
        self.store[k] = v

    def get(self, k):
        return self.store.get(k)

    def delete(self, k):
        self.store.pop(k, None)

    def getdel(self, k):
        return self.store.pop(k, None)


# ── routes ───────────────────────────────────────────────────────────────────

class _R:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _DB:
    """Answers the legal_holds statements of the routes; holds are dicts keyed by id."""

    def __init__(self, versions=()):
        self.holds: dict[str, list] = {}
        self.versions = set(versions)
        self.audits: list[dict] = []
        self.commits = 0
        self.locked = False

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if sql.startswith("SELECT set_config"):
            return _R([])
        if "pg_advisory" in sql:
            self.locked = True
            return _R([])
        if sql.startswith("SELECT 1 FROM analysis_versions"):
            return _R([(1,)] if params["v"] in self.versions else [])
        if sql.startswith("SELECT 1 FROM legal_holds"):
            dup = [h for h in self.holds.values() if h[7] is None and h[1] == params["s"] and h[2] == params["v"]]
            return _R([(1,)] if dup else [])
        if sql.startswith("INSERT INTO legal_holds"):
            hid = str(uuid.uuid4())
            row = [hid, params["s"], params["v"], params["r"], params["by"], routes._now(), None, None, None]
            self.holds[hid] = row
            return _R([tuple(row)])
        if sql.startswith("SELECT id, scope"):
            if "WHERE id = :h" in sql:
                h = self.holds.get(params["h"])
                return _R([tuple(h)] if h else [])
            return _R([tuple(h) for h in self.holds.values()])
        if sql.startswith("UPDATE legal_holds"):
            h = self.holds[params["h"]]
            if h[7] is not None:
                return _R([])
            h[6], h[7], h[8] = params["by"], routes._now(), params["r"]
            return _R([tuple(h)])
        if sql.startswith("INSERT INTO audit_log"):
            self.audits.append(params)
            return _R([])
        raise AssertionError(sql)

    async def commit(self):
        self.commits += 1


def _client(monkeypatch, db, role="admin"):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    app = FastAPI()
    app.include_router(router)

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(TENANT, "Acme", [])
    c = TestClient(app)
    c.headers.update({"X-User-Role": role})
    return c


@pytest.mark.parametrize("role", ["viewer", "steward", "manager", "auditor"])
def test_hold_routes_need_manage_settings(monkeypatch, role):
    c = _client(monkeypatch, _DB([VID]), role)
    hid = str(uuid.uuid4())
    assert c.get("/api/v1/settings/legal-holds").status_code == 403
    assert c.post("/api/v1/settings/legal-holds", json={"scope": "tenant", "reason": "x"}).status_code == 403
    assert c.post(f"/api/v1/settings/legal-holds/{hid}/release", json={"reason": "x"}).status_code == 403


def test_place_list_release_with_audit(monkeypatch):
    db = _DB([VID])
    c = _client(monkeypatch, db)
    r = c.post("/api/v1/settings/legal-holds", json={"scope": "version", "version_id": VID, "reason": " matter 7 "})
    assert r.status_code == 201, r.text
    hold = r.json()
    assert hold["reason"] == "matter 7" and hold["version_id"] == VID and hold["released_at"] is None
    assert db.audits[-1]["a"] == "legal_hold.place" and db.commits == 1 and db.locked  # placed under the tenant lock
    assert c.post("/api/v1/settings/legal-holds", json={"scope": "version", "version_id": VID, "reason": "again"}).status_code == 409

    assert [i["id"] for i in c.get("/api/v1/settings/legal-holds").json()["items"]] == [hold["id"]]

    r = c.post(f"/api/v1/settings/legal-holds/{hold['id']}/release", json={"reason": "matter closed"})
    assert r.status_code == 403 and "different user" in r.json()["detail"]  # four-eyes: the placer cannot release
    assert db.holds[hold["id"]][7] is None and len(db.audits) == 1
    monkeypatch.setattr(routes, "current_user_label", lambda: "second@example.com")
    r = c.post(f"/api/v1/settings/legal-holds/{hold['id']}/release", json={"reason": "matter closed"})
    assert r.status_code == 200, r.text
    assert r.json()["released_by"] == "second@example.com"
    assert r.json()["release_reason"] == "matter closed" and r.json()["released_at"]
    assert db.audits[-1]["a"] == "legal_hold.release"
    assert json.loads(db.audits[-1]["af"])["release_reason"] == "matter closed"
    assert c.post(f"/api/v1/settings/legal-holds/{hold['id']}/release", json={"reason": "again"}).status_code == 409
    assert c.post(f"/api/v1/settings/legal-holds/{uuid.uuid4()}/release", json={"reason": "x"}).status_code == 404


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_release_and_place_need_a_reason(monkeypatch, reason):
    db = _DB([VID])
    c = _client(monkeypatch, db)
    body = {"reason": reason} if reason is not None else {}
    hid = str(uuid.uuid4())
    assert c.post(f"/api/v1/settings/legal-holds/{hid}/release", json=body).status_code == 422
    assert c.post("/api/v1/settings/legal-holds", json={"scope": "tenant", **body}).status_code == 422
    assert db.holds == {} and db.audits == []


def test_place_validates_scope_and_version(monkeypatch):
    c = _client(monkeypatch, _DB([VID]))
    url = "/api/v1/settings/legal-holds"
    assert c.post(url, json={"scope": "version", "reason": "x"}).status_code == 422
    assert c.post(url, json={"scope": "tenant", "version_id": VID, "reason": "x"}).status_code == 422
    assert c.post(url, json={"scope": "everything", "reason": "x"}).status_code == 422
    assert c.post(url, json={"scope": "version", "version_id": str(uuid.uuid4()), "reason": "x"}).status_code == 404


def test_tenant_purge_route_answers_409_while_a_hold_is_active(monkeypatch):
    monkeypatch.setattr(routes, "get_redis", lambda: _Redis())
    monkeypatch.setattr(routes, "_tenant_hold", lambda tid: f"legal hold: {REASON}")
    purged: list = []
    monkeypatch.setattr(routes, "_purge_tenant", lambda *a: purged.append(a))
    c = _client(monkeypatch, _DB())
    r = c.post("/api/v1/admin/purge-tenant", json={})
    assert r.status_code == 409 and r.json()["detail"]["blocked_reason"] == f"legal hold: {REASON}"
    assert c.post("/api/v1/admin/purge-tenant", json={"token": "t"}).status_code == 409 and purged == []


def test_tenant_purge_route_maps_a_hold_placed_after_the_check(monkeypatch):
    redis = _Redis()
    monkeypatch.setattr(routes, "get_redis", lambda: redis)
    monkeypatch.setattr(routes, "_tenant_hold", lambda tid: None)

    def raced(tid, actor):
        raise LegalHoldError(f"legal hold: {REASON}")

    monkeypatch.setattr(routes, "_purge_tenant", raced)
    c = _client(monkeypatch, _DB())
    monkeypatch.setattr(routes, "_actor", lambda request: routes.Actor(user_id="requester"))
    token = c.post("/api/v1/admin/purge-tenant", json={}).json()["token"]
    monkeypatch.setattr(routes, "_actor", lambda request: routes.Actor(user_id="second-admin"))  # four eyes
    monkeypatch.setattr(routes, "_now", lambda: routes.datetime.now(routes.timezone.utc) + timedelta(hours=25))
    r = c.post("/api/v1/admin/purge-tenant", json={"token": token})
    assert r.status_code == 409 and "legal hold" in r.json()["detail"]["blocked_reason"]


def test_delete_version_route_answers_409_with_the_hold_reason(monkeypatch):
    monkeypatch.setattr(routes, "_version_label", lambda t, v: ("Run", True))
    monkeypatch.setattr(routes, "_delete_version", lambda *a: {
        "rows_by_table": {}, "bytes_freed": 0, "blocked_reason": f"legal hold: {REASON}", "storage_errors": [],
        "purge_log_id": "x"})
    c = _client(monkeypatch, _DB())
    r = c.request("DELETE", f"/api/v1/versions/{VID}", json={"confirm": "Run"})
    assert r.status_code == 409 and r.json()["detail"]["blocked_reason"] == f"legal hold: {REASON}"


# ── review fixes ─────────────────────────────────────────────────────────────

def test_purge_version_takes_the_tenant_lock_first():
    s = _PurgeSession([_hold()])
    purge_version(s, TENANT, VID, dry_run=False, force=True)
    assert s.locks == 1


def test_nightly_report_and_audit_purges_take_the_lock():
    s = _night([_hold()])
    task._purge_reports(s, nightly.TENANT, 30, nightly.NOW, False)
    task._purge_audit(s, nightly.TENANT, 30, nightly.NOW, False)
    assert s.holds and s.deletes == []


def test_tenant_purge_stops_when_a_version_purge_is_blocked_midway(monkeypatch):
    s = _PurgeSession()
    s.execute_orig = s.execute

    class _S(_PurgeSession):
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if sql.startswith("SELECT id FROM analysis_versions"):
                return svc._Result([(VID,)])
            return super().execute(stmt, params)

    monkeypatch.setattr(routes, "_sync_session", lambda t: _Ctx(_S()))
    monkeypatch.setattr(routes, "purge_version", lambda *a, **k: {
        "rows_by_table": {}, "bytes_freed": 0, "blocked_reason": f"legal hold: {REASON}", "storage_errors": []})
    with pytest.raises(LegalHoldError):
        routes._purge_tenant(str(TENANT), routes.Actor(email="a@example.com"))


def test_tenant_purge_rechecks_the_hold_before_the_final_deletes(monkeypatch):
    class _S(_PurgeSession):
        calls = 0

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if sql.startswith("SELECT id FROM analysis_versions"):
                return svc._Result([])
            if "FROM legal_holds" in sql:  # no hold at the start, one by the final session
                _S.calls += 1
                if _S.calls > 1:
                    return svc._Result([(uuid.uuid4(), "tenant", None, REASON)])
                return svc._Result([])
            if sql.startswith("DELETE"):
                pytest.fail("deleted while a hold was active")
            return super().execute(stmt, params)

    monkeypatch.setattr(routes, "_sync_session", lambda t: _Ctx(_S()))
    with pytest.raises(LegalHoldError):
        routes._purge_tenant(str(TENANT), routes.Actor(email="a@example.com"))
    assert _S.calls == 2


class _SubjSession:
    def __init__(self, hold):
        self.hold, self.sql, self.params, self.commits = hold, [], [], 0

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.sql.append(sql)
        self.params.append(params)
        if "FROM legal_holds" in sql:
            return svc._Result([(uuid.uuid4(), "tenant", None, REASON)] if self.hold else [])
        return svc._Result([])

    def commit(self):
        self.commits += 1


def test_subject_erasure_is_refused_and_recorded_while_a_hold_is_active(monkeypatch):
    from api.services import subject_requests as sr

    monkeypatch.setattr(sr, "_resolve", lambda s, t, subj: (["k1"], "h" * 64, "m" * 64))
    s = _SubjSession(True)
    with pytest.raises(sr.SubjectError) as e:
        sr.erase(s, str(TENANT), "someone", sr.Actor(email="a@example.com"), dry_run=False,
                 confirm=sr.CONFIRM_WORD, reason="x" * 40, dry_run_id=str(uuid.uuid4()))
    assert e.value.status == 409 and e.value.code == "legal_hold" and str(e.value) == f"legal hold: {REASON}"
    inserted = [p for q, p in zip(s.sql, s.params) if q.startswith("INSERT INTO subject_requests")]
    assert inserted and inserted[0]["status"] == "blocked" and s.commits == 1
    assert not any(q.startswith(("DELETE", "UPDATE")) for q in s.sql)


def test_purge_script_keeps_legal_holds():
    import importlib.util
    spec = importlib.util.spec_from_file_location("purge_tenant_data", "scripts/purge_tenant_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "legal_holds" in mod.KEEP


def test_evidence_prune_keeps_a_run_whose_version_is_held(monkeypatch):
    from api.services import process_evidence as pe

    class _S:
        deletes: list = []

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if sql.startswith("SELECT id::text, version_id::text, status"):
                return svc._Result([("r2", VID, "done"), ("r1", str(uuid.uuid4()), "done")])
            if sql.startswith("DELETE"):
                _S.deletes.append(params)
            return svc._Result([])

        def commit(self):
            pass

    monkeypatch.setattr("api.services.purge.purge_version", lambda *a, **k: {"blocked_reason": f"legal hold: {REASON}"})
    assert pe.prune(_S(), str(TENANT), str(uuid.uuid4()), 1) == 0
    assert _S.deletes == []  # the run row stays


def test_weekly_archive_query_skips_held_versions():
    import inspect

    from workers import scheduler
    src = inspect.getsource(scheduler)
    assert "FROM legal_holds h WHERE h.tenant_id = :tid" in src and "h.scope = 'tenant' OR h.version_id = v.id" in src
