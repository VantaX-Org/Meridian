"""Migrations 215 to 220 against real Postgres (Phase 2 wave 3 spine): forced RLS and tenant isolation, run deletes
cascade to every aggregate, no user name column, the workflow kind 'merge' and the one-pending-merge rule."""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ROOT = Path(__file__).resolve().parents[1]
RUN_TABLES = ("field_actions", "field_usage", "open_document_totals", "dormant_candidates",
              "value_behaviour_profiles", "fix_after_create_patterns")
NEW_TABLES = ("process_evidence_runs", "field_exclusion_proposals", "blast_assessments", "merge_requests") + RUN_TABLES


@pytest.fixture(scope="module")
def eng():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr
    e = create_engine(url)
    yield e
    e.dispose()


def _as(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def _tenant_system(eng) -> tuple[str, str]:
    t, s = str(uuid.uuid4()), str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
        _as(c, t)
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type) "
                       "VALUES (:s, :t, 'ECC', 'ecc')"), {"s": s, "t": t})
    return t, s


def _run(c, t: str, s: str) -> str:
    return c.execute(text("INSERT INTO process_evidence_runs (tenant_id, system_id) VALUES (:t, :s) RETURNING id::text"),
                     {"t": t, "s": s}).scalar()


def _seed_aggregates(c, t: str, s: str, run: str) -> None:
    k = {"t": t, "s": s, "r": run}
    c.execute(text("INSERT INTO field_actions (tenant_id, system_id, evidence_run_id, objectclas, table_name, field, "
                   "action) VALUES (:t, :s, :r, 'KRED', 'LFA1', 'KEY', 'create')"), k)
    c.execute(text("INSERT INTO field_usage (tenant_id, system_id, evidence_run_id, module, table_name, field) "
                   "VALUES (:t, :s, :r, 'vendor', 'LFA1', 'NAME1')"), k)
    c.execute(text("INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, object_id) "
                   "VALUES (:t, :s, :r, 'vendor', 'ap_open_item', '1000')"), k)
    c.execute(text("INSERT INTO dormant_candidates (tenant_id, system_id, evidence_run_id, object, level, table_name, "
                   "object_id, fingerprint) VALUES (:t, :s, :r, 'vendor', 'record', 'LFA1', '1000', 'fp')"), k)
    c.execute(text("INSERT INTO value_behaviour_profiles (tenant_id, system_id, evidence_run_id, field, value) "
                   "VALUES (:t, :s, :r, 'VBAK.AUART', 'OR')"), k)
    c.execute(text("INSERT INTO fix_after_create_patterns (tenant_id, system_id, evidence_run_id, objectclas, "
                   "table_name, field, pattern) VALUES (:t, :s, :r, 'KRED', 'LFA1', 'SORTL', 'blank_then_filled')"), k)


def test_tables_have_forced_rls(eng):
    a, sa_ = _tenant_system(eng)
    b, _ = _tenant_system(eng)
    with eng.begin() as c:
        _as(c, a)
        _seed_aggregates(c, a, sa_, _run(c, a, sa_))
        flags = c.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                               "WHERE relname = ANY(:n) AND relnamespace = 'public'::regnamespace"),
                          {"n": list(NEW_TABLES)}).fetchall()
    assert {r[0] for r in flags} == set(NEW_TABLES)
    assert all(r[1] and r[2] for r in flags), [r for r in flags if not (r[1] and r[2])]
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": b})
            for table in ("process_evidence_runs",) + RUN_TABLES:
                assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
            c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a})
            for table in ("process_evidence_runs",) + RUN_TABLES:
                assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 1, table
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def test_run_delete_cascades(eng):
    t, s = _tenant_system(eng)
    with eng.begin() as c:
        _as(c, t)
        run = _run(c, t, s)
        _seed_aggregates(c, t, s, run)
        c.execute(text("DELETE FROM process_evidence_runs WHERE id = :r"), {"r": run})
        for table in RUN_TABLES:  # the table owner bypasses RLS, so count this tenant's rows only
            assert c.execute(text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": t}).scalar() == 0, table


def test_no_user_name_column(eng):
    with eng.connect() as c:
        rows = c.execute(text("SELECT table_name, column_name FROM information_schema.columns "
                              "WHERE table_schema = 'public' AND table_name = ANY(:n)"), {"n": list(NEW_TABLES)}).fetchall()
    assert rows
    bad = [r for r in rows if "user_name" in r[1] or "username" in r[1]]
    assert not bad, bad


def test_one_pending_merge_per_pair_and_merge_kind(eng):
    t, _ = _tenant_system(eng)
    pair = str(uuid.uuid4())
    ins = ("INSERT INTO merge_requests (tenant_id, match_score_id, domain, survivor_key, merged_key, payload_sha256, "
           "status, requested_by) VALUES (:t, :m, 'vendor', '1', '2', 'h', :st, gen_random_uuid())")
    with eng.begin() as c:
        _as(c, t)
        c.execute(text(ins), {"t": t, "m": pair, "st": "rejected"})  # history rows are not pending
        c.execute(text(ins), {"t": t, "m": pair, "st": "pending"})
        c.execute(text("INSERT INTO workflow_definitions (tenant_id, key, name, object_kind, version, definition) "
                       "VALUES (:t, 'merge', 'Merge', 'merge', 1, '{}'::jsonb)"), {"t": t})
    with pytest.raises(IntegrityError), eng.begin() as c:
        _as(c, t)
        c.execute(text(ins), {"t": t, "m": pair, "st": "pending"})
