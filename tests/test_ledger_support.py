"""Shared helpers of the lane B Postgres tests (ledger capture, service, route, carry-forward, decision reviews).

Seed: tests/m2_seed.py (one tenant, ECC production with a finished run ``run``, issues for R1, R2 and R3 and a draft
batch by Bob). Test tenants stay behind on purpose: deleting a tenant would cascade into the append-only ledger."""
from __future__ import annotations

import json
import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tests.landscape_seed import RUN_AT
from tests.m2_seed import R1, R2, R3, seed_m2  # noqa: F401  (re-exported for the tests)

H1, H2, H3 = b"\x01" * 32, b"\x02" * 32, b"\x03" * 32
PG = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")


@pytest.fixture(scope="module")
def owner():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


@pytest.fixture
def s(owner):
    return seed_m2(owner)


def q(owner, tid, sql, **p):
    """Run ``sql`` as tenant ``tid`` and commit (so the deferred capture triggers fire); rows back for a SELECT."""
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tid)})
        res = c.execute(text(sql), p)
        return res.fetchall() if res.returns_rows else []


def session(owner, tid) -> Session:
    ses = Session(owner)
    ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tid)})
    return ses


def ledger(owner, tid, key=None, check=None, cols="decision, origin, input_hash, note, reason", order="ledger_seq"):
    return q(owner, tid, f"SELECT {cols} FROM decision_ledger WHERE tenant_id = :t AND origin <> 'anchor' "
                         "AND (CAST(:k AS text) IS NULL OR record_key = :k) "
                         f"AND (CAST(:c AS text) IS NULL OR check_id = :c) ORDER BY {order}",
             t=str(tid), k=key, c=check)


def issue(owner, s, key, check="MM014"):
    return q(owner, s["tid"], "SELECT status, resolution FROM record_issues WHERE id = :i",
             i=s["issue"][f"{key}#{check}"])[0]


def sign_off(owner, s, key, check="MM014", resolution="false_positive", h=H1, rule_hash=None):
    """Sign an issue off through its event, the way the work routes do: the capture trigger writes the ledger row,
    with the input hash of the finding record the issue last saw."""
    iid = s["issue"][f"{key}#{check}"]
    if h is not None:
        q(owner, s["tid"], "UPDATE finding_records SET input_hash = :h WHERE version_id = :v AND check_id = :c "
                           "AND record_key = :k", h=h, v=s["run"], c=check, k=key)
    if rule_hash:
        q(owner, s["tid"], "UPDATE findings SET details = coalesce(details, '{}'::jsonb) || CAST(:d AS jsonb) "
                           "WHERE version_id = :v AND check_id = :c", d=json.dumps({"rule_hash": rule_hash}),
          v=s["run"], c=check)
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        c.execute(text("UPDATE record_issues SET status = 'accepted', resolution = :r, resolved_at = now() "
                       "WHERE id = :i"), {"r": resolution, "i": iid})
        c.execute(text("INSERT INTO record_issue_events (tenant_id, issue_id, user_label, action, to_value, note) "
                       "VALUES (:t, :i, 'bob', 'status', 'accepted', 'signed off')"), {"t": s["tid"], "i": iid})
    return iid


def new_run(owner, s, records: dict, days: int = 1, rule_hash=None) -> str:
    """A later finished run of ECC with finding records ``{(key, check): (input_hash, field_values)}``; the issues of
    those records last saw it (what ``track`` does before carry-forward)."""
    vid = str(uuid.uuid4())
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        c.execute(text("INSERT INTO analysis_versions (id, tenant_id, status, run_at, label, metadata) VALUES "
                       "(:v, :t, 'complete', :at, 'next run', CAST(:m AS jsonb))"),
                  {"v": vid, "t": s["tid"], "at": RUN_AT + timedelta(days=days),
                   "m": json.dumps({"system_id": s["ecc"]})})
        for chk in {c_ for (_k, c_) in records}:
            c.execute(text("INSERT INTO findings (version_id, tenant_id, module, check_id, severity, dimension, "
                           "affected_count, total_count, details) VALUES (:v, :t, 'material_master', :c, 'critical', "
                           "'validity', 1, 10, CAST(:d AS jsonb))"),
                      {"v": vid, "t": s["tid"], "c": chk, "d": json.dumps({"rule_hash": rule_hash} if rule_hash else {})})
        for (key, chk), (h, values) in records.items():
            c.execute(text("INSERT INTO finding_records (tenant_id, version_id, check_id, module, grain, record_key, "
                           "field_values, input_hash) VALUES (:t, :v, :c, 'material_master', 'MARA', :k, "
                           "CAST(:fv AS jsonb), :h)"),
                      {"t": s["tid"], "v": vid, "c": chk, "k": key, "fv": json.dumps(values), "h": h})
            c.execute(text("UPDATE record_issues SET last_seen_version = :v WHERE id = :i"),
                      {"v": vid, "i": s["issue"][f"{key}#{chk}"]})
    return vid


def carry(owner, s, vid, mode="on") -> dict:
    from api.services import ledger_carry

    with session(owner, s["tid"]) as ses:
        out = ledger_carry.carry_forward(ses, s["tid"], vid, s["ecc"], mode)
        ses.commit()
    return out


def put_ledger(owner, tid, key="K1", decision="reject", origin="steward", **extra):
    """One ledger row straight into the table (the chain trigger numbers and hashes it)."""
    cols = {"scope": "sys1", "module": "customer", "check_id": "C1", "grain": "KNA1", "record_key": key,
            "decision": decision, "origin": origin, "actor_label": "tester", "source_table": "backfill",
            "note": "a note", "judged_values": '{"KNA1.NAME1": "x"}'}
    cols.update(extra)
    at = cols.pop("decided_at", None)  # a past decision time (days ago as a number) or now
    marks = ", ".join(f"CAST(:{k} AS jsonb)" if k == "judged_values" else f":{k}" for k in cols)
    return q(owner, tid, f"INSERT INTO decision_ledger (tenant_id, decided_at, {', '.join(cols)}) "
                         f"VALUES (:tnt, now() - make_interval(days => CAST(:ago AS int)), {marks}) RETURNING id::text",
             tnt=str(tid), ago=at or 0, **cols)[0][0]
