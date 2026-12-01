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
