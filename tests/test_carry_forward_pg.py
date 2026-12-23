"""Carry-forward (api/services/ledger_carry.py) against Postgres: a standing decision follows its judged values."""
from __future__ import annotations

import time

import pytest
from sqlalchemy import text

from tests.test_ledger_support import (H1, H2, PG, R1, R2, R3, carry, issue, ledger, new_run, owner, q, s,  # noqa: F401
                                       session, sign_off)

pytestmark = PG
SAME = {"MEINS": "XX", "MATKL": None}
CHANGED = {"MEINS": "EA", "MATKL": None}


def events(owner, s, key=R1, action=None):
    return q(owner, s["tid"], "SELECT action, from_value, to_value FROM record_issue_events WHERE issue_id = :i "
                              "AND (CAST(:a AS text) IS NULL OR action = :a) AND action LIKE 'decision_%' ORDER BY created_at",
             i=s["issue"][f"{key}#MM014"], a=action)


def test_unchanged_values_stay_accepted_and_write_nothing(s, owner):
    sign_off(owner, s, R1)
    before = len(ledger(owner, s["tid"]))
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H1, SAME)}))
    assert out["carried"] == 1 and out["reopened"] == 0
    assert issue(owner, s, R1)[0] == "accepted" and len(ledger(owner, s["tid"])) == before


def test_changed_value_reopens_with_before_and_after(s, owner):
    sign_off(owner, s, R1)
    carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)}))
    assert issue(owner, s, R1)[0] == "open"
    assert events(owner, s) == [("decision_reopened", "accepted", "open")]
    assert [d for d, *_ in ledger(owner, s["tid"], R1)] == ["reject", "reopen"]
    rv = q(owner, s["tid"], "SELECT status, kind, before_values, after_values, changed_fields FROM decision_reviews "
                            "WHERE record_key = :k AND tenant_id = :tt", k=R1, tt=s["tid"])
    assert rv == [("open", "input_changed", SAME, CHANGED, ["MEINS"])]


def test_change_outside_judged_fields_does_not_reopen(s, owner):
    sign_off(owner, s, R1)
    # the rule does not read the changed column, so its hash is unchanged
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H1, SAME)}))
    assert out["carried"] == 1 and issue(owner, s, R1)[0] == "accepted"


def test_resolved_then_failing_again_with_same_values_is_reapplied(s, owner):
    sign_off(owner, s, R1)
    q(owner, s["tid"], "UPDATE record_issues SET status = 'open', resolution = NULL WHERE id = :i",
      i=s["issue"][f"{R1}#MM014"])  # it had been resolved and the run reopened it
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H1, SAME)}))
    assert out["reapplied"] == 1 and issue(owner, s, R1) == ("accepted", "false_positive")
    assert [e[0] for e in events(owner, s)] == ["decision_carried"]
    assert ledger(owner, s["tid"], R1, cols="decision, origin")[-1] == ("reject", "carry")


def test_backfilled_decision_is_anchored_on_first_run(s, owner):
    from api.services import ledger as svc

    q(owner, s["tid"], "UPDATE record_issues SET status = 'accepted', resolution = 'false_positive' WHERE id = :i",
      i=s["issue"][f"{R1}#MM014"])
    with session(owner, s["tid"]) as ses:
        svc.backfill(ses, s["tid"])
        ses.commit()
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H1, SAME)}))
    assert out["anchored"] == 1 and issue(owner, s, R1)[0] == "accepted"
    assert q(owner, s["tid"], "SELECT origin FROM decision_ledger WHERE record_key = :k AND tenant_id = :tt ORDER BY ledger_seq",
             k=R1, tt=s["tid"]) == [("backfill",), ("anchor",)]
    assert bytes(q(owner, s["tid"], "SELECT input_hash FROM decision_current WHERE record_key = :k AND tenant_id = :tt", k=R1, tt=s["tid"])[0][0]) == H1
    # the next run, with a changed value, reopens it
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)}, days=2))
    assert out["reopened"] == 1 and issue(owner, s, R1)[0] == "open"


def test_shadow_mode_changes_no_issue(s, owner):
    sign_off(owner, s, R1)
    vid = new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)})
    out = carry(owner, s, vid, mode="shadow")
    assert out["reopened"] == 1 and issue(owner, s, R1)[0] == "accepted" and events(owner, s) == []
    assert q(owner, s["tid"], "SELECT status FROM decision_reviews WHERE record_key = :k AND tenant_id = :tt", k=R1, tt=s["tid"]) == [("shadow",)]
    from api.services import ledger_carry
    with session(owner, s["tid"]) as ses:
        sm = ledger_carry.summary(ses, s["tid"], vid)
    assert sm["mode"] == "shadow" and sm["reopened"] == 1 and sm["considered"] == 1


def test_not_the_newest_run_is_skipped(s, owner):
    sign_off(owner, s, R1)
    old = s["run"]
    new_run(owner, s, {(R1, "MM014"): (H2, CHANGED)})  # a newer run exists
    out = carry(owner, s, old)
    assert "skipped" in out
    assert q(owner, s["tid"], "SELECT count(*) FROM carry_forward_runs WHERE version_id = :v", v=old)[0][0] == 0
    assert issue(owner, s, R1)[0] == "accepted"


def test_rule_change_alone_is_counted_not_reopened(s, owner):
    sign_off(owner, s, R1, rule_hash="aaa")
    out = carry(owner, s, new_run(owner, s, {(R1, "MM014"): (H1, SAME)}, rule_hash="bbb"))
    assert out["rule_changed"] == 1 and out["reopened"] == 0 and issue(owner, s, R1)[0] == "accepted"


@pytest.mark.perf
def test_100k_decisions_within_budget(s, owner):
    """100,000 standing decisions against 400,000 finding records in at most 10 s (spec section 14)."""
    t = s["tid"]
    vid = new_run(owner, s, {})
    q(owner, t, "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, "
                "resolution, last_seen_version) SELECT :t, :sc, 'material_master', 'MMQ01', 'MATNR=Q' || g, 'low', "
                "'accepted', 'false_positive', :v FROM generate_series(1, 100000) g", t=t, sc=s["ecc"], v=vid)
    q(owner, t, "INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, decision, origin, "
                "actor_label, source_table, input_hash, decided_at) SELECT :t, :sc, 'material_master', 'MMQ01', "
                "'MARA', record_key, 'reject', 'steward', 'bob', 'backfill', sha256(convert_to(record_key, 'UTF8')), "
                "now() FROM record_issues WHERE check_id = 'MMQ01'", t=t, sc=s["ecc"])
    # the same 100,000 records fail again with the same hash, among 400,000 finding records in all
    q(owner, t, "INSERT INTO finding_records (tenant_id, version_id, check_id, module, grain, record_key, input_hash) "
                "SELECT :t, :v, CASE WHEN g <= 100000 THEN 'MMQ01' ELSE 'MMQ02' END, 'material_master', 'MARA', "
                "CASE WHEN g <= 100000 THEN 'MATNR=Q' ELSE 'MATNR=R' END || g, "
                "sha256(convert_to(CASE WHEN g <= 100000 THEN 'MATNR=Q' ELSE 'MATNR=R' END || g, 'UTF8')) "
                "FROM generate_series(1, 400000) g", t=t, v=vid)
    t0 = time.perf_counter()
    out = carry(owner, s, vid, mode="shadow")
    secs = time.perf_counter() - t0
    print(f"\n[perf] carry-forward of {out['considered']:,} decisions in {secs:.2f}s")
    assert out["considered"] == 100000 and secs < 10.0
