"""Shapes and guards of the lane B endpoints (docs/phase2/W3-process-spec.md section 13.2), service calls stubbed."""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import field_usage as route
from api.services import field_usage as svc
from api.services import fix_mining
from api.services.process_discovery import field_actions

TID, SID = uuid.uuid4(), uuid.uuid4()
EV = {"run_id": "r1", "date": date(2026, 1, 1), "from": date(2025, 1, 1)}
H = {"X-User-Role": "admin"}


class _DB:
    def __init__(self):
        self.commits = 0

    async def execute(self, stmt, params=None):
        return None

    async def run_sync(self, fn):
        return fn(None)

    async def commit(self):
        self.commits += 1


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr(route, "current_user_id", lambda: str(uuid.uuid4()))
    api = FastAPI()
    api.include_router(route.router)
    db = _DB()

    async def _db():
        yield db

    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(TID, "T", ["*"])
    c = TestClient(api)
    c.db = db
    return c


ACTION = {"tcode": "MM02", "table": "MARA", "field": "MATKL", "action": "change", "l5_id": "P2P-A", "l4_id": "P2P-L4",
          "events": 3, "records": 2, "users": 2, "roles": [{"role_class": "BUYERS", "user_type": "A", "events": 3}],
          "first_at": date(2025, 2, 1), "last_at": date(2025, 3, 1), "in_dictionary": True}
USAGE = {"module": "material_master", "table": "MARA", "field": "MATKL", "state": "used", "write_events": 3,
         "write_objects": 2, "write_steps": 1, "read_steps": 1, "writers": [], "readers": ["P2P-A"],
         "first_write_at": None, "last_write_at": None, "total_rows": 10, "filled_rows": 9, "distinct_values": 4,
         "filled_recent": None, "recent_rows": None, "rule_count": 2, "fill_rate": 0.9, "excluded": False}


def test_field_actions_shape_and_one_selector(client, monkeypatch):
    seen = {}

    def q(s, t, sy, **kw):
        seen.update(kw)
        return {"evidence": EV, "items": [ACTION], "next": None}

    monkeypatch.setattr(field_actions, "query", q)
    r = client.get(f"/api/v1/systems/{SID}/field-actions", params={"l5_id": "P2P-A"}, headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["evidence"] == {"run_id": "r1", "date": "2026-01-01", "from": "2025-01-01"}
    assert set(body["items"][0]) == {"tcode", "table", "field", "action", "l5_id", "l4_id", "events", "records", "users",
                                     "roles", "first_at", "last_at", "in_dictionary"} and seen["l5_id"] == "P2P-A"
    assert client.get(f"/api/v1/systems/{SID}/field-actions", headers=H).status_code == 422
    assert client.get(f"/api/v1/systems/{SID}/field-actions", params={"l5_id": "a", "tcode": "b"}, headers=H).status_code == 422
    assert client.get(f"/api/v1/systems/{SID}/field-actions", params={"outside_model": "true"}, headers=H).status_code == 200


def test_field_usage_shapes(client, monkeypatch):
    monkeypatch.setattr(svc, "usage", lambda *a, **k: {"evidence": EV, "items": [USAGE], "next": None, "counts": {"used": 1}})
    monkeypatch.setattr(svc, "field", lambda *a: {**USAGE, "evidence": EV, "actions": [ACTION], "exclusion": None})
    r = client.get(f"/api/v1/systems/{SID}/field-usage", params={"module": "material_master", "state": "used"}, headers=H)
    assert r.status_code == 200 and r.json()["counts"] == {"used": 1} and r.json()["items"][0]["fill_rate"] == 0.9
    assert client.get(f"/api/v1/systems/{SID}/field-usage", params={"module": "m", "state": "bogus"}, headers=H).status_code == 422
    d = client.get(f"/api/v1/systems/{SID}/field-usage/MARA/MATKL", headers=H).json()
    assert d["actions"][0]["tcode"] == "MM02" and d["exclusion"] is None
    monkeypatch.setattr(svc, "field", lambda *a: None)
    assert client.get(f"/api/v1/systems/{SID}/field-usage/MARA/NOPE", headers=H).status_code == 404


def test_decide_guards(client, monkeypatch):
    ids = [str(uuid.uuid4())]
    r = client.post("/api/v1/field-exclusions/decide", json={"ids": ids, "decision": "approve", "note": ""}, headers=H)
    assert r.status_code == 400  # a note is required to approve
    assert client.post("/api/v1/field-exclusions/decide", json={"ids": [], "decision": "approve", "note": "x"}, headers=H).status_code == 422
    assert client.post("/api/v1/field-exclusions/decide", json={"ids": ids, "decision": "maybe"}, headers=H).status_code == 422

    def deny(*a, **k):
        raise PermissionError("Only the data owner can decide this exclusion.")

    monkeypatch.setattr(svc, "decide_exclusion", deny)
    assert client.post("/api/v1/field-exclusions/decide", json={"ids": ids, "decision": "reject"}, headers=H).status_code == 403
    monkeypatch.setattr(svc, "decide_exclusion", lambda *a: {"updated": 1, "skipped": []})
    ok = client.post("/api/v1/field-exclusions/decide", json={"ids": ids, "decision": "approve", "note": "never used"}, headers=H)
    assert ok.json() == {"updated": 1, "skipped": []} and client.db.commits == 1


def test_viewer_cannot_decide_or_mine(client):
    v = {"X-User-Role": "viewer"}
    assert client.post("/api/v1/field-exclusions/decide", json={"ids": [str(uuid.uuid4())], "decision": "reject"}, headers=v).status_code == 403
    assert client.post(f"/api/v1/systems/{SID}/fix-after-create/mine", json={}, headers=v).status_code == 403


def test_fix_after_create_endpoints(client, monkeypatch):
    pat = {"objectclas": "MATERIAL", "table": "MARA", "field": "MATKL", "pattern": "blank_then_filled", "value_old": "",
           "value_new": "FERT", "records": 30, "created_in_window": 90, "left_unfixed": 4, "median_days": 2.0,
           "same_user_share": 0.5, "by_role": {"BUYERS": 30}, "tcode_create": "MM01", "tcode_change": "MM02",
           "sample_keys": ["1"], "proposal_id": None}
    monkeypatch.setattr(fix_mining, "patterns_page", lambda *a: {"evidence": EV, "items": [pat], "next": "1"})
    r = client.get(f"/api/v1/systems/{SID}/fix-after-create", params={"table": "MARA"}, headers=H)
    assert r.status_code == 200 and r.json()["items"][0]["records"] == 30 and r.json()["next"] == "1"
    monkeypatch.setattr(fix_mining, "mine_source", lambda *a: {"source": "source_fixes", "patterns": 1, "proposed": 1,
                                                               "refreshed": 0, "proposal_ids": ["p"]})
    m = client.post(f"/api/v1/systems/{SID}/fix-after-create/mine", json={"min_records": 5}, headers=H)
    assert m.status_code == 200 and m.json()["source"] == "source_fixes"
