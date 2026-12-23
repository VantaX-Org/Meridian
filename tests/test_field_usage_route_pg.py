"""Lane B endpoints over Postgres: shapes, the lineage hook and tenant isolation (MERIDIAN_TEST_DB_URL)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from api.deps import Tenant, get_db, get_tenant
from api.routes import field_usage as route
from api.routes import lineage as lineage_route
from tests import w3b_support as w
from tests.w3b_support import PG, owner  # noqa: F401

pytestmark = PG
H = {"X-User-Role": "admin"}


def _client(owner, tid: str, monkeypatch) -> TestClient:
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr(route, "current_user_id", lambda: str(uuid.uuid4()))
    ses = w.session_for(owner, tid)
    api = FastAPI()
    api.include_router(route.router)
    api.include_router(lineage_route.router)
    db = w.AsyncOver(ses)

    async def _db():
        yield db

    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T", ["*"])
    c = TestClient(api)
    c.ses = ses
    return c


def test_shapes_and_tenant_isolation(owner, monkeypatch):
    t, s = w.tenant_system(owner)
    t2, _ = w.tenant_system(owner)
    a = _client(owner, t, monkeypatch)
    try:
        run = w.evidence_run(a.ses, t, s)
        w.action_row(a.ses, t, s, run, "MARA", "MATKL", l5="P2P-A", l4="P2P-L4")
        w.action_row(a.ses, t, s, run, "MARA", "BISMT", tcode="SE16")
        a.ses.execute(text("""INSERT INTO field_usage (tenant_id, system_id, evidence_run_id, module, table_name, field, state, write_events)
                              VALUES (:t, :s, :r, 'material_master', 'MARA', 'MATKL', 'used', 3)"""), {"t": t, "s": s, "r": run})
        a.ses.commit()
        r = a.get(f"/api/v1/systems/{s}/field-actions", params={"l5_id": "P2P-A"}, headers=H)
        assert r.status_code == 200 and r.json()["items"][0]["field"] == "MATKL" and r.json()["evidence"]["run_id"] == run
        assert a.get(f"/api/v1/systems/{s}/field-actions", params={"table": "MARA", "field": "BISMT"}, headers=H).json()["items"][0]["tcode"] == "SE16"
        u = a.get(f"/api/v1/systems/{s}/field-usage", params={"module": "material_master"}, headers=H).json()
        assert u["counts"] == {"used": 1} and u["items"][0]["write_events"] == 3
        assert a.get(f"/api/v1/systems/{s}/field-usage/MARA/MATKL", headers=H).json()["actions"][0]["tcode"] == "MM02"
        assert a.get(f"/api/v1/systems/{s}/field-exclusions", headers=H).json() == {"items": []}
        fl = a.get("/api/v1/lineage/fields", params={"module": "material_master", "system_id": s}, headers=H).json()
        rows = {f["field"]: f for tb in fl["tables"] if tb["table"] == "MARA" for f in tb["fields"]}
        assert rows["MATKL"]["usage"]["state"] == "used"
        plain = a.get("/api/v1/lineage/fields", params={"module": "material_master"}, headers=H).json()
        assert all("usage" not in f for tb in plain["tables"] for f in tb["fields"])
        b = _client(owner, t2, monkeypatch)
        try:  # another tenant sees nothing of this system
            assert b.get(f"/api/v1/systems/{s}/field-actions", params={"l5_id": "P2P-A"}, headers=H).json()["items"] == []
            assert b.get(f"/api/v1/systems/{s}/field-usage/MARA/MATKL", headers=H).status_code == 404
        finally:
            b.ses.close()
    finally:
        a.ses.close()
