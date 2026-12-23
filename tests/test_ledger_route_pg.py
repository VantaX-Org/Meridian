"""The ledger endpoints (spec section 10.2) against Postgres: shapes, no input hash anywhere, tenant isolation."""
from __future__ import annotations

import json

import pytest

from tests.m2_client import USER, headers, make_client
from tests.test_ledger_support import H1, PG, R1, carry, new_run, owner, q, s, sign_off  # noqa: F401

pytestmark = PG
ROW_KEYS = {"seq", "decision", "origin", "reason", "module", "check_id", "grain", "record_key", "field_set", "field",
            "value_before", "value_after", "note", "anchored", "snapshot_version_id", "rule_hash", "actor_label",
            "approver_label", "decided_at", "row_hash"}


async def start(monkeypatch, s):
    deps, client = make_client(monkeypatch, s["tid"], USER)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_shapes_and_no_input_hash(s, owner, monkeypatch):
    sign_off(owner, s, R1)
    vid = new_run(owner, s, {(R1, "MM014"): (H1, {"MEINS": "XX", "MATKL": None})})
    carry(owner, s, vid)
    client = await start(monkeypatch, s)
    async with client:
        page = (await client.get("/api/v1/ledger?module=material_master", headers=headers())).json()
        assert set(page) == {"items", "next_seq"} and len(page["items"]) == 1
        assert set(page["items"][0]) == ROW_KEYS and page["items"][0]["anchored"] is True
        assert page["items"][0]["decision"] == "reject" and page["items"][0]["field_set"] == ["MATKL", "MEINS"]
        trail = (await client.get(f"/api/v1/ledger/records/material_master/{R1}", headers=headers())).json()
        assert [i["decision"] for i in trail["items"]] == ["reject"]
        head = (await client.get("/api/v1/ledger/head", headers=headers())).json()
        assert head["last_seq"] == 1 and head["anchored_seq"] == 1 and len(head["last_hash"]) == 64
        ver = (await client.get("/api/v1/ledger/verify", headers=headers())).json()
        assert ver["ok"] and ver["rows_checked"] == 1 and ver["anchors_checked"] == 1 and ver["errors"] == []
        cf = (await client.get(f"/api/v1/ledger/carry-forward/{vid}", headers=headers())).json()
        assert cf["mode"] == "on" and cf["carried"] == 1 and cf["considered"] == 1
        assert (await client.get("/api/v1/ledger/carry-forward/" + s["run"], headers=headers())).status_code == 404
        assert (await client.get("/api/v1/ledger/verify", headers=headers("viewer"))).status_code == 403
        for path in ("/api/v1/ledger", "/api/v1/ledger/head", f"/api/v1/ledger/records/material_master/{R1}"):
            assert "input_hash" not in (await client.get(path, headers=headers())).text
        jl = await client.get("/api/v1/ledger/export?format=jsonl", headers=headers())
        assert jl.status_code == 200 and "input_hash" not in jl.text
        assert [json.loads(x)["decision"] for x in jl.text.splitlines()] == ["reject"]
        cv = await client.get("/api/v1/ledger/export?format=csv", headers=headers())
        assert cv.text.splitlines()[0].startswith("seq,decision") and len(cv.text.splitlines()) == 2
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'ledger.export'",
             t=s["tid"])[0][0] == 2


@pytest.mark.anyio
async def test_backfill_returns_a_job(s, owner, monkeypatch):
    sent = []

    class Job:
        id = "job-1"

    from workers.celery_app import celery_app
    monkeypatch.setattr(celery_app, "send_task", lambda name, args=None, **kw: sent.append((name, args)) or Job())
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/ledger/backfill", headers=headers())
    assert r.status_code == 202 and r.json() == {"job_id": "job-1"}
    assert sent == [("workers.tasks.ledger.backfill_ledger", [s["tid"]])]


@pytest.mark.anyio
async def test_another_tenant_sees_nothing(s, owner, monkeypatch):
    from tests.m2_seed import seed_m2

    sign_off(owner, s, R1)
    other = seed_m2(owner)
    client = await start(monkeypatch, other)
    async with client:
        assert (await client.get("/api/v1/ledger", headers=headers())).json()["items"] == []
        assert (await client.get(f"/api/v1/ledger/records/material_master/{R1}", headers=headers())).json()["items"] == []
        assert (await client.get("/api/v1/ledger/head", headers=headers())).json()["last_seq"] == 0
