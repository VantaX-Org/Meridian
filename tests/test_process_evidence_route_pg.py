"""Process evidence endpoints, section 13.1: shapes, 409 while locked, 422 for another system type, tenant isolation.
Skipped without MERIDIAN_TEST_DB_URL."""
from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests.test_attention_pg import add_user, owner  # noqa: F401  (fixtures)
from tests.test_evidence_store_pg import _seed_run, _seed_system
from tests.test_subject_requests_pg import _schema, pg  # noqa: F401


def serve(owner, monkeypatch, tid: str, scenario: Callable[[AsyncClient], Awaitable[None]]) -> None:
    from fastapi import FastAPI, Request
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
    from starlette.responses import Response

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import process_evidence as route

    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    aeng = create_async_engine(owner.url.set(drivername="postgresql+asyncpg"))
    factory = async_sessionmaker(aeng, expire_on_commit=False)

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as s:
            yield s

    async def _as_user(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.local_user_id = request.headers.get("x-test-uid")
        return await call_next(request)

    api = FastAPI()
    api.include_router(route.router)
    api.add_middleware(BaseHTTPMiddleware, dispatch=_as_user)
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.UUID(tid), "PE", [])

    async def main() -> None:
        try:
            async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as c:
                await scenario(c)
        finally:
            await aeng.dispose()

    asyncio.run(main())


class _Redis:
    def __init__(self, free=True):
        self.free = free

    def set(self, key, value, nx=False, ex=None):
        ok, self.free = self.free, False
        return True if ok else None


class _Chain:
    sent: list = []

    def __init__(self, *sigs):
        self.sigs = sigs

    def apply_async(self, **kw):
        _Chain.sent.append((self.sigs, kw))
        return self


def _admin(owner, tid):
    with owner.begin() as c:
        return add_user(c, tid, "admin", "admin")


@pg
def test_start_run_shape_409_and_422(owner, monkeypatch):
    from api.services import task_progress

    tid, sid = _seed_system(owner)
    _, other = _seed_system(owner, "successfactors")
    uid = _admin(owner, tid)
    with owner.begin() as c:   # the successfactors system must belong to the same tenant
        c.execute(__import__("sqlalchemy").text("UPDATE sap_systems SET tenant_id = :t WHERE id = :s"),
                  {"t": tid, "s": other})
    client = _Redis()
    _Chain.sent = []
    monkeypatch.setattr(task_progress, "_redis_client", lambda: client)
    monkeypatch.setattr("workers.tasks.run_process_discovery.release_lock", lambda *a: setattr(client, "free", True))
    monkeypatch.setattr("api.routes.process_evidence.chain", _Chain)
    h = {"x-test-uid": uid}

    async def scenario(c: AsyncClient) -> None:
        r = await c.post(f"/api/v1/systems/{sid}/process-evidence/runs", headers=h)
        assert r.status_code == 202, r.text
        body = r.json()
        assert set(body) == {"run_id", "job_id"} and body["job_id"] == f"pe-{body['run_id']}"
        (sigs, kw), = _Chain.sent
        extraction, build = sigs
        assert extraction.kwargs["purpose"] == "process_evidence" and extraction.kwargs["analyse"] is False
        assert "process_evidence" in extraction.args[2] and build.args[2] == body["run_id"]
        assert "link_error" in kw
        run = (await c.get(f"/api/v1/process-evidence/runs/{body['run_id']}", headers=h)).json()
        assert set(run) == {"id", "system_id", "version_id", "status", "changedoc_from", "doc_from", "evidence_date",
                            "values_mode", "coverage", "stages", "manifest_sha256", "error", "requested_by_label",
                            "created_at", "finished_at"}
        assert run["status"] == "extracting" and run["version_id"] == build.args[3] and run["values_mode"] == "masked"
        # the lock is held by the run, so a second start is refused
        assert (await c.post(f"/api/v1/systems/{sid}/process-evidence/runs", headers=h)).status_code == 409
        # a system type other than ECC or S/4HANA on premise
        client.free = True
        assert (await c.post(f"/api/v1/systems/{other}/process-evidence/runs", headers=h)).status_code == 422
        assert (await c.post(f"/api/v1/systems/{uuid.uuid4()}/process-evidence/runs", headers=h)).status_code == 404
        listed = (await c.get(f"/api/v1/systems/{sid}/process-evidence/runs?limit=5", headers=h)).json()
        assert [i["id"] for i in listed["items"]] == [body["run_id"]]

    serve(owner, monkeypatch, tid, scenario)


@pg
def test_current_and_isolation(owner, monkeypatch):
    tid, sid = _seed_system(owner)
    uid = _admin(owner, tid)
    _seed_run(owner, tid, sid, status="done", days_ago=30)
    rid, _ = _seed_run(owner, tid, sid, status="partial", days_ago=1)
    _seed_run(owner, tid, sid, status="failed", days_ago=0)
    h = {"x-test-uid": uid}
    # The seed dates evidence from the database's current_date (its session time zone); the route ages it by the
    # API host's date.today(). Between midnight and the zone offset the two differ by a day, so the expected age
    # is computed from the same two clocks instead of a literal 1.
    with owner.connect() as c:
        evidence_date = c.execute(text("SELECT current_date")).scalar_one() - timedelta(days=1)
    expected_age = (date.today() - evidence_date).days

    async def mine(c: AsyncClient) -> None:
        cur = (await c.get(f"/api/v1/systems/{sid}/process-evidence/current", headers=h)).json()
        assert set(cur) == {"run", "stale", "age_days"} and cur["run"]["id"] == rid
        assert cur["stale"] is False and cur["age_days"] == expected_age
        flow = await c.get(f"/api/v1/process-evidence/runs/{rid}/flow?doc_type=purchase_order&doc_key=4500000001",
                           headers=h)
        assert flow.status_code == 200 and set(flow.json()) == {"items"}      # nothing stored for this run: empty, not an error
        assert (await c.get(f"/api/v1/process-evidence/runs/{rid}/flow", headers=h)).status_code == 422
        assert (await c.get("/api/v1/process-evidence/runs/not-a-uuid", headers=h)).status_code == 404

    serve(owner, monkeypatch, tid, mine)
    tid2, _sid2 = _seed_system(owner)
    uid2 = _admin(owner, tid2)

    async def theirs(c: AsyncClient) -> None:
        h2 = {"x-test-uid": uid2}
        assert (await c.get(f"/api/v1/process-evidence/runs/{rid}", headers=h2)).status_code == 404
        assert (await c.get(f"/api/v1/systems/{sid}/process-evidence/runs", headers=h2)).json() == {"items": []}
        cur = (await c.get(f"/api/v1/systems/{sid}/process-evidence/current", headers=h2)).json()
        assert cur == {"run": None, "stale": True, "age_days": None}
        assert (await c.post(f"/api/v1/systems/{sid}/process-evidence/runs", headers=h2)).status_code == 404

    serve(owner, monkeypatch, tid2, theirs)
