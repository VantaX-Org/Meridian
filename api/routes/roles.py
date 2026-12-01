"""Roles, custom-role matrices and per-user scoped grants (RBAC wave 13).

Escalation guards (every write path routes through them):
- ceiling: a caller may only grant, clone or define a permission set that is a subset
  of their own effective permissions at that scope (legacy actions AND matrix pairs);
- nobody grants, alters or approves their own access;
- admin and platform_admin are equal: only a holder of either may grant, clone or define an
  admin-equivalent role (either key, or any role holding licence/admin, i.e. manage_system).
"""

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services.api_keys import NOT_SERVICE_USER_SQL
from api.services.notifications import create_notification
from api.services.rbac import (
    _as_uuid,
    ACTIONS, BUILTIN_NAMES, LEGACY_ROLES, PERSONA_ALIAS, RESOURCES, VALID_ROLES,
    EffectivePermissions, Scope, _get_user_role, _scope_matches, actions_for, current_user_id, dev_role_override,
    effective_actions, effective_permissions, grant_diff, legacy_actions_for_pairs, permissions_for,
    recompute_users_role, require_permission,
    resource_matrix, user_grants, write_audit,
)

router = APIRouter(prefix="/api/v1", tags=["rbac"])

_LEGACY = LEGACY_ROLES
LEGACY_GRANT_DETAIL = "Legacy roles can no longer be granted. Choose a persona role or a custom role"
LAST_ADMIN_DETAIL = "This is the last active admin. Make another user an admin before changing this one."
LAST_LASTING_ADMIN_DETAIL = ("This is the last admin grant without an expiry. Give another user a lasting admin grant "
                             "before setting an expiry on this one, so the tenant cannot be left without an admin.")
_SLUG = re.compile(r"[^a-z0-9]+")
_PLATFORM_ADMIN = {"platform_admin", PERSONA_ALIAS["platform_admin"]}
_PLATFORM_PAIR = ("licence", "admin")  # manage_system: held only by admin / platform_admin


class Pair(BaseModel):
    resource: str
    action: str


class CloneRoleBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    cloned_from: str
    description: Optional[str] = None


class UpdateRoleBody(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = None


class PermissionsBody(BaseModel):
    permissions: list[Pair]


class GrantBody(BaseModel):
    role_key: str
    system_id: Optional[uuid.UUID] = None
    module: Optional[str] = None
    # The grant stops authorising at this instant and the nightly purge deletes it. None = no expiry.
    expires_at: Optional[datetime] = None


class RoleOut(BaseModel):
    key: str
    name: str
    description: Optional[str] = None
    built_in: bool
    legacy: bool = False
    cloned_from: Optional[str] = None
    updated_at: Optional[str] = None
    users: Optional[int] = None


class RoleDeleted(BaseModel):
    key: str
    status: str


class MatrixOut(BaseModel):
    key: str
    built_in: bool
    matrix: dict[str, dict[str, bool]]


class GrantOut(BaseModel):
    id: str
    role_key: str
    system_id: Optional[str] = None
    module: Optional[str] = None
    user_id: Optional[str] = None
    granted_by: Optional[str] = None
    created_at: Optional[str] = None
    expires_at: Optional[str] = None


class GrantDeleted(BaseModel):
    id: str
    status: str


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text(f"SET LOCAL app.tenant_id = '{str(tenant.id)}'"))


def _check_pairs(pairs: list[Pair]) -> set[tuple[str, str]]:
    out = {(p.resource, p.action) for p in pairs}
    bad = [p for p in out if p[0] not in RESOURCES or p[1] not in ACTIONS]
    if bad:
        raise HTTPException(status_code=422, detail=f"Unknown resource/action: {sorted(bad)[:3]}")
    return out


def _matrix_pairs(actions: set[str]) -> set[tuple[str, str]]:
    return {(r, a) for r, acts in resource_matrix(actions).items() for a, ok in acts.items() if ok}


async def _custom_role(db: AsyncSession, tenant_id: uuid.UUID, key: str) -> Optional[Row]:
    row = await db.execute(
        text("SELECT id, key, name, description, built_in, cloned_from FROM roles "
             "WHERE tenant_id = :t AND key = :k"), {"t": str(tenant_id), "k": key})
    return row.fetchone()


async def _role_pairs(db: AsyncSession, tenant_id: uuid.UUID, key: str) -> set[tuple[str, str]]:
    if key in VALID_ROLES:
        return _matrix_pairs(set(permissions_for(key)))
    role = await _custom_role(db, tenant_id, key)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    rows = await db.execute(text("SELECT resource, action FROM role_permissions WHERE role_id = :r"),
                            {"r": str(role[0])})
    return {(r[0], r[1]) for r in rows.fetchall()}


# ── Escalation guards ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Caller:
    user_id: Optional[str]
    actions: frozenset[str]
    platform_admin: bool


async def resolve_caller(db: AsyncSession, tenant: Tenant, request: Request, scope: Scope) -> Caller:
    """The acting user's effective legacy actions at `scope` (users.role + covering grants)."""
    role = await _get_user_role(tenant, db, request)
    uid = current_user_id(request)
    grant_uid = None if dev_role_override(request) else uid  # dev header: role only, as require_permission
    keys = {k for k, s in await user_grants(db, tenant.id, grant_uid, role) if s == Scope()}
    actions = await effective_actions(db, tenant.id, grant_uid, role, scope)
    return Caller(uid, frozenset(actions), bool(keys & _PLATFORM_ADMIN))


def _forbid_above(caller: Caller, actions: set[str], pairs: set[tuple[str, str]],
                  role_key: Optional[str] = None) -> None:
    if (role_key in _PLATFORM_ADMIN or _PLATFORM_PAIR in pairs) and not caller.platform_admin:
        raise HTTPException(status_code=403, detail="Only an admin or platform admin may grant admin rights")
    if caller.platform_admin:  # holds every action (rbac.ALL_ACTIONS), so no role or matrix cell sits above it
        return
    if not (actions <= caller.actions and pairs <= _matrix_pairs(set(caller.actions))):
        raise HTTPException(status_code=403, detail="Exceeds your own permissions")


async def enforce_ceiling(db: AsyncSession, tenant_id: uuid.UUID, caller: Caller, role_key: str) -> None:
    """403 unless `caller` may hand out (or take back) `role_key`."""
    _forbid_above(caller, await actions_for(role_key, tenant_id, db), await _role_pairs(db, tenant_id, role_key),
                  role_key)


def forbid_self(caller: Caller, user_id: str | uuid.UUID) -> None:
    """Compared as UUIDs: Postgres casts text to uuid case-insensitively, so string equality is not enough."""
    me = _as_uuid(caller.user_id)
    if me and me == _as_uuid(str(user_id)):
        raise HTTPException(status_code=403, detail="You cannot change your own access")


async def guard_user_access_change(db: AsyncSession, tenant: Tenant, request: Request,
                                   user_id: uuid.UUID) -> None:
    """Deactivate, reactivate or delete a user: not yourself, and only if every role the user holds
    (users.role and each grant, at its scope) sits under the caller's own permissions."""
    row = (await db.execute(text("SELECT role FROM users WHERE id = :u AND tenant_id = :t"),
                            {"u": str(user_id), "t": str(tenant.id)})).fetchone()
    if not row:
        return  # caller's own 404 path
    caller = await resolve_caller(db, tenant, request, Scope())
    forbid_self(caller, user_id)
    await enforce_ceiling(db, tenant.id, caller, row[0])
    grants = await db.execute(text("SELECT DISTINCT role_key, system_id, module FROM user_role_scopes "
                                   "WHERE tenant_id = :t AND user_id = :u"),
                              {"t": str(tenant.id), "u": str(user_id)})
    for key, system_id, module in grants.fetchall():
        at = caller if system_id is None and module is None else \
            await resolve_caller(db, tenant, request, Scope(system_id, module))
        await enforce_ceiling(db, tenant.id, at, key)


async def lock_admin_rows(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Lock every active admin's users row (FOR UPDATE, in id order) before a last-admin count.

    Two concurrent revokes/demotions/deactivations of different admins each lock the same rows, so
    the second waits for the first to commit; its count, a later statement, then sees the committed
    change (READ COMMITTED takes a new snapshot per statement) and refuses to remove the last admin.
    Every path that can take an admin away (grant revoke, deactivate, delete) holds these locks."""
    await db.execute(text(
        "SELECT u.id FROM users u WHERE u.tenant_id = :t AND u.is_active AND (u.role = ANY(:keys) OR EXISTS ("
        "SELECT 1 FROM user_role_scopes g WHERE g.tenant_id = u.tenant_id AND g.user_id = u.id "
        "AND g.system_id IS NULL AND g.module IS NULL AND g.role_key = ANY(:keys) "
        "AND (g.expires_at IS NULL OR g.expires_at > now()))) "
        "ORDER BY u.id FOR UPDATE OF u"),
        {"t": str(tenant_id), "keys": sorted(_PLATFORM_ADMIN)})


async def forbid_last_admin_grant(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID,
                                  grant_id: uuid.UUID, role_key: str, *, lasting: bool = False) -> None:
    """409 when revoking this unscoped admin/platform_admin grant leaves the tenant without an active admin.

    users.role is derived from grants, so an admin is an active user holding an unscoped grant of either
    key; the grant being revoked no longer counts. Revoking from an inactive user takes no admin away.
    lasting=True (setting an expiry on the grant): only other grants with no expiry count, since an expiring
    grant would leave the tenant without an admin once every expiry passes."""
    if role_key not in _PLATFORM_ADMIN:
        return
    await lock_admin_rows(db, tenant_id)
    active = (await db.execute(text("SELECT is_active FROM users WHERE id = :u AND tenant_id = :t"),
                               {"u": str(user_id), "t": str(tenant_id)})).scalar()
    if not active:
        return
    left = (await db.execute(text(
        "SELECT count(*) FROM user_role_scopes g JOIN users u ON u.id = g.user_id AND u.tenant_id = g.tenant_id "
        "WHERE g.tenant_id = :t AND g.id <> :g AND g.system_id IS NULL AND g.module IS NULL "
        "AND g.role_key = ANY(:keys) AND u.is_active AND (g.expires_at IS NULL"
        + ("" if lasting else " OR g.expires_at > now()") + ")"),
        {"t": str(tenant_id), "g": str(grant_id), "keys": sorted(_PLATFORM_ADMIN)})).scalar()
    if not left:
        raise HTTPException(status_code=409, detail=LAST_LASTING_ADMIN_DETAIL if lasting else LAST_ADMIN_DETAIL)


async def insert_grant(db: AsyncSession, tenant: Tenant, request: Request, user_id: str, role_key: str,
                       system_id: Optional[uuid.UUID], module: Optional[str],
                       expires_at: Optional[datetime] = None, *, delegated: bool = False) -> GrantOut:
    """Validate, guard and insert one grant (idempotent; a repeat sets the latest expiry), then re-derive
    users.role; caller commits."""
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=422, detail="The expiry must be in the future")
    if role_key in _LEGACY:
        raise HTTPException(status_code=422, detail=LEGACY_GRANT_DETAIL)
    if role_key not in VALID_ROLES and not await _custom_role(db, tenant.id, role_key):
        raise HTTPException(status_code=400, detail=f"Invalid role: {role_key}")
    if not (await db.execute(text("SELECT 1 FROM users WHERE id = :u AND tenant_id = :t"),
                             {"u": user_id, "t": str(tenant.id)})).fetchone():
        raise HTTPException(status_code=404, detail="User not found")
    if system_id and not (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                                           {"s": str(system_id), "t": str(tenant.id)})).fetchone():
        raise HTTPException(status_code=404, detail="System not found")
    caller = await resolve_caller(db, tenant, request, Scope(system_id, module))
    forbid_self(caller, user_id)
    if not delegated:  # team route checked DELEGATES at this scope instead
        await enforce_ceiling(db, tenant.id, caller, role_key)
    params = {"t": str(tenant.id), "u": user_id, "k": role_key,
              "s": str(system_id) if system_id else None, "m": module, "x": expires_at}
    existing = await db.execute(
        text("SELECT id FROM user_role_scopes WHERE tenant_id = :t AND user_id = :u AND role_key = :k "
             "AND system_id IS NOT DISTINCT FROM CAST(:s AS uuid) AND module IS NOT DISTINCT FROM :m"), params)
    row = existing.fetchone()
    if row:
        gid = row[0]
        if expires_at is not None and system_id is None and module is None:
            # A repeat grant that adds an expiry must not time out the tenant's last lasting admin.
            await forbid_last_admin_grant(db, tenant.id, uuid.UUID(user_id), gid, role_key, lasting=True)
        await db.execute(text("UPDATE user_role_scopes SET expires_at = :x WHERE id = :g AND tenant_id = :t"),
                         {"x": expires_at, "g": str(gid), "t": str(tenant.id)})
    else:
        ins = await db.execute(
            text("INSERT INTO user_role_scopes (tenant_id, user_id, role_key, system_id, module, granted_by, "
                 "expires_at) VALUES (:t, :u, :k, CAST(:s AS uuid), :m, :g, :x) RETURNING id"),
            {**params, "g": caller.user_id})
        gid = ins.scalar_one()
    await recompute_users_role(db, tenant.id, user_id)
    return GrantOut(id=str(gid), user_id=user_id, role_key=role_key, system_id=params["s"], module=module,
                    expires_at=expires_at.isoformat() if expires_at else None)


# ── Telling the person ──────────────────────────────────────────────────────


async def held_role_names(db: AsyncSession, tenant_id: uuid.UUID, user_id: str) -> list[str]:
    """Names of the roles a user holds now (unexpired grants), once each, in grant order."""
    rows = await db.execute(
        text("SELECT g.role_key, r.name FROM user_role_scopes g LEFT JOIN roles r ON r.tenant_id = g.tenant_id "
             "AND r.key = g.role_key WHERE g.tenant_id = :t AND g.user_id = :u "
             "AND (g.expires_at IS NULL OR g.expires_at > now()) ORDER BY g.created_at, g.role_key"),
        {"t": str(tenant_id), "u": user_id})
    return list(dict.fromkeys(name or BUILTIN_NAMES.get(key, key) for key, name in rows.fetchall()))


async def notify_roles_changed(db: AsyncSession, tenant_id: uuid.UUID, user_id: str, before: list[str]) -> None:
    """In-app notification (type role_change) to the person whose grants just changed, naming the roles before
    and now; nothing when the set of names did not change. The web app reads "Now: ..." to tell them to reload.
    Caller commits."""
    after = await held_role_names(db, tenant_id, user_id)
    if after == before:
        return
    body = f"Before: {', '.join(before) or 'none'}. Now: {', '.join(after) or 'none'}."
    await create_notification(str(tenant_id), user_id, "role_change", "Your access changed", body, None, db)


# ── Roles ────────────────────────────────────────────────────────────────────


@router.get("/roles", dependencies=[Depends(require_permission("manage_users", resource="users"))])
async def list_roles(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> list[RoleOut]:
    await _rls(db, tenant)
    counts: dict[str, int] = {r[0]: r[1] for r in (await db.execute(
        text("SELECT role_key, COUNT(DISTINCT user_id) FROM user_role_scopes WHERE tenant_id = :t "
             "GROUP BY role_key"), {"t": str(tenant.id)})).fetchall()}
    out = [RoleOut(key=k, name=BUILTIN_NAMES.get(k, k), built_in=True, legacy=k in _LEGACY,
                   users=counts.get(k, 0)) for k in sorted(VALID_ROLES)]
    for r in (await db.execute(
            text("SELECT key, name, description, cloned_from, updated_at FROM roles WHERE tenant_id = :t "
                 "ORDER BY key"), {"t": str(tenant.id)})).fetchall():
        updated: datetime = r[4]
        out.append(RoleOut(key=r[0], name=r[1], description=r[2], built_in=False, cloned_from=r[3],
                           updated_at=updated.isoformat(), users=counts.get(r[0], 0)))
    return out


@router.post("/roles", status_code=201, dependencies=[Depends(require_permission("manage_users"))])
async def clone_role(body: CloneRoleBody, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)) -> RoleOut:
    await _rls(db, tenant)
    slug = _SLUG.sub("-", body.name.lower()).strip("-")
    if not slug:
        raise HTTPException(status_code=422, detail="Name must contain letters or digits")
    key = f"custom:{slug}"
    if key in VALID_ROLES or await _custom_role(db, tenant.id, key):
        raise HTTPException(status_code=409, detail="A role with this key already exists")
    pairs = await _role_pairs(db, tenant.id, body.cloned_from)
    caller = await resolve_caller(db, tenant, request, Scope())
    _forbid_above(caller, await actions_for(body.cloned_from, tenant.id, db), pairs, body.cloned_from)
    row = await db.execute(
        text("INSERT INTO roles (tenant_id, key, name, description, built_in, cloned_from, created_by) "
             "VALUES (:t, :k, :n, :d, false, :c, :u) RETURNING id"),
        {"t": str(tenant.id), "k": key, "n": body.name, "d": body.description, "c": body.cloned_from,
         "u": caller.user_id})
    rid = row.scalar_one()
    for res, act in sorted(pairs):
        await db.execute(text("INSERT INTO role_permissions (role_id, resource, action) VALUES (:r, :x, :a)"),
                         {"r": str(rid), "x": res, "a": act})
    out = RoleOut(key=key, name=body.name, description=body.description, built_in=False,
                  cloned_from=body.cloned_from)
    await write_audit(db, tenant.id, request, "role.create", "role", key, None,
                      {**out.model_dump(exclude_none=True), "permissions": sorted(map(list, pairs))})
    await db.commit()
    return out


async def _guard_custom_role(db: AsyncSession, tenant: Tenant, request: Request, key: str) -> Caller:
    """Changing or removing a custom role changes every holder: its current set must sit under the caller."""
    caller = await resolve_caller(db, tenant, request, Scope())
    current = await _role_pairs(db, tenant.id, key)
    _forbid_above(caller, legacy_actions_for_pairs(current), current, key)
    return caller


@router.put("/roles/{key}", dependencies=[Depends(require_permission("manage_users"))])
async def update_role(key: str, body: UpdateRoleBody, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> RoleOut:
    await _rls(db, tenant)
    role = await _custom_role(db, tenant.id, key)
    if not role:
        raise HTTPException(status_code=404, detail="Custom role not found")
    await _guard_custom_role(db, tenant, request, key)
    before = {"name": role[2], "description": role[3]}
    after = {"name": body.name or role[2],
             "description": body.description if body.description is not None else role[3]}
    await db.execute(text("UPDATE roles SET name = :n, description = :d, updated_at = now() "
                          "WHERE id = :i AND tenant_id = :t"),
                     {"n": after["name"], "d": after["description"], "i": str(role[0]), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "role.update", "role", key, before, after)
    await db.commit()
    return RoleOut(key=key, name=after["name"], description=after["description"], built_in=False)


@router.delete("/roles/{key}", dependencies=[Depends(require_permission("manage_users"))])
async def delete_role(key: str, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> RoleDeleted:
    await _rls(db, tenant)
    role = await _custom_role(db, tenant.id, key)
    if not role:
        raise HTTPException(status_code=404, detail="Custom role not found")
    await _guard_custom_role(db, tenant, request, key)
    in_use = (await db.execute(
        text("SELECT (SELECT COUNT(*) FROM user_role_scopes WHERE tenant_id = :t AND role_key = :k) + "
             "(SELECT COUNT(*) FROM users WHERE tenant_id = :t AND role = :k)"),
        {"t": str(tenant.id), "k": key})).scalar_one()
    if in_use:
        raise HTTPException(status_code=409, detail="Role is still held by users")
    before = {"name": role[2], "permissions": sorted(map(list, await _role_pairs(db, tenant.id, key)))}
    await db.execute(text("DELETE FROM roles WHERE id = :i AND tenant_id = :t"),
                     {"i": str(role[0]), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "role.delete", "role", key, before, None)
    await db.commit()
    return RoleDeleted(key=key, status="deleted")


def _matrix(pairs: set[tuple[str, str]]) -> dict[str, dict[str, bool]]:
    return {r: {a: (r, a) in pairs for a in ACTIONS} for r in RESOURCES}


@router.get("/roles/{key}/permissions", dependencies=[Depends(require_permission("manage_users"))])
async def get_role_permissions(key: str, db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant)) -> MatrixOut:
    await _rls(db, tenant)
    return MatrixOut(key=key, built_in=key in VALID_ROLES, matrix=_matrix(await _role_pairs(db, tenant.id, key)))


@router.put("/roles/{key}/permissions", dependencies=[Depends(require_permission("manage_users"))])
async def put_role_permissions(key: str, body: PermissionsBody, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> MatrixOut:
    """Replace a custom role's matrix. Built-ins are read-only (clone first)."""
    await _rls(db, tenant)
    if key in VALID_ROLES:
        raise HTTPException(status_code=409, detail="Built-in roles are read-only; clone to edit")
    role = await _custom_role(db, tenant.id, key)
    if not role:
        raise HTTPException(status_code=404, detail="Custom role not found")
    new = _check_pairs(body.permissions)
    caller = await _guard_custom_role(db, tenant, request, key)  # no stripping a role held above the caller
    _forbid_above(caller, legacy_actions_for_pairs(new), new)
    before = await _role_pairs(db, tenant.id, key)
    await db.execute(text("DELETE FROM role_permissions WHERE role_id = :r"), {"r": str(role[0])})
    for res, act in sorted(new):
        await db.execute(text("INSERT INTO role_permissions (role_id, resource, action) VALUES (:r, :x, :a)"),
                         {"r": str(role[0]), "x": res, "a": act})
    await db.execute(text("UPDATE roles SET updated_at = now() WHERE id = :i AND tenant_id = :t"),
                     {"i": str(role[0]), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "role.update", "role", key,
                      {"permissions": sorted(map(list, before))}, {"permissions": sorted(map(list, new))})
    await db.commit()
    return MatrixOut(key=key, built_in=False, matrix=_matrix(new))


# ── Grants ───────────────────────────────────────────────────────────────────


@router.get("/users/{user_id}/grants", dependencies=[Depends(require_permission("manage_users"))])
async def list_grants(user_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> list[GrantOut]:
    await _rls(db, tenant)
    rows = await db.execute(
        text("SELECT id, role_key, system_id, module, granted_by, created_at, expires_at FROM user_role_scopes "
             "WHERE tenant_id = :t AND user_id = :u ORDER BY created_at"),
        {"t": str(tenant.id), "u": str(user_id)})
    return [GrantOut(id=str(r[0]), role_key=r[1], system_id=str(r[2]) if r[2] else None, module=r[3],
                     granted_by=str(r[4]) if r[4] else None, created_at=r[5].isoformat(),
                     expires_at=r[6].isoformat() if r[6] else None)
            for r in rows.fetchall()]


@router.post("/users/{user_id}/grants", status_code=201,
             dependencies=[Depends(require_permission("manage_users"))])
async def add_grant(user_id: uuid.UUID, body: GrantBody, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> GrantOut:
    await _rls(db, tenant)
    before = await held_role_names(db, tenant.id, str(user_id))
    out = await insert_grant(db, tenant, request, str(user_id), body.role_key, body.system_id, body.module,
                             body.expires_at)
    await notify_roles_changed(db, tenant.id, str(user_id), before)
    await write_audit(db, tenant.id, request, "grant.create", "user", str(user_id), None, out.model_dump())
    await db.commit()
    return out


@router.delete("/users/{user_id}/grants/{grant_id}", dependencies=[Depends(require_permission("manage_users"))])
async def delete_grant(user_id: uuid.UUID, grant_id: uuid.UUID, request: Request,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> GrantDeleted:
    await _rls(db, tenant)
    found = (await db.execute(
        text("SELECT s.role_key, s.system_id, s.module, u.role FROM user_role_scopes s "
             "JOIN users u ON u.id = s.user_id AND u.tenant_id = s.tenant_id "
             "WHERE s.id = :g AND s.user_id = :u AND s.tenant_id = :t"),
        {"g": str(grant_id), "u": str(user_id), "t": str(tenant.id)})).fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="Grant not found")
    key, system_id, module, _users_role = found
    caller = await resolve_caller(db, tenant, request, Scope(system_id, module))
    forbid_self(caller, str(user_id))
    if system_id is None and module is None:
        await forbid_last_admin_grant(db, tenant.id, user_id, grant_id, key)
    await enforce_ceiling(db, tenant.id, caller, key)
    before = await held_role_names(db, tenant.id, str(user_id))
    await db.execute(text("DELETE FROM user_role_scopes WHERE id = :g AND tenant_id = :t"),
                     {"g": str(grant_id), "t": str(tenant.id)})
    # users.role is derived from the unscoped grants: re-derive it so the revoked role stops counting.
    await recompute_users_role(db, tenant.id, user_id)
    await notify_roles_changed(db, tenant.id, str(user_id), before)
    await write_audit(db, tenant.id, request, "grant.delete", "user", str(user_id),
                      {"role_key": key, "system_id": str(system_id) if system_id else None, "module": module},
                      None)
    await db.commit()
    return GrantDeleted(id=str(grant_id), status="deleted")


# ── Team delegation: steward > enhancer > capturer ──────────────────────────
# A data steward hands out enhancer/capturer, an enhancer hands out capturer, only on objects (module scope)
# the delegator holds; no manage_users needed. Fixed map, not the action ceiling: a capturer holds mdm.write,
# which an enhancer does not, yet the owner wants enhancers to staff their own capturers (2026-12-01).
DELEGATES: dict[str, frozenset[str]] = {
    "data_steward": frozenset({"data_enhancer", "data_capturer"}),
    "steward": frozenset({"data_enhancer", "data_capturer"}),
    "data_enhancer": frozenset({"data_capturer"}),
}


def delegable(grants: list[tuple[str, Scope]], scope: Scope) -> set[str]:
    """Role keys a holder of `grants` may hand out at `scope` (a grant covers the scope or not at all)."""
    return {k for role, s in grants if _scope_matches(s, scope) for k in DELEGATES.get(role, ())}


async def _caller_grants(db: AsyncSession, tenant: Tenant, request: Request) -> list[tuple[str, Scope]]:
    role = await _get_user_role(tenant, db, request)
    uid = None if dev_role_override(request) else current_user_id(request)
    return await user_grants(db, tenant.id, uid, role)


class TeamGrantBody(BaseModel):
    user_id: uuid.UUID
    role_key: str
    module: str = Field(min_length=1)
    system_id: Optional[uuid.UUID] = None
    expires_at: Optional[datetime] = None


class TeamMember(BaseModel):
    grant_id: str
    user_id: str
    email: Optional[str]
    name: Optional[str]
    role_key: str
    system_id: Optional[str]
    module: str
    granted_by: Optional[str]
    expires_at: Optional[str]


@router.get("/team", dependencies=[Depends(require_permission("view"))])
async def list_team(request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> list[TeamMember]:
    """Enhancer and capturer grants on objects the caller may delegate on."""
    await _rls(db, tenant)
    mine = await _caller_grants(db, tenant, request)
    rows = (await db.execute(text(
        "SELECT g.id, g.user_id, u.email, u.name, g.role_key, g.system_id, g.module, g.granted_by, g.expires_at "
        "FROM user_role_scopes g JOIN users u ON u.id = g.user_id AND u.tenant_id = g.tenant_id "
        "WHERE g.tenant_id = :t AND g.module IS NOT NULL AND g.role_key = ANY(:keys) ORDER BY g.module, u.email"),
        {"t": str(tenant.id), "keys": ["data_enhancer", "data_capturer"]})).fetchall()
    return [TeamMember(grant_id=str(r[0]), user_id=str(r[1]), email=r[2], name=r[3], role_key=r[4],
                       system_id=str(r[5]) if r[5] else None, module=r[6],
                       granted_by=str(r[7]) if r[7] else None, expires_at=r[8].isoformat() if r[8] else None)
            for r in rows if r[4] in delegable(mine, Scope(r[5], r[6]))]


def team_scopes(grants: list[tuple[str, Scope]]) -> list[dict]:
    """Where the caller may delegate and which roles: one entry per delegating grant, merged by scope.
    module None means every object (an unscoped steward); the picker then lists all objects."""
    out: dict[tuple, set[str]] = {}
    for role, s in grants:
        if role in DELEGATES:
            out.setdefault((s.system_id, s.module), set()).update(DELEGATES[role])
    return [{"system_id": str(sid) if sid else None, "module": mod, "roles": sorted(roles)}
            for (sid, mod), roles in sorted(out.items(), key=lambda kv: (kv[0][1] or "", str(kv[0][0] or "")))]


@router.get("/team/options", dependencies=[Depends(require_permission("view"))])
async def team_options(request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)) -> dict:
    """What the My team form offers: the caller's delegable scopes and the people they may add.
    People are listed only to a caller who can delegate somewhere, so a capturer learns nothing new."""
    await _rls(db, tenant)
    scopes = team_scopes(await _caller_grants(db, tenant, request))
    people: list[dict] = []
    if scopes:
        rows = await db.execute(text(
            f"SELECT id, name, email FROM users WHERE tenant_id = :t AND is_active "
            f"AND {NOT_SERVICE_USER_SQL.format(col='email')} ORDER BY name, email"), {"t": str(tenant.id)})
        people = [{"id": str(r[0]), "name": r[1], "email": r[2]} for r in rows.fetchall()]
    return {"scopes": scopes, "people": people}


@router.post("/team/grants", status_code=201, dependencies=[Depends(require_permission("view"))])
async def add_team_grant(body: TeamGrantBody, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> GrantOut:
    await _rls(db, tenant)
    if body.role_key not in delegable(await _caller_grants(db, tenant, request), Scope(body.system_id, body.module)):
        raise HTTPException(status_code=403, detail="You can only add people below you on objects you look after")
    uid = str(body.user_id)
    before = await held_role_names(db, tenant.id, uid)
    out = await insert_grant(db, tenant, request, uid, body.role_key, body.system_id, body.module,
                             body.expires_at, delegated=True)
    await notify_roles_changed(db, tenant.id, uid, before)
    await write_audit(db, tenant.id, request, "grant.delegate", "user", uid, None, out.model_dump())
    await db.commit()
    return out


@router.delete("/team/grants/{grant_id}", dependencies=[Depends(require_permission("view"))])
async def delete_team_grant(grant_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)) -> GrantDeleted:
    await _rls(db, tenant)
    found = (await db.execute(text(
        "SELECT user_id, role_key, system_id, module FROM user_role_scopes WHERE id = :g AND tenant_id = :t"),
        {"g": str(grant_id), "t": str(tenant.id)})).fetchone()
    if not found:
        raise HTTPException(status_code=404, detail="Grant not found")
    user_id, key, system_id, module = found
    if module is None or key not in delegable(await _caller_grants(db, tenant, request), Scope(system_id, module)):
        raise HTTPException(status_code=403, detail="You can only remove people below you on objects you look after")
    caller = await resolve_caller(db, tenant, request, Scope(system_id, module))
    forbid_self(caller, str(user_id))
    before = await held_role_names(db, tenant.id, str(user_id))
    await db.execute(text("DELETE FROM user_role_scopes WHERE id = :g AND tenant_id = :t"),
                     {"g": str(grant_id), "t": str(tenant.id)})
    await recompute_users_role(db, tenant.id, user_id)
    await notify_roles_changed(db, tenant.id, str(user_id), before)
    await write_audit(db, tenant.id, request, "grant.undelegate", "user", str(user_id),
                      {"role_key": key, "system_id": str(system_id) if system_id else None, "module": module}, None)
    await db.commit()
    return GrantDeleted(id=str(grant_id), status="deleted")


class ConvertBody(BaseModel):
    confirm: bool = False


class ConvertOut(BaseModel):
    converted: list[str]            # always empty: a conversion creates no grant
    skipped: list[str]              # approve=true entries dropped: the role already decides approve
    kept: list[str]                 # explicit denials: a grant cannot express them, so they stay in JSONB
    cleared: bool                   # users.permissions set to NULL (only on confirm, nothing left)
    confirmed: bool


@router.post("/users/{user_id}/object-approvals/convert",
             dependencies=[Depends(require_permission("manage_users"))])
async def convert_object_approvals(user_id: uuid.UUID, body: ConvertBody, request: Request,
                                   db: AsyncSession = Depends(get_db),
                                   tenant: Tenant = Depends(get_tenant)) -> ConvertOut:
    """Legacy users.permissions JSONB cleanup (rbac.md §3.4 step 4), never widening (§3.2).
    Creates no grant. approve=true confers nothing the user's role does not already decide, so those
    entries are dropped and reported as `skipped`. approve=false is a denial a grant cannot express, so
    it stays. Without `confirm` it only previews; with nothing to drop, confirm writes nothing."""
    await _rls(db, tenant)
    row = (await db.execute(text("SELECT permissions FROM users WHERE id = :u AND tenant_id = :t FOR UPDATE"),
                            {"u": str(user_id), "t": str(tenant.id)})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    if row[0] is not None and not isinstance(row[0], dict):
        raise HTTPException(status_code=422, detail="users.permissions is not an object; fix it by hand")
    perms: dict[str, object] = row[0] or {}
    dropped = sorted(k for k, v in perms.items() if isinstance(v, dict) and v.get("approve", True))
    keep = {k: v for k, v in perms.items() if k not in dropped}
    out = ConvertOut(converted=[], skipped=dropped, kept=sorted(keep), cleared=False, confirmed=body.confirm)
    if not body.confirm or not dropped:
        return out
    caller = await resolve_caller(db, tenant, request, Scope())
    forbid_self(caller, user_id)
    out.cleared = not keep
    await db.execute(text("UPDATE users SET permissions = CAST(:p AS jsonb) WHERE id = :u AND tenant_id = :t"),
                     {"p": None if out.cleared else json.dumps(keep), "u": str(user_id), "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "grant.create", "user", str(user_id), {"permissions": perms},
                      {"dropped": dropped, "kept": sorted(keep)})
    await db.commit()
    return out


@router.get("/users/{user_id}/effective", dependencies=[Depends(require_permission("view"))], response_model=None)
async def user_effective(user_id: uuid.UUID, request: Request, system_id: Optional[uuid.UUID] = None,
                         module: Optional[str] = None, with_grant: Optional[str] = None,
                         db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> EffectivePermissions | dict[str, object]:
    """Same shape as /me/permissions. manage_users, or the user themself.

    With `with_grant=<role key>` (manage_users only; `system_id`/`module` are then the proposed grant's
    scope) it previews that grant without writing it: {before, after, diff} where `after` is `before` plus
    the grant and `diff` is rbac.grant_diff(before, after): added_actions, added_pairs, widened_scopes."""
    caller = await resolve_caller(db, tenant, request, Scope())
    if "manage_users" not in caller.actions and (with_grant or _as_uuid(caller.user_id) != user_id):
        raise HTTPException(status_code=403, detail="Not permitted")
    await _rls(db, tenant)
    row = (await db.execute(text("SELECT role FROM users WHERE id = :u AND tenant_id = :t"),
                            {"u": str(user_id), "t": str(tenant.id)})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    if with_grant is None:
        return await effective_permissions(db, tenant.id, str(user_id), row[0], system_id, module,
                                           narrowed=system_id is not None or module is not None)
    if with_grant in _LEGACY:
        raise HTTPException(status_code=422, detail=LEGACY_GRANT_DETAIL)
    if with_grant not in VALID_ROLES and not await _custom_role(db, tenant.id, with_grant):
        raise HTTPException(status_code=404, detail="Role not found")
    before = await effective_permissions(db, tenant.id, str(user_id), row[0])
    after = await effective_permissions(db, tenant.id, str(user_id), row[0],
                                        extra=[(with_grant, Scope(system_id, module))])
    return {"before": before, "after": after, "diff": grant_diff(before, after)}


class MatrixRole(BaseModel):
    key: str
    name: str
    built_in: bool
    legacy: bool = False
    matrix: dict[str, dict[str, bool]]
    legacy_actions: list[str]


class RolesMatrixOut(BaseModel):
    resources: list[str]
    actions: list[str]
    roles: list[MatrixRole]


@router.get("/roles/matrix", dependencies=[Depends(require_permission("manage_users"))])
async def roles_matrix(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> RolesMatrixOut:
    """Every built-in and custom role against RESOURCES x ACTIONS, plus the legacy action strings it implies."""
    await _rls(db, tenant)
    roles = [MatrixRole(key=k, name=BUILTIN_NAMES.get(k, k), built_in=True, legacy=k in _LEGACY,
                        matrix=resource_matrix(set(permissions_for(k))), legacy_actions=permissions_for(k))
             for k in sorted(VALID_ROLES)]
    custom = (await db.execute(text(
        "SELECT r.key, r.name, rp.resource, rp.action FROM roles r LEFT JOIN role_permissions rp ON rp.role_id = r.id "
        "WHERE r.tenant_id = :t ORDER BY r.key"), {"t": str(tenant.id)})).fetchall()
    pairs: dict[str, set[tuple[str, str]]] = {}
    names: dict[str, str] = {}
    for key, name, res, act in custom:
        names[key] = name
        pairs.setdefault(key, set())
        if res:
            pairs[key].add((res, act))
    roles += [MatrixRole(key=k, name=names[k], built_in=False, matrix=_matrix(p),
                         legacy_actions=sorted(legacy_actions_for_pairs(p))) for k, p in sorted(pairs.items())]
    return RolesMatrixOut(resources=list(RESOURCES), actions=list(ACTIONS), roles=roles)
