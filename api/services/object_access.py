"""Object access: which objects (modules) a signed-in user may see.

An administrator (admin or platform_admin, through users.role or an unscoped grant) sees every object. Anyone else
sees only the objects assigned to them: a steward assignment (as steward or deputy, any slice) or a module-scoped
role grant (the analyst object assignment, made on the admin Users screen). A user with neither sees no object.

A manager (manager, programme_lead) or auditor additionally READS every object except HR data: SuccessFactors
(category "successfactors" in the rule catalogue) and ECC HCM ("hcm"). HR data stays with the users assigned to it
(owner decision 2026-12-04).
That read is view only: write actions (anything outside rbac's read actions) need an assigned object, see
write_denied, which rbac.require_permission and require_scope call.

ObjectScopeMiddleware is the one choke point. On every /api/ request of a scoped user it
  * answers 403 when the path, the query or a JSON body names an object outside the user's set
    (a module id, a "module:..." record key, or a rule check id, which belongs to exactly one object);
  * narrows request.state.licensed_modules to the user's set, so routes that list objects list only theirs;
  * filters JSON answers: drops list items and dict keys that belong to another object, narrows "modules" lists,
    and answers 403 for a single resource that belongs to another object;
  * refuses a file download (any non-JSON answer with a Content-Disposition) unless the request names one of the
    user's objects or the route filtered its rows to the caller's export scopes (rbac.export_scopes).
"""
from __future__ import annotations

import json
import time
import uuid
from functools import lru_cache
from typing import Any, Optional

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse

# Keys that name the object a JSON item belongs to.
_ITEM_KEYS = ("module", "object_type", "domain", "object", "module_id", "module_name")
# Query parameters that name an object.
_QUERY_KEYS = _ITEM_KEYS + ("modules",)
_ADMIN_ROLES = ("admin", "platform_admin")
# Read every object but SuccessFactors without an assignment (rbac role keys; programme_lead is the manager persona).
_READER_ROLES = ("manager", "programme_lead", "auditor")
_TTL_S = 10.0
_MAX_BODY = 1 << 20

# ponytail: a per-process TTL cache keyed by (tenant, user); an assignment change applies within _TTL_S seconds
# (no invalidation hook). Move to a shared cache with explicit invalidation if seconds matter.
_cache: dict[tuple[str, str], tuple[float, Optional[tuple[frozenset[str], frozenset[str]]]]] = {}


@lru_cache(maxsize=1)
def known_modules() -> frozenset[str]:
    from api.services.tenant_seed import rule_catalogue

    return frozenset(r["module"] for r in rule_catalogue())


@lru_cache(maxsize=1)
def sf_modules() -> frozenset[str]:
    """The HR objects (SuccessFactors plus ECC HCM): never readable through the manager/auditor role, only by
    assignment."""
    from api.services.tenant_seed import rule_catalogue

    return frozenset(r["module"] for r in rule_catalogue() if r["category"] == "successfactors") | {"hcm"}


@lru_cache(maxsize=1)
def _check_modules() -> dict[str, str]:
    """Rule check id -> its object (every check id belongs to exactly one object)."""
    from api.services.tenant_seed import rule_catalogue

    return {r["rid"]: r["module"] for r in rule_catalogue()}


def module_of(value: object) -> Optional[str]:
    """The object a path segment or parameter value names: a module id, a "module:..." record key or a check id."""
    if not isinstance(value, str) or not value:
        return None
    if value in known_modules():
        return value
    head = value.split(":", 1)[0]
    if head != value and head in known_modules():
        return head
    return _check_modules().get(value)


async def allowed_modules(tenant_id: str, user_id: str) -> Optional[frozenset[str]]:
    """None for an administrator (every object), else the set of objects the user may read (maybe empty).

    None too for a user row that does not exist: LocalAuthMiddleware already refuses a session of an unknown
    user, so this only happens in route tests that stub authentication."""
    acc = await access_sets(tenant_id, user_id)
    return None if acc is None else acc[0]


async def access_sets(tenant_id: str, user_id: str) -> Optional[tuple[frozenset[str], frozenset[str]]]:
    """None for an administrator, else (read, write): write is the assigned objects; read adds every object but
    SuccessFactors for a manager or auditor (users.role or an unscoped grant)."""
    key = (tenant_id, user_id)
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    from api.deps import async_session_factory

    p = {"t": tenant_id, "u": user_id, "admin": list(_ADMIN_ROLES), "reader": list(_READER_ROLES)}
    has_role = ("(u.role = ANY(:{k}) OR EXISTS (SELECT 1 FROM user_role_scopes g WHERE g.tenant_id = u.tenant_id "
                "AND g.user_id = u.id AND g.system_id IS NULL AND g.module IS NULL AND g.role_key = ANY(:{k}) "
                "AND (g.expires_at IS NULL OR g.expires_at > now())))")
    out: Optional[tuple[frozenset[str], frozenset[str]]]
    async with async_session_factory() as db, db.begin():
        await db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
        row = (await db.execute(text(
            f"SELECT {has_role.format(k='admin')}, {has_role.format(k='reader')} "
            "FROM users u WHERE u.id = :u AND u.tenant_id = :t"), p)).fetchone()
        if row is None or row[0]:
            out = None
        else:
            mods = (await db.execute(text(
                "SELECT module FROM steward_assignments WHERE tenant_id = :t "
                "AND (steward_user_id = :u OR deputy_user_id = :u) "
                "UNION SELECT module FROM user_role_scopes WHERE tenant_id = :t AND user_id = :u "
                "AND module IS NOT NULL AND (expires_at IS NULL OR expires_at > now())"), p)).fetchall()
            write = frozenset(m[0] for m in mods if m[0])
            out = ((known_modules() - sf_modules()) | write if row[1] else write, write)
    _cache[key] = (now + _TTL_S, out)
    return out


def write_denied(request: Request, action: str, module: Optional[str] = None) -> bool:
    """True when a write `action` touches an object the caller only reads (a manager or auditor's unassigned
    object), or when a caller who reads without any assignment tries any write at all."""
    from api.services.rbac import READ_ACTIONS

    write = getattr(request.state, "object_write_scope", None)
    if write is None or action in READ_ACTIONS:
        return False
    if not write and getattr(request.state, "object_scope", None):
        return True
    named = list(getattr(request.state, "object_named", ())) + ([module] if module else [])
    return any(m not in write for m in named)


def objects_for_request(request: Request) -> Optional[frozenset[str]]:
    """The caller's object set as resolved by the middleware (None: every object)."""
    return getattr(request.state, "object_scope", None)


def forbidden(modules: list[str] | str | None = None) -> JSONResponse:
    return JSONResponse(status_code=403, content={
        "detail": {"detail": "This object is not assigned to you. Ask an administrator for access.",
                   "error": "object_not_assigned", "request_access": True}})


def require_object(request: Request, module: Optional[str]) -> None:
    """In-route check for a scoped caller: 403 unless `module` names one of their objects (None is refused too,
    so a cross-object answer is never built for them)."""
    from fastapi import HTTPException

    allowed = objects_for_request(request)
    if allowed is not None and module not in allowed:
        raise HTTPException(status_code=403, detail={
            "detail": "This object is not assigned to you. Ask an administrator for access.",
            "error": "object_not_assigned", "request_access": True})


def require_writable(request: Request, action: str, module: Optional[str] = None) -> None:
    """403 object_not_assigned when write_denied: read-only access never carries a write or fix action."""
    from fastapi import HTTPException

    if write_denied(request, action, module):
        raise HTTPException(status_code=403, detail={
            "detail": "You can view this object but not change it. Ask an administrator to assign it to you.",
            "error": "object_not_assigned", "action": action, "request_access": True})


# ── the JSON filter ───────────────────────────────────────────────────────────

class _Deny(Exception):
    pass


def _foreign(value: object, allowed: frozenset[str]) -> bool:
    return isinstance(value, str) and value in known_modules() and value not in allowed


def _item_foreign(d: dict, allowed: frozenset[str]) -> bool:
    if any(_foreign(d.get(k), allowed) for k in _ITEM_KEYS):
        return True
    mods = d.get("modules")
    return (isinstance(mods, list) and bool(mods) and all(isinstance(m, str) for m in mods)
            and any(m in known_modules() for m in mods) and not any(m in allowed for m in mods))


def _filter(node: Any, allowed: frozenset[str]) -> Any:
    if isinstance(node, list):
        return [_filter(x, allowed) for x in node if not (isinstance(x, dict) and _item_foreign(x, allowed))
                and not _foreign(x, allowed)]
    if isinstance(node, dict):
        return {k: _filter(v, allowed) for k, v in node.items() if not _foreign(k, allowed)}
    return node


def filter_json(payload: Any, allowed: frozenset[str]) -> Any:
    """`payload` with everything that belongs to another object removed. Raises _Deny when the payload itself is a
    single resource of another object.

    ponytail: matches on the keys in _ITEM_KEYS and on module-named dict keys; counts and totals computed across
    objects are not recomputed, and text that mentions an object is left alone. Routes that build cross-object
    aggregates read request.state.licensed_modules (already narrowed) or need their own filter."""
    if isinstance(payload, dict) and _item_foreign(payload, allowed):
        raise _Deny
    return _filter(payload, allowed)


# ── the middleware ────────────────────────────────────────────────────────────

def _query_modules(request: Request) -> list[str]:
    out = []
    for k, v in request.query_params.multi_items():
        if k in _QUERY_KEYS or k == "check_id" or k == "record_key":
            out += [m for m in (module_of(x.strip()) for x in v.split(",")) if m]
    return out


def _path_modules(path: str) -> list[str]:
    return [m for m in (module_of(s) for s in path.split("/")[3:]) if m]


def _body_modules(body: Any) -> list[str]:
    if not isinstance(body, dict):
        return []
    out = [m for m in (module_of(body.get(k)) for k in _ITEM_KEYS + ("check_id", "record_key")) if m]
    mods = body.get("modules")
    if isinstance(mods, list):
        out += [m for m in (module_of(x) for x in mods) if m]
    return out


class ObjectScopeMiddleware:
    """Pure ASGI, so it can rewrite a JSON answer. Mounted inside GZip (reads plain bytes) and inside LocalAuth and
    Licence (request.state carries the user and the licence)."""

    def __init__(self, app):  # type: ignore[no-untyped-def]
        self.app = app

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        st = request.state
        uid = getattr(st, "local_user_id", None)
        tid = getattr(st, "verified_tenant_id", None) or getattr(st, "tenant_id", None)
        from api.services.rbac import dev_role_override

        if not uid or not tid or dev_role_override(request) is not None:
            return await self.app(scope, receive, send)
        try:
            uuid.UUID(str(uid))
        except ValueError:
            return await self.app(scope, receive, send)
        acc = await access_sets(str(tid), str(uid))
        if acc is None:
            return await self.app(scope, receive, send)
        allowed, st.object_write_scope = acc
        st.object_scope = allowed
        lic = getattr(st, "licensed_modules", None)
        st.licensed_modules = sorted(allowed if lic is None or "*" in lic else set(lic) & allowed)

        named = _path_modules(scope["path"]) + _query_modules(request)
        ctype = request.headers.get("content-type", "")
        if request.method in ("POST", "PUT", "PATCH") and ctype.startswith("application/json"):
            chunks, more = [], True
            size = 0
            while more:
                msg = await receive()
                chunks.append(msg.get("body", b""))
                size += len(chunks[-1])
                more = msg.get("more_body", False)
            raw = b"".join(chunks)
            if size <= _MAX_BODY:
                try:
                    named += _body_modules(json.loads(raw or b"null"))
                except ValueError:
                    pass
            sent = False

            async def receive():  # type: ignore[no-redef]
                nonlocal sent
                if sent:
                    return {"type": "http.disconnect"}
                sent = True
                return {"type": "http.request", "body": raw, "more_body": False}
        if any(m not in allowed for m in named):
            return await forbidden()(scope, receive, send)
        st.object_named = tuple(named)
        names_own = bool(named)

        start: dict = {}
        body: list[bytes] = []
        mode = ""  # "json": buffer and filter; "deny": refuse the download; "pass": untouched

        async def wrapped(msg):  # type: ignore[no-untyped-def]
            nonlocal mode
            if msg["type"] == "http.response.start":
                headers = {k.decode().lower(): v.decode() for k, v in msg.get("headers", [])}
                ct = headers.get("content-type", "")
                if ct.startswith("application/json") and "content-encoding" not in headers:
                    mode = "json"
                elif ("content-disposition" in headers and msg["status"] < 300 and not names_own
                      and not getattr(st, "export_scoped", False)):
                    mode = "deny"
                else:
                    mode = "pass"
                    return await send(msg)
                start.update(msg)
                return
            if mode == "pass":
                return await send(msg)
            body.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            if mode == "deny":
                return await _replay(forbidden(), send)
            raw_out = b"".join(body)
            try:
                out = json.dumps(filter_json(json.loads(raw_out), allowed)).encode() if raw_out else raw_out
            except _Deny:
                return await _replay(forbidden(), send)
            except ValueError:
                out = raw_out
            headers = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(out)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": out, "more_body": False})

        return await self.app(scope, receive, wrapped)


async def _replay(resp: JSONResponse, send) -> None:  # type: ignore[no-untyped-def]
    await send({"type": "http.response.start", "status": resp.status_code, "headers": resp.raw_headers})
    await send({"type": "http.response.body", "body": resp.body, "more_body": False})
