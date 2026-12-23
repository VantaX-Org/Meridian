"""Key forecast endpoints (docs/phase2/W2-semantic-spec.md section 11.2) on real Postgres: shapes, permissions,
object scope, tenant isolation. Skipped without MERIDIAN_TEST_DB_URL; not run where it was built (no local Postgres)."""
from __future__ import annotations

import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests import test_replay_support as sup
from tests.test_key_forecast_pg import body, w  # noqa: F401  (w is a fixture)

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
SCENARIO_KEYS = {"id", "name", "kind", "target", "sources", "objects", "status", "agreed_by_label", "agreed_at",
                 "created_at", "updated_at", "latest_run"}


@pytest.fixture(autouse=True)
def dev_roles(monkeypatch):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")


def test_shapes_permissions_and_tenant_isolation(w):
    from api.routes.key_forecasts import router
    adm, viewer = sup.user(w.eng, w.tid, "adm"), sup.user(w.eng, w.tid, "vw", "viewer")
    app, aeng = sup.route_app(w.eng, w.tid, [router], {adm: "adm", viewer: "vw"})
    other = sup.tenant(w.eng)
    stranger = sup.user(w.eng, other, "x")
    app2, aeng2 = sup.route_app(w.eng, other, [router], {stranger: "x"})

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            h, v = sup.headers(adm), sup.headers(viewer, "viewer")
            r = await c.post("/api/v1/key-forecasts/scenarios", json=body(w), headers=h)
            assert r.status_code == 201 and set(r.json()) == SCENARIO_KEYS, r.text
            sid = r.json()["id"]
            assert (await c.post("/api/v1/key-forecasts/scenarios", json=body(w, "y"), headers=v)).status_code == 403
            assert (await c.post("/api/v1/key-forecasts/scenarios", json={"name": "z"}, headers=h)).status_code == 422
            assert (await c.get("/api/v1/key-forecasts/scenarios", headers=v)).json()["items"][0]["id"] == sid
            assert (await c.get(f"/api/v1/key-forecasts/scenarios/{sid}/rules", headers=v)).json() == {"items": []}
            run = await c.post(f"/api/v1/key-forecasts/scenarios/{sid}/run", headers=h)
            assert run.status_code == 409                          # neither side has a sealed snapshot
            assert (await c.get(f"/api/v1/key-forecasts/scenarios/{uuid.uuid4()}", headers=h)).status_code == 404
            bad = await c.get(f"/api/v1/key-forecasts/runs/{uuid.uuid4()}/collisions?object=bogus", headers=h)
            assert bad.status_code == 400
            assert (await c.get(f"/api/v1/key-forecasts/scenarios/{sid}/mapping?object=customer", headers=v)).status_code == 403
            assert (await c.delete(f"/api/v1/key-forecasts/scenarios/{sid}", headers=v)).status_code == 403
        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://t") as c:
            h = sup.headers(stranger)
            assert (await c.get(f"/api/v1/key-forecasts/scenarios/{sid}", headers=h)).status_code == 404
            assert (await c.get("/api/v1/key-forecasts/scenarios", headers=h)).json() == {"items": []}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            gone = await c.delete(f"/api/v1/key-forecasts/scenarios/{sid}", headers=sup.headers(adm))
            assert gone.status_code == 204, gone.text

    sup.go(scenario(), aeng)
    sup.go(sup_noop(), aeng2)


async def sup_noop():
    return None
