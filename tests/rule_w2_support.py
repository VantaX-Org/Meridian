"""Helpers of the lane A Postgres tests (rule identity, precision, tuning, review queue). Same seed as the ledger tests
(tests/m2_seed.py); decisions are written straight into the ledger, whose triggers number, chain and project them."""
from __future__ import annotations

import uuid

from sqlalchemy import text

from tests.test_ledger_support import PG, owner, q, s, session  # noqa: F401


def decisions(owner, tid, check, n, decision="reject", actor=None, prefix="K", rule_hash=None, origin="steward",
              burst=False, scope="sys1", module="customer") -> str:
    """``n`` ledger rows of one decision on keys ``<prefix>1..n`` by one person. ``burst`` puts them all in one minute
    (what a bulk click does); otherwise each is in its own minute. Returns the person's id."""
    actor = actor or str(uuid.uuid4())
    when = "date_trunc('minute', now())" if burst else "date_trunc('minute', now()) - (g * interval '1 minute')"
    q(owner, tid, f"""
        INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, decision, origin,
               actor_label, actor_user_id, source_table, rule_hash, decided_at)
        SELECT CAST(:t AS uuid), :sc, :m, :c, 'KNA1', :p || g, :d, :o, 'tester', CAST(:a AS uuid), 'backfill', :rh,
               {when} FROM generate_series(1, :n) g""",
      t=str(tid), sc=scope, m=module, c=check, p=prefix, d=decision, o=origin, a=actor, rh=rule_hash, n=n)
    return actor


def revision(owner, tid, check, rule_hash, rev, module="customer") -> None:
    q(owner, tid, "INSERT INTO rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, "
                  "first_version_id) VALUES (:t, :c, :h, :r, :m, 'shipped', gen_random_uuid())",
      t=str(tid), c=check, h=rule_hash, r=rev, m=module)


def precision_row(owner, tid, check, rule_hash=""):
    rows = q(owner, tid, 'SELECT "real", reject, queue_real, real_eff, reject_eff, actors, "precision", wilson_low, '
                         "wilson_high, is_current, revision FROM rule_precision WHERE tenant_id = :t AND check_id = :c "
                         "AND rule_hash = :h", t=str(tid), c=check, h=rule_hash)
    return rows[0] if rows else None


def measure(owner, tid, ids=None) -> int:
    from api.services import rule_precision
    with session(owner, tid) as ses:
        n = rule_precision.measure(ses, str(tid), ids)
        ses.commit()
    return n


def set_floor(owner, tid, floor=0.8, **extra) -> None:
    from api.services import rule_precision
    with session(owner, tid) as ses:
        rule_precision.set_policy(ses, str(tid), {"floor": floor, **extra}, {"user_id": None, "label": "tester"})
        ses.commit()


def evaluate(owner, tid, mode="on") -> dict:
    from api.services import rule_tuning
    with session(owner, tid) as ses:
        out = rule_tuning.evaluate(ses, str(tid), mode)
        ses.commit()
    return out


def demotions(owner, tid, check=None):
    return q(owner, tid, "SELECT state, proposed_because, restore_reason, hold_n, id::text, notified_at "
                         "FROM rule_demotions WHERE tenant_id = :t AND (CAST(:c AS text) IS NULL OR check_id = :c) "
                         "ORDER BY created_at", t=str(tid), c=check)


# ── whole-run harness (the checkpoint test's fake rule engine, with a logic hash on every result) ──────────────────

def run_support():
    """(engines fixture, FakeRules, runner) of tests/test_run_checks_checkpoint_pg.py, re-exported for the tests."""
    from tests import test_run_checks_checkpoint_pg as ck
    return ck


def new_version(owner_engine, tid=None, vid=None, label="W2") -> tuple[str, str]:
    from tests.test_run_checks_checkpoint_pg import MODULES
    import json
    tid, vid = tid or str(uuid.uuid4()), vid or str(uuid.uuid4())
    with owner_engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :n) ON CONFLICT (id) DO NOTHING"),
                  {"t": tid, "n": label})
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, metadata) "
                       "VALUES (:v, :t, 'pending', CAST(:m AS jsonb))"),
                  {"v": vid, "t": tid, "m": json.dumps({"modules": MODULES})})
    return tid, vid
