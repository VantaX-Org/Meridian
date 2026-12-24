"""Source guard endpoints (docs/phase2 section 10.4) against real Postgres: shapes, permissions, tenant isolation."""
from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture(autouse=True)
def dev_roles(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")


def _run_row(eng, tid, vid, scope="S1"):
    from sqlalchemy import text
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        c.execute(text("INSERT INTO source_guard_runs (tenant_id, version_id, scope, status, decisions_checked, flagged, "
                       "flagged_named, tables_compared, tables_not_compared, changedocs) VALUES "
                       "(:t, :v, :s, 'done', 5, 2, 1, 3, '{ZTAB}', true)"), {"t": tid, "v": vid, "s": scope})


def test_runs_shape_permissions_and_isolation(monkeypatch):
    eng = sup.owner_engine()
    tid, other = sup.tenant(eng), sup.tenant(eng)
    adm, viewer = sup.user(eng, tid, "adm"), sup.user(eng, tid, "vw", "viewer")
    _run_row(eng, tid, sup.version(eng, tid, {"system_id": "S1"}))
    _run_row(eng, other, sup.version(eng, other, {"system_id": "S1"}))
    from api.routes.source_guard import router
    app, aeng = sup.route_app(eng, tid, [router], {adm: "adm", viewer: "vw"})

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get("/api/v1/source-guard/runs", headers=sup.headers(viewer, "viewer"))
            assert r.status_code == 200, r.text
            (item,) = r.json()["items"]                                 # the other tenant's run is not here
            assert item["status"] == "done" and item["decisions_checked"] == 5 and item["flagged"] == 2
            assert item["flagged_named"] == 1 and item["tables_not_compared"] == ["ZTAB"] and item["changedocs"] is True
            assert set(item) == {"version_id", "baseline_version_id", "status", "decisions_checked", "flagged",
                                 "flagged_named", "tables_compared", "tables_not_compared", "changedocs", "field_detail",
                                 "flagged_judged", "created_at"}
            assert (await c.get("/api/v1/source-guard/runs?system_id=S2", headers=sup.headers(adm))).json() == {"items": []}
            return None

    sup.go(scenario(), aeng)


def test_run_queues_for_admin_only_and_knows_its_versions(monkeypatch):
    eng = sup.owner_engine()
    tid, other = sup.tenant(eng), sup.tenant(eng)
    adm, viewer = sup.user(eng, tid, "adm"), sup.user(eng, tid, "vw", "viewer")
    mine, theirs = sup.version(eng, tid, {}), sup.version(eng, other, {})
    from api.routes.source_guard import router
    from workers.tasks import decision_guard
    sent = []
    monkeypatch.setattr(decision_guard.run_source_guard, "delay", lambda *a: sent.append(a) or type("J", (), {"id": "job-1"})())
    app, aeng = sup.route_app(eng, tid, [router], {adm: "adm", viewer: "vw"})

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/api/v1/source-guard/run", json={"version_id": mine}, headers=sup.headers(adm))
            assert r.status_code == 202 and r.json() == {"job_id": "job-1"} and sent == [(tid, mine)]
            assert (await c.post("/api/v1/source-guard/run", json={"version_id": mine},
                                 headers=sup.headers(viewer, "viewer"))).status_code == 403
            assert (await c.post("/api/v1/source-guard/run", json={"version_id": theirs},
                                 headers=sup.headers(adm))).status_code == 404
            assert (await c.post("/api/v1/source-guard/run", json={"version_id": "nope"},
                                 headers=sup.headers(adm))).status_code == 404

    sup.go(scenario(), aeng)
