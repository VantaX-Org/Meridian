"""Lane D routes on Postgres: shapes of spec 13.4, permissions, tenant isolation."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from api.routes.pruning import router
from api.services import process_evidence
from tests import w3d_support as w
from tests.test_config_pairing_pg import _client_run, _system, _tenant, app_engine, pg  # noqa: F401


def _seed(app, tid, sid, n=2, eligible=True):
    rid = str(uuid.uuid4())
    ids = []
    with app.begin() as c:
        c.execute(text("SET LOCAL app.tenant_id = :t"), {"t": tid})
        c.execute(text("INSERT INTO process_evidence_runs (id, tenant_id, system_id, status, evidence_date, finished_at) "
                       "VALUES (:r, :t, :s, 'done', :d, now())"), {"r": rid, "t": tid, "s": sid, "d": w.EVIDENCE_DATE})
        for i in range(n):
            cid = str(uuid.uuid4())
            ids.append(cid)
            c.execute(text("INSERT INTO dormant_candidates (id, tenant_id, system_id, evidence_run_id, object, level, "
                           "table_name, object_id, fingerprint, eligible) VALUES (:i, :t, :s, :r, 'vendor', 'record', "
                           "'LFA1', :o, :f, :e)"),
                      {"i": cid, "t": tid, "s": sid, "r": rid, "o": f"V{i}", "f": f"fp{i}-{cid}", "e": eligible})
    return rid, ids


@pg
def test_dormant_route_shapes_and_flow(app_engine, monkeypatch):
    owner, app = app_engine
    tid = _tenant(owner)
    sid = _system(app, tid, "PRD", "ecc")
    rid, ids = _seed(app, tid, sid)
    monkeypatch.setattr(process_evidence, "current", lambda s, t, sy: {"id": rid, "evidence_date": w.EVIDENCE_DATE,
                                                                       "doc_from": w.CUTOFF, "changedoc_from": w.CUTOFF})

    async def calls(c):
        listed = await c.get(f"/api/v1/systems/{sid}/dormant", params={"object": "vendor", "limit": 1})
        page2 = await c.get(f"/api/v1/systems/{sid}/dormant", params={"limit": 1, "after": listed.json()["next"]})
        bad_obj = await c.get(f"/api/v1/systems/{sid}/dormant", params={"object": "pump"})
        nosys = await c.get(f"/api/v1/systems/{uuid.uuid4()}/dormant")
        viewer = await c.post("/api/v1/dormant/propose", json={"ids": ids}, headers={"X-User-Role": "viewer"})
        empty = await c.post("/api/v1/dormant/propose", json={"ids": []})
        prop = await c.post("/api/v1/dormant/propose", json={"ids": ids})
        noten = await c.post("/api/v1/dormant/decide", json={"ids": ids, "decision": "approve", "note": " "})
        dec = await c.post("/api/v1/dormant/decide", json={"ids": ids, "decision": "approve", "note": "dormant"})
        draft = await c.post("/api/v1/dormant/draft-batch", json={"ids": ids})
        none = await c.post("/api/v1/dormant/draft-batch", json={"ids": [str(uuid.uuid4())]})
        return listed, page2, bad_obj, nosys, viewer, empty, prop, noten, dec, draft, none

    listed, page2, bad_obj, nosys, viewer, empty, prop, noten, dec, draft, none = _client_run(
        app, tid, router, calls, monkeypatch)
    body = listed.json()
    assert set(body) == {"evidence", "items", "next", "counts"} and len(body["items"]) == 1 and body["next"]
    assert body["evidence"]["run_id"] == rid and body["evidence"]["dormant_months"] == 24
    assert {"id", "object", "level", "table_name", "object_id", "org_key", "created_on", "last_activity_at",
            "open_documents", "blockers", "not_checked", "eligible", "status", "gap_note"} <= set(body["items"][0])
    assert body["counts"]["total"] == 2 and body["counts"]["eligible"] == 2
    assert page2.status_code == 200 and page2.json()["items"][0]["id"] != body["items"][0]["id"]
    assert bad_obj.status_code == 422 and nosys.status_code == 404
    assert viewer.status_code == 403 and empty.status_code == 422
    assert prop.json() == {"proposed": 2, "skipped": []}
    assert noten.status_code == 422
    assert dec.json() == {"updated": 2, "skipped": []} or dec.json()["updated"] == 2
    assert set(draft.json()) == {"batch_id", "items", "skipped"} and len(draft.json()["items"]) == 2
    assert none.status_code == 409


@pg
def test_dormant_route_is_tenant_isolated(app_engine, monkeypatch):
    owner, app = app_engine
    a, b = _tenant(owner), _tenant(owner)
    sa, sb = _system(app, a, "PRD", "ecc"), _system(app, b, "PRD", "ecc")
    rid, ids = _seed(app, a, sa)
    monkeypatch.setattr(process_evidence, "current", lambda s, t, sy: None)

    async def calls(c):
        other_system = await c.get(f"/api/v1/systems/{sa}/dormant")  # tenant b asks for tenant a's system
        own = await c.get(f"/api/v1/systems/{sb}/dormant")
        decide = await c.post("/api/v1/dormant/decide", json={"ids": ids, "decision": "reject", "note": ""})
        return other_system, own, decide

    other_system, own, decide = _client_run(app, b, router, calls, monkeypatch)
    assert other_system.status_code == 404
    assert own.json()["items"] == [] and own.json()["evidence"] is None
    assert decide.json()["updated"] == 0 and decide.json()["skipped"][0]["reason"] == "unknown"
