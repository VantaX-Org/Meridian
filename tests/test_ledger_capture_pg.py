"""The capture triggers of migration 200 against Postgres: every steward decision lands in the ledger at commit.

Seed: tests/m2_seed.py through tests/test_ledger_support.py."""
from __future__ import annotations

import time

import pytest
from sqlalchemy.exc import IntegrityError

from tests.m2_client import USER, headers, make_client
from tests.test_ledger_support import H1, PG, R1, R2, R3, ledger, owner, q, s, sign_off  # noqa: F401

pytestmark = PG


async def start(monkeypatch, s):
    deps, client = make_client(monkeypatch, s["tid"], USER)
    await deps.engine.dispose()
    return client


def decide(key, action, note="checked with the plant"):
    return {"items": [{"module": "material_master", "record_key": key, "check_id": "MM014", "action": action,
                       "note": note}]}


@pytest.mark.anyio
async def test_sign_off_not_an_issue_writes_reject(s, owner, monkeypatch):
    q(owner, s["tid"], "UPDATE finding_records SET input_hash = :h WHERE version_id = :v AND check_id = 'MM014' "
                       "AND record_key = :k", h=H1, v=s["run"], k=R1)
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/work/decide", headers=headers(), json=decide(R1, "not_an_issue"))
        assert r.status_code == 200, r.text
    rows = q(owner, s["tid"], "SELECT decision, origin, note, input_hash, judged_values, actor_label, field_set, "
                              "snapshot_version_id::text FROM decision_ledger WHERE record_key = :k AND check_id = 'MM014' AND tenant_id = :tt",
             k=R1, tt=s["tid"])
    assert len(rows) == 1
    d, origin, note, ih, jv, actor, fields, snap = rows[0]
    assert (d, origin, note) == ("reject", "steward", "checked with the plant")
    assert bytes(ih) == H1 and jv == {"MEINS": "XX", "MATKL": None} and fields == ["MATKL", "MEINS"]
    assert actor and actor != "system" and snap == s["run"]


@pytest.mark.anyio
async def test_accept_risk_writes_waive(s, owner, monkeypatch):
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/work/decide", headers=headers(), json=decide(R2, "accept_risk", "known"))
        assert r.status_code == 200, r.text
    assert [(d, o) for d, o, *_ in ledger(owner, s["tid"], R2)] == [("waive", "steward")]


@pytest.mark.anyio
async def test_bulk_status_writes_one_row_per_issue(s, owner, monkeypatch):
    q(owner, s["tid"], "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, "
                       "first_seen_version, last_seen_version) "
                       "SELECT :t, :sc, 'material_master', 'MMB01', 'MATNR=B' || g, 'low', 'open', :v, :v "
                       "FROM generate_series(1, 50) g", t=s["tid"], sc=s["ecc"], v=s["run"])
    ids = [r[0] for r in q(owner, s["tid"], "SELECT id::text FROM record_issues WHERE check_id = 'MMB01'")]
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/record-issues/bulk", headers=headers(),
                              json={"ids": ids, "status": "accepted", "resolution": "accepted_risk"})
        assert r.status_code == 200, r.text
    assert ledger(owner, s["tid"], check="MMB01", cols="decision") == [("waive",)] * 50


@pytest.mark.anyio
async def test_undo_writes_withdraw(s, owner, monkeypatch):
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/work/decide", headers=headers(), json=decide(R3, "not_an_issue"))
        u = await client.post("/api/v1/actions/undo", headers=headers(), json={"action_id": r.json()["action_id"]})
        assert u.status_code == 200, u.text
    rows = ledger(owner, s["tid"], R3, cols="decision, origin, id::text, supersedes::text")
    assert [(d, o) for d, o, *_ in rows] == [("reject", "steward"), ("withdraw", "undo")]
    assert rows[1][3] == rows[0][2]


@pytest.mark.anyio
async def test_batch_approval_writes_fix_rows_with_maker_and_approver(s, owner, monkeypatch):
    q(owner, s["tid"], "INSERT INTO remediation_items (tenant_id, batch_id, issue_id, scope, module, check_id, "
                       "record_key, field, current_value, proposed_value, proposal_source) "
                       "VALUES (:t, :b, :i, :sc, 'material_master', 'MM014', :k, 'MARA.MEINS', 'XX', 'EA', 'rule')",
      t=s["tid"], b=s["bob_batch"], i=s["issue"][f"{R2}#MM014"], sc=s["ecc"], k=R2)
    client = await start(monkeypatch, s)
    async with client:
        assert (await client.post(f"/api/v1/remediation/batches/{s['bob_batch']}/approve",
                                  headers=headers())).status_code == 200
    rows = q(owner, s["tid"], "SELECT decision, origin, actor_label, approver_label, value_before, value_after, "
                              "field, reason FROM decision_ledger WHERE batch_id = :b ORDER BY decision",
             b=s["bob_batch"])
    assert [r[0] for r in rows] == ["accept", "fix_value"]
    accept, fix = rows
    assert accept[1] == "approval" and accept[2] == "bob" and accept[3] and accept[4:7] == ("XX", "EA", "MARA.MEINS")
    assert fix[7] == "steward" and fix[5] == "EA"


@pytest.mark.anyio
async def test_send_back_withdraws(s, owner, monkeypatch):
    client = await start(monkeypatch, s)
    async with client:
        await client.post(f"/api/v1/remediation/batches/{s['bob_batch']}/approve", headers=headers())
        r = await client.post(f"/api/v1/remediation/batches/{s['bob_batch']}/send-back", headers=headers(),
                              json={"note": "Wrong unit"})
        assert r.status_code == 200, r.text
    assert [d for (d,) in q(owner, s["tid"], "SELECT decision FROM decision_ledger WHERE batch_id = :b "
                                             "ORDER BY ledger_seq", b=s["bob_batch"])] == ["fix_value", "withdraw"]


def test_event_before_update_order_is_irrelevant(s, owner):
    iid = s["issue"][f"{R3}#MM014"]
    with owner.begin() as c:
        from sqlalchemy import text
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        c.execute(text("INSERT INTO record_issue_events (tenant_id, issue_id, user_label, action, to_value) "
                       "VALUES (:t, :i, 'bob', 'status', 'accepted')"), {"t": s["tid"], "i": iid})
        c.execute(text("UPDATE record_issues SET status = 'accepted', resolution = 'false_positive' WHERE id = :i"),
                  {"i": iid})
    assert [(d, o) for d, o, *_ in ledger(owner, s["tid"], R3)] == [("reject", "steward")]


def test_sandbox_scope_is_not_captured(s, owner):
    iid = q(owner, s["tid"], "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, "
                             "status, resolution, first_seen_version, last_seen_version) VALUES (:t, 'sandbox:x', "
                             "'material_master', 'MM014', 'MATNR=S', 'low', 'accepted', 'false_positive', :v, :v) "
                             "RETURNING id::text", t=s["tid"], v=s["run"])[0][0]
    q(owner, s["tid"], "INSERT INTO record_issue_events (tenant_id, issue_id, user_label, action, to_value) "
                       "VALUES (:t, :i, 'bob', 'status', 'accepted')", t=s["tid"], i=iid)
    assert ledger(owner, s["tid"], "MATNR=S") == []


def test_capture_is_idempotent_per_source(s, owner):
    from sqlalchemy import text

    sign_off(owner, s, R3, h=None)
    row = q(owner, s["tid"], "SELECT id::text FROM decision_ledger WHERE record_key = :k AND source_id IS NOT NULL AND tenant_id = :tt",
            k=R3, tt=s["tid"])
    assert len(row) == 1
    with pytest.raises(IntegrityError):  # the unique index (tenant, source table, source id, decision, origin)
        with owner.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
            c.execute(text("INSERT INTO decision_ledger (tenant_id, scope, module, check_id, record_key, decision, "
                           "origin, actor_label, source_table, source_id, decided_at) SELECT tenant_id, scope, module, "
                           "check_id, record_key, decision, origin, actor_label, source_table, source_id, now() "
                           "FROM decision_ledger WHERE id = :i"), {"i": row[0][0]})


@pytest.mark.perf
def test_5000_decisions_commit_within_budget(s, owner):
    from sqlalchemy import text

    q(owner, s["tid"], "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, "
                       "first_seen_version, last_seen_version) "
                       "SELECT :t, :sc, 'material_master', 'MMP01', 'MATNR=P' || g, 'low', 'open', :v, :v "
                       "FROM generate_series(1, 5000) g", t=s["tid"], sc=s["ecc"], v=s["run"])
    c = owner.connect()
    tx = c.begin()
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
    c.execute(text("UPDATE record_issues SET status = 'accepted', resolution = 'false_positive' "
                   "WHERE check_id = 'MMP01'"))
    c.execute(text("INSERT INTO record_issue_events (tenant_id, issue_id, user_label, action, to_value) "
                   "SELECT tenant_id, id, 'bob', 'status', 'accepted' FROM record_issues WHERE check_id = 'MMP01'"))
    t0 = time.perf_counter()
    tx.commit()
    secs = time.perf_counter() - t0
    c.close()
    print(f"\n[perf] 5000 decisions committed in {secs:.2f}s")
    assert len(ledger(owner, s["tid"], check="MMP01", cols="decision")) == 5000
    assert secs < 3.0
