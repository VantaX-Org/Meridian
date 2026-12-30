"""The system overrides routes: read with "found on this system", replace with an audit row of before and after,
validation against the SuccessFactors dictionary, permissions, tenant scoping and the catalogue cache refresh.

A sync SQLite session behind a small async wrapper (set_config is Postgres-only and answered here); write_audit is
recorded rather than written, since its jsonb casts are Postgres-only (the audit SQL is held by tests/test_rbac*)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from api.deps import Tenant, get_db, get_tenant
from api.routes import system_overrides as routes
from tests.test_source_overrides import DDL

A, B = str(uuid.uuid4()), str(uuid.uuid4())
SYS = str(uuid.uuid4())
EDMX = ('<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"><Schema>'
        '<EntityType Name="G"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/></EntityType>'
        '<EntityContainer><EntitySet Name="Goal_4" EntityType="S.G"/><EntitySet Name="Photo" EntityType="S.G"/>'
        '</EntityContainer></Schema></edmx:Edmx>')


class _Async:
    def __init__(self, s: Session):
        self.s = s

    async def execute(self, stmt, params=None):
        if "set_config" in str(stmt):
            return self.s.execute(text("SELECT 1"))
        return self.s.execute(stmt, params or {})

    async def commit(self):
        self.s.commit()


@pytest.fixture
def db():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with eng.begin() as c:
        for d in DDL:
            c.execute(text(d))
        c.execute(text("CREATE TABLE sap_systems (id text, tenant_id text)"))
        c.execute(text("CREATE TABLE audit_log (tenant_id text, actor_email text, action text, entity_type text, "
                       "entity_id text, before_json text, after_json text, created_at timestamp)"))
        c.execute(text("INSERT INTO sap_systems VALUES (:s, :a), (:s, :b)"), {"s": SYS, "a": A, "b": B})
    with Session(eng) as s:
        yield s


def _client(monkeypatch, db, tenant=A, role="admin"):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")

    async def audit(session, tenant_id, request, action, entity_type, entity_id, before, after):
        await session.execute(text("INSERT INTO audit_log VALUES (:t, 'lead@example.test', :a, :et, :ei, :b, :af, :n)"),
                              {"t": str(tenant_id), "a": action, "et": entity_type, "ei": entity_id,
                               "b": json.dumps(before) if before is not None else None,
                               "af": json.dumps(after) if after is not None else None,
                               "n": datetime.now(timezone.utc)})

    monkeypatch.setattr(routes, "write_audit", audit)
    app = FastAPI()
    app.include_router(routes.router)

    async def _db():
        yield _Async(db)

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tenant), "Acme", [])
    c = TestClient(app)
    c.headers.update({"X-User-Role": role})
    return c


BODY = {"sources": {"GOALPLAN.GOAL_ID": "Goal_4.id", "GOALPLAN.USERID": "Goal_9.userId"},
        "set_aliases": {"Goal": "Goal_4"}, "excluded_sets": ["Photo", "Background_Gone"], "locale": "de_DE",
        "page_size": 500}


def test_put_then_get_with_found_and_audit(monkeypatch, db):
    c = _client(monkeypatch, db)
    empty = c.get(f"/api/v1/systems/{SYS}/overrides").json()
    assert empty["sources"] == [] and empty["catalogue"] is None and empty["history"] == []
    assert empty["builtin"]["GOALPLAN.GOAL_ID"] == "Goal_*.id"
    db.execute(text("INSERT INTO system_catalogue_cache (tenant_id, system_id, metadata_hash, etag, edmx, fetched_at, "
                    "checked_at) VALUES (:t, :s, 'h1', '\"e\"', :d, :n, :n)"),
               {"t": A, "s": SYS, "d": EDMX, "n": datetime.now(timezone.utc)})
    db.commit()
    r = c.put(f"/api/v1/systems/{SYS}/overrides", json=BODY)
    assert r.status_code == 200, r.text
    d = r.json()
    assert {e["key"]: e["found"] for e in d["sources"]} == {"GOALPLAN.GOAL_ID": True, "GOALPLAN.USERID": False}
    assert d["set_aliases"] == [{"key": "Goal", "value": "Goal_4", "found": True}]
    assert {e["key"]: e["found"] for e in d["excluded_sets"]} == {"Background_Gone": False, "Photo": True}
    assert (d["locale"], d["page_size"], d["catalogue"]["metadata_hash"], d["catalogue"]["etag"]) == ("de_DE", 500, "h1", True)
    h = d["history"]
    assert len(h) == 1 and h[0]["actor"] == "lead@example.test"
    assert h[0]["before"]["sources"] == {} and h[0]["after"]["page_size"] == 500
    # the same body again changes nothing and writes no audit row
    assert len(c.put(f"/api/v1/systems/{SYS}/overrides", json=BODY).json()["history"]) == 1


def test_another_tenant_sees_none_of_it(monkeypatch, db):
    _client(monkeypatch, db).put(f"/api/v1/systems/{SYS}/overrides", json=BODY)
    other = _client(monkeypatch, db, tenant=B).get(f"/api/v1/systems/{SYS}/overrides").json()
    assert other["sources"] == [] and other["locale"] is None and other["history"] == []
    # a system the tenant does not own is a 404
    assert _client(monkeypatch, db, tenant=str(uuid.uuid4())).get(f"/api/v1/systems/{SYS}/overrides").status_code == 404


@pytest.mark.parametrize("bad", [
    {"sources": {"NOT_A_TABLE.FIELD": "EmpJob.x"}},
    {"sources": {"GOALPLAN.GOAL_ID": "no dot"}},
    {"set_aliases": {"Goal": "Goal 4"}},
    {"excluded_sets": ["a/b"]},
    {"locale": "german"},
    {"page_size": 5000},
])
def test_invalid_bodies_are_refused(monkeypatch, db, bad):
    assert _client(monkeypatch, db).put(f"/api/v1/systems/{SYS}/overrides", json=bad).status_code == 422


def test_editing_needs_manage_systems(monkeypatch, db):
    c = _client(monkeypatch, db, role="viewer")
    assert c.get(f"/api/v1/systems/{SYS}/overrides").status_code == 200
    assert c.put(f"/api/v1/systems/{SYS}/overrides", json=BODY).status_code == 403
    assert c.delete(f"/api/v1/systems/{SYS}/catalogue-cache").status_code == 403


def test_refresh_drops_only_this_tenants_cache(monkeypatch, db):
    for t in (A, B):
        db.execute(text("INSERT INTO system_catalogue_cache (tenant_id, system_id, metadata_hash, edmx) "
                        "VALUES (:t, :s, 'h', '<x/>')"), {"t": t, "s": SYS})
    db.commit()
    assert _client(monkeypatch, db).delete(f"/api/v1/systems/{SYS}/catalogue-cache").json() == {"status": "cleared"}
    left = db.execute(text("SELECT tenant_id FROM system_catalogue_cache")).scalars().all()
    assert left == [B]
