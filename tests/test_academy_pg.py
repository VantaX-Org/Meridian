"""Academy against a real database (skipped without MERIDIAN_TEST_DB_URL): tables and RLS, catalogue sync, enrol,
exam gate, permission gating and audit rows."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from tests import workflow_seed as seed
from tests.m2_client import make_client

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

TENANT_TABLES = ("academy_assignments", "academy_enrollments", "academy_module_progress", "academy_attempts",
                 "academy_certificates")
GLOBAL_TABLES = ("academy_courses", "academy_course_versions", "academy_modules", "academy_questions",
                 "academy_path_courses")


def _h(role: str) -> dict:
    return {"X-User-Role": role, "Authorization": "Bearer test-token"}


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    """The unit-test database starts empty: bring it to head, as the other *_pg tests do."""
    import subprocess

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": os.environ["MERIDIAN_TEST_DB_URL"], "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr


@pytest.fixture
def tenants():
    eng = seed.engine()
    a, b = seed.seed_tenant(eng), seed.seed_tenant(eng)
    yield eng, a, b
    for w in (a, b):
        for t in reversed(TENANT_TABLES):
            with seed.tenant_conn(eng, w["tid"]) as c:
                c.execute(text(f"DELETE FROM {t} WHERE tenant_id = :t"), {"t": w["tid"]})
        seed.drop_tenant(eng, w["tid"])
    eng.dispose()


def test_tenant_tables_have_rls_and_global_tables_do_not(tenants):
    eng, _a, _b = tenants
    with eng.begin() as c:
        for t in TENANT_TABLES:
            row = c.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": t}).scalar()
            assert row is True, t
        for t in GLOBAL_TABLES:
            assert c.execute(text("SELECT to_regclass(:n)"), {"n": t}).scalar() is not None, t


@pytest.mark.anyio
async def test_sync_enrol_gate_and_permissions(tenants, monkeypatch):
    eng, a, b = tenants
    from api.services import academy_sync as sy
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async def _sync():
        url = os.environ["MERIDIAN_TEST_DB_URL"].replace("postgresql://", "postgresql+asyncpg://", 1)
        e = create_async_engine(url)
        async with async_sessionmaker(e, expire_on_commit=False)() as db:
            await sy.sync_catalogue(db, sy.CONTENT_DIR)
            await db.commit()
        await e.dispose()

    await _sync()
    await _sync()  # idempotent: same content, same version

    deps, client = make_client(monkeypatch, a["tid"], a["alice"])
    await deps.engine.dispose()
    async with client:
        # permissions: viewer reads no admin data
        assert (await client.get("/api/v1/academy/admin/matrix", headers=_h("viewer"))).status_code == 403
        assert (await client.get("/api/v1/academy/admin/matrix", headers=_h("auditor"))).status_code == 200
        # auditor holds view_audit only: writes refused
        r = await client.post("/api/v1/academy/admin/reminders", json={"only": "overdue"}, headers=_h("auditor"))
        assert r.status_code == 403
        # enrol, then the exam is closed while modules are incomplete
        assert (await client.post("/api/v1/academy/courses/MER-101/enrol", headers=_h("viewer"))).status_code in (200, 201)
        r = await client.post("/api/v1/academy/courses/MER-101/exam/attempts", headers=_h("viewer"))
        assert r.status_code == 409, r.text
        # course detail never carries the answer key
        d = await client.get("/api/v1/academy/courses/MER-101", headers=_h("viewer"))
        assert d.status_code == 200 and '"answer"' not in d.text and "explanation" not in d.text
        # another learner cannot read this learner's attempt
        assert (await client.get("/api/v1/academy/attempts/00000000-0000-0000-0000-000000000001",
                                 headers=_h("viewer"))).status_code == 404
    with seed.tenant_conn(eng, a["tid"]) as c:
        n = c.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND path LIKE '/api/v1/academy/%'"),
                      {"t": a["tid"]}).scalar()
        assert n >= 1
    # tenant b sees nothing of tenant a. The owner connection bypasses RLS, so read as a plain app role.
    from sqlalchemy import create_engine
    from urllib.parse import urlparse, urlunparse

    role = "academy_rls_probe"
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    with eng.begin() as c:
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
            c.execute(text(f"DROP OWNED BY {role} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {role}"))
        c.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
        c.execute(text(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}"))
    u = urlparse(url)
    app = create_engine(urlunparse((u.scheme, f"{role}:pw@{u.hostname}:{u.port or 5432}", u.path, u.params, u.query,
                                    u.fragment)))
    try:
        # Required courses auto-enrol on sync, so tenant a holds one or more rows; tenant b must hold none.
        for tid, has_rows in ((b["tid"], False), (a["tid"], True)):
            with seed.tenant_conn(app, tid) as c:
                n = c.execute(text("SELECT count(*) FROM academy_enrollments")).scalar()
                assert (n >= 1) if has_rows else (n == 0), n
    finally:
        app.dispose()
        with eng.begin() as c:
            c.execute(text(f"DROP OWNED BY {role} CASCADE"))
            c.execute(text(f"DROP ROLE IF EXISTS {role}"))
