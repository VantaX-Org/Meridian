"""The per-run ledger of SAP interface calls (slice C4): counted by the guard, stored per run, served per system.

Acceptance (sap-certification.md C4): an extraction on the fake connector writes one row per interface with the
right count. The database half runs with MERIDIAN_TEST_DB_URL (migration 258 applied).
"""
from __future__ import annotations

import asyncio
import os
import uuid
from collections import Counter

import pytest
from sqlalchemy import create_engine, text

from sap import interface_register as ir
from tests.sap.fake_rfc import FakeRFCConnector
from tests.sap.test_interface_policy import _ap_tables, _extract


def _extraction(monkeypatch):
    """A full extraction plan (accounts payable) on the fake connector, inside one recording, as a run does."""
    with ir.recording() as ledger:
        fake = FakeRFCConnector(_ap_tables())
        fake.interface_guard.bind("any", "MERIDIAN_RFC")
        _extract(fake, monkeypatch)
    sent = Counter(fm for f in fake.fakes for fm, _ in f.calls)
    return ledger.rows(), sent


def test_an_extraction_gives_one_row_per_interface_with_the_calls_sap_saw(monkeypatch):
    monkeypatch.delenv(ir.POLICY_ENV, raising=False)
    rows, sent = _extraction(monkeypatch)
    assert [r["interface"] for r in rows] == sorted({r["interface"] for r in rows})  # one row each
    assert {r["interface"]: r["calls"] for r in rows} == dict(sent)
    assert sent["RFC_READ_TABLE"] > 2
    r = next(r for r in rows if r["interface"] == "RFC_READ_TABLE")
    assert (r["kind"], r["state"], r["policy"], r["technical_user"], r["system_type"]) == \
        ("rfc", "noAPI", "any", "MERIDIAN_RFC", "rfc")
    assert r["first_at"] <= r["last_at"] and r["refused"] == 0


def test_the_extraction_task_stores_the_ledger_under_its_version_even_when_it_fails(monkeypatch):
    from workers.tasks import run_extraction as rx

    stored: list = []
    monkeypatch.setattr(rx, "store_interface_calls", lambda *a: stored.append(a))

    def run(self, tenant_id, system_id, *a):
        fake = FakeRFCConnector(_ap_tables())
        fake.read_table("LFA1", ["LIFNR"])
        raise RuntimeError("SAP went away")

    monkeypatch.setattr(rx, "_extract_run", run)
    with pytest.raises(RuntimeError):
        rx._extract(None, "t1", "s1", ["accounts_payable"], False, "data", None, False, "lbl", None, False, "data")
    (tenant, system, kind, run_id, rows), = stored
    assert (tenant, system, kind) == ("t1", "s1", "extraction") and uuid.UUID(run_id)
    assert {r["interface"] for r in rows} >= {"RFC_READ_TABLE"}


URL = os.environ.get("MERIDIAN_TEST_DB_URL", "")
pg = pytest.mark.skipif(not URL, reason="requires MERIDIAN_TEST_DB_URL")


@pg
def test_stored_rows_add_up_on_resume_and_the_system_page_serves_them(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from api import deps as api_deps
    from api.main import app
    from api.services import interface_ledger
    from tests.route_auth import patch_tenant
    from workers.db import tenant_session

    monkeypatch.delenv(ir.POLICY_ENV, raising=False)
    rows, sent = _extraction(monkeypatch)
    engine = create_engine(URL)
    tid, other, sid = (str(uuid.uuid4()) for _ in range(3))
    with engine.begin() as c:
        for t in (tid, other):
            c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :id)"), {"id": t})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type, host, client, sysnr, "
                       "interface_policy) VALUES (:s, :t, 'ECC', 'ecc', 'sap-host', '100', '00', 'classic')"),
                  {"s": sid, "t": tid})
    try:
        for _ in range(2):  # a resumed run adds its calls to the same rows
            with tenant_session(engine, tid) as s:
                assert interface_ledger.store(s, tid, sid, "extraction", "v-1", rows) == len(rows)
                s.commit()
        with engine.begin() as c:  # row level security, as the app role (the test user bypasses it)
            c.execute(text("SET LOCAL ROLE meridian_app"))
            count = "SELECT count(*) FROM sap_interface_calls WHERE system_id = CAST(:s AS uuid)"
            for t, n in ((other, 0), (tid, len(rows))):
                c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t})
                assert c.execute(text(count), {"s": sid}).scalar() == n

        patch_tenant(monkeypatch, tid)

        async def get(path):
            await api_deps.engine.dispose()
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                return await c.get(path, headers={"X-User-Role": "viewer", "Authorization": "Bearer test-token"})

        r = asyncio.run(get(f"/api/v1/systems/{sid}/interfaces"))
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["policy"], body["policy_setting"], body["deployment_default"]) == ("classic", "classic", "any")
        assert body["source"]["commit"].startswith("f5ca7597") and body["source"]["licence"] == "Apache-2.0"
        by_id = {e["id"]: e for e in body["interfaces"]}
        assert by_id["RFC_READ_TABLE"]["allowed"] and not by_id["RODPS_REPL_ODP_OPEN"]["allowed"]
        assert by_id["RFC_READ_TABLE"]["authorisation"] .startswith("S_RFC: RFC_TYPE FUGR, RFC_NAME SDTX")
        assert "sf.odata_v2" not in by_id  # only this system type's interfaces
        (run,) = body["runs"]
        assert run["run_id"] == "v-1" and run["calls"] == 2 * sum(sent.values())
        assert {x["interface"]: x["calls"] for x in run["rows"]} == {k: 2 * v for k, v in sent.items()}
        assert asyncio.run(get(f"/api/v1/systems/{uuid.uuid4()}/interfaces")).status_code == 404
        assert asyncio.run(get("/api/v1/systems/not-a-uuid/interfaces")).status_code == 404
    finally:
        with engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
            c.execute(text("DELETE FROM sap_systems WHERE tenant_id = :t"), {"t": tid})  # cascades to the ledger
            c.execute(text("DELETE FROM tenants WHERE id IN (:a, :b)"), {"a": tid, "b": other})
        engine.dispose()
