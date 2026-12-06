"""Policy submit gates on fix batches: a class of an applied policy pack set to block refuses a batch's approval while a
rule of that class fails on one of its new values, with the change request's 422 shape. The batch stays a draft and
the refusal is audited. Needs MERIDIAN_TEST_DB_URL."""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
if os.getenv("MERIDIAN_TEST_DB_URL"):
    from tests import workflow_seed as seed
    from tests.test_change_requests_pg import call, world  # noqa: F401 - world is a fixture


def _batch(eng, w, value: str) -> str:
    bid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO remediation_batches (id, tenant_id, name, status, created_by, created_by_label) "
                       "VALUES (:b, :t, 'Expiry dates', 'draft', :u, 'requester@example.com')"),
                  {"b": bid, "t": w["tid"], "u": w["requester"]})
        c.execute(text("INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, field, "
                       "current_value, proposed_value) VALUES (:t, :b, 'S', 'material_master', 'MM326', "
                       "'MATNR=000000000000000700', 'MARA.IPRKZ', '', :v)"), {"t": w["tid"], "b": bid, "v": value})
    return bid


def _status(eng, w, bid) -> str:
    with seed.tenant_conn(eng, w["tid"]) as c:
        return c.execute(text("SELECT status FROM remediation_batches WHERE id = :b"), {"b": bid}).scalar()


@pytest.mark.anyio
async def test_gate_blocks_batch_approval_keeps_draft_and_audits(world, monkeypatch):
    eng, w = world
    assert (await call(monkeypatch, w, "admin", "PUT", "/policy-packs/gxp/classes/shelf_life/gate",
                       {"min_severity": "medium"})).status_code == 200
    assert (await call(monkeypatch, w, "admin", "POST", "/policy-packs/gxp/apply")).status_code == 200

    bad = _batch(eng, w, "Q")  # not a value of domain DATTP: MM326, medium
    r = await call(monkeypatch, w, "alice", "POST", f"/remediation/batches/{bad}/approve")
    assert r.status_code == 422, r.text
    d = r.json()["detail"]
    assert d["detail"].startswith("Blocked by policy: Shelf life and expiry (21 CFR 211.137")
    assert [x["check_id"] for x in d["policy_blocks"][0]["rules"]] == ["MM326"]
    assert d["policy_blocks"][0]["fields"] == ["MARA.IPRKZ"]
    assert _status(eng, w, bad) == "draft"
    with seed.tenant_conn(eng, w["tid"]) as c:
        audit = c.execute(text("SELECT action, entity_id FROM audit_log WHERE tenant_id = :t AND entity_type = "
                               "'remediation_batch'"), {"t": w["tid"]}).fetchall()
    assert [tuple(a) for a in audit] == [("policy_blocked", bad)]

    good = _batch(eng, w, "2")  # 2 = Month, a value of DATTP: nothing fails, the gate lets it through
    r = await call(monkeypatch, w, "alice", "POST", f"/remediation/batches/{good}/approve")
    assert r.status_code == 200, r.text
    assert _status(eng, w, good) == "approved"

    assert (await call(monkeypatch, w, "admin", "DELETE", "/policy-packs/gxp/classes/shelf_life/gate")).status_code == 200
    r = await call(monkeypatch, w, "alice", "POST", f"/remediation/batches/{bad}/approve")
    assert r.status_code == 200, r.text
