"""The shadow load endpoints (spec section 9.1): permissions, paging, the flag, and object scope on the records list."""
from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy.orm import Session

from api.config import settings
from api.services.migration import shadow_load as sl
from api.services.migration import shadow_predictors as sp
from sap.ddic import get_dictionary
from tests._w4a_seed import PG, _as, engine, install, load_frame, rk, upload, world
from tests.m2_client import headers, make_client
from tests.m2_seed import seed_m2

pytestmark = PG
CMAP = '{"key": ["LIFNR", "BUKRS"], "msg_type": "Type"}'


@pytest.fixture(scope="module")
def eng():
    e = engine()
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    install(monkeypatch, tmp_path)


def _two_modules(eng, tid, run):
    """The run's prediction again, with five records of material_master and five of sd_customer_master."""
    sink = sp.ShadowSink(b"k" * 32, "live")
    frame = load_frame(["0001"] * 10)
    sink.begin_table("LFB1", frame, pd.Series([rk(i) for i in range(10)]))
    for module, lo in (("material_master", 0), ("sd_customer_master", 5)):
        sink.module = module
        keys = pd.Series([rk(i) for i in range(lo, lo + 5)])
        sink.add("LFB1", keys, "check_table_value", "LFB1.ZTERM", "high", "target_live_config", pd.Series(["Z099"] * 5))
    with eng.begin() as c:
        _as(c, tid)
        sl.record(Session(bind=c), tid, run, sink, {}, None, get_dictionary("s4hana"), records=10)


@pytest.fixture
def run(eng):
    s = seed_m2(eng)
    with eng.begin() as c:
        from sqlalchemy import text

        c.execute(text("INSERT INTO steward_assignments (tenant_id, module, slice_kind, slice_value, steward_user_id, source) "
                       "VALUES (:t, 'material_master', 'none', '', :u, 'manual')"), {"t": s["tid"], "u": s["bob"]})
    w = world(eng, ["0001"] * 10, {i: "Z099" for i in range(10)}, tenant=s["tid"])
    _two_modules(eng, s["tid"], w.r)
    return s, w


async def _client(monkeypatch, tid, sub):
    deps, client = make_client(monkeypatch, tid, sub)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_read_permissions_paging_and_the_summary(run, monkeypatch):
    s, w = run
    base = f"/api/v1/migration/runs/{w.r}"
    async with await _client(monkeypatch, s["tid"], s["user"]) as client:
        r = (await client.get(f"{base}/shadow", headers=headers("viewer"))).json()
        assert r["records"] == 10 and r["predicted_fail"] == 10 and r["match"] is None
        g = (await client.get(f"{base}/shadow/groups", headers=headers("viewer"))).json()["items"]
        assert {x["module"] for x in g} == {"material_master", "sd_customer_master"}
        p1 = (await client.get(f"{base}/shadow/records?predictor=SL-CT&limit=4", headers=headers("viewer"))).json()
        assert len(p1["items"]) == 4 and p1["next"]
        p2 = (await client.get(f"{base}/shadow/records?predictor=SL-CT&limit=4&after={p1['next']}",
                               headers=headers("viewer"))).json()
        assert not {i["record_key"] for i in p1["items"]} & {i["record_key"] for i in p2["items"]}
        # writing needs more than a view: a viewer cannot upload, compare or delete
        assert (await client.post(f"{base}/shadow/compare", json={}, headers=headers("viewer"))).status_code == 403
        assert (await client.post(f"{base}/load-logs", headers=headers("viewer"),
                                  files={"file": ("l.csv", b"a,b\n1,2\n")})).status_code == 403
        assert (await client.post("/api/v1/migration/load-logs/preview", headers=headers("viewer"),
                                  files={"file": ("l.csv", b"a,b\n1,2\n")})).status_code == 403
        assert (await client.post(f"{base}/shadow/compare", json={}, headers=headers("admin"))).status_code == 409  # no log yet


@pytest.mark.anyio
async def test_an_assigned_steward_sees_only_the_records_of_their_object(run, monkeypatch):
    s, w = run
    url = f"/api/v1/migration/runs/{w.r}/shadow/records?predictor=SL-CT&limit=50"
    from api.services import object_access

    deps, client = make_client(monkeypatch, s["tid"], s["bob"])   # as a signed-in steward: no dev role header
    monkeypatch.delenv("MERIDIAN_DEV_ROLE_HEADER", raising=False)
    monkeypatch.setattr("api.middleware.local_auth.decode_access_token", lambda *_a, **_k: {
        "sub": s["bob"], "email": "bob@example.com", "role": "steward", "tenant_id": s["tid"]})
    object_access._cache.clear()
    await deps.engine.dispose()
    async with client:
        mine = (await client.get(url, headers={"Authorization": "Bearer test-token"})).json()["items"]
        assert {i["record_key"] for i in mine} == {rk(i) for i in range(5)}      # material_master's five
    async with await _client(monkeypatch, s["tid"], s["user"]) as client:
        everyone = (await client.get(url, headers=headers("admin"))).json()["items"]
        assert {i["record_key"] for i in everyone} == {rk(i) for i in range(10)}


@pytest.mark.anyio
async def test_the_flag_off_answers_404(run, monkeypatch):
    s, w = run
    monkeypatch.setattr(settings, "shadow_load", False)
    async with await _client(monkeypatch, s["tid"], s["user"]) as client:
        for path in (f"/api/v1/migration/runs/{w.r}/shadow", f"/api/v1/migration/runs/{w.r}/shadow/groups",
                     "/api/v1/migration/shadow/predictors"):
            assert (await client.get(path, headers=headers("admin"))).status_code == 404, path


@pytest.mark.anyio
async def test_the_load_simulation_carries_the_shadow_groups_and_match(run, monkeypatch, eng):
    from tests._w4a_seed import compare_and_learn, log_csv

    s, w = run
    upload(eng, w, log_csv([(0, "E", "F2", "123", "bad")]))
    compare_and_learn(eng, w)
    async with await _client(monkeypatch, s["tid"], s["user"]) as client:
        r = await client.get(f"/api/v1/migration/runs/{w.r}/load-simulation", headers=headers("viewer"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["match"] and body["match"]["scope_records"] == 10 and body["match"]["tp"] == 1
