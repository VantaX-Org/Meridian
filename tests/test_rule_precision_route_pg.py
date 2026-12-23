"""The rule precision, demotion and review queue endpoints against Postgres (docs/phase2/W2-semantic-spec.md 11.1)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.m2_client import USER, headers, make_client
from tests.rule_w2_support import PG, decisions, evaluate, measure, owner, q, s, set_floor  # noqa: F401
from tests.test_ledger_support import R1

pytestmark = PG
POLICY = {"floor", "min_decisions", "confidence", "min_actors", "bulk_cap", "agreed_by_label", "agreed_at",
          "suggested_floor", "target"}
RULE = {"check_id", "module", "severity", "message", "revision", "rule_hash", "real", "reject", "queue_real", "n_eff",
        "actors", "precision", "wilson_low", "wilson_high", "rated", "state", "open_undecided",
        "has_tuning_proposal", "computed_at"}
DEMOTION = {"id", "check_id", "state", "restore_reason", "floor", "precision", "wilson_low", "wilson_high", "n_eff",
            "actors", "proposed_because", "decided_by_label", "note", "created_at", "ended_at"}
ITEM = {"id", "issue_id", "check_id", "rule_message", "module", "record_key", "stratum", "reason", "field_values",
        "assigned_to", "created_at"}


async def start(monkeypatch, s):
    deps, client = make_client(monkeypatch, s["tid"], USER)
    await deps.engine.dispose()
    return client


def evidence(owner, s, check="C1"):
    set_floor(owner, s["tid"])
    for i in range(2):
        who = decisions(owner, s["tid"], check, 5, "accept", prefix=f"ok{i}-")
        decisions(owner, s["tid"], check, 15, "reject", actor=who, prefix=f"no{i}-")
    measure(owner, s["tid"])
    evaluate(owner, s["tid"])


@pytest.mark.anyio
async def test_policy_get_put_and_bounds(s, owner, monkeypatch):
    client = await start(monkeypatch, s)
    async with client:
        got = (await client.get("/api/v1/rule-precision/policy", headers=headers())).json()
        assert set(got) == POLICY and got["floor"] is None and got["suggested_floor"] == 0.8 and got["target"] == 0.9
        assert (await client.put("/api/v1/rule-precision/policy", json={"floor": 0.8}, headers=headers("viewer"))
                ).status_code == 403
        for bad in ({"floor": 0.95}, {"floor": 0.2}, {"min_decisions": 5}, {"confidence": 0.5},
                    {"min_actors": 9}, {"bulk_cap": 0}):
            assert (await client.put("/api/v1/rule-precision/policy", json=bad, headers=headers())).status_code in (400, 422)
        put = (await client.put("/api/v1/rule-precision/policy", json={"floor": 0.8, "bulk_cap": 10},
                                headers=headers())).json()
        assert put["floor"] == 0.8 and put["bulk_cap"] == 10 and put["min_decisions"] == 30 and put["agreed_at"]
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'rule_tuning.policy'",
             t=s["tid"])[0][0] == 1


@pytest.mark.anyio
async def test_list_and_detail_shapes_and_isolation(s, owner, monkeypatch):
    evidence(owner, s)
    client = await start(monkeypatch, s)
    async with client:
        page = (await client.get("/api/v1/rule-precision?state=advisory", headers=headers())).json()
        assert set(page) == {"policy", "mode", "items", "next"} and set(page["policy"]) == POLICY
        assert [i["check_id"] for i in page["items"]] == ["C1"] and set(page["items"][0]) == RULE
        assert page["items"][0]["state"] == "advisory" and page["items"][0]["n_eff"] == 40
        unrated = (await client.get("/api/v1/rule-precision?state=unrated", headers=headers())).json()["items"]
        assert "C1" not in [i["check_id"] for i in unrated]
        detail = (await client.get("/api/v1/rule-precision/C1", headers=headers())).json()
        assert set(detail) == {"rule", "revisions", "demotions"} and set(detail["rule"]) == RULE
        assert [d["state"] for d in detail["demotions"]] == ["advisory"] and set(detail["demotions"][0]) == DEMOTION
        assert (await client.get("/api/v1/rule-precision/NOPE", headers=headers())).status_code == 404
    other = await start_other(monkeypatch, owner)
    async with other:
        assert (await other.get("/api/v1/rule-precision", headers=headers())).json()["items"] == []
        assert (await other.get("/api/v1/rule-precision/C1", headers=headers())).status_code == 404
        assert (await other.get("/api/v1/review-queue", headers=headers())).json()["total"] == 0


async def start_other(monkeypatch, owner):
    import uuid
    from sqlalchemy import text
    tid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, 'other')"), {"t": tid})
    deps, client = make_client(monkeypatch, tid, USER)
    await deps.engine.dispose()
    return client


@pytest.mark.anyio
async def test_demotion_actions_permissions_notes_and_states(s, owner, monkeypatch):
    set_floor(owner, s["tid"])
    who = decisions(owner, s["tid"], "C1", 10, "accept", prefix="ok")
    decisions(owner, s["tid"], "C1", 30, "reject", actor=who, prefix="no")  # one person: a proposal
    measure(owner, s["tid"])
    evaluate(owner, s["tid"])
    did = q(owner, s["tid"], "SELECT id::text FROM rule_demotions WHERE tenant_id = :t", t=s["tid"])[0][0]
    client = await start(monkeypatch, s)
    async with client:
        for verb in ("confirm", "restore", "dismiss"):
            assert (await client.post(f"/api/v1/rule-demotions/{did}/{verb}", json={"note": "n"},
                                      headers=headers("viewer"))).status_code == 403
        assert (await client.post(f"/api/v1/rule-demotions/{did}/restore", json={"note": ""},
                                  headers=headers())).status_code == 400
        assert (await client.post(f"/api/v1/rule-demotions/{did}/dismiss", json={}, headers=headers())).status_code == 400
        assert (await client.post(f"/api/v1/rule-demotions/{did}/restore", json={"note": "n"},
                                  headers=headers())).status_code == 409  # a proposal is not advisory
        assert (await client.post("/api/v1/rule-demotions/00000000-0000-0000-0000-000000000000/confirm",
                                  headers=headers())).status_code == 404
        done = await client.post(f"/api/v1/rule-demotions/{did}/confirm", headers=headers())
        assert done.status_code == 200 and set(done.json()) == DEMOTION and done.json()["state"] == "advisory"
        assert (await client.post(f"/api/v1/rule-demotions/{did}/confirm", headers=headers())).status_code == 409
        back = await client.post(f"/api/v1/rule-demotions/{did}/restore", json={"note": "data changed"},
                                 headers=headers())
        assert back.json()["state"] == "restored" and back.json()["restore_reason"] == "manual"
        assert back.json()["note"] == "data changed"


@pytest.mark.anyio
async def test_review_queue_endpoints(s, owner, monkeypatch):
    from api.services import review_queue
    from tests.rule_w2_support import session
    measure(owner, s["tid"])
    with session(owner, s["tid"]) as ses:
        review_queue.plan(ses, s["tid"])
        ses.commit()
    client = await start(monkeypatch, s)
    async with client:
        page = (await client.get("/api/v1/review-queue?check_id=MM014", headers=headers())).json()
        assert set(page) == {"items", "next", "total"} and page["total"] == 3 and set(page["items"][0]) == ITEM
        summary = (await client.get("/api/v1/review-queue/summary", headers=headers())).json()
        assert set(summary) == {"pending", "mine", "rules", "by_reason"} and summary["pending"] >= 3
        ids = [i["id"] for i in page["items"]]
        assert (await client.post("/api/v1/review-queue/verdict", json={"ids": ids[:1], "verdict": "skip"},
                                  headers=headers())).status_code == 400  # a note is required
        out = (await client.post("/api/v1/review-queue/verdict", json={"ids": ids[:2], "verdict": "real"},
                                 headers=headers())).json()
        assert out == {"updated": 2, "skipped": []}
        again = (await client.post("/api/v1/review-queue/verdict", json={"ids": ids[:1], "verdict": "real"},
                                   headers=headers())).json()
        assert again["updated"] == 0 and again["skipped"][0]["reason"] == "not_pending"
        assert (await client.post("/api/v1/review-queue/verdict", json={"ids": ids[2:], "verdict": "real"},
                                  headers=headers("viewer"))).status_code == 403
        assert (await client.post("/api/v1/review-queue/verdict", json={"ids": [], "verdict": "real"},
                                  headers=headers())).status_code == 422


@pytest.mark.anyio
async def test_recompute_is_queued(s, owner, monkeypatch):
    sent = []
    monkeypatch.setattr("workers.celery_app.celery_app.send_task",
                        lambda name, args=None, **k: sent.append((name, args)) or SimpleNamespace(id="job-1"))
    client = await start(monkeypatch, s)
    async with client:
        r = await client.post("/api/v1/rule-precision/recompute", headers=headers())
        assert r.status_code == 202 and r.json() == {"job_id": "job-1"}
        assert (await client.post("/api/v1/rule-precision/recompute", headers=headers("viewer"))).status_code == 403
    assert sent == [("workers.tasks.rule_tuning.tune", [s["tid"]])]
