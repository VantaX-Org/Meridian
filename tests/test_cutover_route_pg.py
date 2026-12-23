"""Cutover routes: permissions, 422 and 409 cases, the runbook export in the report history (W4 spec 9.3).
Needs MERIDIAN_TEST_DB_URL."""
import pytest
from sqlalchemy import text

from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, new_wave
from tests.m2_client import make_client

pytestmark = [PG, pytest.mark.anyio]
H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
VIEWER = {"X-User-Role": "viewer", "Authorization": "Bearer test-token"}


async def test_routes(monkeypatch):
    eng = seed.engine()
    w, wid, _ = new_wave(eng, ["fi_gl"])
    deps, client = make_client(monkeypatch, w["tid"], w["admin"])
    await deps.engine.dispose()
    base = f"/api/v1/migration/waves/{wid}/cutover"
    async with client:
        assert (await client.post(f"{base}/seed", headers=VIEWER)).status_code == 403
        added = (await client.post(f"{base}/seed", headers=H)).json()["added"]
        assert added == 6
        listing = (await client.get(f"{base}/steps", headers=VIEWER)).json()
        assert len(listing["items"]) == 6 and [s["stage"] for s in listing["stages"]] == ["mock1", "mock2", "dress", "cutover"]
        first, last = listing["items"][0], listing["items"][-1]
        # a loop is refused with the steps named; a foreign predecessor is refused
        loop = await client.patch(f"/api/v1/migration/cutover/steps/{first['id']}", headers=H,
                                  json={"depends_on": [last["id"]]})
        assert loop.status_code == 422 and loop.json()["cycle"][0] == loop.json()["cycle"][-1]
        foreign = await client.post(f"{base}/steps", headers=H, json={
            "name": "X", "kind": "manual", "depends_on": ["00000000-0000-0000-0000-000000000001"]})
        assert foreign.status_code == 422
        # removing a step another depends on is a conflict
        assert (await client.delete(f"/api/v1/migration/cutover/steps/{first['id']}", headers=H)).status_code == 409
        assert (await client.delete(f"/api/v1/migration/cutover/steps/{last['id']}", headers=H)).status_code == 204
        # timings: finish before start is 422, a viewer may not enter one
        t = {"stage": "mock1", "started_at": "2026-11-01T10:00:00Z", "finished_at": "2026-11-01T09:00:00Z"}
        assert (await client.post(f"/api/v1/migration/cutover/steps/{first['id']}/timings", headers=H, json=t)).status_code == 422
        t["finished_at"] = "2026-11-01T11:00:00Z"
        assert (await client.post(f"/api/v1/migration/cutover/steps/{first['id']}/timings", headers=VIEWER, json=t)).status_code == 403
        ok = (await client.post(f"/api/v1/migration/cutover/steps/{first['id']}/timings", headers=H, json=t)).json()
        assert ok["seconds"] == 3600
        assert (await client.get(f"{base}/simulation", headers=H)).status_code == 404
        sim = (await client.post(f"{base}/simulate", headers=H, json={})).json()
        assert sim["verdict"] == "incomplete" and sim["id"] is None
        assert (await client.post(f"{base}/simulate", headers=VIEWER, json={"save": True})).status_code == 403
        # the runbook export lands in the report history
        r = await client.get(f"{base}/runbook.xlsx", headers=H)
        assert r.status_code == 200 and r.content[:2] == b"PK"
    with seed.tenant_conn(eng, w["tid"]) as c:
        assert c.execute(text("SELECT count(*) FROM report_files WHERE tenant_id = :t AND kind = 'cutover_runbook'"),
                         {"t": w["tid"]}).scalar() == 1
