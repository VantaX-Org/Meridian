"""The stage plan routes: put, read, actual dates from the stage events, an end before the start refused."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests._w4b_seed import seed
from tests.m2_client import headers, make_client
from tests.test_ledger_support import PG, owner  # noqa: F401

pytestmark = PG


async def as_user(monkeypatch, tid, sub):
    deps, client = make_client(monkeypatch, tid, sub)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_put_read_and_actual_dates_from_events(owner, monkeypatch):
    s = seed(owner)
    base = f"/api/v1/migration/waves/{s['wave']}/stage-plan"
    async with await as_user(monkeypatch, s["tid"], s["ann"]) as client:
        r = await client.get(base, headers=headers("viewer"))
        assert r.status_code == 200 and [i["stage"] for i in r.json()["items"]] == ["mock1", "mock2", "dress", "cutover"]
        # dates relative to today, so a future-date rule on the plan never turns this test into a time bomb
        start = date.today() + timedelta(days=90)
        end, posting = start + timedelta(days=4), start - timedelta(days=1)
        body = {"planned_start": f"{start}T08:00:00Z", "planned_end": f"{end}T08:00:00Z",
                "posting_date": f"{posting}", "parallel_loads": 3, "note": "first mock"}
        assert (await client.put(f"{base}/mock1", json=body, headers=headers("viewer"))).status_code == 403
        r = await client.put(f"{base}/mock1", json=body, headers=headers("admin"))
        assert r.status_code == 200, r.text
        assert r.json()["parallel_loads"] == 3 and r.json()["posting_date"] == f"{posting}"
        bad = await client.put(f"{base}/mock2", json={**body, "planned_end": f"{start - timedelta(days=31)}T00:00:00Z"},
                               headers=headers("admin"))
        assert bad.status_code == 422
        assert (await client.put(f"{base}/nope", json=body, headers=headers("admin"))).status_code == 422
        with owner.begin() as c:   # the stage trigger writes the event; the plan reads it back
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
            c.execute(text("UPDATE migration_waves SET stage = 'mock1' WHERE id = :w"), {"w": s["wave"]})
        mock1 = (await client.get(base, headers=headers("viewer"))).json()["items"][0]
        assert mock1["stage"] == "mock1" and mock1["actual_start"] and mock1["actual_end"] is None
        assert mock1["planned_end"].startswith(f"{end}")
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        assert c.execute(text("SELECT count(*) FROM audit_log WHERE action = 'stage_plan_set' AND tenant_id = :t"),
                         {"t": s["tid"]}).scalar() == 1
