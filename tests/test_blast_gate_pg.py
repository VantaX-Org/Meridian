"""Lane C: the gate on a real database. Fix batches get the hard step BLAST_STEP under enforce, warn only records,
a risky merge becomes a request for a second person. Lane A's evidence functions are faked (tests/blast_seed.py)."""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import text

from api.config import settings
from tests import blast_seed as bs
from tests import workflow_seed as seed
from tests.m2_client import make_client

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}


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
    bs.totals(eng, w, ev, "material", "po_open_item", "M1", org="WERKS=1000", docs=4)
    yield eng, w, ev, bid
    bs.cleanup(eng, w)
    eng.dispose()


def _q(eng, tid, sql, **p):
    with seed.tenant_conn(eng, tid) as c:
        return c.execute(text(sql), {"t": tid, **p}).fetchall()


async def _post(monkeypatch, tid, who, path, body=None):
    deps, client = make_client(monkeypatch, tid, who)
    await deps.engine.dispose()
    async with client:
        return await client.post(path, headers=H, json=body)


@pytest.mark.anyio
async def test_enforce_appends_step_and_needs_a_third_person(world, monkeypatch):
    eng, w, ev, bid = world
    monkeypatch.setattr(settings, "blast_gate", "enforce")
    url = f"/api/v1/remediation/batches/{bid}/approve"
    first = await _post(monkeypatch, w["tid"], w["alice"], url)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "draft" and first.json()["workflow"]["waiting_step"] == "Open document approval"
    assert [r[0] for r in _q(eng, w["tid"], "SELECT action FROM workflow_events WHERE object_id = :b AND action = "
                                            "'blast_step_added'", b=bid)] == ["blast_step_added"]
    assert (await _post(monkeypatch, w["tid"], w["requester"], url)).status_code == 403   # the requester
    twice = await _post(monkeypatch, w["tid"], w["alice"], url)                             # the first approver
    assert twice.status_code == 403 and "different person" in twice.json()["detail"]
    done = await _post(monkeypatch, w["tid"], w["bob"], url)
    assert done.status_code == 200 and done.json()["status"] == "approved", done.text


@pytest.mark.anyio
async def test_warn_changes_nothing_but_records(world, monkeypatch):
    eng, w, ev, bid = world
    monkeypatch.setattr(settings, "blast_gate", "warn")
    r = await _post(monkeypatch, w["tid"], w["alice"], f"/api/v1/remediation/batches/{bid}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    assert _q(eng, w["tid"], "SELECT level FROM blast_assessments WHERE tenant_id = :t AND subject_kind = 'fix_batch'") == [
        ("second_approver",)]
    rows = _q(eng, w["tid"], "SELECT after_json FROM audit_log WHERE tenant_id = :t AND action = 'blast.would_hold'")
    assert len(rows) >= 1 and rows[0][0]["codes"] == ["base_unit_open_documents"]
    assert "KG" not in json.dumps(rows[0][0])  # counts and codes, never a value


@pytest.mark.anyio
async def test_send_refused_when_open_documents_appear_after_approval(world, monkeypatch):
    eng, w, ev, bid = world
    monkeypatch.setattr(settings, "blast_gate", "off")
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    assert (await _post(monkeypatch, w["tid"], w["alice"], f"/api/v1/remediation/batches/{bid}/approve")).status_code == 200
    monkeypatch.setattr(settings, "blast_gate", "enforce")
    r = await _post(monkeypatch, w["tid"], w["bob"], f"/api/v1/writeback/batches/{bid}/send")
    assert r.status_code == 409 and r.json()["detail"] == (
        "Open documents were found after this batch was approved. Send it back and approve it again.")


def _pair(eng, w, survivor="V1", merged="V2"):
    with seed.tenant_conn(eng, w["tid"]) as c:
        for k in (survivor, merged):
            c.execute(text("INSERT INTO master_records (tenant_id, domain, sap_object_key, golden_fields, status, "
                           "overall_confidence) VALUES (:t, 'accounts_payable', :k, CAST(:f AS jsonb), 'golden', 0.8)"),
                      {"t": w["tid"], "k": k, "f": json.dumps({"NAME1": f"Vendor {k}"})})
        return str(c.execute(text("INSERT INTO match_scores (tenant_id, candidate_a_key, candidate_b_key, domain, "
                                  "total_score, auto_action) VALUES (:t, :a, :b, 'accounts_payable', 0.97, 'queued') "
                                  "RETURNING id"), {"t": w["tid"], "a": survivor, "b": merged}).scalar())


@pytest.mark.anyio
async def test_risky_merge_becomes_a_request(world, monkeypatch):
    eng, w, ev, bid = world
    monkeypatch.setattr(settings, "blast_gate", "enforce")
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V2", docs=3, by_currency={"ZAR": 70.0})
    sid = _pair(eng, w)
    body = {"reason": "same vendor", "survivor": "V1"}
    r = await _post(monkeypatch, w["tid"], w["requester"], f"/api/v1/match-scores/{sid}/merge", body)
    assert r.status_code == 202 and r.json()["pending_approval"], r.text
    rid = r.json()["request_id"]
    assert _q(eng, w["tid"], "SELECT count(*) FROM mdm_merge_events WHERE tenant_id = :t") == [(0,)]
    assert _q(eng, w["tid"], "SELECT status FROM merge_requests WHERE id = :i", i=rid) == [("pending",)]
    # asking again returns the same request
    assert (await _post(monkeypatch, w["tid"], w["requester"], f"/api/v1/match-scores/{sid}/merge", body)).json()["request_id"] == rid
    assert (await _post(monkeypatch, w["tid"], w["requester"], f"/api/v1/merge-requests/{rid}/approve", {})).status_code == 403
    with seed.tenant_conn(eng, w["tid"]) as c:  # a changed payload
        c.execute(text("UPDATE merge_requests SET overrides = '{\"NAME1\": \"x\"}'::jsonb WHERE id = :i"), {"i": rid})
    assert (await _post(monkeypatch, w["tid"], w["alice"], f"/api/v1/merge-requests/{rid}/approve", {})).status_code == 409
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("UPDATE merge_requests SET overrides = '{}'::jsonb WHERE id = :i"), {"i": rid})
    ok = await _post(monkeypatch, w["tid"], w["alice"], f"/api/v1/merge-requests/{rid}/approve", {"note": "checked"})
    assert ok.status_code == 200 and ok.json()["status"] == "merged", ok.text
    # the approval merges once (the pair accept is a second event of the same action)
    assert _q(eng, w["tid"], "SELECT count(*) FROM mdm_merge_events WHERE tenant_id = :t AND event_type = 'merge'") == [(1,)]


@pytest.mark.anyio
async def test_bulk_and_automatic_merge_skip_risky_pairs(world, monkeypatch):
    eng, w, ev, bid = world
    monkeypatch.setattr(settings, "blast_gate", "enforce")
    bs.totals(eng, w, ev, "vendor", "ap_open_item", "V2", docs=3, by_currency={"ZAR": 70.0})
    _pair(eng, w)
    r = await _post(monkeypatch, w["tid"], w["requester"], "/api/v1/match-scores/bulk-merge",
                    {"min_score": 0.9, "reason": "bulk", "domain": "accounts_payable"})
    assert r.status_code == 200, r.text
    assert r.json()["held_for_approval"] == 1 and r.json()["merged"] == 0
