"""Steward hierarchy: data_steward > data_enhancer > data_capturer (owner request 2026-12-01)."""

from api.services.rbac import (
    ROLE_RANK, VALID_ROLES, has_permission, legacy_actions_for_pairs, permissions_for,
)


def test_enhancer_proposes_but_never_approves_or_applies() -> None:
    p = set(permissions_for("data_enhancer"))
    assert {"propose", "export", "upload", "view"} <= p
    assert not p & {"apply", "approve", "assign", "manage_rules", "mdm.write"}


def test_capturer_raises_change_requests_only() -> None:
    p = set(permissions_for("data_capturer"))
    assert {"mdm.write", "upload", "view"} <= p
    assert not p & {"propose", "apply", "approve", "export"}


def test_every_apply_holder_can_propose() -> None:
    for role in VALID_ROLES:
        if has_permission(role, "apply"):
            assert has_permission(role, "propose"), role
    # custom roles made before `propose` existed keep their edit rights
    assert "propose" in legacy_actions_for_pairs({("fixes", "run")})


def test_rank_puts_steward_over_enhancer_over_capturer() -> None:
    r = ROLE_RANK.index
    assert r("data_steward") < r("data_enhancer") < r("data_capturer")


def test_team_delegation_map_is_scoped_and_one_way() -> None:
    from api.routes.roles import delegable
    from api.services.rbac import Scope

    sf = Scope(None, "employee_central")
    mat = Scope(None, "material_master")
    steward = [("data_steward", sf)]
    assert delegable(steward, sf) == {"data_enhancer", "data_capturer"}
    assert delegable(steward, mat) == set()  # not their object
    assert delegable([("data_enhancer", sf)], sf) == {"data_capturer"}
    assert delegable([("data_capturer", sf)], sf) == set()  # bottom of the chain
    assert delegable([("viewer", Scope())], sf) == set()


def test_team_options_scopes_follow_delegating_grants() -> None:
    from api.routes.roles import team_scopes
    from api.services.rbac import Scope

    grants = [("data_steward", Scope(None, "employee_central")),
              ("data_enhancer", Scope(None, "material_master")),
              ("data_capturer", Scope(None, "customer_master")),  # delegates nothing
              ("viewer", Scope())]
    assert team_scopes(grants) == [
        {"system_id": None, "module": "employee_central", "roles": ["data_capturer", "data_enhancer"]},
        {"system_id": None, "module": "material_master", "roles": ["data_capturer"]},
    ]
    assert team_scopes([("data_capturer", Scope(None, "material_master"))]) == []
    # an unscoped steward delegates on every object
    assert team_scopes([("data_steward", Scope())])[0]["module"] is None


def test_scoped_enhancer_reads_everything_but_exports_only_its_object() -> None:
    """Read side: view is the tenant-wide viewer floor (users.role), so every object reads; export, the one read
    that leaves the platform, is scoped. A scoped grant never passes a tenant-wide export check; the cross-object
    exports instead filter their rows to the caller's export scopes (see the export_scopes tests below)."""
    import asyncio

    from api.services.rbac import Scope, _grants_allow, strongest_role

    tid = __import__("uuid").uuid4()
    role = strongest_role([])  # no unscoped grant -> users.role is viewer
    grants = [("data_enhancer", Scope(None, "material_master")), (role, Scope())]

    def ok(action: str, scope: Scope) -> bool:
        return asyncio.run(_grants_allow(grants, action, scope, tid, None))  # built-ins never touch the db

    assert role == "viewer"
    assert ok("view", Scope(None, "employee_central"))
    assert ok("export", Scope(None, "material_master"))
    assert not ok("export", Scope(None, "employee_central"))
    assert not ok("export", Scope())  # every object at once: never from a scoped grant
    assert not ok("propose", Scope(None, "employee_central"))


SYS = "11111111-1111-1111-1111-111111111111"


def _export_scopes(monkeypatch, role: str, grants: list, uid: str | None = "u1"):
    """export_scopes for a caller with users.role `role` and these grants (no database, no dev header)."""
    import asyncio
    import types
    import uuid

    from api.services import rbac

    async def _role(*_a, **_k):
        return role

    async def _grants(_db, _tid, _uid, user_role):
        return [*grants, (user_role, rbac.Scope())]

    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    monkeypatch.setattr(rbac, "_get_user_role", _role)
    monkeypatch.setattr(rbac, "user_grants", _grants)
    req = types.SimpleNamespace(state=types.SimpleNamespace(local_user_id=uid), headers={})
    tenant = types.SimpleNamespace(id=uuid.uuid4())
    return asyncio.run(rbac.export_scopes(req, tenant, None))


def test_export_scopes_tenant_wide_caller_sees_all(monkeypatch) -> None:
    from api.services.rbac import Scope, scopes_where

    assert _export_scopes(monkeypatch, "data_steward", []) == [Scope()]
    assert _export_scopes(monkeypatch, "data_steward", [], uid=None) == [Scope()]  # auth off
    p: dict = {}
    assert scopes_where([Scope()], "w.scope", "w.module", p) is None and p == {}


def test_export_scopes_scoped_caller_gets_only_its_object(monkeypatch) -> None:
    import uuid

    from api.routes.runs import run_covered
    from api.services.rbac import Scope, scopes_cover, scopes_where

    mat = Scope(uuid.UUID(SYS), "material_master")
    got = _export_scopes(monkeypatch, "viewer", [("data_enhancer", mat), ("data_capturer", Scope(None, "employee_central"))])
    assert got == [mat]  # the viewer floor and the capturer grant carry no export
    assert scopes_cover(got, SYS, "material_master")
    assert not scopes_cover(got, SYS, "employee_central")
    assert not scopes_cover(got, "22222222-2222-2222-2222-222222222222", "material_master")
    p: dict = {}
    assert scopes_where(got, "w.scope", "w.module", p) == "((w.scope = :xs_sys_0 AND w.module = :xs_mod_0))"
    assert p == {"xs_sys_0": SYS, "xs_mod_0": "material_master"}
    assert run_covered(got, {"system_id": SYS, "modules": ["material_master", "fi_gl"]}, None)
    assert not run_covered(got, {"system_id": SYS}, {"employee_central": 80})
    assert run_covered([Scope()], {}, None)
    assert scopes_where([], "w.scope", "w.module", {}) == "FALSE"  # no matching grant: an empty export


def test_export_scopes_caller_without_export_anywhere_keeps_403(monkeypatch) -> None:
    import pytest
    from fastapi import HTTPException

    from api.services.rbac import Scope

    with pytest.raises(HTTPException) as e:
        _export_scopes(monkeypatch, "viewer", [("data_capturer", Scope(None, "material_master"))])
    assert e.value.status_code == 403
