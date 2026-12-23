"""The intent check against Postgres (docs/phase2/W5-scale-aletheia-spec.md section 5)."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from api.services import rule_gate, rule_tests
from tests.m2_client import headers, make_client
from tests.rule_w5a_support import (ANN, BOB, MODULE, PG, judge, no_broker, owner, q, s, sample, session)  # noqa: F401

pytestmark = PG
RULE = {"id": "AP_W5_1", "check_class": "null_check", "field": "LFA1.LAND1", "severity": "high",
        "dimension": "completeness", "message": "Country is mandatory"}


def _draft(owner, s, rule=None) -> str:
    did = str(uuid.uuid4())
    q(owner, s["tid"], "INSERT INTO ai_proposed_rules (id, tenant_id, domain, proposed_rule, rationale, status) "
                       "VALUES (:i, :t, :d, CAST(:r AS jsonb), 'test', 'draft')",
      i=did, t=s["tid"], d=f"dq_rule:{MODULE}", r=json.dumps(rule or RULE))
    return did


def _tests(n_fail=3, n_pass=2, derived=0):
    mk = lambda kind, i, actual, note=None: {"kind": kind, "grain": "LFA1", "record_key": f"LIFNR={kind}{i}",  # noqa: E731
                                               "field_values": {"LFA1.LAND1": ""}, "actual": actual, "change_note": note,
                                               "input_digest": None}
    return ([mk("real_fail", i, "fail") for i in range(n_fail)] + [mk("real_pass", i, "pass") for i in range(n_pass)]
            + [mk("derived_fail", i, "fail", "LFA1.LAND1 was emptied") for i in range(derived)])


def _built(ses, s, draft, complete=True, **kw):
    it = rule_tests.open_check(ses, s["tid"], draft, "Every vendor must have a country", ANN(s))
    rule_tests.fill(ses, s["tid"], it["id"], {"text": "Flags a record when Country Key (LFA1.LAND1) is empty.",
                                              "complete": complete}, _tests(**kw), s["run"])
    return it["id"]


def _answer_as_engine(ses, s, iid):
    got = rule_tests.get(ses, s["tid"], iid)
    return rule_tests.answer(ses, s["tid"], iid, [{"test_id": t["id"], "expected": t["actual"]} for t in got["tests"]], BOB(s))


def test_open_check_is_idempotent_per_rule_hash_and_goes_stale_on_an_edit(s, owner, no_broker):
    d = _draft(owner, s)
    with session(owner, s["tid"]) as ses:
        a = rule_tests.open_check(ses, s["tid"], d, "first words", ANN(s))
        b = rule_tests.open_check(ses, s["tid"], d, "first words", ANN(s))
        assert a["id"] == b["id"] and a["status"] == "building"
        assert [t for t in no_broker if "build_intent" in t[0]]
        ses.execute(text("UPDATE ai_proposed_rules SET proposed_rule = CAST(:r AS jsonb) WHERE id = CAST(:i AS uuid)"),
                    {"r": json.dumps({**RULE, "field": "LFA1.KTOKK"}), "i": d})
        c = rule_tests.open_check(ses, s["tid"], d, "edited", ANN(s))
        assert c["id"] != a["id"] and rule_tests.get(ses, s["tid"], a["id"])["status"] == "stale"


def test_mismatch_blocks_approval(s, owner):
    with session(owner, s["tid"]) as ses:
        iid = _built(ses, s, _draft(owner, s))
        got = rule_tests.get(ses, s["tid"], iid)
        bad = next(t for t in got["tests"] if t["kind"] == "real_fail")
        out = rule_tests.answer(ses, s["tid"], iid, [{"test_id": t["id"], "expected": "pass" if t["id"] == bad["id"] else t["actual"]}
                                                     for t in got["tests"]], BOB(s))
        assert out["mismatches"] == [bad["id"]] and rule_tests.get(ses, s["tid"], iid)["status"] == "mismatch"
        with pytest.raises(rule_gate.ReviewBlocked):
            rule_tests.approve(ses, s["tid"], iid, BOB(s))
        rule_tests.answer(ses, s["tid"], iid, [{"test_id": bad["id"], "expected": "fail"}], BOB(s))  # the steward changed their mind
        assert rule_tests.get(ses, s["tid"], iid)["status"] == "open"


def test_approval_needs_every_test_answered(s, owner):
    with session(owner, s["tid"]) as ses:
        iid = _built(ses, s, _draft(owner, s))
        with pytest.raises(rule_gate.ReviewBlocked, match="not answered"):
            rule_tests.approve(ses, s["tid"], iid, BOB(s))


def test_approval_opens_gate_and_seeds_confirmed_fail_tests(s, owner):
    with session(owner, s["tid"]) as ses:
        iid = _built(ses, s, _draft(owner, s), derived=2)
        _answer_as_engine(ses, s, iid)
        out = rule_tests.approve(ses, s["tid"], iid, BOB(s))
        assert out["intent"]["status"] == "approved" and out["intent"]["gate_review_id"] == out["review"]["id"]
        rows = ses.execute(text("SELECT origin, verdict, verdict_by_label, record_key FROM rule_gate_samples "
                                "WHERE review_id = CAST(:r AS uuid) ORDER BY ordinal"), {"r": out["review"]["id"]}).fetchall()
        assert len(rows) == 3 and {(r[0], r[1], r[2]) for r in rows} == {("intent_test", "correct", "bob")}
        assert not [r for r in rows if "derived" in r[3]]  # a derived record is not a real one
        assert out["review"]["correct"] == 3 and out["review"]["source"] == "authored"
        # the review's maker is the person who wrote the draft, so Ann cannot close it
        rule_gate.fill_sample(ses, s["tid"], out["review"]["id"], sample(27, hits=900, start=100), s["run"])
        judge(ses, s["tid"], out["review"]["id"], 27)
        with pytest.raises(rule_gate.ReviewBlocked, match="cannot close"):
            rule_gate.close(ses, s["tid"], out["review"]["id"], ANN(s))
        assert rule_gate.close(ses, s["tid"], out["review"]["id"], BOB(s))["status"] == "passed"


def test_incomplete_paraphrase_needs_read_rule_text(s, owner):
    with session(owner, s["tid"]) as ses:
        iid = _built(ses, s, _draft(owner, s), complete=False)
        _answer_as_engine(ses, s, iid)
        with pytest.raises(ValueError, match="read the rule text"):
            rule_tests.approve(ses, s["tid"], iid, BOB(s))
        assert rule_tests.approve(ses, s["tid"], iid, BOB(s), read_rule_text=True)["intent"]["status"] == "approved"


def test_replay_blocks_a_version_that_breaks_a_test(s, owner, monkeypatch):
    import pandas as pd

    from api.services.rule_authoring import build_tests
    from checks.frames import TableFrames
    from sap.ddic import get_dictionary
    D = get_dictionary("s4hana")
    df = pd.DataFrame({"LFA1.LIFNR": [f"{i:08d}" for i in range(40)], "LFA1.LAND1": ["" if i % 4 == 0 else "ZA" for i in range(40)],
                       "LFA1.KTOKK": ["KRED"] * 40})
    frames = TableFrames({"LFA1": df}, D)
    built = build_tests({**RULE, "module": MODULE}, frames, per_side=3, seed=5)
    with session(owner, s["tid"]) as ses:
        it = rule_tests.open_check(ses, s["tid"], _draft(owner, s), "words", ANN(s))
        rule_tests.fill(ses, s["tid"], it["id"], {"text": "t", "complete": True}, built, s["run"])
        _answer_as_engine(ses, s, it["id"])
        rule_tests.bind_rule(ses, s["tid"], it["id"], "AP_W5_1")
        monkeypatch.setattr(rule_gate, "load_frames", lambda *a, **k: (frames, D))
        same = rule_tests.replay(ses, s["tid"], "AP_W5_1", {**RULE, "module": MODULE})
        assert same["ok"] and same["changed"] == [] and len(same["results"]) == len(built)
        flipped = rule_tests.replay(ses, s["tid"], "AP_W5_1", {**RULE, "module": MODULE, "field": "LFA1.KTOKK"})
        assert not flipped["ok"] and {c["kind"] for c in flipped["changed"]} == {"real_fail"}
        monkeypatch.setattr(rule_gate, "load_frames", lambda *a, **k: None)  # the snapshot was purged
        gone = rule_tests.replay(ses, s["tid"], "AP_W5_1", {**RULE, "module": MODULE, "field": "LFA1.KTOKK"})
        assert gone["ok"] and gone["changed"] == [] and len(gone["stale"]) == len(built)  # reported, not failed
        assert rule_tests.list_for_rule(ses, s["tid"], "AP_W5_1")["last_replay"]["stale"] == len(built)
        t = rule_tests.list_for_rule(ses, s["tid"], "AP_W5_1")["items"][0]
        assert rule_tests.reanswer(ses, s["tid"], "AP_W5_1", t["id"], "pass", BOB(s))["expected"] == "pass"
        ses.commit()
    assert q(owner, s["tid"], "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'rule_test.reanswered'",
             t=s["tid"])[0][0] == 1


def test_erasure_nulls_test_rows(s, owner):
    with session(owner, s["tid"]) as ses:
        iid = _built(ses, s, _draft(owner, s))
        assert rule_tests.erase_subject(ses, s["tid"], ["LIFNR=real_fail0"]) == 1
        t = [x for x in rule_tests.get(ses, s["tid"], iid)["tests"] if x["kind"] == "real_fail"]
        assert sum(1 for x in t if x["record_key"] is None and x["field_values"] is None) == 1


@pytest.mark.anyio
async def test_publish_needs_intent_then_gate(s, owner, monkeypatch):
    d = _draft(owner, s)
    deps, client = make_client(monkeypatch, s["tid"], s["user"])
    await deps.engine.dispose()
    url = f"/api/v1/rule-authoring/drafts/{d}/publish"
    async with client:
        r = await client.post(url, headers=headers())
        assert r.status_code == 409 and r.json()["detail"] == "intent_check_required"
        r = await client.post(f"/api/v1/rule-authoring/drafts/{d}/intent", json={"description": "Every vendor needs a country"},
                              headers=headers())
        assert r.status_code == 202 and r.json()["status"] == "building"
        iid = r.json()["id"]
        with session(owner, s["tid"]) as ses:  # the worker builds the check; the steward answers it
            rule_tests.fill(ses, s["tid"], iid, {"text": "Flags a record when Country Key (LFA1.LAND1) is empty.", "complete": True},
                            _tests(), s["run"])
            ses.commit()
        got = (await client.get(f"/api/v1/rule-authoring/intent/{iid}", headers=headers())).json()
        ans = await client.post(f"/api/v1/rule-authoring/intent/{iid}/answers", headers=headers(),
                                json={"answers": [{"test_id": t["id"], "expected": t["actual"]} for t in got["tests"]]})
        assert ans.status_code == 200 and ans.json()["mismatches"] == []
        ok = await client.post(f"/api/v1/rule-authoring/intent/{iid}/approve", json={"read_rule_text": False}, headers=headers())
        assert ok.status_code == 200 and ok.json()["intent"]["status"] == "approved"
        r = await client.post(url, headers=headers())
        assert r.status_code == 409 and r.json()["detail"] == "sample_review_required"
        rid = r.json()["review"]["id"]
        assert rid == ok.json()["review"]["id"]
        with session(owner, s["tid"]) as ses:  # a second person judges the sample
            rule_gate.fill_sample(ses, s["tid"], rid, sample(27, hits=900, start=100), s["run"])
            judge(ses, s["tid"], rid, 27)
            rule_gate.close(ses, s["tid"], rid, BOB(s))
            ses.commit()
        r = await client.post(url, headers=headers())
        assert r.status_code == 200 and r.json()["name"].startswith("AP_W5_1")
    assert q(owner, s["tid"], "SELECT rule_id FROM rule_gate_reviews WHERE id = :i", i=rid)[0][0] == "AP_W5_1"
    assert q(owner, s["tid"], "SELECT DISTINCT rule_id FROM rule_tests WHERE intent_id = :i", i=iid)[0][0] == "AP_W5_1"
