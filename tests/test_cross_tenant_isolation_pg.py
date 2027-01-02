"""Proof that no tenant can read another tenant's rows, for every table and every parameterless GET route.

Most queries in api/ rely on row-level security alone (no ``WHERE tenant_id = ...``). This file proves that is
safe as production runs it: connected as ``meridian_app`` (NOSUPERUSER NOBYPASSRLS, migration 040; the role
api/services/db_role_guard.py insists on), never as the superuser CI migrates with.

1. Catalogue: every table with a ``tenant_id`` column has RLS enabled AND forced, with a policy that compares
   ``tenant_id`` to ``current_setting('app.tenant_id')``. Every table the app role can read that has neither a
   tenant_id nor RLS is named in GLOBAL_TABLES with the reason it is shared.
2. Tables: two tenants, one row in every RLS table that a generic seeder can fill (type-driven values, foreign
   keys resolved to the tenant's own rows, CHECK lists honoured). As meridian_app with app.tenant_id = B, every
   row visible in every tenant table and view is B's, B sees its own seeded rows, and A's child rows (tables
   isolated through their parent) are invisible. Then the same the other way round.
3. Routes: every GET route without a path parameter, enumerated from the app's router, called through the real
   auth path (a session token signed with tenant B's own secret, for a B admin) with the app's engines switched to
   meridian_app. No response body may contain tenant A's marker, tenant id or user id.

Run locally:  MERIDIAN_TEST_DB_URL=postgresql://<superuser>:<pw>@localhost:<port>/<db> pytest tests/test_cross_tenant_isolation_pg.py -v
"""
from __future__ import annotations

import asyncio
import os
import re
import secrets
import subprocess
import uuid
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import Text, bindparam, create_engine, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ROOT = Path(__file__).resolve().parent.parent
APP_ROLE = "meridian_app"

# Readable by the app role, no tenant_id and no RLS: shared by every tenant on purpose. Found from the migrated
# catalogue (test_catalogue_rls_is_enabled_forced_and_tenant_scoped fails on any table not listed here).
GLOBAL_TABLES = {
    # The tenant registry itself. Sign-in reads tenants.jwt_secret by id before any tenant context exists
    # (api/middleware/local_auth._load_jwt_secret_for), so it cannot sit behind app.tenant_id. Every query of it
    # must name the tenant id; the route sweep below catches one that lists other tenants.
    "tenants": "tenant registry, read by id before a tenant context exists",
    "alembic_version": "schema version",
    # Meridian Academy course catalogue (migration 195): one published curriculum for every tenant;
    # per-tenant progress and certificates live in the tenant-scoped academy_* tables.
    "academy_courses": "shared course catalogue",
    "academy_course_versions": "shared course catalogue",
    "academy_modules": "shared course catalogue",
    "academy_questions": "shared course catalogue",
    "academy_path_courses": "shared course catalogue",
    "relationship_types": "SAP table relationship reference data (migration 016)",
    "rules_hq_cache": "rule catalogue mirrored from HQ, the same for every tenant (migration 050)",
}

# tenant_id tables with RLS enabled but deliberately not FORCEd. FORCE only changes what the table OWNER sees;
# meridian_app is not the owner, so the policy still applies to it (the table test below proves it).
NOT_FORCED = {
    # migration 175: the audit_log hash-chain trigger is SECURITY DEFINER and runs as the owner, which must read and
    # move the head row. The app role is granted SELECT only.
    "audit_chain_head",
}

# GET routes (no path parameter) that cannot run in a test process. Each one, and why.
ROUTE_SKIP = {
    # Server-sent event stream: it never ends, so the request cannot complete. It relays the Redis channel named by
    # the caller's own tenant id (api/routes/jobs.py, events:{tenant.id}:jobs), not database rows.
    "/api/v1/jobs/events": "server-sent event stream, never completes",
}
# The first route to load the whole rule catalogue pays a cold load of 20-40 s (which route that is depends on order).
ROUTE_TIMEOUT_S = 120


# ---------------------------------------------------------------- setup


def _alembic_head(url: str) -> None:
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr


def _as_role(url: str, role: str, pw: str) -> str:
    u = urlparse(url)
    host = (u.hostname or "") + (f":{u.port}" if u.port else "")
    return urlunparse((u.scheme, f"{role}:{pw}@{host}", u.path, u.params, u.query, u.fragment))


@pytest.fixture(scope="module")
def dbs():
    """(owner engine, app-role URL). The owner migrates and seeds; every assertion runs as meridian_app."""
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic_head(url)
    owner = create_engine(url)
    pw = secrets.token_hex(16)
    with owner.begin() as c:  # migration 040 made the role; give it a password this run knows
        c.execute(text(f"ALTER ROLE {APP_ROLE} WITH LOGIN PASSWORD '{pw}'"))
    yield owner, _as_role(url, APP_ROLE, pw)
    owner.dispose()


def _catalogue(conn) -> dict:
    rows = conn.execute(text("""
        SELECT c.relname, c.relkind, c.relrowsecurity, c.relforcerowsecurity,
               EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'tenant_id'
                       AND NOT a.attisdropped) AS has_tenant,
               has_table_privilege(:role, c.oid, 'SELECT') AS app_reads
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')"""), {"role": APP_ROLE}).all()
    return {r.relname: r for r in rows}


def _policies(conn) -> dict[str, list]:
    out: dict[str, list] = {}
    for p in conn.execute(text("SELECT tablename, policyname, cmd, permissive, qual, with_check FROM pg_policies "
                               "WHERE schemaname = 'public'")).all():
        out.setdefault(p.tablename, []).append(p)
    return out


# ---------------------------------------------------------------- 1. catalogue


_TENANT_QUAL = re.compile(r"tenant_id\s*=\s*\(?current_setting\('app\.tenant_id'")


def test_catalogue_rls_is_enabled_forced_and_tenant_scoped(dbs):
    owner, _ = dbs
    with owner.connect() as c:
        cat, pols = _catalogue(c), _policies(c)
        assert c.execute(text("SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname = :r"),
                         {"r": APP_ROLE}).scalar(), f"{APP_ROLE} must be NOSUPERUSER NOBYPASSRLS"
    tenant_tables = sorted(t for t, r in cat.items() if r.has_tenant and r.relkind in ("r", "p"))
    assert len(tenant_tables) > 200, "catalogue read found almost no tenant tables"

    problems = []
    for t in tenant_tables:
        r = cat[t]
        if not r.relrowsecurity:
            problems.append(f"{t}: RLS not enabled")
        if not r.relforcerowsecurity and t not in NOT_FORCED:
            problems.append(f"{t}: RLS not forced")
        ps = pols.get(t, [])
        # a permissive policy that does not pin tenant_id would OR-widen every other policy
        if not any(p.permissive == "PERMISSIVE" and _TENANT_QUAL.search(p.qual or "") for p in ps):
            problems.append(f"{t}: no permissive policy on tenant_id = current_setting('app.tenant_id')")
        for p in ps:
            if p.permissive == "PERMISSIVE" and p.cmd in ("ALL", "SELECT") and not _TENANT_QUAL.search(p.qual or ""):
                problems.append(f"{t}: policy {p.policyname} reads without a tenant_id condition: {p.qual}")
    assert not problems, "\n".join(problems)
    assert NOT_FORCED <= set(tenant_tables), "NOT_FORCED names a table that no longer exists"

    # No-tenant_id tables the app can read: either RLS through a parent, or listed as global.
    unlisted = sorted(t for t, r in cat.items() if r.relkind in ("r", "p") and not r.has_tenant and r.app_reads
                      and not r.relrowsecurity and t not in GLOBAL_TABLES)
    assert not unlisted, f"readable tables with no tenant_id and no RLS; scope them or add to GLOBAL_TABLES: {unlisted}"
    stale = sorted(t for t in GLOBAL_TABLES if t not in cat or cat[t].has_tenant or cat[t].relrowsecurity)
    assert not stale, f"GLOBAL_TABLES entries that are gone or now tenant-scoped: {stale}"


# ---------------------------------------------------------------- 2. seeding


def _columns(conn, table: str) -> list:
    return conn.execute(text("""
        SELECT a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type, t.typtype, t.typcategory,
               a.attnotnull AS notnull, a.atthasdef AS hasdef, a.attidentity <> '' AS ident,
               a.attgenerated <> '' AS gen, a.atttypid AS typid
        FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
        WHERE a.attrelid = CAST(:t AS regclass) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"""),
        {"t": table}).all()


def _fks(conn, table: str) -> dict[str, tuple[str, str]]:
    """{column: (referenced table, referenced column)} for single-column foreign keys."""
    out = {}
    for r in conn.execute(text("""
        SELECT a.attname AS col, cf.relname AS ref, af.attname AS refcol
        FROM pg_constraint k
        JOIN pg_class cf ON cf.oid = k.confrelid
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
        JOIN pg_attribute af ON af.attrelid = k.confrelid AND af.attnum = k.confkey[1]
        WHERE k.contype = 'f' AND k.conrelid = CAST(:t AS regclass) AND array_length(k.conkey, 1) = 1"""),
            {"t": table}).all():
        out[r.col] = (r.ref, r.refcol)
    return out


def _checks(conn, table: str) -> str:
    return " ".join(r[0] for r in conn.execute(text(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' AND conrelid = CAST(:t AS regclass)"),
        {"t": table}).all())


def _allowed(checks: str, col: str) -> str | None:
    """The first literal a CHECK allows for ``col`` (``col = ANY (ARRAY['a', ...])`` or ``col = 'a'``)."""
    c = re.escape(col)
    m = (re.search(rf"\(?\b{c}\b\)?(?:::[\w ]+)?\s*=\s*ANY\s*\(+ARRAY\[\s*'((?:[^']|'')*)'", checks)
         or re.search(rf"\(?\b{c}\b\)?(?:::[\w ]+)?\s*=\s*'((?:[^']|'')*)'", checks))
    return m.group(1).replace("''", "'") if m else None


def _value(col, checks: str, mark: str, n: int, conn):
    """A value for ``col``: CHECK-allowed literal first, else one by type. Text carries the tenant's marker."""
    allowed = _allowed(checks, col.name)
    if allowed is not None:
        return allowed
    ty = col.type
    if col.typtype == "e":
        return conn.execute(text("SELECT enumlabel FROM pg_enum WHERE enumtypid = :o ORDER BY enumsortorder LIMIT 1"),
                            {"o": col.typid}).scalar()
    if ty.endswith("[]"):
        return []
    if ty == "uuid":
        return str(uuid.uuid4())
    if ty in ("json", "jsonb"):
        return {"m": f"{mark}{n}"}
    if ty == "boolean":
        return False
    if ty == "bytea":
        return mark.encode()
    if ty in ("inet", "cidr"):
        return "10.0.0.1"
    if ty == "interval":
        return "1 hour"
    if col.typcategory == "N":
        return 1
    if col.typcategory == "S":
        size = re.search(r"\((\d+)\)", ty)
        v = f"{mark}{n}"
        return v[: int(size.group(1))] if size else v
    return None


def _insert(conn, table: str, tenant: str, mark: str, seeded: dict, counter: list) -> dict | None:
    """Insert one row of ``table`` for ``tenant`` in a savepoint; its column values, or None when it will not go in.
    Foreign keys point at this tenant's own seeded rows; a required one whose target is not seeded yet defers."""
    cols, fks, checks = _columns(conn, table), _fks(conn, table), _checks(conn, table)
    row, sqlv = {}, {}
    for col in cols:
        if col.gen or col.ident:
            continue
        name = col.name
        if name == "tenant_id":
            row[name] = tenant
            continue
        if name in fks:
            ref, refcol = fks[name]
            if ref == "tenants":
                row[name] = tenant
            elif ref in seeded and refcol in seeded[ref]:
                row[name] = seeded[ref][refcol]
            elif col.notnull and not col.hasdef:
                return None  # defer: its parent is not seeded yet
            continue
        if col.hasdef and col.typcategory != "S":
            continue  # keep the column default (ids, counters, timestamps)
        if not col.notnull and col.typcategory != "S":
            continue
        counter[0] += 1
        if col.type.startswith(("timestamp", "date", "time")):
            sqlv[name] = "now()"
            continue
        v = _value(col, checks, mark, counter[0], conn)
        if v is None:
            if col.notnull:
                return None  # a type the seeder does not know
            continue
        row[name] = v
    names = [*row, *sqlv]
    vals = [f":{k}" for k in row] + [sqlv[k] for k in sqlv]
    quoted = ", ".join(f'"{k}"' for k in names)
    stmt = text(f'INSERT INTO {table} ({quoted}) VALUES ({", ".join(vals)}) RETURNING *')
    types = {c.name: c.type for c in cols}
    binds = []
    for k, v in row.items():
        if isinstance(v, dict):
            binds.append(bindparam(k, type_=JSONB))
        elif isinstance(v, list):
            base = types[k][:-2]
            binds.append(bindparam(k, type_=ARRAY(JSONB if base == "jsonb" else Text)))
    if binds:
        stmt = stmt.bindparams(*binds)
    sp = conn.begin_nested()
    try:
        out = conn.execute(stmt, row).mappings().one()
        sp.commit()
        return {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in out.items()}
    except Exception:  # noqa: BLE001 - a table the generic seeder cannot fill is reported, not fatal
        sp.rollback()
        return None


def _seed_tenant(owner, tables: list[str], tenant: str, mark: str, seeded: dict[str, dict]) -> dict[str, dict]:
    counter = [0]
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant})
        pending = list(tables)
        while pending:  # passes until no table goes in: parents first, whatever the order
            left = []
            for t in pending:
                r = _insert(c, t, tenant, mark, seeded, counter)
                if r is None:
                    left.append(t)
                else:
                    seeded[t] = r
            if len(left) == len(pending):
                break
            pending = left
    return seeded


def _purge(owner, tenants: list[str], tables: list[str]) -> None:
    """Delete everything the two tenants own. Replica mode skips FK order and the audit guards; test DB only."""
    with owner.begin() as c:
        c.execute(text("SET LOCAL session_replication_role = replica"))
        for t in tables:
            c.execute(text(f"DELETE FROM {t} WHERE tenant_id = ANY(CAST(:ids AS uuid[]))"), {"ids": tenants})
        c.execute(text("DELETE FROM tenants WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": tenants})


@pytest.fixture(scope="module")
def world(dbs):
    """Tenants A and B, each with an admin user, a signing secret and one row in every table the seeder can fill."""
    owner, app_url = dbs
    with owner.connect() as c:
        cat = _catalogue(c)
    rls = sorted(t for t, r in cat.items() if r.relkind in ("r", "p") and r.relrowsecurity)
    tenant_tables = sorted(t for t in rls if cat[t].has_tenant)
    w: dict = {"rls": rls, "tenant_tables": tenant_tables, "cat": cat, "app_url": app_url}
    for name in ("a", "b"):
        tid, uid = str(uuid.uuid4()), str(uuid.uuid4())
        mark = f"xt{name}{secrets.token_hex(3)}q"  # e.g. xta1f2e3dq: appears nowhere else
        secret = f"iso-{name}-" + secrets.token_hex(16)
        with owner.begin() as c:
            c.execute(text("INSERT INTO tenants (id, name, jwt_secret) VALUES (:t, :n, :s)"),
                      {"t": tid, "n": f"{mark} tenant", "s": secret})
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            c.execute(text("INSERT INTO users (id, tenant_id, email, name, role) VALUES (:u, :t, :e, :n, 'admin')"),
                      {"u": uid, "t": tid, "e": f"{mark}@example.test", "n": f"{mark} admin"})
        seeded = _seed_tenant(owner, [t for t in rls if t != "users"], tid, mark,
                              {"users": {"id": uid, "tenant_id": tid}})
        w[name] = {"tenant": tid, "user": uid, "mark": mark, "secret": secret, "seeded": seeded}
    yield w
    _purge(owner, [w["a"]["tenant"], w["b"]["tenant"]], tenant_tables)


def _pk(conn, table: str) -> list[str]:
    return [r[0] for r in conn.execute(text("""
        SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = CAST(:t AS regclass) AND i.indisprimary"""), {"t": table}).all()]


def _check_reader(app, me: dict, other: dict, w: dict) -> tuple[list[str], int]:
    """Problems seen reading as ``me`` (app.tenant_id = me) and the number of relations checked."""
    problems, checked = [], 0
    cat = w["cat"]
    views = sorted(t for t, r in cat.items() if r.relkind in ("v", "m") and r.has_tenant and r.app_reads)
    with app.connect() as c:
        for t in [*w["tenant_tables"], *views]:
            if not cat[t].app_reads:
                continue
            with c.begin():
                c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": me["tenant"]})
                foreign, own = c.execute(text(
                    f"SELECT count(*) FILTER (WHERE tenant_id IS DISTINCT FROM CAST(:me AS uuid)), "
                    f"count(*) FILTER (WHERE tenant_id = CAST(:me AS uuid)) FROM {t}"), {"me": me["tenant"]}).one()
            checked += 1
            if foreign:
                problems.append(f"{t}: tenant {me['tenant']} sees {foreign} row(s) of other tenants")
            if t in me["seeded"] and not own:
                problems.append(f"{t}: tenant {me['tenant']} cannot see its own seeded row (check is vacuous)")
        # tables isolated through a parent (no tenant_id): the other tenant's seeded row must be invisible
        for t in w["rls"]:
            if cat[t].has_tenant or t not in other["seeded"] or not cat[t].app_reads:
                continue
            with c.begin():
                pk = _pk(c, t)
                c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": me["tenant"]})
                where = " AND ".join(f'"{k}"::text = :{k}' for k in pk)
                n = c.execute(text(f"SELECT count(*) FROM {t} WHERE {where}"),
                              {k: str(other["seeded"][t][k]) for k in pk}).scalar() if pk else 0
            checked += 1
            if n:
                problems.append(f"{t}: tenant {me['tenant']} sees the other tenant's child row")
    return problems, checked


def test_no_tenant_reads_another_tenants_rows(world):
    app = create_engine(world["app_url"])
    try:
        with app.connect() as c:
            who = c.execute(text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                                 "WHERE rolname = current_user")).one()
        assert (who[0], who[1], who[2]) == (APP_ROLE, False, False), who
        a, b = world["a"], world["b"]
        seeded = sorted(set(a["seeded"]) & set(b["seeded"]) & set(world["tenant_tables"]))
        # the seeder must reach most tables, or the row check proves little
        assert len(seeded) >= 0.8 * len(world["tenant_tables"]), (
            f"seeded {len(seeded)} of {len(world['tenant_tables'])} tenant tables; unseeded: "
            f"{sorted(set(world['tenant_tables']) - set(seeded))}")
        problems_b, checked = _check_reader(app, b, a, world)
        problems_a, _ = _check_reader(app, a, b, world)
        assert not problems_b + problems_a, "\n".join(problems_b + problems_a)
        assert checked >= len(world["tenant_tables"]) - 5
        print(f"\nisolation: {checked} relations checked each way; seeded {len(seeded)} of "
              f"{len(world['tenant_tables'])} tenant tables; unseeded: "
              f"{sorted(set(world['tenant_tables']) - set(seeded))}")
    finally:
        app.dispose()


# ---------------------------------------------------------------- 3. routes


@pytest.fixture
def app_as_app_role(world, monkeypatch):
    """The app with every engine it reads through connected as meridian_app."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from api import deps as api_deps
    from api.config import settings
    from api.middleware import local_auth
    from api.services import llm_decision_cache
    from workers import db as workers_db

    sync_url = world["app_url"]
    async_url = sync_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    for k, v in (("DATABASE_URL", async_url), ("DATABASE_URL_SYNC", sync_url)):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(settings, "database_url", async_url)
    monkeypatch.setattr(settings, "database_url_sync", sync_url)
    eng = create_async_engine(async_url, poolclass=NullPool)  # no pooled connection outlives the test's event loop
    workers_db.reset_tenant_on_checkin(eng.sync_engine)
    sync_eng = workers_db.reset_tenant_on_checkin(create_engine(sync_url))
    monkeypatch.setattr(api_deps, "engine", eng)
    monkeypatch.setattr(api_deps, "async_session_factory", async_sessionmaker(eng, expire_on_commit=False))
    monkeypatch.setattr(api_deps, "_sync_engine", sync_eng)
    monkeypatch.setattr(workers_db, "_engine", sync_eng)
    monkeypatch.setattr(llm_decision_cache, "_engine", None)
    local_auth.forget_jwt_secret()
    yield eng
    local_auth.forget_jwt_secret()
    sync_eng.dispose()


def _get_routes() -> list[str]:
    from tests.test_all_routes_guarded import _routes

    paths = sorted({p for p, r, _ in _routes() if "GET" in r.methods and "{" not in p})
    assert len(paths) > 100, "route enumeration found almost nothing; the router layout changed"
    return paths


@pytest.mark.anyio
async def test_no_get_route_serves_another_tenants_data(world, app_as_app_role):
    from httpx import ASGITransport, AsyncClient

    from api.main import app
    from api.services.local_auth import create_access_token

    async with app_as_app_role.connect() as c:
        who = (await c.execute(text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles "
                                    "WHERE rolname = current_user"))).one()
    assert (who[0], who[1], who[2]) == (APP_ROLE, False, False), who

    a, b = world["a"], world["b"]
    tok = create_access_token(b["user"], b["tenant"], f"{b['mark']}@example.test", "admin", b["secret"])
    hdr = {"Authorization": f"Bearer {tok}"}
    needles = (a["mark"], a["tenant"], a["user"])
    paths = [p for p in _get_routes() if p not in ROUTE_SKIP]
    assert set(ROUTE_SKIP) <= set(_get_routes()), "ROUTE_SKIP names a route that no longer exists"

    leaks, statuses, own_data, timeouts = [], {}, 0, []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/v1/me/permissions", headers=hdr)).status_code == 200, "B's token is refused"
        for p in paths:
            try:
                r = await asyncio.wait_for(client.get(p, headers=hdr), ROUTE_TIMEOUT_S)
            except asyncio.TimeoutError:
                timeouts.append(p)
                continue
            except Exception as e:  # noqa: BLE001 - a route that raises served nothing; record it
                statuses.setdefault("raised", []).append(f"{p}: {type(e).__name__}")
                continue
            statuses.setdefault(r.status_code, []).append(p)
            body = r.text
            hit = [n for n in needles if n in body]
            if hit:
                leaks.append(f"{p} -> {r.status_code} contains tenant A's {hit}")
            own_data += b["mark"] in body
    summary = {k: len(v) for k, v in statuses.items()}
    print(f"\nroutes: {len(paths)} called, statuses {summary}, {own_data} returned tenant B's own seeded data, "
          f"timeouts {timeouts}, raised {statuses.get('raised')}, skipped {sorted(ROUTE_SKIP)}")
    assert not leaks, "\n".join(leaks)
    assert not timeouts, f"routes that did not answer in {ROUTE_TIMEOUT_S}s (add to ROUTE_SKIP with a reason): {timeouts}"
    assert len(statuses.get(200, [])) > 0.5 * len(paths), f"most routes failed, the sweep proves little: {summary}"
    assert own_data >= 20, f"only {own_data} routes returned tenant B's own seeded data; the sweep proves little"
