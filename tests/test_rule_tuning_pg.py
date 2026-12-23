"""Demotion of rules against Postgres (docs/phase2/W2-semantic-spec.md section 6.3 to 6.5)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from tests.rule_w2_support import (PG, decisions, demotions, evaluate, measure, owner, q, revision, s, session,  # noqa: F401
                                   set_floor)

pytestmark = PG
WHO = {"user_id": None, "label": "tester"}


def _decide(owner, t, check="C1", real=10, reject=30, people=2, rule_hash=None, tag=""):
    """``real`` accepts and ``reject`` rejects split between ``people`` people, each decision in its own minute.
    Returns the people's ids."""
    ppl = [str(uuid.uuid4()) for _ in range(people)]
    for i, who in enumerate(ppl):
        decisions(owner, t, check, real // people, "accept", actor=who, prefix=f"{tag}ok{i}-", rule_hash=rule_hash)
        decisions(owner, t, check, reject // people, "reject", actor=who, prefix=f"{tag}no{i}-", rule_hash=rule_hash)
    return ppl


def _go(owner, t, mode="on"):
    measure(owner, t)
    return evaluate(owner, t, mode)


def _owner_of(owner, s, check="C1"):
    q(owner, s["tid"], "INSERT INTO data_owners (tenant_id, kind, ref, owner_user_id) VALUES (:t, 'rule', :c, :u)",
      t=s["tid"], c=check, u=s["bob"])


def test_no_floor_no_demotion(s, owner):
    _decide(owner, s["tid"])
    measure(owner, s["tid"])
    assert evaluate(owner, s["tid"]) == {"status": "no_floor"}
    assert demotions(owner, s["tid"]) == []


def test_demotes_when_upper_bound_below_floor(s, owner):
    t = s["tid"]
    _owner_of(owner, s)
    set_floor(owner, t)
    _decide(owner, t)  # 40 decisions, 10 real, two people
    out = _go(owner, t)
    assert out["opened"] == 1 and [d[0] for d in demotions(owner, t)] == ["advisory"]
    assert q(owner, t, "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'rule.demoted' "
                       "AND entity_id = 'C1'", t=t)[0][0] == 1
    note = q(owner, t, "SELECT user_id::text, type, title, body, link FROM notifications WHERE tenant_id = :t", t=t)
    assert len(note) == 1 and note[0][0] == s["bob"] and note[0][1] == "rule_demoted"
    assert note[0][4] == "/rules?view=precision&rule=C1"


def test_does_not_demote_on_point_estimate_alone(s, owner):
    t = s["tid"]
    set_floor(owner, t)
    _decide(owner, t, real=22, reject=8)  # 22 of 30: 0.73, but the interval still reaches 0.8
    assert _go(owner, t)["opened"] == 0 and demotions(owner, t) == []


def test_too_few_decisions_no_demotion(s, owner):
    t = s["tid"]
    set_floor(owner, t)
    _decide(owner, t, real=4, reject=16)  # 20 decisions
    _go(owner, t)
    assert demotions(owner, t) == []


def test_single_actor_gives_proposal(s, owner):
    t = s["tid"]
    set_floor(owner, t)
    _decide(owner, t, people=1)
    _go(owner, t)
    assert [(d[0], d[1]) for d in demotions(owner, t)] == [("proposed", "single_actor")]


def test_critical_rule_gives_proposal(s, owner, monkeypatch):
    from api.config import settings
    t = s["tid"]  # MM014 is critical in the seed's findings
    set_floor(owner, t)
    _decide(owner, t, check="MM014")
    _go(owner, t)
    assert [(d[0], d[1]) for d in demotions(owner, t)] == [("proposed", "critical")]
    q(owner, t, "DELETE FROM rule_demotions WHERE tenant_id = :t", t=t)
    monkeypatch.setattr(settings, "rule_tuning_demote_critical", True)
    _go(owner, t)
    assert [d[0] for d in demotions(owner, t)] == ["advisory"]


def test_shadow_mode_changes_nothing(s, owner):
    from api.services import rule_tuning
    t = s["tid"]
    _owner_of(owner, s)
    set_floor(owner, t)
    _decide(owner, t)
    out = _go(owner, t, "shadow")
    assert out["shadow"] == 1 and [d[0] for d in demotions(owner, t)] == ["shadow"]
    with session(owner, t) as ses:
        assert rule_tuning.advisory_ids(ses, t) == set()
    assert q(owner, t, "SELECT count(*) FROM notifications WHERE tenant_id = :t", t=t)[0][0] == 0
    assert _go(owner, t, "shadow")["shadow"] == 0  # a second look adds no second row
    _go(owner, t, "on")  # switching on promotes the shadow row
    assert [d[0] for d in demotions(owner, t)] == ["advisory"]


def test_restored_when_rule_changes(s, owner):
    t = s["tid"]
    set_floor(owner, t)
    revision(owner, t, "C1", "h1", 1)
    _decide(owner, t, rule_hash="h1")
    _go(owner, t)
    assert [d[0] for d in demotions(owner, t)] == ["advisory"]
    revision(owner, t, "C1", "h2", 2)
    _go(owner, t)
    rows = demotions(owner, t)
    assert [(d[0], d[2]) for d in rows] == [("restored", "rule_changed")]


def test_restored_only_when_lower_bound_reaches_floor(s, owner):
    t = s["tid"]
    set_floor(owner, t)
    ppl = _decide(owner, t)
    _go(owner, t)
    decisions(owner, t, "C1", 160, "accept", actor=ppl[0], prefix="rec1-")  # 170 of 200: 0.85, lower bound under 0.8
    _go(owner, t)
    assert [d[0] for d in demotions(owner, t)] == ["advisory"]
    decisions(owner, t, "C1", 100, "accept", actor=ppl[1], prefix="rec2-")  # 270 of 300: lower bound over 0.8
    _go(owner, t)
    assert [(d[0], d[2]) for d in demotions(owner, t)] == [("restored", "precision_recovered")]


def test_manual_restore_holds_until_more_evidence(s, owner):
    from api.services import rule_tuning
    t = s["tid"]
    set_floor(owner, t)
    ppl = _decide(owner, t)
    _go(owner, t)
    did = demotions(owner, t)[0][4]
    with session(owner, t) as ses:
        out = rule_tuning.restore(ses, t, did, "the rule is right, the data is new", WHO)
        ses.commit()
    assert out["state"] == "restored" and out["restore_reason"] == "manual"
    assert demotions(owner, t)[0][3] == 70  # n_eff 40 + min_decisions 30
    _go(owner, t)
    assert len(demotions(owner, t)) == 1  # the same evidence does not demote again
    for p in ppl:
        decisions(owner, t, "C1", 20, "reject", actor=p, prefix=f"more{p[:4]}-")
    _go(owner, t)
    assert [d[0] for d in demotions(owner, t)] == ["restored", "advisory"]


def test_confirm_restore_dismiss_states_and_notes(s, owner):
    from api.services import rule_tuning
    t = s["tid"]
    set_floor(owner, t)
    _decide(owner, t, people=1)
    _go(owner, t)  # one person: a proposal
    did = demotions(owner, t)[0][4]
    with session(owner, t) as ses:
        with pytest.raises(rule_tuning.WrongState):
            rule_tuning.restore(ses, t, did, "n", WHO)  # not advisory yet
        with pytest.raises(ValueError):
            rule_tuning.dismiss(ses, t, did, "  ", WHO)  # a note is required
        with pytest.raises(rule_tuning.DemotionNotFound):
            rule_tuning.confirm(ses, t, "00000000-0000-0000-0000-000000000000", WHO)
        assert rule_tuning.confirm(ses, t, did, WHO)["state"] == "advisory"
        with pytest.raises(rule_tuning.WrongState):
            rule_tuning.confirm(ses, t, did, WHO)
        with pytest.raises(rule_tuning.WrongState):
            rule_tuning.dismiss(ses, t, did, "n", WHO)  # advisory is not dismissed, it is restored
        ses.commit()


def test_notification_holds_counts_only_and_is_sent_once(s, owner):
    t = s["tid"]
    _owner_of(owner, s)
    set_floor(owner, t)
    _decide(owner, t)
    _go(owner, t)
    _go(owner, t)
    rows = q(owner, t, "SELECT title, body FROM notifications WHERE tenant_id = :t", t=t)
    assert len(rows) == 1
    assert "C1" in rows[0][0] and "30 of 40" in rows[0][1] and "no0-" not in rows[0][1] + rows[0][0]
    assert q(owner, t, "SELECT notified_at FROM rule_demotions WHERE tenant_id = :t", t=t)[0][0] is not None


def test_confirm_revokes_the_rules_passing_gate_review(s, owner):
    """A demoted rule's sample review no longer stands: confirm() revokes it (precision gate, wave 5)."""
    t = s["tid"]
    set_floor(owner, t)
    _decide(owner, t, people=1)
    _go(owner, t)
    did = demotions(owner, t)[0][4]
    q(owner, t, "INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_id, rule_hash, rule_body, status) "
      "VALUES (:t, 'authored', 'C1', 'm', 'C1', 'h', '{}'::jsonb, 'passed')", t=t)
    from api.services import rule_tuning
    with session(owner, t) as ses:
        rule_tuning.confirm(ses, t, did, WHO)
        ses.commit()
    st = q(owner, t, "SELECT status, reason FROM rule_gate_reviews WHERE tenant_id = :t AND rule_id = 'C1'", t=t)
    assert st == [("revoked", "demoted for low precision")]
