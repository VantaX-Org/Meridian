"""The readiness routes: shapes, permissions, the insights list of objects that will miss or do not converge."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from api.services import readiness_forecast as rf
from tests._w4b_seed import issue, seed, session, today
from tests.m2_client import headers, make_client
from tests.test_ledger_support import PG, owner  # noqa: F401

pytestmark = PG


async def as_user(monkeypatch, tid, sub):
    deps, client = make_client(monkeypatch, tid, sub)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_shapes_and_permissions(owner, monkeypatch):
    s = seed(owner)
    for n in range(60):
        issue(owner, s, f"MATNR={n:018d}")
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
    base = f"/api/v1/migration/waves/{s['wave']}"
    async with await as_user(monkeypatch, s["tid"], s["dan"]) as client:
        r = await client.get(f"{base}/readiness", headers=headers("viewer"))
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {"taken_on", "wave", "deadline", "items", "total"}
        assert body["wave"] == {"id": s["wave"], "name": "Wave 1", "stage": "plan", "min_readiness": 95.0}
        row = body["items"][0]
        assert set(row) == {"ref", "label", "module", "records", "ready", "score", "open_rule", "open_decision",
                            "open_load", "forecast"}
        assert row["records"] == 1000 and row["open_rule"] == 60 and row["score"] == 94.0
        assert {"status", "exit_p50", "exit_early", "exit_late", "deadline", "deadline_stage", "required_per_week",
                "confidence", "by_class", "reasons"} <= set(row["forecast"])
        assert (await client.get(f"{base}/readiness?dimension=process", headers=headers("viewer"))).json()["items"]
        assert (await client.get(f"{base}/readiness?dimension=bogus", headers=headers("viewer"))).status_code == 422
        h = (await client.get(f"{base}/readiness/history?days=30", headers=headers("viewer"))).json()["items"]
        assert h and set(h[0]) == {"taken_on", "score", "open_rule", "open_decision", "open_load", "exit_p50"}
        assert (await client.post(f"{base}/readiness/refresh", headers=headers("viewer"))).status_code == 403
        from workers.tasks import readiness_forecast as task

        monkeypatch.setattr(task.snapshot_wave, "delay", lambda *a: type("J", (), {"id": "job-1"})())
        r = await client.post(f"{base}/readiness/refresh", headers=headers("analyst"))
        assert r.status_code == 202 and r.json() == {"job_id": "job-1"}


@pytest.mark.anyio
async def test_insights_lists_only_objects_that_will_miss_or_do_not_converge(owner, monkeypatch):
    s = seed(owner)
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        for module, status in (("material_master", "will_miss"), ("fi_gl", "on_track"), ("controlling", "not_converging")):
            c.execute(text("INSERT INTO readiness_forecasts (tenant_id, wave_id, taken_on, module, status, deadline, "
                           "deadline_stage) VALUES (:t, :w, :d, :m, :s, :d, 'mock1')"),
                      {"t": s["tid"], "w": s["wave"], "d": today(), "m": module, "s": status})
    async with await as_user(monkeypatch, s["tid"], s["dan"]) as client:
        r = await client.get("/api/v1/insights/readiness-forecast", headers=headers("viewer"))
    assert r.status_code == 200, r.text
    w = next(w for w in r.json()["waves"] if w["wave_id"] == s["wave"])
    assert w["status"] == "will_miss" and w["deadline"] == {"stage": "mock1", "date": today().isoformat()}
    assert sorted(m["module"] for m in w["missing"]) == ["controlling", "material_master"]
