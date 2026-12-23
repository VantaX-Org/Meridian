"""The precision gate against Postgres (docs/phase2/W5-scale-aletheia-spec.md section 4)."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from api.routes import learned_rules
from api.services import rule_gate
from tests.m2_client import headers, make_client
from tests.rule_w5a_support import (ANN, BOB, BODY, MODULE, PG, judge, no_broker, owner, proposal, q, review_of,  # noqa: F401
                                    s, sample, session, suppressed)

pytestmark = PG


def _cand(pid, body=None):
    return rule_gate.Candidate("learned", pid, MODULE, None, {**(body or BODY), "module": MODULE})


def _approve(ses, s, pid):
    return learned_rules.approve_sync(ses, s["tid"], pid, "medium", None, "tester")


def _lr_rows(owner, s):
    return q(owner, s["tid"], "SELECT rule_id, state FROM rule_versions WHERE tenant_id = :t AND rule_id LIKE 'LR-%'", t=s["tid"])


def test_learned_approval_is_refused_without_a_passed_review(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        with pytest.raises(rule_gate.GateRequired) as e:
            _approve(ses, s, pid)
        ses.commit()
        assert e.value.review["status"] == "sampling" and e.value.review["source_ref"] == pid
    assert _lr_rows(owner, s) == []


def test_learned_approval_succeeds_after_a_passed_review(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        rv = review_of(ses, s["tid"], _cand(pid))
        assert rv["status"] == "passed" and abs(rv["precision_low"] - 0.886) < 0.001
        out = _approve(ses, s, pid)
        ses.commit()
    assert _lr_rows(owner, s) == [(out["rule_id"], "active")]
    assert q(owner, s["tid"], "SELECT rule_id FROM rule_gate_reviews WHERE id = :i", i=rv["id"])[0][0] == out["rule_id"]


def test_failed_review_blocks_and_top_up_can_rescue(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        rv = review_of(ses, s["tid"], _cand(pid), n=30, correct=27, wrong=3, hits=5000)  # a census passes at 90%, a sample needs the lower bound
        assert rv["status"] == "failed"
        with pytest.raises(rule_gate.GateRequired):
            _approve(ses, s, pid)
        top = rule_gate.top_up(ses, s["tid"], rv["id"], ANN(s))
        assert top["status"] == "sampling"
        with pytest.raises(rule_gate.ReviewBlocked):  # only once
            rule_gate.top_up(ses, s["tid"], rv["id"], ANN(s))
        rule_gate.fill_sample(ses, s["tid"], rv["id"], sample(30, hits=5000, start=100, top_up=True), s["run"])
        judge(ses, s["tid"], rv["id"], 30)
        done = rule_gate.close(ses, s["tid"], rv["id"], ANN(s))
        assert (done["status"], done["correct"], done["wrong"]) == ("passed", 57, 3)
        assert _approve(ses, s, pid)["status"] == "approved"


def test_close_is_refused_while_rows_are_open_or_too_many_are_unsure(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], _cand(pid))
        rid = e.value.review["id"]
        rule_gate.fill_sample(ses, s["tid"], rid, sample(30, hits=900), s["run"])
        judge(ses, s["tid"], rid, 20)
        with pytest.raises(rule_gate.ReviewBlocked, match="10 records still need a verdict"):
            rule_gate.close(ses, s["tid"], rid, ANN(s))
        judge(ses, s["tid"], rid, 0, 0, 10)  # 10 of 30 unsure: more than 20%
        with pytest.raises(rule_gate.ReviewBlocked, match="unsure"):
            rule_gate.close(ses, s["tid"], rid, ANN(s))


def test_authored_closer_must_not_be_the_maker(s, owner):
    body = {"id": "AP_W5_1", **BODY}
    cand = rule_gate.Candidate("authored", "draft-1", MODULE, "AP_W5_1", body, ANN(s))
    with session(owner, s["tid"]) as ses:
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], cand)
        rid = e.value.review["id"]
        rule_gate.fill_sample(ses, s["tid"], rid, sample(30, hits=900), s["run"])
        judge(ses, s["tid"], rid, 30)
        with pytest.raises(rule_gate.ReviewBlocked, match="cannot close"):
            rule_gate.close(ses, s["tid"], rid, ANN(s))
        assert rule_gate.close(ses, s["tid"], rid, BOB(s))["status"] == "passed"


def test_edited_rule_needs_a_new_review(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        review_of(ses, s["tid"], _cand(pid))
        assert rule_gate.require(ses, s["tid"], _cand(pid))["status"] == "passed"
        edited = rule_gate.Candidate("learned", pid, MODULE, None, {**BODY, "module": MODULE, "field": "LFA1.KTOKK"})
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], edited)
        assert e.value.review["status"] == "sampling"
        wording = rule_gate.Candidate("learned", pid, MODULE, None, {**BODY, "module": MODULE, "message": "other words"})
        assert rule_gate.require(ses, s["tid"], wording)["status"] == "passed"  # a message edit keeps the review


def test_zero_hit_rule_is_provisional_and_suppressed(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], _cand(pid))
        empty = {**sample(0, hits=0), "keys": [], "values": []}
        rule_gate.fill_sample(ses, s["tid"], e.value.review["id"], empty, s["run"])
        out = _approve(ses, s, pid)  # the review closed at once as provisional, so the writer may go on
        ses.commit()
        assert rule_gate._fetch(ses, s["tid"], e.value.review["id"])["status"] == "provisional"
        assert suppressed(ses, out["rule_id"])
        from checks.lifecycle import load_suppressions
        assert out["rule_id"] in load_suppressions(ses)[0]  # the score ignores it


def test_provisional_rule_is_reassessed_when_it_flags_enough(s, owner):
    from workers.tasks.rule_gate import _reassess_tenant
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], _cand(pid))
        rule_gate.fill_sample(ses, s["tid"], e.value.review["id"], {**sample(0, hits=0), "keys": [], "values": []}, s["run"])
        rid = _approve(ses, s, pid)["rule_id"]
        assert _reassess_tenant(ses, s["tid"])["renewed"] == 1 and suppressed(ses, rid)  # nothing to assess yet
        ses.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                         "affected_count, total_count) VALUES (CAST(:v AS uuid), CAST(:t AS uuid), :m, :c, 'medium', "
                         "'validity', 40, 1000)"), {"v": s["run"], "t": s["tid"], "m": MODULE, "c": rid})
        assert _reassess_tenant(ses, s["tid"])["resampled"] == 1
        review = ses.execute(text("SELECT id::text, status FROM rule_gate_reviews WHERE rule_id = :r"), {"r": rid}).fetchone()
        assert review[1] == "sampling"
        rule_gate.fill_sample(ses, s["tid"], review[0], sample(30, hits=40), s["run"])
        judge(ses, s["tid"], review[0], 30)
        assert rule_gate.close(ses, s["tid"], review[0], ANN(s))["status"] == "passed"
        assert not suppressed(ses, rid)  # on trial no longer

        pid2 = proposal(owner, s, {**BODY, "field": "LFA1.KTOKK"})  # a second rule that fails its sample
        with pytest.raises(rule_gate.GateRequired) as e2:
            rule_gate.require(ses, s["tid"], _cand(pid2, {**BODY, "field": "LFA1.KTOKK"}))
        rule_gate.fill_sample(ses, s["tid"], e2.value.review["id"], {**sample(0, hits=0), "keys": [], "values": []}, s["run"])
        rid2 = _approve(ses, s, pid2)["rule_id"]
        ses.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                         "affected_count, total_count) VALUES (CAST(:v AS uuid), CAST(:t AS uuid), :m, :c, 'medium', "
                         "'validity', 40, 1000)"), {"v": s["run"], "t": s["tid"], "m": MODULE, "c": rid2})
        _reassess_tenant(ses, s["tid"])
        r2 = ses.execute(text("SELECT id::text FROM rule_gate_reviews WHERE rule_id = :r"), {"r": rid2}).scalar()
        rule_gate.fill_sample(ses, s["tid"], r2, sample(30, hits=40), s["run"])
        judge(ses, s["tid"], r2, 10, 20)
        assert rule_gate.close(ses, s["tid"], r2, ANN(s))["status"] == "failed"
        assert ses.execute(text("SELECT state FROM rule_versions WHERE rule_id = :r"), {"r": rid2}).scalar() == "retired"


def _active_lr(owner, s, rid=None, body=None):
    rid = rid or f"LR-{uuid.uuid4().hex[:8]}"  # unique: the test role is a superuser and sees every tenant's versions
    q(owner, s["tid"], "INSERT INTO rule_versions (tenant_id, rule_id, version, body, state) "
                       "VALUES (:t, :r, 1, CAST(:b AS jsonb), 'active')",
      t=s["tid"], r=rid, b=json.dumps({**(body or BODY), "module": MODULE, "severity": "medium"}))
    return rid


def test_backstop_holds_back_a_rule_with_no_review(s, owner, monkeypatch):
    from checks.overrides import load_overrides
    with session(owner, s["tid"]) as ses:
        rule_gate.grandfather(ses, s["tid"])  # the back-fill has already run for this tenant
        ses.commit()
    rid = _active_lr(owner, s)
    with session(owner, s["tid"]) as ses:
        ov = load_overrides(ses)
        assert "body" not in ov.get(rid, {}) and rid in ov["__gate_blocked__"]  # (a superuser also sees other tenants' rules)
    monkeypatch.setattr(rule_gate, "mode", lambda: "off")
    with session(owner, s["tid"]) as ses:
        ov = load_overrides(ses)
        assert ov[rid]["body"]["field"] == "LFA1.LAND1" and not ov.get("__gate_blocked__")


def test_grandfather_keeps_existing_rules_running(s, owner):
    from checks.overrides import load_overrides
    rid = _active_lr(owner, s)  # active before the gate arrived
    with session(owner, s["tid"]) as ses:
        assert load_overrides(ses)[rid]["body"]["field"] == "LFA1.LAND1"  # first load grandfathers it
    assert q(owner, s["tid"], "SELECT status, sample_size FROM rule_gate_reviews WHERE rule_id = :r", r=rid) == [("grandfathered", 0)]
    with session(owner, s["tid"]) as ses:
        assert rule_gate.grandfather(ses, s["tid"]) == 0  # idempotent
        assert rule_gate.ensure_grandfathered(ses) == 0


def test_advise_mode_blocks_nothing(s, owner, monkeypatch):
    monkeypatch.setattr(rule_gate, "mode", lambda: "advise")
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        out = _approve(ses, s, pid)
        ses.commit()
    assert out["status"] == "approved"
    assert q(owner, s["tid"], "SELECT count(*) FROM rule_gate_reviews WHERE source_ref = :p", p=pid)[0][0] == 1


def test_revoke_requires_a_new_review(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        review_of(ses, s["tid"], _cand(pid))
        rid = _approve(ses, s, pid)["rule_id"]
        assert rule_gate.revoke(ses, s["tid"], rid, "demoted") == 1
        assert rid not in rule_gate.passing_rules(ses)
        with pytest.raises(rule_gate.GateRequired) as e:
            rule_gate.require(ses, s["tid"], _cand(pid))
        assert e.value.review["status"] == "sampling"  # a fresh sample, not the old verdict


def test_erasure_nulls_sample_rows(s, owner):
    pid = proposal(owner, s)
    with session(owner, s["tid"]) as ses:
        rv = review_of(ses, s["tid"], _cand(pid))
        assert rule_gate.erase_subject(ses, s["tid"], ["LIFNR=00000003", "LIFNR=00000004"]) == 2
        rows = ses.execute(text("SELECT record_key, field_values, note FROM rule_gate_samples WHERE review_id = CAST(:r AS uuid) "
                                "AND ordinal IN (3, 4)"), {"r": rv["id"]}).fetchall()
        assert rows and all(r == (None, None, None) for r in rows)


def test_list_reviews_pages_and_filters(s, owner):
    with session(owner, s["tid"]) as ses:
        for i in range(3):
            rule_gate.open_review(ses, s["tid"], rule_gate.Candidate("learned", f"p{i}", MODULE, None, {**BODY, "field": f"LFA1.F{i}"}))
        first = rule_gate.list_reviews(ses, s["tid"], limit=2)
        assert len(first["items"]) == 2 and first["next"]
        rest = rule_gate.list_reviews(ses, s["tid"], limit=2, after=first["next"])
        assert len(rest["items"]) == 1 and rest["next"] is None
        assert rule_gate.list_reviews(ses, s["tid"], status="passed")["items"] == []


@pytest.mark.anyio
async def test_learned_approval_route_answers_409_with_the_review(s, owner, monkeypatch):
    pid = proposal(owner, s)
    deps, client = make_client(monkeypatch, s["tid"], s["user"])
    await deps.engine.dispose()
    async with client:
        r = await client.post(f"/api/v1/learned-rules/{pid}/approve", json={"severity": "medium"}, headers=headers())
        assert r.status_code == 409 and r.json()["detail"] == "sample_review_required"
        assert r.json()["review"]["status"] == "sampling" and r.json()["review"]["source_ref"] == pid
        again = await client.post(f"/api/v1/learned-rules/{pid}/approve", json={"severity": "medium"}, headers=headers())
        assert again.json()["review"]["id"] == r.json()["review"]["id"]  # the same review, not a second one
        got = await client.get(f"/api/v1/rule-gate/reviews/{r.json()['review']['id']}", headers=headers())
        assert got.status_code == 200 and got.json()["samples"] == []
    assert _lr_rows(owner, s) == []


@pytest.mark.anyio
async def test_promotion_apply_skips_rules_that_need_review(s, owner, monkeypatch):
    from api.routes import rule_promotion as route
    from api.services import rule_promotion as rp
    module = next(iter(rp.generated_modules()))
    rule = rp.generated_rules(module)[0]
    row = {"id": rule["id"], "bucket": "promote", "rate": 0.0, "populated_pct": 90.0, "failing": 0, "total": 500,
           "sample_keys": []}

    async def fake(db, tenant, module_, system_id, only=None):
        return [dict(row)], None, rp.DEFAULTS
    monkeypatch.setattr(route, "_evaluate", fake)
    deps, client = make_client(monkeypatch, s["tid"], s["user"])
    await deps.engine.dispose()
    async with client:
        r = await client.post("/api/v1/rule-promotion/apply", json={"module": module}, headers=headers())
        assert r.status_code == 200 and r.json()["enabled"] == [] and r.json()["needs_review"] == [rule["id"]]
    assert q(owner, s["tid"], "SELECT count(*) FROM rules WHERE tenant_id = :t AND source = 'promotion'", t=s["tid"])[0][0] == 0
    assert q(owner, s["tid"], "SELECT count(*) FROM rule_gate_reviews WHERE source = 'promotion' AND tenant_id = :t",
             t=s["tid"])[0][0] == 1


def test_run_backstop_holds_back_custom_rules_without_a_passing_review(s, owner):
    """The run's rule load (checks.overrides.mined_and_custom_rules, used by workers/tasks/run_checks.py):
    with the gate enforcing, a custom rule needs a passing review; a mined one and a reviewed one run."""
    from checks.overrides import mined_and_custom_rules

    for name, src in (("CU1: reviewed", "custom"), ("CU2: unreviewed", "custom"), ("MI1: mined", "mined")):
        q(owner, s["tid"], "INSERT INTO rules (tenant_id, name, module, category, severity, enabled, conditions, source) "
          "VALUES (:t, :n, :m, 'consistency', 'medium', true, '{}'::jsonb, :s)", t=s["tid"], n=name, m=MODULE, s=src)
    with session(owner, s["tid"]) as ses:
        rules, held = mined_and_custom_rules(ses, [MODULE], {"CU1": "h"})
        mine = lambda ids: sorted({i for i in ids if i in ("CU1", "CU2", "MI1")})  # noqa: E731 - superuser sees other tenants' rows
        assert mine(r["id"] for r in rules) == ["CU1", "MI1"] and mine(held) == ["CU2"]
        rules, held = mined_and_custom_rules(ses, [MODULE], None)  # gate not enforcing: nothing held
        assert mine(r["id"] for r in rules) == ["CU1", "CU2", "MI1"] and held == []
