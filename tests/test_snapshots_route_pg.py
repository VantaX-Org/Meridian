"""Snapshot endpoints against a real Postgres with row level security enforced (docs/phase2/W1-foundation-spec.md 10.1).

Runs with MERIDIAN_TEST_DB_URL (see tests/test_drilldown_routes_pg.py); skipped otherwise. One sealed delta extraction
of tenant one: a KNA1 table object and a KNA1 delta set of three keys (one insert, one update, one delete).
"""
from __future__ import annotations

import io
import json
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")

_ROLE = "meridian_snap_app"


@pytest.fixture(scope="module")
def app_engine():
    import subprocess
    from urllib.parse import urlparse, urlunparse

    from sqlalchemy import create_engine, text

    url = os.environ["MERIDIAN_TEST_DB_URL"]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": root})
    assert r.returncode == 0, r.stderr
    owner = create_engine(url)
    with owner.begin() as c:
        if c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": _ROLE}).scalar():
            c.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE IF EXISTS {_ROLE}"))
        c.execute(text(f"CREATE ROLE {_ROLE} LOGIN PASSWORD 'pw' NOSUPERUSER NOBYPASSRLS"))
        c.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {_ROLE}"))
        c.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {_ROLE}"))
    u = urlparse(url)
    app = create_engine(urlunparse((u.scheme, f"{_ROLE}:pw@{u.hostname}:{u.port or 5432}", u.path, u.params, u.query,
                                    u.fragment)))
    yield owner, app
    app.dispose()
    with owner.begin() as c:
        c.execute(text(f"DROP OWNED BY {_ROLE} CASCADE"))
        c.execute(text(f"DROP ROLE {_ROLE}"))
    owner.dispose()


def _object(table, kind, key, data: bytes):
    from api.services.snapshot_store import describe
    return describe(table, kind, key, data)


def _parquet(**cols) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq
    buf = io.BytesIO()
    pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in cols.items()}), buf)
    return buf.getvalue()


def test_snapshot_routes(app_engine, tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")  # the X-User-Role header stands in for a login below
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import Session

    from api.config import settings
    from api.deps import Tenant, get_db, get_tenant
    from api.routes.snapshots import router
    from api.services import snapshot_store

    owner, app_eng = app_engine
    t1, t2, v, v_other = (str(uuid.uuid4()) for _ in range(4))
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:a, 'S1'), (:b, 'S2')"), {"a": t1, "b": t2})
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata, dqs_summary) VALUES "
                       "(:v, :t, 'complete', '{}'::jsonb, '{}'::jsonb)"), {"v": v, "t": t1})
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": t1})
        c.execute(text("INSERT INTO extraction_changes (tenant_id, version_id, table_name, mode, rows_read, rows_total, "
                       "inserted, updated, deleted, unchanged) VALUES (:t, :v, 'KNA1', 'full', 3, 3, 1, 1, 1, 0), "
                       "(:t, :v, 'KNB1', 'full', 2, 2, 0, 0, 0, 2)"), {"t": t1, "v": v})
    delta_key = f"staging/{t1}/_delta/{v}/KNA1.parquet"
    delta = _parquet(KUNNR=["2", "3", "4"], record_key=["KUNNR=2", "KUNNR=3", "KUNNR=4"], op=["U", "D", "I"],
                     hash_before=["a", "b", ""], hash_after=["c", "", "d"])
    table = _parquet(**{"KNA1.KUNNR": ["1", "2", "4"]})
    local = tmp_path / "store" / settings.minio_bucket_uploads
    (local / delta_key).parent.mkdir(parents=True)
    (local / delta_key).write_bytes(delta)
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'store'}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    with Session(owner) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": t1})
        snapshot_store.seal(s, t1, v, [_object("KNA1", "table", f"staging/{t1}/{v}/KNA1.parquet", table),
                                       _object("KNA1", "delta", delta_key, delta)],
                            system_id=None, extraction_mode="delta", baseline_version_id=None)

    queued: list = []
    monkeypatch.setattr("api.services.jobs.start_job", lambda *a, **k: queued.append(("job", a)))
    monkeypatch.setattr("workers.celery_app.celery_app.send_task", lambda name, args=None, **k: queued.append((name, args)))

    aeng = create_async_engine(app_eng.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    who = {"tenant": t1}
    api = FastAPI()
    api.include_router(router)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(who["tenant"]), "S", [])

    async def scenario():
        view, admin = {"X-User-Role": "analyst"}, {"X-User-Role": "admin"}
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://t") as c:
            m = await c.get(f"/api/v1/snapshots/{v}/manifest", headers=view)
            assert m.status_code == 200, m.text
            body = m.json()
            assert set(body) == {"version_id", "manifest_sha256", "sealed_at", "sealed_by", "extraction_mode", "system_id",
                                 "baseline_version_id", "table_count", "row_count", "bytes", "purged", "objects", "events",
                                 "pending_tombstones", "last_verified"}
            assert body["version_id"] == v and body["extraction_mode"] == "delta" and body["sealed_by"] == "extraction"
            assert (body["table_count"], body["row_count"], body["purged"], body["last_verified"]) == (1, 3, False, None)
            assert {(o["kind"], o["table"], o["generation"]) for o in body["objects"]} == {("table", "KNA1", 1), ("delta", "KNA1", 1)}
            assert all(len(o["sha256"]) == 64 and o["reason"] is None for o in body["objects"])
            assert body["events"] == [] and body["pending_tombstones"] == []

            d = (await c.get(f"/api/v1/snapshots/{v}/delta", headers=view)).json()
            assert d == {"tables": [{"table": "KNA1", "inserted": 1, "updated": 1, "deleted": 1, "has_keys": True},
                                    {"table": "KNB1", "inserted": 0, "updated": 0, "deleted": 0, "has_keys": False}]}

            p1 = (await c.get(f"/api/v1/snapshots/{v}/delta/KNA1", headers=view, params={"limit": 2})).json()
            assert p1 == {"items": [{"record_key": "KUNNR=2", "op": "U"}, {"record_key": "KUNNR=3", "op": "D"}],
                          "next": "KUNNR=3"}
            p2 = (await c.get(f"/api/v1/snapshots/{v}/delta/KNA1", headers=view,
                              params={"limit": 2, "after": p1["next"]})).json()
            assert p2 == {"items": [{"record_key": "KUNNR=4", "op": "I"}], "next": None}
            only = (await c.get(f"/api/v1/snapshots/{v}/delta/KNA1", headers=view, params={"op": "D"})).json()
            assert only["items"] == [{"record_key": "KUNNR=3", "op": "D"}]
            assert (await c.get(f"/api/v1/snapshots/{v}/delta/KNA1", headers=view, params={"op": "X"})).status_code == 422
            assert (await c.get(f"/api/v1/snapshots/{v}/delta/KNB1", headers=view)).status_code == 404  # no key set

            # no manifest, a malformed id, and another tenant's version are all 404
            assert (await c.get(f"/api/v1/snapshots/{v_other}/manifest", headers=view)).status_code == 404
            assert (await c.get("/api/v1/snapshots/not-a-uuid/manifest", headers=view)).status_code == 404
            assert (await c.get(f"/api/v1/snapshots/{v_other}/delta", headers=view)).status_code == 404

            # verify: queued for an admin, refused for a viewer, 404 without a manifest
            assert (await c.post(f"/api/v1/snapshots/{v}/verify", headers=view)).status_code == 403
            q = await c.post(f"/api/v1/snapshots/{v}/verify", headers=admin)
            assert q.status_code == 202 and q.json()["job_id"].startswith("snapverify-")
            assert queued[-1][0] == "workers.tasks.snapshots.verify_snapshot" and queued[-1][1][:2] == [t1, v]
            assert (await c.post(f"/api/v1/snapshots/{v_other}/verify", headers=admin)).status_code == 404

            who["tenant"] = t2  # tenant two cannot see tenant one's snapshot
            for path in ("/manifest", "/delta", "/delta/KNA1"):
                assert (await c.get(f"/api/v1/snapshots/{v}{path}", headers=view)).status_code == 404, path
            assert (await c.post(f"/api/v1/snapshots/{v}/verify", headers=admin)).status_code == 404

    try:
        asyncio.run(scenario())
    finally:
        asyncio.run(aeng.dispose())
        with owner.begin() as c:
            c.execute(text("SET LOCAL app.snapshot_purge = 'on'"))
            for table_ in ("snapshot_events", "snapshot_objects", "snapshot_manifests"):
                c.execute(text(f"DELETE FROM {table_} WHERE tenant_id IN (:a, :b)"), {"a": t1, "b": t2})
            c.execute(text("DELETE FROM extraction_changes WHERE tenant_id = :a"), {"a": t1})
            c.execute(text("DELETE FROM analysis_versions WHERE tenant_id = :a"), {"a": t1})
            c.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": t1, "b": t2})
