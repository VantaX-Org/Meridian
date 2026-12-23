"""Lane B: review rows, decisions, calibration, erasure and routes against Postgres (W5 spec 6.7, 6.8, 9.3).
Needs MERIDIAN_TEST_DB_URL. The Parquet artefact needs the object store and is covered by the DuckDB tests."""
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from api.config import settings
from api.services import attr_extraction as svc
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, session
from tests.m2_client import make_client

pytestmark = PG
MOD = "material_master"


def _run(eng, tid, status="done"):
    rid = str(uuid.uuid4())
    with seed.tenant_conn(eng, tid) as c:
        c.execute(text("INSERT INTO attr_extraction_runs (id, tenant_id, version_id, module, status) "
                       "VALUES (:r, :t, :v, :m, :s)"), {"r": rid, "t": tid, "v": str(uuid.uuid4()), "m": MOD, "s": status})
    return rid


def _row(s, tid, rid, obj, value="RED", *, target="0000000100", kind="characteristic", method="allowed_value", conf=0.8,
         outcome="review", status="open", span="red", ctx="BALL VALVE red"):
    s.execute(text("""INSERT INTO attr_extractions (tenant_id, run_id, module, object_key, key_hash, target_kind, target, target_name,
                      value, source, span_start, span_end, span_text, context_text, method, confidence, outcome, status)
                      VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :m, :o, ledger_key_hash(CAST(:t AS uuid), :m, :o), :k, :tg, 'COLOUR',
                              :v, 'MAKT.MAKTX', 11, 14, :sp, :cx, :me, :c, :oc, :st)"""),
              {"t": tid, "r": rid, "m": MOD, "o": obj, "k": kind, "tg": target, "v": value, "sp": span, "cx": ctx, "me": method,
               "c": conf, "oc": outcome, "st": status})
    return str(s.execute(text("SELECT id FROM attr_extractions WHERE run_id = CAST(:r AS uuid) AND object_key = :o AND value = :v "
                              "ORDER BY created_at DESC LIMIT 1"), {"r": rid, "o": obj, "v": value}).scalar())


def _actor(w):
    return SimpleNamespace(id=w["alice"], label="Alice")


def test_accept_creates_a_draft_batch_item_and_never_writes_sap(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = _run(eng, w["tid"])
    monkeypatch.setattr(svc, "_allowed_values", lambda *a: ["RED", "BLUE"])
    with session(eng, w["tid"]) as s:
        a, b = _row(s, w["tid"], rid, "M1"), _row(s, w["tid"], rid, "M2", value="BLUE")
        out = svc.decide(s, w["tid"], [a], "accept", None, _actor(w))
        assert out["updated"] == 1 and out["batch_id"] and out["skipped"] == []
        it = s.execute(text("SELECT proposal_source, record_key, field, proposed_value, check_id FROM remediation_items "
                            "WHERE batch_id = CAST(:b AS uuid)"), {"b": out["batch_id"]}).one()
        assert tuple(it) == ("attribute_extraction", "OBJEK=M1|ATINN=0000000100|KLART=001", "AUSP.ATWRT", "RED", "ATTR:0000000100")
        assert s.execute(text("SELECT status FROM remediation_batches WHERE id = CAST(:b AS uuid)"), {"b": out["batch_id"]}).scalar() == "draft"
        assert s.execute(text("SELECT count(*) FROM writeback_runs WHERE tenant_id = CAST(:t AS uuid)"), {"t": w["tid"]}).scalar() == 0
        # a decided row is skipped, a bad correction is refused with its reason, a good one is stored
        again = svc.decide(s, w["tid"], [a, b], "correct", {"value": "GREEN"}, _actor(w))
        assert {x["reason"] for x in again["skipped"]} == {"already_decided", "not_allowed_value"} and again["updated"] == 0
        ok = svc.decide(s, w["tid"], [b], "correct", {"value": "red"}, _actor(w))
        assert ok["updated"] == 1
        row = s.execute(text("SELECT status, corrected_value, item_id FROM attr_extractions WHERE id = CAST(:i AS uuid)"), {"i": b}).one()
        assert row.status == "corrected" and row.corrected_value == "red" and row.item_id
        # the corrected value is a token of the text: a steward lexicon entry
        assert s.execute(text("SELECT source, value FROM attr_lexicon WHERE tenant_id = CAST(:t AS uuid)"), {"t": w["tid"]}).one() == ("steward", "red")
        s.rollback()


def test_two_candidates_for_one_target_second_is_superseded():
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = _run(eng, w["tid"])
    with session(eng, w["tid"]) as s:
        a, b = _row(s, w["tid"], rid, "M1", "RED", outcome="ambiguous"), _row(s, w["tid"], rid, "M1", "BLUE", outcome="ambiguous")
        svc.decide(s, w["tid"], [a], "accept", None, _actor(w))
        assert s.execute(text("SELECT status FROM attr_extractions WHERE id = CAST(:i AS uuid)"), {"i": b}).scalar() == "superseded"
        s.rollback()


def test_observed_confidence_replaces_the_prior_after_20_decisions():
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = _run(eng, w["tid"])
    with session(eng, w["tid"]) as s:
        for i in range(19):
            _row(s, w["tid"], rid, f"M{i}", status="accepted" if i < 18 else "rejected")
        [c] = svc.calibration(s, w["tid"], MOD)
        assert (c["decisions"], c["basis"], c["confidence"]) == (19, "prior", 0.95)
        _row(s, w["tid"], rid, "M99", status="accepted")
        [c] = svc.calibration(s, w["tid"], MOD)  # 19 accepted of 20: (19 + 1) / (20 + 2)
        assert (c["decisions"], c["basis"], c["confidence"]) == (20, "observed", round(20 / 22, 4))
        assert svc._load_calibration(s, w["tid"], MOD) == {("0000000100", "allowed_value"): round(20 / 22, 4)}
        page = svc.page(s, w["tid"], rid, status="accepted", limit=5)
        assert len(page["items"]) == 5 and page["total"] == 19 and page["next"]
        assert page["items"][0]["confidence_basis"] == "observed"
        nxt = svc.page(s, w["tid"], rid, status="accepted", limit=50, after=page["next"])
        assert len(nxt["items"]) == 14 and nxt["next"] is None
        s.rollback()


def test_erasure_nulls_keys_and_text():
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = _run(eng, w["tid"])
    with session(eng, w["tid"]) as s:
        a, b = _row(s, w["tid"], rid, "M1"), _row(s, w["tid"], rid, "M2")
        assert svc.erase_subject(s, w["tid"], ["M1"]) == 1
        r = s.execute(text("SELECT object_key, span_text, context_text FROM attr_extractions WHERE id = CAST(:i AS uuid)"), {"i": a}).one()
        assert tuple(r) == (None, None, None)
        assert s.execute(text("SELECT object_key FROM attr_extractions WHERE id = CAST(:i AS uuid)"), {"i": b}).scalar() == "M2"
        s.rollback()


@pytest.mark.anyio
async def test_routes_switch_missing_tables_and_permissions(monkeypatch):
    eng = seed.engine()
    w = seed.seed_tenant(eng)
    rid = _run(eng, w["tid"])
    with session(eng, w["tid"]) as s:
        _row(s, w["tid"], rid, "M1")
        s.commit()
    deps, client = make_client(monkeypatch, w["tid"], w["admin"])
    await deps.engine.dispose()
    H = {"X-User-Role": "admin", "Authorization": "Bearer test-token"}
    V = {"X-User-Role": "viewer", "Authorization": "Bearer test-token"}
    async with client:
        st = (await client.get("/api/v1/attributes/status", headers=V)).json()
        assert st["enabled"] is False and st["model"]["configured"] is False and st["sources"][0]["module"] == MOD
        monkeypatch.setattr(settings, "attr_extract", False)
        assert (await client.post("/api/v1/attributes/runs", headers=H, json={"module": MOD})).status_code == 404  # off
        monkeypatch.setattr(settings, "attr_extract", True)
        assert (await client.post("/api/v1/attributes/runs", headers=V, json={"module": MOD})).status_code == 403
        r = await client.post("/api/v1/attributes/runs", headers=H, json={"module": MOD})
        assert r.status_code == 409 and r.json()["detail"] == "classification_tables_missing"  # no sealed version: names MARA
        got = (await client.get(f"/api/v1/attributes/runs/{rid}/items", headers=V)).json()
        assert got["total"] == 1 and got["items"][0]["object_key"] == "M1" and got["items"][0]["span_text"] == "red"
        iid = got["items"][0]["id"]
        assert (await client.post("/api/v1/attributes/items/decide", headers=V, json={"ids": [iid], "action": "reject"})).status_code == 403
        bad = await client.post("/api/v1/attributes/items/decide", headers=H, json={"ids": [iid], "action": "correct"})
        assert bad.status_code == 422
        ok = (await client.post("/api/v1/attributes/items/decide", headers=H, json={"ids": [iid], "action": "reject"})).json()
        assert ok["updated"] == 1 and ok["batch_id"] is None
        assert (await client.get(f"/api/v1/attributes/runs/{rid}/export", headers=V)).status_code == 403
        csv = await client.get(f"/api/v1/attributes/runs/{rid}/export", headers=H)
        assert csv.status_code == 200 and csv.text.startswith("OBJECT_KEY,KLART,ATINN")
        assert (await client.get("/api/v1/attributes/objects/material_master/M1", headers=V)).json()["items"][0]["status"] == "rejected"
        assert (await client.get(f"/api/v1/attributes/runs/{rid}", headers=V)).json()["calibration"][0]["decisions"] == 1
