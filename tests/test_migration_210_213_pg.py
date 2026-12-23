"""Migrations 210 to 213 against real Postgres (Phase 2 wave 2 spine): the new tables are tenant-isolated, the
findings columns default as the spec says, the one-live and one-pending rules hold, and the word list is seeded."""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

NEW_TABLES = ("rule_revisions", "rule_precision", "rule_demotions", "rule_review_queue", "key_merge_scenarios",
              "key_forecast_runs", "key_mapping_rules", "key_mapping_overrides", "description_templates",
              "normalisation_terms", "normalisation_runs")
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def eng():
    import subprocess

    url = os.environ["MERIDIAN_TEST_DB_URL"]
    r = subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr
    e = create_engine(url)
    yield e
    e.dispose()


def _as(c, tid: str) -> None:
    c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})


def _tenant(eng) -> str:
    t = str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
    return t


def test_tables_have_forced_rls(eng):
    a, b = _tenant(eng), _tenant(eng)
    with eng.begin() as c:
        _as(c, a)
        c.execute(text("INSERT INTO rule_revisions (tenant_id, check_id, rule_hash, revision, module, source, "
                       "first_version_id) VALUES (:t, 'X1', 'h', 1, 'm', 'shipped', gen_random_uuid())"), {"t": a})
        c.execute(text("INSERT INTO normalisation_terms (tenant_id, kind, term, term_key) "
                       "VALUES (:t, 'noun', 'Bolt', 'bolt')"), {"t": a})
        flags = c.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                               "WHERE relname = ANY(:n) AND relnamespace = 'public'::regnamespace"),
                          {"n": list(NEW_TABLES)}).fetchall()
    assert {r[0] for r in flags} == set(NEW_TABLES)
    assert all(r[1] and r[2] for r in flags), [r for r in flags if not (r[1] and r[2])]
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": b})
            for table in ("rule_revisions", "normalisation_terms"):
                assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
            c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": a})
            assert c.execute(text("SELECT count(*) FROM rule_revisions")).scalar() == 1
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def test_findings_columns_default(eng):
    from tests.m2_step10_seed import seed_run, seed_tenant

    s = seed_tenant(eng)
    run = seed_run(eng, s["tid"], s["ecc"])
    with eng.begin() as c:
        _as(c, s["tid"])
        rows = c.execute(text("SELECT rule_hash, rule_revision, snapshot_id, advisory FROM findings "
                              "WHERE version_id = :v"), {"v": run}).fetchall()
    assert rows and all(r[0] is None and r[1] is None and r[2] is None and r[3] is False for r in rows)


def test_one_live_demotion_per_rule(eng):
    t = _tenant(eng)
    ins = ("INSERT INTO rule_demotions (tenant_id, check_id, module, state) VALUES (:t, 'AP039', 'm', :s)")
    with eng.begin() as c:
        _as(c, t)
        c.execute(text(ins), {"t": t, "s": "shadow"})
        c.execute(text(ins), {"t": t, "s": "restored"})  # history rows are not live
        c.execute(text(ins), {"t": t, "s": "dismissed"})
    with pytest.raises(IntegrityError):
        with eng.begin() as c:
            _as(c, t)
            c.execute(text(ins), {"t": t, "s": "advisory"})


def test_one_pending_queue_row_per_issue(eng):
    from tests.m2_step10_seed import seed_run, seed_tenant

    s = seed_tenant(eng)
    t, run = s["tid"], seed_run(eng, s["tid"], s["ecc"])
    with eng.begin() as c:
        _as(c, t)
        issue = c.execute(text(
            "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, "
            "first_seen_version, last_seen_version) VALUES (:t, :s, 'accounts_payable', 'AP039', 'K1', 'high', "
            "'open', :v, :v) RETURNING id"), {"t": t, "s": s["ecc"], "v": run}).scalar()
    ins = ("INSERT INTO rule_review_queue (tenant_id, check_id, module, issue_id, reason, order_key, status) "
           "VALUES (:t, 'AP039', 'accounts_payable', :i, 'unrated', 'k', :s)")
    with eng.begin() as c:
        _as(c, t)
        c.execute(text(ins), {"t": t, "i": issue, "s": "pending"})
        c.execute(text(ins), {"t": t, "i": issue, "s": "decided"})  # only pending is unique
    with pytest.raises(IntegrityError):
        with eng.begin() as c:
            _as(c, t)
            c.execute(text(ins), {"t": t, "i": issue, "s": "pending"})


def test_seed_words_present(eng):
    spec = importlib.util.spec_from_file_location("m213", ROOT / "db/migrations/versions/213_normalisation.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    t = _tenant(eng)  # created after the migration ran, so seeded here exactly as the migration seeds a tenant
    with eng.begin() as c:
        m.seed_tenant(c, t)
        m.seed_tenant(c, t)  # repeating changes nothing
        rows = c.execute(text("SELECT kind, count(*), bool_and(status = 'active' AND origin = 'seed') "
                              "FROM normalisation_terms WHERE tenant_id = :t GROUP BY kind"), {"t": t}).fetchall()
    got = {r[0]: (r[1], r[2]) for r in rows}
    assert got == {"abbreviation": (7, True), "unit": (len(m._UNITS), True)}
