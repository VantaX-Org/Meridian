"""Scoped grants on query, body and instance-move plan routes (scope_from_request, _resolve_scope, view_scopes).

A data_steward grant scoped to one system and material_master must pass a POST that names that system and module
in its body, and fail when the body names another system, a module it does not cover, or a target system it
does not cover. Filtered views drop rows outside the held scopes instead of refusing."""

import uuid
from typing import Optional

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api.deps import Tenant, get_db, get_tenant
from api.services import rbac
from api.services.rbac import Scope, require_permission, scope_from_path, scope_from_request, scopes_cover, view_scopes

SYS_A = "00000000-0000-4000-8000-00000000000a"
SYS_B = "00000000-0000-4000-8000-00000000000b"
VER_A = "00000000-0000-4000-8000-0000000000a1"
PLAN_AB = "00000000-0000-4000-8000-0000000000c1"
PLAN_AA = "00000000-0000-4000-8000-0000000000c2"
RUN_AB = "00000000-0000-4000-8000-0000000000d1"

_VERSIONS = {VER_A: SYS_A}
_PLANS = {PLAN_AB: (SYS_A, SYS_B, ["material_master"]), PLAN_AA: (SYS_A, SYS_A, ["material_master"])}
_RUNS = {RUN_AB: PLAN_AB}


class _Res:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row

    def fetchall(self):
        return [self._row] if self._row else []


class _DB:
    async def execute(self, stmt, params=None):
        sql, i = str(stmt), (params or {}).get("i")
        if "analysis_versions" in sql:
            return _Res((_VERSIONS[i],) if i in _VERSIONS else None)
        if "move_plans" in sql:
            p = _PLANS.get(i)
            return _Res((uuid.UUID(p[0]), uuid.UUID(p[1]), p[2]) if p else None)
        if "move_runs" in sql:
            return _Res((uuid.UUID(_RUNS[i]),) if i in _RUNS else None)
        return _Res()


class Body(BaseModel):
    system_id: str
    modules: list[str] = []
    target_system_id: Optional[str] = None


class PlanBody(BaseModel):
    source_system_id: str
    target_system_id: str
    modules: list[str]


GATE = Depends(require_permission("trigger_sync", scope=scope_from_request))
PLAN_GATE = Depends(require_permission("trigger_sync", scope=scope_from_path))


def _app() -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def _uid(request: Request, call_next):
        request.state.local_user_id = str(uuid.UUID(int=7))
        return await call_next(request)

    @app.get("/api/v1/q", dependencies=[GATE])
    async def by_query(system_id: str, version_id: Optional[str] = None):
        return {"ok": True}

    @app.post("/api/v1/extract", dependencies=[GATE])
    async def extract(body: Body):
        return {"ok": True}

    @app.post("/api/v1/migration/move/plans", dependencies=[GATE])
    async def plan(body: PlanBody):
        return {"ok": True}

    @app.post("/api/v1/migration/move/plans/{plan_id}/run", dependencies=[PLAN_GATE])
    async def run_plan(plan_id: str):
        return {"ok": True}

    @app.post("/api/v1/migration/move/runs/{run_id}/retry", dependencies=[PLAN_GATE])
    async def retry(run_id: str):
        return {"ok": True}

    @app.get("/api/v1/monitor")
    async def monitor(scopes: list[Scope] = Depends(view_scopes)):
        rows = [(SYS_A, "material_master"), (SYS_A, "employee_central"), (SYS_B, "material_master")]
        return [list(r) for r in rows if scopes_cover(scopes, *r)]

    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(int=1), "D", [])
    app.dependency_overrides[get_db] = lambda: _DB()
    return app


def _client(monkeypatch, grants, role_grant=True) -> TestClient:
    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)

    async def role(tenant, db, request):
        return "viewer"

    async def user_grants(db, tenant_id, uid, user_role):
        return list(grants) + ([("viewer", Scope())] if role_grant else [])

    monkeypatch.setattr(rbac, "_get_user_role", role)
    monkeypatch.setattr(rbac, "user_grants", user_grants)
    return TestClient(_app(), raise_server_exceptions=False)


MM_A = [("data_steward", Scope(uuid.UUID(SYS_A), "material_master"))]
SYS_ONLY_A = [("data_steward", Scope(uuid.UUID(SYS_A)))]
MM_AB = MM_A + [("data_steward", Scope(uuid.UUID(SYS_B), "material_master"))]


@pytest.mark.parametrize("grants,body,status", [
    (MM_A, {"system_id": SYS_A, "modules": ["material_master"]}, 200),  # the prod 403 this fixes
    (MM_A, {"system_id": SYS_B, "modules": ["material_master"]}, 403),
    (MM_A, {"system_id": SYS_A, "modules": ["material_master", "employee_central"]}, 403),
    (SYS_ONLY_A, {"system_id": SYS_A, "modules": ["material_master", "employee_central"]}, 200),
    (MM_A, {"system_id": SYS_A, "modules": []}, 403),  # no module named: only a system-wide grant covers it
    (MM_A, {"system_id": SYS_A, "modules": ["material_master"], "target_system_id": SYS_B}, 403),
    (MM_AB, {"system_id": SYS_A, "modules": ["material_master"], "target_system_id": SYS_B}, 200),
    (MM_A, {"system_id": SYS_A, "modules": "material_master"}, 403),  # malformed modules fails closed
    (MM_A, {"system_id": "not-a-uuid", "modules": ["material_master"]}, 403),
])
def test_body_scope(monkeypatch, grants, body, status):
    r = _client(monkeypatch, grants).post("/api/v1/extract", json=body)
    assert r.status_code == status, r.text


def test_viewer_without_grant_is_denied(monkeypatch):
    r = _client(monkeypatch, []).post("/api/v1/extract", json={"system_id": SYS_A, "modules": ["material_master"]})
    assert r.status_code == 403


@pytest.mark.parametrize("params,status", [
    ({"system_id": SYS_A}, 200),
    ({"system_id": SYS_B}, 403),
    ({"system_id": SYS_A, "version_id": VER_A}, 200),
    ({"system_id": SYS_B, "version_id": VER_A}, 403),  # the query system and the version's system disagree
    ({"system_id": SYS_A, "version_id": "nope"}, 403),
])
def test_query_scope(monkeypatch, params, status):
    r = _client(monkeypatch, SYS_ONLY_A).get("/api/v1/q", params=params)
    assert r.status_code == status, r.text


def test_undeclared_body_keys_are_ignored(monkeypatch):
    """A key the route does not declare cannot widen or redirect the scope."""
    c = _client(monkeypatch, MM_A)
    r = c.post("/api/v1/extract", json={"system_id": SYS_B, "modules": ["material_master"], "version_id": VER_A})
    assert r.status_code == 403


@pytest.mark.parametrize("grants,body,status", [
    (MM_A, {"source_system_id": SYS_A, "target_system_id": SYS_B, "modules": ["material_master"]}, 403),
    (MM_AB, {"source_system_id": SYS_A, "target_system_id": SYS_B, "modules": ["material_master"]}, 200),
    (MM_AB, {"source_system_id": SYS_A, "target_system_id": SYS_B, "modules": ["employee_central"]}, 403),
])
def test_create_move_plan_needs_both_systems(monkeypatch, grants, body, status):
    r = _client(monkeypatch, grants).post("/api/v1/migration/move/plans", json=body)
    assert r.status_code == status, r.text


@pytest.mark.parametrize("grants,path,status", [
    (MM_A, f"/api/v1/migration/move/plans/{PLAN_AA}/run", 200),
    (MM_A, f"/api/v1/migration/move/plans/{PLAN_AB}/run", 403),
    (MM_AB, f"/api/v1/migration/move/plans/{PLAN_AB}/run", 200),
    (MM_A, f"/api/v1/migration/move/runs/{RUN_AB}/retry", 403),
    (MM_AB, f"/api/v1/migration/move/runs/{RUN_AB}/retry", 200),
    (MM_AB, f"/api/v1/migration/move/plans/{uuid.UUID(int=99)}/run", 403),  # unknown plan fails closed
])
def test_plan_and_run_routes_resolve_the_plan(monkeypatch, grants, path, status):
    r = _client(monkeypatch, grants).post(path)
    assert r.status_code == status, r.text


def test_filtered_view_keeps_only_covered_rows(monkeypatch):
    """A caller whose view is held only through scoped grants sees only the rows those grants cover."""
    rows = _client(monkeypatch, MM_A, role_grant=False).get("/api/v1/monitor").json()
    assert rows == [[SYS_A, "material_master"]]
    assert len(_client(monkeypatch, MM_A).get("/api/v1/monitor").json()) == 3  # a tenant-wide view sees all


def test_real_routes_resolve_query_and_body():
    """The routes this fix covers use scope_from_request (or view_scopes for the filtered lists)."""
    from api.routes import config_intelligence, connectivity, findings, instance_move, objects, reference_data, versions

    def scopes_of(route):
        out = set()
        for d in route.dependant.dependencies:
            cells = dict(zip(d.call.__code__.co_freevars, (c.cell_contents for c in d.call.__closure__ or ())))
            if cells.get("scope") is not None:
                out.add(cells["scope"].__name__)
            if d.call is view_scopes:
                out.add("view_scopes")
        return out

    want = {
        connectivity: [("POST", "/api/v1/connectivity/extract", "scope_from_request"),
                       ("POST", "/api/v1/connectivity/config-sync", "scope_from_request"),
                       ("POST", "/api/v1/connectivity/config-load", "scope_from_request")],
        instance_move: [("POST", "/api/v1/migration/move/plans", "scope_from_request")],
        objects: [("GET", "/api/v1/objects/monitor", "view_scopes")],
        findings: [("GET", "/api/v1/scores/history", "view_scopes")],
    }
    for mod, checks in want.items():
        for method, path, name in checks:
            routes = [r for r in mod.router.routes if r.path == path and method in r.methods]
            assert routes, (mod.__name__, path)
            assert name in scopes_of(routes[0]), (path, scopes_of(routes[0]))
    for mod in (config_intelligence, reference_data, versions):
        assert any("scope_from_request" in scopes_of(r) for r in mod.router.routes), mod.__name__
