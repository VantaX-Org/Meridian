"""Lane C: the blast routes over real Postgres (lane A's evidence functions faked, tests/blast_seed.py): the record
view, the documents page without evidence, assess and the latest assessment, merge requests, and who may do what."""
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
VIEWER = {"X-User-Role": "viewer", "Authorization": "Bearer test-token"}


@pytest.fixture
def world(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    ev = bs.evidence(eng, w)
    bs.fake_evidence(monkeypatch, ev, w["tid"])
    bid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO remediation_batches (id, tenant_id, name, status, created_by, created_by_label) "
                       "VALUES (:b, :t, 'Base units', 'draft', :u, 'requester@example.com')"),
                  {"b": bid, "t": w["tid"], "u": w["requester"]})
        c.execute(text("INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, field, "
                       "current_value, proposed_value) VALUES (:t, :b, 'S', 'material_master', 'MM_MEINS', 'MATNR=M1', "
                       "'MARA.MEINS', 'EA', 'KG')"), {"t": w["tid"], "b": bid})
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V1", docs=3, by_currency={"ZAR": 70.0})
    bs.totals(eng, w, ev, "material", "po_open_item", "M1", org="WERKS=1000", docs=4)
    yield eng, w, ev, bid
    bs.cleanup(eng, w)
    eng.dispose()


async def _call(monkeypatch, tid, who, method, path, headers=H, body=None):
    deps, client = make_client(monkeypatch, tid, who)
    await deps.engine.dispose()
    async with client:
        return await client.request(method, path, headers=headers, json=body)


@pytest.mark.anyio
async def test_record_view_lists_kinds_with_a_status_and_no_number_for_unread_ones(world, monkeypatch):
    eng, w, ev, _ = world
    r = await _call(monkeypatch, w["tid"], w["alice"], "GET",
                    f"/api/v1/blast/records/accounts_payable/LIFNR=V1?system_id={ev['system_id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body["kinds"], list) and body["evidence"]["run_id"] == ev["run_id"]
    ap = next(k for k in body["kinds"] if k["kind"] == "ap_open_item")
    assert ap["status"] == "ok" and ap["documents"] == 3 and ap["by_currency"] == {"ZAR": 70.0}
    assert all(k["documents"] is None for k in body["kinds"] if k["status"] != "ok")


@pytest.mark.anyio
async def test_documents_without_evidence_is_404(world, monkeypatch):
    eng, w, ev, _ = world
    bs.fake_evidence(monkeypatch, ev, w["tid"], present=False)
    r = await _call(monkeypatch, w["tid"], w["alice"], "GET",
                    f"/api/v1/blast/documents?system_id={ev['system_id']}&object=vendor&object_id=V1&kind=ap_open_item")
    assert r.status_code == 404


@pytest.mark.anyio
async def test_assess_then_latest_and_who_may_assess(world, monkeypatch):
    eng, w, ev, bid = world
    body = {"subject_kind": "fix_batch", "subject_id": bid}
    assert (await _call(monkeypatch, w["tid"], w["alice"], "POST", "/api/v1/blast/assess", VIEWER, body)).status_code == 403
    a = await _call(monkeypatch, w["tid"], w["alice"], "POST", "/api/v1/blast/assess", H, body)
    assert a.status_code == 200, a.text
    got = a.json()
    assert got["subject_kind"] == "fix_batch" and got["subject_id"] == bid and got["records"] >= 1
    assert isinstance(got["kinds"], dict) and isinstance(got["risks"], list)
    latest = await _call(monkeypatch, w["tid"], w["alice"], "GET", f"/api/v1/blast/assessments/fix_batch/{bid}")
    assert latest.status_code == 200 and latest.json()["id"] == got["id"]
    missing = await _call(monkeypatch, w["tid"], w["alice"], "POST", "/api/v1/blast/assess", H,
                          {"subject_kind": "fix_batch", "subject_id": str(uuid.uuid4())})
    assert missing.status_code == 404
    assert (await _call(monkeypatch, w["tid"], w["alice"], "GET",
                        f"/api/v1/blast/assessments/fix_batch/{uuid.uuid4()}")).status_code == 404


@pytest.mark.anyio
async def test_merge_requests_list_and_unknown_request(world, monkeypatch):
    eng, w, ev, _ = world
    r = await _call(monkeypatch, w["tid"], w["alice"], "GET", "/api/v1/merge-requests")
    assert r.status_code == 200 and r.json() == {"items": []}
    nope = await _call(monkeypatch, w["tid"], w["alice"], "POST", f"/api/v1/merge-requests/{uuid.uuid4()}/approve", H, {})
    assert nope.status_code == 404
    bad = await _call(monkeypatch, w["tid"], w["alice"], "POST", f"/api/v1/merge-requests/{uuid.uuid4()}/reject", H, {})
    assert bad.status_code == 422  # a rejection says why
