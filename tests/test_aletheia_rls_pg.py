"""Row-level security on Meridian's Aletheia tables (aletheia_actions, survivorship_decisions; migration 236): enabled
and forced, one tenant_isolation policy with USING and WITH CHECK, and a non-superuser application role reads, changes
and writes only the rows of the tenant its session is set to; a session without a tenant sees nothing."""
from __future__ import annotations

import os
import uuid
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

TABLES = ("aletheia_actions", "survivorship_decisions")
ROLE, PW = "meridian_aletheia_rls_app", "aletheia_rls_app_pw"
_INSERT = {
    "aletheia_actions": "INSERT INTO aletheia_actions (tenant_id, module, check_id, action, version_id) "
                        "VALUES (:t, 'material_master', 'MM014', 'fix', gen_random_uuid())",
    "survivorship_decisions": "INSERT INTO survivorship_decisions (tenant_id, domain, sap_object_key, field, decision, "
                              "prior_source, new_source) VALUES (:t, 'material', '4711', 'MTART', 'accept', 'ECC', 'ECC')",
}


@pytest.fixture(scope="module")
def engines():
    owner = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    with owner.begin() as c:
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).first():
            c.execute(text(f"DROP OWNED BY {ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))
        c.execute(text(f"CREATE ROLE {ROLE} LOGIN PASSWORD '{PW}' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {ROLE}"))
    u = urlparse(os.environ["MERIDIAN_TEST_DB_URL"])
    app = create_engine(urlunparse((u.scheme, f"{ROLE}:{PW}@{u.hostname or ''}" + (f":{u.port}" if u.port else ""),
                                    u.path, u.params, u.query, u.fragment)))
    yield owner, app
    app.dispose()
    with owner.begin() as c:
        c.execute(text(f"DROP OWNED BY {ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {ROLE}"))
    owner.dispose()


@pytest.fixture
def two(engines):
    owner, _ = engines
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, :a), (:b, :b)"), {"a": a, "b": b})
    for t in (a, b):
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t})
            for sql in _INSERT.values():
                c.execute(text(sql), {"t": t})
    yield a, b
    for t in (a, b):
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t})
            for table in TABLES:
                c.execute(text(f"DELETE FROM {table} WHERE tenant_id = :t"), {"t": t})
            c.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": t})


def test_rls_is_forced_with_one_tenant_isolation_policy_using_and_with_check(engines):
    owner, _ = engines
    with owner.connect() as c:
        forced = dict(c.execute(text("SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class "
                                     "WHERE relname = ANY(:n) AND relkind = 'r'"), {"n": list(TABLES)}).fetchall())
        policies = c.execute(text("SELECT tablename, policyname, qual, with_check FROM pg_policies "
                                  "WHERE tablename = ANY(:n) ORDER BY tablename"), {"n": list(TABLES)}).fetchall()
    assert forced == {t: True for t in TABLES}
    assert [(p[0], p[1]) for p in policies] == [(t, "tenant_isolation") for t in TABLES]
    assert all("app.tenant_id" in p[2] and "app.tenant_id" in p[3] for p in policies)


def test_tenant_b_reads_and_changes_none_of_tenant_as_rows(engines, two):
    _, app = engines
    a, b = two
    for table in TABLES:
        with app.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": b})
            assert c.execute(text(f"SELECT DISTINCT tenant_id::text FROM {table}")).scalars().all() == [b], table
            assert c.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id = :a"), {"a": a}).scalar() == 0
            assert c.execute(text(f"UPDATE {table} SET tenant_id = tenant_id WHERE tenant_id = :a"),
                             {"a": a}).rowcount == 0, table
            assert c.execute(text(f"DELETE FROM {table} WHERE tenant_id = :a"), {"a": a}).rowcount == 0, table


@pytest.mark.parametrize("table", TABLES)
def test_tenant_b_cannot_write_a_row_for_tenant_a(engines, two, table):
    _, app = engines
    a, b = two
    with pytest.raises(DBAPIError):
        with app.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": b})
            c.execute(text(_INSERT[table]), {"t": a})
    with pytest.raises(DBAPIError):  # nor move its own row over to A
        with app.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": b})
            c.execute(text(f"UPDATE {table} SET tenant_id = :a WHERE tenant_id = :b"), {"a": a, "b": b})


def test_a_session_without_a_tenant_reads_and_writes_nothing(engines, two):
    _, app = engines
    a, _b = two
    fresh = create_engine(app.url, poolclass=NullPool)  # a new session: app.tenant_id never set on it
    try:
        for table in TABLES:
            with fresh.connect() as c:
                assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
            with pytest.raises(DBAPIError):
                with fresh.begin() as c:
                    c.execute(text(_INSERT[table]), {"t": a})
    finally:
        fresh.dispose()
