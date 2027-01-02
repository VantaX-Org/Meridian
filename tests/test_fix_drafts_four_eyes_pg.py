"""Fix drafts against a real Postgres: four-eyes approval through the fix_draft workflow, bulk drafting of move
findings (idempotent, decided drafts left alone), and the finding card's intelligence for a move and a rule finding.

Runs with MERIDIAN_TEST_DB_URL; skipped otherwise.
"""
from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import text

from tests import workflow_seed as seed
from tests.m2_client import make_client

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
MOVE = "move:material:view_without_material:material_plant"
RULE = "AP084"


@pytest.fixture
def world():
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    vid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata) VALUES (:v, :t, 'complete', "
                       "CAST(:m AS jsonb))"),
                  {"v": vid, "t": w["tid"], "m": json.dumps({"modules": ["material_master", "accounts_payable"],
                                                             "dataset_path": "unused/dataset"})})
        c.execute(text(
            "INSERT INTO findings (id, version_id, tenant_id, module, check_id, severity, dimension, affected_count, "
            "total_count, pass_rate, details, remediation_text, finding_type) VALUES "
            "(gen_random_uuid(), :v, :t, 'material_master', :m, 'high', 'consistency', 2, 4, 50, "
            "CAST(:d AS jsonb), 'Load the basic data first', 'move'), "
            "(gen_random_uuid(), :v, :t, 'accounts_payable', :r, 'high', 'consistency', 3, 10, 70, "
            "CAST(:dr AS jsonb), 'Point the branch to the head office', 'rule')"),
            {"v": vid, "t": w["tid"], "m": MOVE, "r": RULE, "d": json.dumps({"level": "error", "table": "material_plant"}),
             "dr": json.dumps({"root_cause": {"root_cause_type": "bad_data", "reasoning": "x", "element_type": "LNRZE",
                                              "flagged_values_in_config": ["A", "B"]}})})
        c.execute(text("INSERT INTO finding_records (tenant_id, version_id, check_id, record_key, module, grain) "
                       "VALUES (:t, :v, :m, 'M1', 'material_master', 'material_plant')"), {"t": w["tid"], "v": vid, "m": MOVE})
    yield eng, w, vid
    with seed.tenant_conn(eng, w["tid"]) as c:
        for t in ("tenant_settings", "finding_records", "findings", "analysis_versions"):
            c.execute(text(f"DELETE FROM {t} WHERE tenant_id = :t"), {"t": w["tid"]})
    seed.drop_tenant(eng, w["tid"])
    eng.dispose()


def _draft(eng, tid: str, rule_id: str) -> dict:
    with seed.tenant_conn(eng, tid) as c:
        v = c.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = :t AND key = :k"),
                      {"t": tid, "k": f"fix_draft.{rule_id}"}).scalar()
    return json.loads(v) if isinstance(v, str) else v


def _put(eng, tid: str, rule_id: str, doc: dict) -> None:
    from api.services.fix_drafts_bulk import put_sync
    with seed.tenant_conn(eng, tid) as c:
        put_sync(c, tid, f"fix_draft.{rule_id}", doc)


async def _call(monkeypatch, tid, who, method, path, body=None):
    deps, client = make_client(monkeypatch, tid, who)
    await deps.engine.dispose()
    async with client:
        return await client.request(method, path, headers=H, json=body)


def test_bulk_drafts_move_findings_and_leaves_decided_ones(world):
    from sqlalchemy.orm import Session

    from api.services import fix_drafts_bulk as bulk

    eng, w, vid = world
    tid = w["tid"]
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
        out = bulk.run(s, eng, tid, requested_by=w["requester"], modules=["material_master"])
    [m] = out["modules"]
    assert (m["version_id"], m["failing"], m["instructions"], m["drafted"]) == (vid, 1, 1, 0)
    d = _draft(eng, tid, MOVE)
    assert d["status"] == "pending" and d["steps"] == [] and d["kind"] == "instruction"
    assert d["instruction"] and d["drafted_by"] == w["requester"] and d["basis"]["kind"] == "registry"
    # a decided draft is left as it is on the next run
    _put(eng, tid, MOVE, {**d, "status": "rejected"})
    with Session(eng) as s:
        s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
        again = bulk.run(s, eng, tid, requested_by=w["requester"], modules=["material_master"])
    assert again["modules"][0]["decided"] == 1 and _draft(eng, tid, MOVE)["status"] == "rejected"
    with seed.tenant_conn(eng, tid) as c:
        run = c.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = :t AND key = 'fix_draft_run'"),
                        {"t": tid}).scalar()
    assert run["status"] == "done" and run["modules"][0]["module"] == "material_master"


@pytest.mark.anyio
async def test_four_eyes_approval_through_the_workflow(world, monkeypatch):
    eng, w, _ = world
    tid = w["tid"]
    steps = [{"op": "snap_source"}]
    _put(eng, tid, RULE, {"rule_id": RULE, "module": "accounts_payable", "field": "LFB1.LNRZE", "status": "pending",
                          "source": "derived", "kind": "snap_target_keys", "steps": steps, "confidence": "high",
                          "drafted_by": w["requester"], "shape": None, "errors": [], "llm_tried": False})
    own = await _call(monkeypatch, tid, w["requester"], "POST", f"/api/v1/aletheia/fix-drafts/{RULE}/approve", {})
    assert own.status_code == 403 and "second person" in own.json()["detail"]
    ok = await _call(monkeypatch, tid, w["alice"], "POST", f"/api/v1/aletheia/fix-drafts/{RULE}/approve", {})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved" and ok.json()["decided_by"] == w["alice"]
    with seed.tenant_conn(eng, tid) as c:
        inst = c.execute(text("SELECT status, requester_id::text FROM workflow_instances WHERE object_kind = 'fix_draft' "
                              "AND object_id = :o"), {"o": RULE}).fetchall()
        assert inst == [("approved", w["requester"])]
        from sqlalchemy.orm import Session

        from checks import overrides
        with Session(bind=c) as s:
            ov = overrides.load_overrides(s)
    assert ov[RULE]["auto_fix"] == {"steps": steps, "confidence": "high"}
    again = await _call(monkeypatch, tid, w["bob"], "POST", f"/api/v1/aletheia/fix-drafts/{RULE}/approve", {})
    assert again.status_code == 409
    # many at once: each decided on its own, the drafter's own refused
    _put(eng, tid, MOVE, {"rule_id": MOVE, "module": "material_master", "status": "pending", "steps": [],
                          "drafted_by": w["bob"], "kind": "instruction"})
    many = await _call(monkeypatch, tid, w["bob"], "POST", "/api/v1/aletheia/fix-drafts/approve-many",
                       {"rule_ids": [MOVE, "NOPE"]})
    res = {r["rule_id"]: r for r in many.json()["results"]}
    assert "second person" in res[MOVE]["error"] and res["NOPE"]["error"] == "No draft for this rule."


@pytest.mark.anyio
async def test_finding_card_intelligence(world, monkeypatch):
    eng, w, vid = world
    tid = w["tid"]
    r = await _call(monkeypatch, tid, w["alice"], "GET", f"/api/v1/findings/intel?version_id={vid}&check_id={MOVE}")
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["finding_type"] == "move" and card["root_cause"]["kind"] == "structural"
    assert card["root_cause"]["detail"]["message_id"] == "check.material.view_without_material"
    assert card["impact"]["blocks_load"] and "material_master" not in card["impact"]["downstream"]
    assert card["prediction"]["state"] == "no_shadow_load"
    assert card["fix"]["status"] == "not_drafted" and card["fix"]["instruction"]
    r = await _call(monkeypatch, tid, w["alice"], "GET", f"/api/v1/findings/intel?version_id={vid}&check_id={RULE}")
    card = r.json()
    assert card["root_cause"]["kind"] == "data" and card["root_cause"]["basis"] == "config_inventory"
    assert card["fix"]["status"] == "derivable" and card["fix"]["kind"] == "snap_target_keys"
    assert card["fix"]["basis"]["target"] == "LFA1.LIFNR"
    missing = await _call(monkeypatch, tid, w["alice"], "GET", f"/api/v1/findings/intel?version_id={vid}&check_id=X1")
    assert missing.status_code == 404
