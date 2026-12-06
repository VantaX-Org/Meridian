"""The role matrix in docs/project/role-matrix.md is what the API enforces.

Walks every built-in role across every legacy action through the real `require_permission` dependency, ties every
cell of the resource grid to an action that dependency lets through, and checks assigned against unassigned objects
for the restricted roles with `write_denied` / `require_writable`.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.deps import Tenant
from api.routes.mdm_metrics import RESTRICTED_ROLES
from api.services import object_access, rbac

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("gen_role_matrix", ROOT / "scripts" / "gen_role_matrix.py")
gen = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(gen)  # type: ignore[union-attr]

ROLES = gen.ROLES
LEGACY = sorted(set(rbac.LEGACY_ACTION_MAP) | set().union(*(rbac.permissions_for(r) for r in ROLES)))


def _allowed(action: str, role: str) -> bool:
    """Run the real require_permission dependency for `role` (no grants, so only users.role counts)."""
    return _passes(rbac.require_permission(action), role)


def _passes(dep, role: str) -> bool:  # noqa: ANN001
    async def fake_role(*_a, **_k) -> str:
        return role

    class _DB:
        async def execute(self, *_a, **_k):  # noqa: ANN202
            return SimpleNamespace(fetchall=lambda: [], fetchone=lambda: None)

    req = SimpleNamespace(state=SimpleNamespace(local_user_id=None), headers={})
    orig = rbac._get_user_role
    rbac._get_user_role = fake_role  # type: ignore[assignment]
    try:
        asyncio.run(dep(req, Tenant(id=uuid.uuid4(), name="t", licensed_modules=[]), _DB()))  # type: ignore[arg-type]
        return True
    except HTTPException as e:
        assert e.status_code == 403
        return False
    finally:
        rbac._get_user_role = orig  # type: ignore[assignment]


def test_doc_is_current() -> None:
    assert gen.DOC.read_text(encoding="utf-8") == gen.render(), "run: python scripts/gen_role_matrix.py"


def test_every_builtin_role_is_in_the_matrix_and_named() -> None:
    assert set(ROLES) == set(rbac.PERMISSIONS) | set(rbac.PERSONA_ROLES)
    assert set(ROLES) <= set(rbac.BUILTIN_NAMES), set(ROLES) - set(rbac.BUILTIN_NAMES)


@pytest.mark.parametrize("role", ROLES)
def test_require_permission_matches_permissions_for(role: str) -> None:
    held = set(rbac.permissions_for(role))
    assert held, role
    for action in LEGACY:
        assert _allowed(action, role) == (action in held), (role, action)


@pytest.mark.parametrize("role", ROLES)
def test_resource_grid_cells_are_backed_by_require_permission(role: str) -> None:
    """A `yes` cell has a legacy action the dependency allows that implies it; a `-` cell has none."""
    held = set(rbac.permissions_for(role))
    grid = rbac.resource_matrix(held)
    for res in rbac.RESOURCES:
        for act in rbac.ACTIONS:
            backers = [a for a in held if (res, act) in rbac._expand(rbac.LEGACY_ACTION_MAP.get(a, set()))]
            assert grid[res][act] == bool(backers), (role, res, act)
            assert all(_allowed(a, role) for a in backers), (role, res, act)


def test_grid_size() -> None:
    assert len(ROLES) * len(rbac.RESOURCES) * len(rbac.ACTIONS) == 16 * 17 * 7


def test_admins_hold_every_cell_but_the_never_granted() -> None:
    for role in ("admin", "platform_admin"):
        grid = rbac.resource_matrix(set(rbac.permissions_for(role)))
        full = rbac.resource_matrix(set(rbac.LEGACY_ACTION_MAP))
        assert grid == full, role


def test_viewer_only_views() -> None:
    grid = rbac.resource_matrix(set(rbac.permissions_for("viewer")))
    assert {a for r in grid for a, ok in grid[r].items() if ok} == {"view"}


def test_frontend_fixture_actions_match_rbac() -> None:
    fx = json.loads((ROOT / "frontend/lib/api/v2/fixtures/role-actions.json").read_text())["roles"]
    for role in ROLES:
        assert sorted(fx[role]) == rbac.permissions_for(role), role


def test_approvals_menu_follows_approve() -> None:
    approvers = {r for r in ROLES if rbac.has_permission(r, "approve")}
    assert approvers == {"admin", "approver", "data_owner", "data_steward", "manager", "platform_admin",
                         "programme_lead", "steward"}


# ── assigned against unassigned objects ─────────────────────────────────────

MAT, CUST, EC = "material_master", "sd_customer_master", "employee_central"


def _req(scope: frozenset[str] | None, write: frozenset[str] | None, named: tuple[str, ...] = ()):
    return SimpleNamespace(state=SimpleNamespace(object_scope=scope, object_write_scope=write, object_named=named))


def _scopes(role: str, assigned: frozenset[str]) -> tuple[frozenset[str] | None, frozenset[str] | None]:
    """The (read, write) object sets object_access resolves for a role (mirrors its SQL)."""
    if role in object_access._ADMIN_ROLES:
        return None, None
    if role in object_access._READER_ROLES:
        return frozenset({MAT, CUST}) | assigned, assigned  # every non-HR object to read
    return assigned, assigned


@pytest.mark.parametrize("role", ROLES)
def test_assigned_object_allows_writes_unassigned_refuses(role: str) -> None:
    read, write = _scopes(role, frozenset({MAT}))
    for action in rbac.permissions_for(role):
        is_read = action in rbac.READ_ACTIONS
        assert not object_access.write_denied(_req(read, write), action, MAT), (role, action)
        denied = object_access.write_denied(_req(read, write), action, CUST)
        assert denied == (write is not None and not is_read), (role, action)
        if denied:
            with pytest.raises(HTTPException) as e:
                object_access.require_writable(_req(read, write), action, CUST)
            assert e.value.status_code == 403 and e.value.detail["error"] == "object_not_assigned"


@pytest.mark.parametrize("role", object_access._READER_ROLES)
def test_reader_without_assignment_reads_but_never_writes(role: str) -> None:
    read, write = _scopes(role, frozenset())
    assert not object_access.write_denied(_req(read, write), "view")
    assert object_access.write_denied(_req(read, write), "approve")


@pytest.mark.parametrize("role", [r for r in ROLES if r not in object_access._ADMIN_ROLES])
def test_unassigned_object_is_hidden_from_scoped_roles(role: str) -> None:
    read, _ = _scopes(role, frozenset({MAT}))
    assert EC not in read, role  # HR objects only when assigned, readers included
    req = SimpleNamespace(state=SimpleNamespace(object_scope=read))
    object_access.require_object(req, MAT)  # type: ignore[arg-type]
    if role not in object_access._READER_ROLES:
        with pytest.raises(HTTPException):
            object_access.require_object(req, CUST)  # type: ignore[arg-type]


def test_mdm_restricted_roles() -> None:
    assert RESTRICTED_ROLES == {"viewer", "process_analyst"}


def _route_guards(method: str, path: str) -> list:
    """The rbac checks FastAPI runs for a route (router-level and route-level)."""
    from fastapi.routing import APIRoute

    import sys

    from api.main import app

    # Other tests mount routers on throwaway apps; read every source router too so test order never matters.
    routers = [m.router for n, m in list(sys.modules.items()) if n.startswith("api.routes.") and hasattr(m, "router")]
    routes = [*app.routes, *(r for rt in routers for r in rt.routes)]
    route = next(r for r in routes if isinstance(r, APIRoute) and r.path == path and method in (r.methods or ()))
    found, todo = [], list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        if "require_" in getattr(d.call, "__qualname__", ""):
            found.append(d.call)
        todo += d.dependencies
    return found


SCHEDULE_ROUTES = [("GET", "/api/v1/reports/schedules"), ("GET", "/api/v1/reports/schedules/options"),
                   ("POST", "/api/v1/reports/schedules"), ("PUT", "/api/v1/reports/schedules/{schedule_id}"),
                   ("DELETE", "/api/v1/reports/schedules/{schedule_id}"),
                   ("POST", "/api/v1/reports/schedules/{schedule_id}/run")]


@pytest.mark.parametrize("method,path", SCHEDULE_ROUTES)
def test_report_schedule_routes_need_export(method: str, path: str) -> None:
    guards = _route_guards(method, path)
    assert guards, (method, path)
    for role in ROLES:
        assert all(_passes(g, role) for g in guards) == _allowed("export", role), (role, method, path)


def test_check_with_sap_needs_apply_or_approve() -> None:
    guards = _route_guards("POST", "/api/v1/writeback/batches/{batch_id}/check")
    assert guards
    for role in ROLES:
        want = _allowed("apply", role) or _allowed("approve", role)
        assert all(_passes(g, role) for g in guards) == want, role
