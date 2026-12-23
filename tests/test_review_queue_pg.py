"""The review queue against Postgres (docs/phase2/W2-semantic-spec.md section 7)."""
from __future__ import annotations

import time

import pytest

from tests.rule_w2_support import PG, decisions, measure, owner, q, revision, s, session  # noqa: F401
from tests.test_ledger_support import R1, R2, R3, put_ledger

pytestmark = PG
WHO = {"user_id": None, "label": "tester"}


def more_issues(owner, s, check, n):
    """``n`` further open issues of ``check``, last seen in the seed's run."""
    q(owner, s["tid"], """
        INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, first_seen_version,
                                   last_seen_version) SELECT CAST(:t AS uuid), :sc, 'material_master', :c,
               'MATNR=' || :c || '-' || g, 'critical', 'open', CAST(:v AS uuid), CAST(:v AS uuid)
          FROM generate_series(1, :n) g""", t=s["tid"], sc=s["ecc"], c=check, v=s["run"], n=n)


def plan(owner, s) -> dict:
    from api.services import review_queue
    measure(owner, s["tid"])
    with session(owner, s["tid"]) as ses:
        out = review_queue.plan(ses, s["tid"])
        ses.commit()
    return out


def pending(owner, s, group="check_id"):
    return dict(q(owner, s["tid"], f"SELECT {group}::text, count(*) FROM rule_review_queue WHERE tenant_id = :t "
                                   "AND status = 'pending' GROUP BY 1", t=s["tid"]))


def test_plan_respects_per_rule_and_per_steward_caps(s, owner, monkeypatch):
    from api.config import settings
    more_issues(owner, s, "MM014", 60)
    more_issues(owner, s, "MM031", 60)
    monkeypatch.setattr(settings, "review_queue_per_steward", 6)
    out = plan(owner, s)
    assert out["queued"] > 0
    assert max(pending(owner, s).values()) <= 10  # per rule
    assert max(pending(owner, s, "assigned_to").values()) <= 6  # per assignee (the object's steward)


def test_plan_is_idempotent(s, owner):
    more_issues(owner, s, "MM014", 30)
    first = plan(owner, s)
    assert first["queued"] > 0
    assert plan(owner, s)["queued"] == 0
    assert sum(pending(owner, s).values()) == first["queued"]


def test_plan_picks_open_undecided_issues_only(s, owner):
    put_ledger(owner, s["tid"], key=R1, decision="reject", scope=s["ecc"], check_id="MM014", module="material_master")
    plan(owner, s)
    keys = [r[0] for r in q(owner, s["tid"], "SELECT ri.record_key FROM rule_review_queue q JOIN record_issues ri "
                                             "ON ri.id = q.issue_id WHERE q.tenant_id = :t AND q.check_id = 'MM014'",
                            t=s["tid"])]
    assert sorted(keys) == sorted([R2, R3])  # R1 has a standing decision


def test_recheck_rules_get_a_share(s, owner, monkeypatch):
    from api.config import settings
    more_issues(owner, s, "MM014", 40)
    more_issues(owner, s, "MM031", 40)
    q(owner, s["tid"], "INSERT INTO rule_demotions (tenant_id, check_id, rule_hash, module, state) "
                       "VALUES (:t, 'MM031', '', 'material_master', 'advisory')", t=s["tid"])
    monkeypatch.setattr(settings, "review_queue_per_steward", 5)
    plan(owner, s)
    rows = q(owner, s["tid"], "SELECT reason, count(*) FROM rule_review_queue WHERE tenant_id = :t GROUP BY 1",
             t=s["tid"])
    total = sum(n for _, n in rows)
    recheck = dict(rows).get("recheck", 0)
    assert recheck >= 1 and recheck * 10 >= total  # at least a tenth, and placed first


def test_decided_and_stale_rows_are_closed(s, owner):
    from api.services import review_queue
    t, issue = s["tid"], s["issue"]
    revision(owner, t, "MM014", "new", 1, "material_master")
    for key, check, h, age in ((R1, "MM014", "new", 0), (R2, "MM014", "new", 0), (R3, "MM014", "old", 0),
                               (R1, "MM031", "", 31)):
        q(owner, t, "INSERT INTO rule_review_queue (tenant_id, check_id, rule_hash, module, issue_id, reason, "
                    "order_key, created_at) VALUES (:t, :c, :h, 'material_master', :i, 'unrated', 'x', "
                    "now() - make_interval(days => :a))", t=t, c=check, h=h, i=issue[f"{key}#{check}"], a=age)
    put_ledger(owner, t, key=R1, decision="reject", scope=s["ecc"], check_id="MM014", module="material_master")
    q(owner, t, "UPDATE record_issues SET status = 'resolved' WHERE id = :i", i=issue[f"{R2}#MM014"])
    with session(owner, t) as ses:
        assert review_queue.close(ses, t) == {"decided": 1, "expired": 3}
        ses.commit()
    got = {(r[0], r[1]): r[2] for r in q(owner, t, "SELECT ri.record_key, q.check_id, q.status FROM rule_review_queue q "
                                                   "JOIN record_issues ri ON ri.id = q.issue_id WHERE q.tenant_id = :t",
                                         t=t)}
    assert got == {(R1, "MM014"): "decided", (R2, "MM014"): "expired", (R3, "MM014"): "expired",
                   (R1, "MM031"): "expired"}


def _queued(owner, s, key=R1, check="MM014"):
    return q(owner, s["tid"], "INSERT INTO rule_review_queue (tenant_id, check_id, rule_hash, module, issue_id, reason, "
                              "order_key) VALUES (:t, :c, '', 'material_master', :i, 'unrated', 'x') RETURNING id::text",
             t=s["tid"], c=check, i=s["issue"][f"{key}#{check}"])[0][0]


def test_verdict_real_sets_steward_verdict_and_event(s, owner):
    from api.services import review_queue
    t, qid = s["tid"], _queued(owner, s)
    before = q(owner, t, "SELECT count(*) FROM decision_ledger WHERE tenant_id = :t", t=t)[0][0]
    with session(owner, t) as ses:
        out = review_queue.verdict(ses, t, [qid, "00000000-0000-0000-0000-000000000000"], "real", None, WHO)
        ses.commit()
    assert out["updated"] == 1 and out["skipped"] == [{"id": "00000000-0000-0000-0000-000000000000",
                                                       "reason": "not_found"}]
    assert q(owner, t, "SELECT status FROM rule_review_queue WHERE id = :i", i=qid)[0][0] == "confirmed_real"
    assert q(owner, t, "SELECT steward_verdict FROM record_issues WHERE id = :i",
             i=s["issue"][f"{R1}#MM014"])[0][0] == "real"
    assert q(owner, t, "SELECT count(*) FROM record_issue_events WHERE issue_id = :i AND action = 'verdict' "
                       "AND to_value = 'real'", i=s["issue"][f"{R1}#MM014"])[0][0] == 1
    assert q(owner, t, "SELECT count(*) FROM decision_ledger WHERE tenant_id = :t", t=t)[0][0] == before
    with session(owner, t) as ses:  # a second verdict on the same row is refused
        assert review_queue.verdict(ses, t, [qid], "real", None, WHO)["skipped"][0]["reason"] == "not_pending"


def test_skip_needs_a_note_and_is_not_requeued(s, owner):
    from api.services import review_queue
    t, qid = s["tid"], _queued(owner, s)
    with session(owner, t) as ses:
        with pytest.raises(ValueError):
            review_queue.verdict(ses, t, [qid], "skip", "  ", WHO)
        assert review_queue.verdict(ses, t, [qid], "skip", "cannot tell from the key", WHO)["updated"] == 1
        ses.commit()
    plan(owner, s)
    keys = [r[0] for r in q(owner, t, "SELECT ri.record_key FROM rule_review_queue q JOIN record_issues ri "
                                      "ON ri.id = q.issue_id WHERE q.tenant_id = :t AND q.status = 'pending' "
                                      "AND q.check_id = 'MM014'", t=t)]
    assert R1 not in keys and R2 in keys


def test_list_and_summary(s, owner):
    from api.services import review_queue
    t = s["tid"]
    plan(owner, s)
    with session(owner, t) as ses:
        page = review_queue.list_items(ses, t, assignee=None, check_id="MM014", limit=2)
        assert len(page["items"]) == 2 and page["next"] and page["total"] >= 3
        rest = review_queue.list_items(ses, t, assignee=None, check_id="MM014", limit=50, after=page["next"])
        assert {i["id"] for i in rest["items"]}.isdisjoint(i["id"] for i in page["items"])
        item = page["items"][0]
        assert set(item) == {"id", "issue_id", "check_id", "module", "stratum", "reason", "assigned_to", "created_at",
                             "record_key", "rule_message", "field_values"}
        mine = review_queue.list_items(ses, t, assignee=s["bob"], check_id=None)
        assert mine["total"] == review_queue.summary(ses, t, s["bob"])["mine"]
        summ = review_queue.summary(ses, t, None)
        assert set(summ["by_reason"]) == {"unrated", "near_floor", "stratum", "recheck"} and summ["pending"] > 0


@pytest.mark.perf
def test_400k_issues_within_budget(s, owner):
    t = s["tid"]
    q(owner, t, """
        INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, details)
        SELECT CAST(:v AS uuid), CAST(:t AS uuid), 'customer', 'RQ' || g, 'high', 'validity', '{}'::jsonb
          FROM generate_series(0, 499) g""", t=t, v=s["run"])
    q(owner, t, """
        INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status,
                                   first_seen_version, last_seen_version)
        SELECT CAST(:t AS uuid), :sc, 'customer', 'RQ' || (g % 500), 'K' || g, 'high', 'open', CAST(:v AS uuid),
               CAST(:v AS uuid) FROM generate_series(1, 400000) g""", t=t, sc=s["ecc"], v=s["run"])
    measure(owner, t)
    from api.services import review_queue
    with session(owner, t) as ses:
        started = time.monotonic()
        review_queue.plan(ses, t)
        assert time.monotonic() - started <= 10
