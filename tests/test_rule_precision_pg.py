"""Rule precision from the decision ledger against Postgres (docs/phase2/W2-semantic-spec.md section 6.2)."""
from __future__ import annotations

import time

import pytest
from sqlalchemy import text

from tests.rule_w2_support import PG, decisions, measure, owner, precision_row, q, revision, s, session  # noqa: F401
from tests.test_ledger_support import R1, put_ledger

pytestmark = PG


def test_reject_is_false_positive_and_the_rest_real(s, owner):
    t = s["tid"]
    for d in ("reject", "waive", "accept", "fix_value"):
        decisions(owner, t, "C1", 1, d, prefix=d)
    measure(owner, t)
    real, reject, _qr, real_eff, reject_eff, actors, precision, *_ = precision_row(owner, t, "C1")
    assert (real, reject, real_eff, reject_eff, actors) == (3, 1, 3, 1, 4) and float(precision) == 0.75


def test_withdrawn_and_reopened_decisions_do_not_count(s, owner):
    t = s["tid"]
    decisions(owner, t, "C1", 3, "reject", prefix="a")
    decisions(owner, t, "C1", 1, "withdraw", prefix="a")  # a1 withdrawn
    decisions(owner, t, "C1", 1, "reopen", prefix="a")    # a1 reopened: the newest row of the key stands
    decisions(owner, t, "C1", 1, "accept", prefix="b")
    measure(owner, t)
    row = precision_row(owner, t, "C1")
    assert (row[0], row[1]) == (1, 2)  # a1 no longer stands; a2, a3 reject and b1 accept do


def test_carried_decision_counts_on_the_judged_revision(s, owner):
    t = s["tid"]
    revision(owner, t, "C1", "h1", 1)
    decisions(owner, t, "C1", 5, "reject", prefix="k", rule_hash="h1")
    revision(owner, t, "C1", "h2", 2)  # the rule changed; the run of revision 2 carried the decisions
    decisions(owner, t, "C1", 5, "reject", prefix="k", rule_hash="h2", origin="carry")
    measure(owner, t)
    assert precision_row(owner, t, "C1", "h1")[1] == 5
    now = precision_row(owner, t, "C1", "h2")
    assert now[1] == 0 and now[9] is True  # the new revision starts clean, and is the current one


def test_backfilled_decisions_count_only_while_revision_is_one(s, owner):
    from api.services import rule_precision
    t = s["tid"]
    revision(owner, t, "C1", "h1", 1)
    decisions(owner, t, "C1", 6, "reject", prefix="b", origin="backfill")
    decisions(owner, t, "C1", 2, "accept", prefix="c", origin="backfill")
    measure(owner, t)
    with session(owner, t) as ses:
        ev = rule_precision.evidence(ses, t, "C1")
    assert ev["revision"] == 1 and (ev["reject"], ev["real"], ev["n_eff"]) == (6, 2, 8)
    revision(owner, t, "C1", "h2", 2)
    measure(owner, t)
    with session(owner, t) as ses:
        ev = rule_precision.evidence(ses, t, "C1")
    assert ev["revision"] == 2 and ev["n_eff"] == 0


def test_bulk_cap_limits_one_burst(s, owner):
    t = s["tid"]
    decisions(owner, t, "C1", 500, "reject", burst=True)
    measure(owner, t)
    row = precision_row(owner, t, "C1")
    assert (row[1], row[4]) == (500, 25)  # raw 500, effective the default cap
    from tests.rule_w2_support import set_floor
    set_floor(owner, t, 0.8, bulk_cap=40)
    measure(owner, t)
    assert precision_row(owner, t, "C1")[4] == 40


def test_sandbox_scope_is_ignored(s, owner):
    t = s["tid"]
    decisions(owner, t, "C1", 4, "reject", scope="sandbox:sys1")
    measure(owner, t)
    assert precision_row(owner, t, "C1") is None


def test_queue_real_counts_until_a_ledger_decision(s, owner):
    t, issue = s["tid"], s["issue"][f"{R1}#MM014"]
    q(owner, t, "INSERT INTO rule_review_queue (tenant_id, check_id, rule_hash, module, issue_id, reason, order_key, "
                "status) VALUES (:t, 'MM014', '', 'material_master', :i, 'unrated', 'x', 'confirmed_real')",
      t=t, i=issue)
    measure(owner, t)
    row = precision_row(owner, t, "MM014")
    assert (row[0], row[2], row[3]) == (0, 1, 1)  # no ledger decision: one queue verdict
    put_ledger(owner, t, key=R1, decision="reject", scope=s["ecc"], check_id="MM014", module="material_master")
    measure(owner, t)
    row = precision_row(owner, t, "MM014")
    assert (row[0], row[1], row[2], row[3]) == (0, 1, 0, 0)  # the decision replaces it


def test_measure_includes_rules_with_open_undecided_issues(s, owner):
    t = s["tid"]
    measure(owner, t)
    row = q(owner, t, "SELECT open_undecided, module FROM rule_precision WHERE tenant_id = :t AND check_id = 'MM014'",
            t=t)
    assert row and row[0][0] == 3 and row[0][1] == "material_master"  # R1, R2, R3 are open and undecided


@pytest.mark.perf
def test_100k_decisions_within_budget(s, owner):
    t = s["tid"]
    q(owner, t, """
        INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, decision, origin,
               actor_label, actor_user_id, source_table, decided_at)
        SELECT CAST(:t AS uuid), 'sys1', 'customer', 'P' || (g % 2000), 'KNA1', 'K' || g,
               CASE WHEN g % 3 = 0 THEN 'reject' ELSE 'accept' END, 'steward', 'tester', gen_random_uuid(),
               'backfill', now() - (g * interval '1 second') FROM generate_series(1, 100000) g""", t=t)
    started = time.monotonic()
    assert measure(owner, t) >= 2000
    assert time.monotonic() - started <= 5
