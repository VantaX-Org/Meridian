"""Migration 238's definer functions hand out one tenant's secret (the session tenant's only, except the sign-in
jwt_secret lookup), and with the secret columns revoked (db/sql/tenant_secret_grants.sql, applied here the way
the release after 238 applies it) sign-in, SSO and LLM settings still work with every query running under
meridian_app's privileges. So the code no longer needs the table SELECT that 238 still leaves in place.

The app-side connections log in as a throwaway role that is a member of meridian_app (so they hold exactly its
grants) instead of changing meridian_app's cluster-wide password. Runs with MERIDIAN_TEST_DB_URL (see
tests/test_rls_integration.py); skipped otherwise.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import Engine, create_engine, exc, select, text
from sqlalchemy.orm import Session

from tests.test_rbac_escalation_pg import owner, pytestmark  # noqa: F401  (owner is a module-scoped fixture)

SECRETS = ("jwt_secret", "sso_config", "llm_config", "ledger_hash_key")
ROLE = "tenant_secret_probe"
DEV = "00000000-0000-0000-0000-000000000001"
PASSWORD = "a-long-enough-password"


def _as_role(url: str) -> str:
    u = urlparse(url)
    return urlunparse((u.scheme, f"{ROLE}:pw@{u.hostname}:{u.port or 5432}", u.path, u.params, u.query, u.fragment))


GRANTS_SQL = Path(__file__).resolve().parents[1] / "db" / "sql" / "tenant_secret_grants.sql"


@pytest.fixture(scope="module")
def app_url(owner: Engine) -> Iterator[str]:  # noqa: F811
    with owner.begin() as c:
        c.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))
        c.execute(text(f"CREATE ROLE {ROLE} LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS INHERIT IN ROLE meridian_app"))
        had_table_select = c.execute(text("SELECT has_table_privilege('meridian_app', 'tenants', 'SELECT')")).scalar()
        c.exec_driver_sql(GRANTS_SQL.read_text().replace("%", "%%"))  # the driver formats % even with no params
    yield _as_role(owner.url.render_as_string(hide_password=False))
    with owner.begin() as c:
        c.execute(text(f"DROP ROLE {ROLE}"))
        if had_table_select:  # leave the database as the migrations made it
            c.execute(text("REVOKE SELECT ON tenants FROM meridian_app; GRANT SELECT ON tenants TO meridian_app"))


@pytest.fixture(scope="module")
def app(app_url: str) -> Iterator[Engine]:
    eng = create_engine(app_url)
    yield eng
    eng.dispose()


@pytest.fixture
def two(owner: Engine) -> Iterator[dict[str, str]]:  # noqa: F811
    """Tenants A and B, each with its own jwt_secret, llm_config and sso_config."""
    t = {"a": str(uuid.uuid4()), "b": str(uuid.uuid4())}
    with owner.begin() as c:
        for k, tid in t.items():
            c.execute(text("INSERT INTO tenants (id, name, jwt_secret, llm_config, sso_config) VALUES "
                           "(:t, :n, :j, CAST(:l AS jsonb), CAST(:s AS jsonb))"),
                      {"t": tid, "n": f"Secrets {k}", "j": f"jwt-{k}", "l": json.dumps({"provider": f"p-{k}"}),
                       "s": json.dumps({"issuer": f"https://idp-{k}.test"})})
    yield t
    with owner.begin() as c:
        c.execute(text("DELETE FROM tenants WHERE id = ANY(CAST(:i AS uuid[]))"), {"i": list(t.values())})


def _tenant_ctx(c: Any, tid: str | None) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid or ""})


def test_app_role_cannot_select_a_secret_column(app: Engine, two: dict[str, str]) -> None:
    for sql in [f"SELECT {col} FROM tenants" for col in SECRETS] + ["SELECT * FROM tenants",
                                                                     "SELECT to_jsonb(t) FROM tenants t"]:
        with app.connect() as c, pytest.raises(exc.ProgrammingError, match="permission denied"):
            _tenant_ctx(c, two["a"])  # not even the session tenant's own row
            c.execute(text(sql)).fetchall()
    with app.connect() as c:  # a write of a secret leaks nothing and stays allowed
        assert c.execute(text("UPDATE tenants SET jwt_secret = 'jwt-a2' WHERE id = :t"), {"t": two["a"]}).rowcount == 1


def test_app_role_reads_every_other_column(owner: Engine) -> None:  # noqa: F811
    """A column added to tenants later needs its own GRANT SELECT (col) ON tenants TO meridian_app."""
    with owner.connect() as c:
        got = dict(c.execute(text(
            "SELECT attname, has_column_privilege('meridian_app', 'tenants', attname, 'SELECT') FROM pg_attribute "
            "WHERE attrelid = 'tenants'::regclass AND attnum > 0 AND NOT attisdropped")).fetchall())
    assert {c for c, ok in got.items() if not ok} == set(SECRETS)
    assert len(got) > len(SECRETS) + 5


def test_orm_full_row_load_leaves_the_secrets_out(app: Engine, two: dict[str, str]) -> None:
    from db.schema import Tenant

    with Session(app) as s:
        t = s.execute(select(Tenant).where(Tenant.id == uuid.UUID(two["a"]))).scalar_one()
        assert t.name == "Secrets a"


def test_sign_in_lookup_returns_only_that_jwt_secret_without_a_tenant(app: Engine, two: dict[str, str]) -> None:
    with app.connect() as c:
        _tenant_ctx(c, None)
        r = c.execute(text("SELECT * FROM tenant_jwt_secret(CAST(:t AS uuid))"), {"t": two["b"]})
        assert list(r.keys()) == ["tenant_jwt_secret"] and r.fetchall() == [("jwt-b",)]


@pytest.mark.parametrize(("fn", "want"), [("tenant_llm_config", {"provider": "p-a"}),
                                          ("tenant_sso_config", {"issuer": "https://idp-a.test"}),
                                          ("tenant_ledger_key", 32)])
def test_scoped_functions_return_only_the_session_tenant(app: Engine, two: dict[str, str], fn: str, want: Any) -> None:
    q = text(f"SELECT {fn}(CAST(:t AS uuid))")
    with app.connect() as c:
        _tenant_ctx(c, two["a"])
        got = c.execute(q, {"t": two["a"]}).scalar()
        assert (len(got) if isinstance(want, int) else got) == want
    for ctx in (two["b"], None):  # another tenant's context, or none at all
        with app.connect() as c, pytest.raises(exc.ProgrammingError, match="is not the session tenant"):
            _tenant_ctx(c, ctx)
            c.execute(q, {"t": two["a"]}).scalar()


def test_service_paths_work_as_the_app_role(app: Engine, two: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    from api.services import crypto, ledger, oidc, subject_requests
    from workers.db import tenant_session

    with app.connect() as c:
        _tenant_ctx(c, two["a"])
        assert oidc.load_config(c, two["a"]) == {"issuer": "https://idp-a.test"}
    s = tenant_session(app, two["a"])
    try:
        assert len(ledger.tenant_key(s, two["a"])) == 32
        assert subject_requests._secret(s, two["a"]) == b"jwt-a"
    finally:
        s.close()
    # startup re-seal walks every tenant in its own context
    sealed = crypto.encrypt_api_key("sk-a", "jwt-a")
    monkeypatch.delenv(crypto.DATA_KEY_ENV, raising=False)
    with app.begin() as c:
        _tenant_ctx(c, two["a"])
        c.execute(text("UPDATE tenants SET llm_config = CAST(:l AS jsonb) WHERE id = :t"),
                  {"l": json.dumps({"provider": "p-a", "api_key_encrypted": sealed}), "t": two["a"]})
    monkeypatch.setenv(crypto.DATA_KEY_ENV, "data-key-238")
    assert crypto.reseal_all(app) >= 1
    with app.connect() as c:
        _tenant_ctx(c, two["a"])
        cfg = c.execute(text("SELECT tenant_llm_config(CAST(:t AS uuid))"), {"t": two["a"]}).scalar()
    assert cfg["provider"] == "p-a" and crypto.decrypt_api_key(cfg["api_key_encrypted"], "") == "sk-a"


@pytest.fixture
def client(owner: Engine, app: Engine, app_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:  # noqa: F811
    """auth, admin SSO and LLM settings routes; every engine they read through logs in with meridian_app's grants."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    import api.middleware.local_auth as mw
    from api.deps import get_db
    from api.routes import auth, auth_oidc, llm_settings
    from api.services.local_auth import generate_jwt_secret, hash_password

    monkeypatch.setenv("DATABASE_URL_SYNC", app_url)  # local_auth's own psycopg2 reads (token secret, version)
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    monkeypatch.setattr(mw, "_jwt_secret_cache", {})
    monkeypatch.setattr(mw, "_token_version_cache", {})
    for mod in (auth, auth_oidc):
        monkeypatch.setattr(mod, "get_sync_engine_or_create", lambda: app)
    email = f"secrets-{uuid.uuid4().hex[:8]}@example.test"
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, 'Dev') ON CONFLICT (id) DO NOTHING"), {"t": DEV})
        prior = c.execute(text("SELECT jwt_secret, sso_config, llm_config FROM tenants WHERE id = :t"), {"t": DEV}).one()
        c.execute(text("UPDATE tenants SET jwt_secret = COALESCE(jwt_secret, :s), sso_config = NULL, llm_config = NULL "
                       "WHERE id = :t"), {"s": generate_jwt_secret(), "t": DEV})
        c.execute(text("INSERT INTO users (id, tenant_id, email, name, role, is_active, password_hash) "
                       "VALUES (:i, :t, :e, 'Admin', 'admin', true, :ph)"),
                  {"i": str(uuid.uuid4()), "t": DEV, "e": email, "ph": hash_password(PASSWORD)})
    aeng = create_async_engine(app_url.replace("postgresql://", "postgresql+asyncpg://", 1), poolclass=NullPool)
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():  # noqa: ANN202
        async with factory() as s:
            yield s

    api = FastAPI()
    for r in (auth.router, auth_oidc.router, auth_oidc.admin_router, llm_settings.router):
        api.include_router(r)
    api.add_middleware(mw.LocalAuthMiddleware)
    api.dependency_overrides[get_db] = _db
    for dep in (auth._login_rate_limit, auth._login_failure_gate, auth_oidc._oidc_rate_limit):
        api.dependency_overrides[dep] = lambda: None
    yield TestClient(api, base_url="http://testserver"), email
    with owner.begin() as c:
        c.execute(text("UPDATE users SET is_active = false WHERE email = :e"), {"e": email})  # audit rows keep it
        c.execute(text("UPDATE tenants SET jwt_secret = :j, sso_config = CAST(:s AS jsonb), llm_config = CAST(:l AS jsonb) "
                       "WHERE id = :t"), {"j": prior[0], "s": json.dumps(prior[1]) if prior[1] else None,
                                          "l": json.dumps(prior[2]) if prior[2] else None, "t": DEV})


def test_sign_in_sso_and_llm_settings_work_as_the_app_role(client: Any) -> None:
    c, email = client
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    c.cookies.clear()
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    assert c.get("/api/v1/auth/me", headers=h).status_code == 200

    r = c.put("/api/v1/admin/sso", headers=h, json={
        "issuer": "https://idp.example.test/t", "client_id": "cid", "client_secret": "cs-238", "display_name": "Corp",
        "allowed_domains": ["example.test"], "default_role": "viewer", "enforce": False})
    assert r.status_code == 200, r.text
    got = c.get("/api/v1/admin/sso", headers=h).json()
    assert got["configured"] and got["has_secret"] and got["issuer"] == "https://idp.example.test/t"
    assert c.get("/api/v1/auth/oidc/config").json()["enabled"] is True  # public, before any tenant is signed in

    r = c.put("/api/v1/settings/llm", headers=h, json={"provider": "ollama", "model": "m-238",
                                                        "base_url": "http://ollama.test:11434"})
    assert r.status_code == 200, r.text
    assert c.put("/api/v1/settings/llm/aggregates-only", headers=h, json={"aggregates_only": True}).status_code == 200
    got = c.get("/api/v1/settings/llm", headers=h).json()
    assert got["source"] == "database" and got["model"] == "m-238" and got["aggregates_only"] is True


def test_migration_238_down_drops_the_functions(owner: Engine) -> None:  # noqa: F811
    from tests.test_rbac_escalation_pg import _alembic

    q = text("SELECT has_table_privilege('meridian_app', 'tenants', 'SELECT'), (SELECT count(*) FROM pg_proc "
             "WHERE proname IN ('tenant_jwt_secret', 'tenant_llm_config', 'tenant_sso_config', 'tenant_ledger_key'))")
    with owner.connect() as c:
        before = tuple(c.execute(q).one())
    assert before[1] == 4
    _alembic("downgrade", "237")
    try:
        with owner.connect() as c:
            assert tuple(c.execute(q).one()) == (True, 0)  # 239's downgrade gives the table SELECT back
    finally:
        _alembic("upgrade", "head")
    with owner.connect() as c:
        assert tuple(c.execute(q).one()) == before


def test_migration_239_revokes_the_secret_columns_and_downgrades_cleanly(owner: Engine) -> None:  # noqa: F811
    from tests.test_rbac_escalation_pg import _alembic

    q = text("SELECT has_table_privilege('meridian_app', 'tenants', 'SELECT'), "
             "has_column_privilege('meridian_app', 'tenants', 'jwt_secret', 'SELECT'), "
             "has_column_privilege('meridian_app', 'tenants', 'name', 'SELECT')")
    with owner.connect() as c:
        assert tuple(c.execute(q).one()) == (False, False, True)
    _alembic("downgrade", "238")
    try:
        with owner.connect() as c:
            assert tuple(c.execute(q).one()) == (True, True, True)
    finally:
        _alembic("upgrade", "head")
    with owner.connect() as c:
        assert tuple(c.execute(q).one()) == (False, False, True)
