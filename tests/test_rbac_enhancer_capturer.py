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
    that leaves the platform, is scoped. The cross-object list export has no module in its path, so it resolves to
    Scope() and only a tenant-wide grant passes it."""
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
    assert not ok("export", Scope())  # GET /objects/export, every object at once
    assert not ok("propose", Scope(None, "employee_central"))
