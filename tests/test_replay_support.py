"""Shared pieces of the lane C Postgres tests (source guard, replay inputs, replay, report provenance). No tests here.

Real: Postgres (tables, triggers, the ledger and decision services of lane B). Faked, because they need object
storage: the snapshot manifest reads of lane A (``snapshot_store.manifest`` and ``current_objects``), the columnar
engine's table views (real DuckDB over in-memory Arrow tables), the object store and the extraction dataset reader.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path

import duckdb
import pyarrow as pa
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parent.parent
_ENGINE = None


def owner_engine():
    """The test database at the migration head, once per process."""
    global _ENGINE
    if _ENGINE is None:
        url = os.environ["MERIDIAN_TEST_DB_URL"]
        r = subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
        assert r.returncode == 0, r.stderr
        _ENGINE = create_engine(url)
    return _ENGINE


def as_tenant(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def tenant(eng) -> str:
    """A new tenant, left behind on purpose: the ledger is append-only and refuses the cascade."""
    t = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
    return t


def user(eng, tid: str, name: str, role: str = "admin") -> str:
    uid = str(uuid.uuid4())
    with eng.begin() as c:
        as_tenant(c, tid)
        c.execute(text("INSERT INTO users (id, tenant_id, email, name, role) VALUES (:u, :t, :e, :n, :r)"),
                  {"u": uid, "t": tid, "e": f"{name}@example.test", "n": name, "r": role})
    return uid


def version(eng, tid: str, metadata: dict | None = None, label: str = "Run") -> str:
    vid = str(uuid.uuid4())
    with eng.begin() as c:
        as_tenant(c, tid)
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, label, status, metadata) "
                       "VALUES (:v, :t, :l, 'complete', CAST(:m AS jsonb))"),
                  {"v": vid, "t": tid, "l": label, "m": json.dumps(metadata or {})})
    return vid


def decision(eng, tid: str, *, key: str, grain: str = "MARA", scope: str = "upload", decision: str = "waive",
             check_id: str = "MM002", module: str = "material_master", decided_at=None, input_hash: bytes | None = None,
             snapshot_version_id: str | None = None, origin: str = "steward") -> None:
    """One ledger row; the spine's triggers chain it and project it into decision_current."""
    with eng.begin() as c:
        as_tenant(c, tid)
        c.execute(text("""
            INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, decision, origin,
                                         actor_label, source_table, input_hash, snapshot_version_id, decided_at)
            VALUES (:t, :s, :m, :c, :g, :k, :d, :o, 'tester', 'backfill', :ih, CAST(:sv AS uuid),
                    COALESCE(CAST(:at AS timestamptz), now()))"""),
                  {"t": tid, "s": scope, "m": module, "c": check_id, "g": grain, "k": key, "d": decision, "o": origin,
                   "ih": input_hash, "sv": snapshot_version_id, "at": decided_at})


def session(eng, tid: str):
    from workers.db import tenant_session
    return tenant_session(eng, tid)


# --- faked lane A -------------------------------------------------------------------------------------------

class FakeColumnar:
    """DuckDB over in-memory Arrow tables keyed by (kind, table)."""

    def __init__(self, tables: dict):
        self.tables = tables

    @contextmanager
    def connect(self, **kw):
        con = duckdb.connect()
        try:
            yield con
        finally:
            con.close()

    def table_view(self, con, session, tenant_id, version_id, table, *, kind="table", columns=None, view=None):
        con.register(view, self.tables[(kind, table)])
        return view

    def register_rows(self, con, view, rows):
        con.register(view, rows)
        return view

    def stream(self, con, sql, params=None, batch_rows=50_000):
        yield from con.execute(sql, params or []).fetch_record_batch(batch_rows)


def fake_snapshot(monkeypatch, tables: dict, *, mode: str = "delta", baseline: str | None = None, purged: bool = False,
                  events: list | None = None, manifest_sha256: str = "m" * 64) -> dict:
    """Make the sealed snapshot read as ``tables`` ({(kind, table): pa.Table}). Returns the manifest dict, whose
    ``events`` and ``purged`` a test may change between calls."""
    from api.services import columnar, snapshot_store
    man = {"extraction_mode": mode, "baseline_version_id": baseline, "purged": purged, "events": events or [],
           "manifest_sha256": manifest_sha256}
    fake = FakeColumnar(tables)
    for name in ("connect", "table_view", "register_rows", "stream"):
        monkeypatch.setattr(columnar, name, getattr(fake, name))
    monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: man)
    monkeypatch.setattr(snapshot_store, "current_objects", lambda s, t, v, kind="table": {
        t: {} for (k, t) in tables if k == kind})
    return man


def delta_table(key_fields: tuple[str, ...], keys: list[tuple], ops: list[str]) -> pa.Table:
    cols = {f: [k[i] for k in keys] for i, f in enumerate(key_fields)}
    return pa.table({**cols, "op": ops, "hash_before": ["a"] * len(ops), "hash_after": ["b"] * len(ops)})


def cdhdr_table(*docs: tuple) -> pa.Table:
    names = ("OBJECTCLAS", "OBJECTID", "CHANGENR", "USERNAME", "UDATE", "UTIME", "TCODE", "CHANGE_IND")
    return pa.table({n: [d[i] for d in docs] for i, n in enumerate(names)})


# --- faked object store --------------------------------------------------------------------------------------

class _Resp:
    def __init__(self, data: bytes):
        self.data = data

    def read(self):
        return self.data

    def stream(self, n):
        for i in range(0, len(self.data), n):
            yield self.data[i:i + n]

    def close(self):
        pass

    def release_conn(self):
        pass


class FakeStore:
    """One dict standing in for MinIO: the storage service, the minio client and the dataset reader."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []

    def upload_file(self, bucket, key, data, ct="", suppress=True):
        self.objects[key] = bytes(data)
        self.uploads.append(key)
        return key

    def download_file(self, bucket, key):
        return self.objects[key]

    def fput_object(self, bucket, key, path, ct=""):
        self.objects[key] = Path(path).read_bytes()

    def get_object(self, bucket, key):
        return _Resp(self.objects[key])

    def list_objects(self, bucket, prefix=""):
        return [type("O", (), {"object_name": k}) for k in sorted(self.objects) if k.startswith(prefix)]


def fake_object_store(monkeypatch) -> FakeStore:
    from api.services import storage, suppression
    from workers import dataset
    st = FakeStore()
    monkeypatch.setattr(storage, "upload_file", st.upload_file)
    monkeypatch.setattr(storage, "download_file", st.download_file)
    monkeypatch.setattr(storage, "get_minio_client", lambda: st)
    monkeypatch.setattr(dataset, "_client", lambda: st)
    monkeypatch.setattr(suppression, "filter_parquet", lambda name, data: (data, {}, None))
    return st


def no_celery(monkeypatch) -> list:
    """Capture send_task instead of reaching a broker."""
    from workers.celery_app import celery_app
    sent: list = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args=None, task_id=None, **kw: sent.append((name, args, task_id)))
    return sent


# --- routes ---------------------------------------------------------------------------------------------------

_AUTH_ORIG: dict = {}  # the middleware globals route_app replaces; go() puts them back
_USERS: dict[str, str] = {}  # every token route_app has been given since go(): a second app must not unseat the first's


def route_app(eng, tid: str, routers: list, users: dict[str, str]):
    """An app with ``routers`` over LocalAuthMiddleware; the bearer token is the user id. Returns (app, async engine)."""
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import api.middleware.local_auth as local_auth
    from api.deps import Tenant, get_db, get_tenant
    from api.middleware.local_auth import LocalAuthMiddleware

    aeng = create_async_engine(eng.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db():
        async with factory() as s:
            yield s

    api = FastAPI()
    api.add_middleware(LocalAuthMiddleware)
    for r in routers:
        api.include_router(r)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "T", [])
    _AUTH_ORIG.update({k: getattr(local_auth, k) for k in ("_load_jwt_secret", "decode_access_token") if k not in _AUTH_ORIG})
    local_auth._load_jwt_secret = lambda: "test-secret"
    _USERS.update(users)
    local_auth.decode_access_token = lambda token, secret: (
        {"sub": token, "email": f"{_USERS[token]}@example.test"} if token in _USERS else None)
    return api, aeng


def headers(uid: str, role: str = "admin") -> dict:
    return {"Authorization": f"Bearer {uid}", "X-User-Role": role}


def go(coro, aeng):
    async def main():
        try:
            return await coro
        finally:
            await aeng.dispose()

    try:
        return asyncio.run(main())
    finally:
        import api.middleware.local_auth as local_auth
        for k, v in _AUTH_ORIG.items():
            setattr(local_auth, k, v)
        _AUTH_ORIG.clear()
        _USERS.clear()
