"""api/services/decision_reviews.py and its endpoint against Postgres."""
from __future__ import annotations

import uuid

import pytest

from tests.m2_client import USER, headers, make_client
from tests.test_ledger_support import (H1, H2, PG, R1, R3, carry, issue, ledger, new_run, owner, q, s,  # noqa: F401
                                       session, sign_off)

pytestmark = PG
SAME = {"MEINS": "XX", "MATKL": None}
CHANGED = {"MEINS": "EA", "MATKL": None}
ACTOR = {"user_id": None, "label": "cara"}


def reopened(owner, s):
    """R1 signed off, then its judged value changed: the issue is open and one review waits."""
    sign_off(owner, s, R1)
    carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)}))
    return q(owner, s["tid"], "SELECT id::text FROM decision_reviews WHERE record_key = :k AND tenant_id = :tt", k=R1, tt=s["tid"])[0][0]


def resolve(owner, s, rid, action, note="ok"):
    from api.services import decision_reviews

    with session(owner, s["tid"]) as ses:
        out = decision_reviews.resolve(ses, s["tid"], [rid], action, note, ACTOR)
        ses.commit()
    return out


def test_confirm_resigns_with_new_hash(s, owner):
    rid = reopened(owner, s)
    assert resolve(owner, s, rid, "confirm", "the new unit is right") == {"updated": 1, "skipped": []}
    assert issue(owner, s, R1) == ("accepted", "false_positive")
    last = ledger(owner, s["tid"], R1, cols="decision, origin, input_hash, note")[-1]
    assert last[:2] == ("reject", "review") and bytes(last[2]) == H2
    assert q(owner, s["tid"], "SELECT status, resolution_note FROM decision_reviews WHERE id = :i", i=rid) == \
        [("confirmed", "the new unit is right")]
    # the next run with the same new values carries the decision
    assert carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)}, days=2))["carried"] == 1


def test_revise_withdraws(s, owner):
    rid = reopened(owner, s)
    assert resolve(owner, s, rid, "revise", "it is an issue after all")["updated"] == 1
    assert ledger(owner, s["tid"], R1, cols="decision")[-1] == ("withdraw",)
    assert issue(owner, s, R1)[0] == "open"
    assert q(owner, s["tid"], "SELECT status FROM decision_reviews WHERE id = :i", i=rid) == [("revised",)]


def test_one_live_review_per_decision(s, owner):
    from api.services import decision_reviews

    sign_off(owner, s, R3)
    lid = q(owner, s["tid"], "SELECT id::text FROM decision_ledger WHERE record_key = :k AND tenant_id = :tt", k=R3, tt=s["tid"])[0][0]
    with session(owner, s["tid"]) as ses:
        first = decision_reviews.open_review(ses, s["tid"], lid, "source_edit", str(uuid.uuid4()),
                                             timing="after_decision", match="record", changed_by="JSMITH")
        second = decision_reviews.open_review(ses, s["tid"], lid, "source_edit", str(uuid.uuid4()))
        ses.commit()
        assert first and second is None
        listed = decision_reviews.list_reviews(ses, s["tid"], kind="source_edit")
    assert listed["total"] == 1 and listed["items"][0]["changed_by"] == "JSMITH"
    assert listed["items"][0]["decision"] == "reject"


def test_dismiss_is_for_source_edits_only(s, owner):
    rid = reopened(owner, s)
    out = resolve(owner, s, rid, "dismiss")
    assert out["updated"] == 0 and out["skipped"][0]["reason"] == "only a source edit can be dismissed"


@pytest.mark.anyio
async def test_resolve_needs_approve_permission_and_note(s, owner, monkeypatch):
    rid = reopened(owner, s)
    deps, client = make_client(monkeypatch, s["tid"], USER)
    await deps.engine.dispose()
    body = {"ids": [rid], "action": "confirm", "note": "fine"}
    async with client:
        assert (await client.post("/api/v1/decision-reviews/resolve", headers=headers("viewer"),
                                  json=body)).status_code == 403
        assert (await client.post("/api/v1/decision-reviews/resolve", headers=headers("admin"),
                                  json={**body, "note": "  "})).status_code == 400
        ok = await client.post("/api/v1/decision-reviews/resolve", headers=headers("admin"), json=body)
        assert ok.status_code == 200 and ok.json()["updated"] == 1
        page = (await client.get("/api/v1/decision-reviews?status=confirmed", headers=headers())).json()
        assert page["total"] == 1 and page["items"][0]["changed_fields"] == ["MEINS"]
        sm = (await client.get("/api/v1/decision-reviews/summary", headers=headers())).json()
        assert sm["open"] == {"input_changed": 0, "source_edit": 0}
