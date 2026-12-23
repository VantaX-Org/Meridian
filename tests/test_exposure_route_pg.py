"""Lane C: GET /insights/exposure/{metric}/documents on a real database (lane A's evidence functions faked)."""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text

from tests import blast_seed as bs
from tests import workflow_seed as seed
from tests.m2_client import make_client

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
METRIC = "exposure_open_payables"


@pytest.fixture
def world(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    ev = bs.evidence(eng, w)
    bs.fake_evidence(monkeypatch, ev, w["tid"])
    vid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, run_at) VALUES (:v, :t, 'complete', now())"),
                  {"v": vid, "t": w["tid"]})
        c.execute(text("INSERT INTO proven_cost_results (tenant_id, version_id, metric, amount, currency, by_currency, "
                       "documents, check_ids, items, evidence_run_id) VALUES (:t, :v, :m, 100, 'ZAR', "
                       "'{\"ZAR\": 100}', 5, '{AP_1}', '[]', :r)"),
                  {"t": w["tid"], "v": vid, "m": METRIC, "r": ev["run_id"]})
    yield eng, w, ev, vid
    bs.cleanup(eng, w)
    eng.dispose()


async def _get(monkeypatch, w, path):
    deps, client = make_client(monkeypatch, w["tid"], w["alice"])
    await deps.engine.dispose()
    async with client:
        return await client.get(path, headers=H)


@pytest.mark.anyio
async def test_unknown_metric_and_missing_row_are_404(world, monkeypatch):
    eng, w, ev, vid = world
    assert (await _get(monkeypatch, w, f"/api/v1/insights/exposure/nope/documents?version_id={vid}")).status_code == 404
    other = str(uuid.uuid4())
    assert (await _get(monkeypatch, w, f"/api/v1/insights/exposure/{METRIC}/documents?version_id={other}")).status_code == 404
    assert (await _get(monkeypatch, w, f"/api/v1/insights/exposure/exposure_open_sales_orders/documents?version_id={vid}")
            ).status_code == 404


@pytest.mark.anyio
async def test_purged_evidence_is_410(world, monkeypatch):
    eng, w, ev, vid = world
    from api.services import blast
    monkeypatch.setattr(blast, "purged", lambda s, t, r: True)
    r = await _get(monkeypatch, w, f"/api/v1/insights/exposure/{METRIC}/documents?version_id={vid}")
    assert r.status_code == 410


@pytest.mark.anyio
async def test_a_newer_evidence_run_is_410(world, monkeypatch):
    """The row was computed from an older run: its documents are no longer readable."""
    eng, w, ev, vid = world
    from api.services import process_evidence as pe
    run = pe.current(None, w["tid"], ev["system_id"])
    monkeypatch.setattr(pe, "current", lambda s, t, sys: {**run, "id": str(uuid.uuid4())})
    r = await _get(monkeypatch, w, f"/api/v1/insights/exposure/{METRIC}/documents?version_id={vid}")
    assert r.status_code == 410


@pytest.mark.anyio
async def test_limit_is_bounded(world, monkeypatch):
    eng, w, ev, vid = world
    r = await _get(monkeypatch, w, f"/api/v1/insights/exposure/{METRIC}/documents?version_id={vid}&limit=500")
    assert r.status_code == 422
