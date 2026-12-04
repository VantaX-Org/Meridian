"""Data collection: value checks, permission gates, steward routing and visibility, progress status, the rule
re-check on the staged record, and submit through the change request workflow (cleaning queue as fallback)."""
import datetime as dt
import uuid

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import api.routes.change_requests as cr_routes
import api.services.change_requests as crs
from api.deps import Tenant, get_db, get_tenant
from api.routes import data_collection as route

RID, OWNER, ITEM_A, ITEM_B, STEWARD, CREATOR, CR_ID = (str(uuid.uuid4()) for _ in range(7))
HEAD = {"id": RID, "version_id": str(uuid.uuid4()), "module": "material_master", "owner_id": OWNER, "owner_name": "Owner",
        "steward_id": STEWARD, "created_by": CREATOR,
        "due_date": dt.date(2030, 1, 1), "note": "Please fill", "created_at": dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc),
        "total": 2, "open": 2, "submitted": 0, "approved": 0, "rejected": 0}


def _item(i, state="open"):
    return {"id": i, "check_id": "FS-MARA-REQ", "record_key": f"M{i[:2]}", "field": "MARA.MTART", "current_value": None,
            "new_value": None, "state": state, "valid_values": ["ROH", "FERT"], "change_request_id": None}


class _Result:
    def __init__(self, rows=(), scalar=None):
        self.rows, self._s = list(rows), scalar

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows

    def scalar(self):
        return self._s


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False


class _DB:
    def __init__(self):
        self.inserts, self.updates, self.requests, self.lists, self.committed = [], [], [], [], False

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "unnest(" in sql:
            return _Result(scalar=STEWARD)
        if "INSERT INTO data_requests" in sql:
            self.requests.append(params)
        elif "FROM data_requests r" in sql:
            self.lists.append(params)
            return _Result([HEAD])
        elif "FROM data_request_items i" in sql:
            return _Result([_item(ITEM_A), _item(ITEM_B)])
        elif "INSERT INTO cleaning_queue" in sql:
            self.inserts.append(params)
        elif "UPDATE data_request_items" in sql:
            self.updates.append(params)
        elif "SELECT created_by" in sql:
            return _Result(scalar=str(uuid.uuid4()))
        elif "FROM users" in sql:
            return _Result([("Owner", True)])
        elif "FROM finding_records fr" in sql:
            return _Result([{"check_id": "FS-MARA-REQ", "record_key": "MATNR=1", "field": "MARA.MTART",
                             "field_values": {"MARA.MTART": ""}}])
        elif "SELECT context FROM finding_records" in sql:
            return _Result(scalar={"MARA.MATNR": "1", "country": "ZAF"})
        return _Result()

    async def commit(self):
        self.committed = True

    async def run_sync(self, fn):
        return fn(None)

    def begin_nested(self):
        return _Nested()


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    audit, notes = [], []
    me = {"id": OWNER, "refuse": False, "failures": [], "staged": [], "cr": []}

    async def _noop(*_a, **_k):
        return None

    async def _audit(*a, **k):
        audit.append((a[3], k.get("metadata")))

    async def _note(*a, **_k):
        notes.append(a[3])

    async def _draft(body, *_a, **_k):
        if me["refuse"]:
            raise HTTPException(status_code=422, detail="refused")
        me["cr"].append(body)
        return {"id": CR_ID}

    def _rules(_t, _obj, payload, *_a):
        me["staged"].append(payload)
        return {"rules_run": 1, "failures": me["failures"]}

    monkeypatch.setattr(route, "_rls", _noop)
    monkeypatch.setattr(route, "_create_audit", _audit)
    monkeypatch.setattr(route, "create_notification", _note)
    monkeypatch.setattr(route, "mark_work_changed", lambda *_a: None)
    monkeypatch.setattr(route, "current_user_id", lambda _r=None: me["id"])
    monkeypatch.setattr(cr_routes, "draft_request", _draft)
    monkeypatch.setattr(cr_routes, "start_approval", _noop)
    monkeypatch.setattr(crs, "governance", lambda _s: ({}, []))
    monkeypatch.setattr(crs, "rule_results", _rules)
    app = FastAPI()
    app.include_router(route.router)
    db = _DB()

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(app), db, audit, notes, me


def test_check_value_length_and_allowed():
    allowed = [{"value": "ROH"}, {"value": "FERT"}]
    assert route.check_value("  ", None, None) == "Enter a value"
    assert route.check_value("ABCDE", 4, None) == "At most 4 characters"
    assert route.check_value("XXX", 4, allowed) == "Use one of the allowed values"
    assert route.check_value(" ROH ", 4, allowed) is None
    assert route.check_value("anything", None, None) is None


def test_status_derivation():
    assert route._status(2, 2, 0, 0) == "approved"
    assert route._status(2, 0, 0, 0) == "submitted"
    assert route._status(2, 0, 1, 0) == "open"
    assert route._status(2, 1, 0, 1) == "open"
    assert route._status(0, 0, 0, 0) == "open"


def test_gates(ctx):
    client, *_ = ctx
    v = {"X-User-Role": "viewer"}
    assert client.get("/api/v1/data-requests/findings?module=m", headers=v).status_code == 403
    assert client.post("/api/v1/data-requests", json={}, headers=v).status_code in (403, 422)
    assert client.get("/api/v1/data-requests", headers=v).status_code == 403  # all requests need assign
    assert client.get("/api/v1/data-requests?mine=true", headers=v).status_code == 200


def test_detail_shows_rule_values_and_hides_other_owners(ctx):
    client, _db, _a, _n, me = ctx
    body = client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "viewer"}).json()
    assert body["total"] == 2 and body["items"][0]["allowed_values"][0]["value"] == "ROH"
    me["id"] = str(uuid.uuid4())
    assert client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "viewer"}).status_code == 403
    assert client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "admin"}).status_code == 200


def test_create_routes_to_steward_and_notifies(ctx, monkeypatch):
    client, db, _a, notes, me = ctx

    async def _ver(*_a):
        return HEAD["version_id"]

    monkeypatch.setattr(route, "_version", _ver)
    me["id"] = CREATOR
    r = client.post("/api/v1/data-requests", headers={"X-User-Role": "manager"},
                    json={"module": "material_master", "check_ids": ["FS-MARA-REQ"], "owner_id": OWNER,
                          "due_date": "2030-01-01", "note": "Please fill"})
    assert r.status_code == 201, r.text
    assert r.json()["steward_id"] == STEWARD
    assert db.requests[0]["s"] == STEWARD and db.requests[0]["by"] == CREATOR
    assert notes == ["Data request: material_master", "Data request routed to you: material_master"]


def test_steward_sees_only_own_requests(ctx):
    client, db, _a, _n, me = ctx
    me["id"] = STEWARD
    assert client.get("/api/v1/data-requests", headers={"X-User-Role": "steward"}).status_code == 200
    assert db.lists[-1]["scope"] == STEWARD and db.lists[-1]["mine"] is None
    client.get("/api/v1/data-requests", headers={"X-User-Role": "manager"})
    assert db.lists[-1]["scope"] is None  # a manager sees every request
    assert client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "data_steward"}).status_code == 200
    me["id"] = str(uuid.uuid4())  # another steward: the assign permission alone does not open it
    assert client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "steward"}).status_code == 403
    assert client.get(f"/api/v1/data-requests/{RID}/status", headers={"X-User-Role": "steward"}).status_code == 403
    assert client.get(f"/api/v1/data-requests/{RID}", headers={"X-User-Role": "manager"}).status_code == 200


def test_status_lists_item_states(ctx):
    client, *_ = ctx
    body = client.get(f"/api/v1/data-requests/{RID}/status", headers={"X-User-Role": "viewer"}).json()
    assert body["status"] == "open" and body["steward_id"] == STEWARD and body["total"] == 2
    assert body["items"][0] == {"id": ITEM_A, "record_key": f"M{ITEM_A[:2]}", "field": "MARA.MTART", "state": "open",
                                "change_request_id": None}


def test_submit_opens_change_request_with_staged_record(ctx):
    client, db, audit, _n, me = ctx
    r = client.post(f"/api/v1/data-requests/{RID}/submit", headers={"X-User-Role": "viewer"},
                    json={"values": [{"item_id": ITEM_A, "value": "ROH"}]})
    assert r.json() == {"submitted": 1, "errors": []}
    body = me["cr"][0]
    assert (body.kind, body.object, body.payload) == ("change", "material", {"MARA.MTART": "ROH"})
    assert me["staged"] == [{"MARA.MATNR": "1", "MARA.MTART": "ROH"}]  # record context kept, non-field keys dropped
    assert not db.inserts and db.updates[0]["cr"] == CR_ID and '"MARA.MTART": "ROH"' in db.updates[0]["s"]
    assert audit == []  # the change request keeps its own trail


def test_submit_rejects_value_that_still_fails_the_rule(ctx):
    client, db, _a, _n, me = ctx
    me["failures"] = [{"check_id": "FS-MARA-REQ", "field": "MTART", "message": "Material type is required"}]
    r = client.post(f"/api/v1/data-requests/{RID}/submit", headers={"X-User-Role": "viewer"},
                    json={"values": [{"item_id": ITEM_A, "value": "ROH"}]})
    assert r.json() == {"submitted": 0, "errors": [
        {"item_id": ITEM_A, "error": "Still fails FS-MARA-REQ: Material type is required"}]}
    assert not me["cr"] and not db.updates and not db.inserts
    me["failures"] = [{"check_id": "OTHER-RULE", "field": "MARA.MTART", "message": "x"}]
    r = client.post(f"/api/v1/data-requests/{RID}/submit", headers={"X-User-Role": "viewer"},
                    json={"values": [{"item_id": ITEM_A, "value": "ROH"}]})
    assert r.json()["submitted"] == 1  # another rule failing is not this request's concern


def test_submit_falls_back_to_queue_audits_and_reports_errors(ctx):
    client, db, audit, notes, me = ctx
    me["refuse"] = True  # the change request refuses: the value becomes a cleaning_queue proposal
    h = {"X-User-Role": "viewer"}
    r = client.post(f"/api/v1/data-requests/{RID}/submit", headers=h,
                    json={"values": [{"item_id": ITEM_A, "value": "ROH"}, {"item_id": ITEM_B, "value": "BAD"}]})
    assert r.status_code == 200 and r.json()["submitted"] == 1
    assert r.json()["errors"] == [{"item_id": ITEM_B, "error": "Use one of the allowed values"}]
    assert len(db.inserts) == 1 and '"ROH"' in db.inserts[0]["a"] and db.inserts[0]["c"] == "FS-MARA-REQ"
    assert db.updates[0]["i"] == ITEM_A and '"ROH"' in db.updates[0]["s"]
    assert audit == [("proposed", {"source": "data_request", "request_id": RID})]
    assert db.committed and notes
    me["id"] = str(uuid.uuid4())
    other = client.post(f"/api/v1/data-requests/{RID}/submit", headers={"X-User-Role": "admin"},
                        json={"values": [{"item_id": ITEM_A, "value": "ROH"}]})
    assert other.status_code == 403
