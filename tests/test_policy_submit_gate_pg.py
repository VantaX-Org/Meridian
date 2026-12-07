"""Policy submit gates: a class of an applied policy pack set to block refuses a change request at submit while a rule
of that class fails on the proposal, and says why. The pure matcher runs without a database; the API test needs
MERIDIAN_TEST_DB_URL."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from api.services import policy_packs as pp

CLS = {"pack_id": "gxp", "class_id": "shelf_life", "label": "Shelf life and expiry", "authority": "21 CFR 211.137",
       "fields": ["MARA.MHDHB", "MARA.IPRKZ"], "rules": ["MM326"], "min_severity": "medium"}
FAIL = {"check_id": "MM326", "severity": "medium", "field": "MARA.IPRKZ", "message": "not a value of its SAP domain"}


def test_blocking_needs_a_touched_field_a_class_rule_and_the_severity():
    b = pp.blocking([CLS], ["mara.iprkz", "MAKT.MAKTX"], [FAIL])
    assert [(x["class_id"], [r["check_id"] for r in x["rules"]]) for x in b] == [("shelf_life", ["MM326"])]
    assert pp.blocking([CLS], ["MAKT.MAKTX"], [FAIL]) == []  # the proposal does not touch the class
    assert pp.blocking([{**CLS, "min_severity": "high"}], ["MARA.IPRKZ"], [FAIL]) == []  # below the gate
    other = {"check_id": "MM999", "severity": "critical", "field": "MARA.MHDHB", "message": "x"}
    assert pp.blocking([CLS], ["MARA.MHDHB"], [other])[0]["rules"][0]["check_id"] == "MM999"  # a class field fails
    unrelated = {"check_id": "MM041", "severity": "critical", "field": "MARA.NTGEW", "message": "x"}
    assert pp.blocking([CLS], ["MARA.IPRKZ", "MARA.NTGEW"], [unrelated]) == []


needs_db = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
if os.getenv("MERIDIAN_TEST_DB_URL"):
    from tests.test_change_requests_pg import MAT, call, world  # noqa: F401 - world is a fixture


@needs_db
@pytest.mark.anyio
async def test_gate_blocks_submit_with_the_reason(world, monkeypatch):
    eng, w = world
    gate = "/policy-packs/gxp/classes/shelf_life/gate"
    assert (await call(monkeypatch, w, "dave", "PUT", gate, {"min_severity": "medium"})).status_code == 403
    assert (await call(monkeypatch, w, "admin", "PUT", "/policy-packs/gxp/classes/nope/gate", {})).status_code == 404
    assert (await call(monkeypatch, w, "admin", "PUT", gate, {"min_severity": "medium"})).status_code == 200

    payload = {**MAT, "MARA.IPRKZ": "Q"}  # not a value of domain DATTP: MM326, medium

    async def draft() -> str:
        r = await call(monkeypatch, w, "requester", "POST", "/change-requests",
                       {"kind": "create", "object": "material", "target_system_id": w["sys"], "payload": payload})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    # the pack is not applied: its gate does not count
    first = await draft()
    s = await call(monkeypatch, w, "requester", "POST", f"/change-requests/{first}/submit")
    assert s.status_code == 200, s.text

    assert (await call(monkeypatch, w, "admin", "POST", "/policy-packs/gxp/apply")).status_code == 200
    listed = (await call(monkeypatch, w, "dave", "GET", "/policy-packs")).json()
    sl = next(c for p in listed["packs"] if p["id"] == "gxp" for c in p["classes"] if c["id"] == "shelf_life")
    assert sl["gate"]["min_severity"] == "medium"

    cid = await draft()
    s = await call(monkeypatch, w, "requester", "POST", f"/change-requests/{cid}/submit")
    assert s.status_code == 422, s.text
    d = s.json()["detail"]
    assert d["detail"].startswith("Blocked by policy: Shelf life and expiry (21 CFR 211.137")
    assert [r["check_id"] for r in d["policy_blocks"][0]["rules"]] == ["MM326"]
    with seed_conn(eng, w) as c:
        assert c.execute(text("SELECT status FROM change_requests WHERE id = :i"), {"i": cid}).scalar() == "draft"

    assert (await call(monkeypatch, w, "admin", "DELETE", gate)).status_code == 200
    s = await call(monkeypatch, w, "requester", "POST", f"/change-requests/{cid}/submit")
    assert s.status_code == 200, s.text
    with seed_conn(eng, w) as c:
        acts = [r[0] for r in c.execute(text("SELECT action FROM audit_log WHERE tenant_id = :t AND entity_type = "
                                             "'policy_class' ORDER BY created_at"), {"t": w["tid"]})]
    assert acts == ["policy_gate_set", "policy_gate_cleared"]


def seed_conn(eng, w):
    from tests import workflow_seed as seed
    return seed.tenant_conn(eng, w["tid"])
