"""Migrations 222 to 225 against real Postgres (Phase 2 wave 4 spine; the specification numbers them 230 to 233):
forced RLS and tenant isolation on every new table, the run and log stage stamp, the stage event trigger, the
write-once pack, the signing key guard, the cutover same-wave guard, and the downgrade and upgrade round trip."""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

ROOT = Path(__file__).resolve().parents[1]
NEW_TABLES = (
    "load_shadow_runs", "load_shadow_groups", "load_logs", "load_shadow_matches", "load_message_map",
    "load_learned_rules", "load_predictor_stats", "wave_stage_plan", "wave_stage_events", "readiness_snapshots",
    "readiness_forecasts", "cutover_steps", "cutover_step_runs", "cutover_simulations", "signing_keys",
    "evidence_packs", "evidence_verifications")


def _alembic(url: str, *args: str) -> None:
    r = subprocess.run(["alembic", *args], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "DATABASE_URL_MIGRATE": url, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def eng():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "upgrade", "head")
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


def _wave(c, t: str, stage: str = "plan") -> str:
    return c.execute(text("INSERT INTO migration_waves (tenant_id, name, stage) VALUES (:t, :n, :s) RETURNING id::text"),
                     {"t": t, "n": f"w-{uuid.uuid4()}", "s": stage}).scalar()


def _run(c, t: str, wave: str | None) -> str:
    return c.execute(text("INSERT INTO migration_runs (tenant_id, mode, wave_id) VALUES (:t, 'source_to_source', :w) "
                          "RETURNING id::text"), {"t": t, "w": wave}).scalar()


def _seed(c, t: str) -> None:
    """One row in each new table, so a second tenant can be shown to read none of them."""
    w = _wave(c, t)
    r = _run(c, t, w)
    k = {"t": t, "w": w, "r": r}
    c.execute(text("INSERT INTO load_shadow_runs (run_id, tenant_id, config_basis, catalogue_sha256, object_key, sha256) "
                   "VALUES (:r, :t, 'baseline', 'c', 'k', 's')"), k)
    c.execute(text("INSERT INTO load_shadow_groups (run_id, tenant_id, module, predictor, target_table, target_field, "
                   "org_unit, severity, basis) VALUES (:r, :t, 'vendor', 'SL-CT', 'LFB1', 'ZTERM', '(client)', "
                   "'critical', 'baseline')"), k)
    c.execute(text("INSERT INTO load_logs (tenant_id, run_id, source) VALUES (:t, :r, 'upload')"), k)
    c.execute(text("INSERT INTO load_shadow_matches (tenant_id, run_id) VALUES (:t, :r)"), k)
    c.execute(text("INSERT INTO load_message_map (tenant_id, predictor, target_table, target_field, msg_class, msg_no) "
                   "VALUES (:t, 'SL-CT', 'LFB1', 'ZTERM', 'F2', '123')"), k)
    c.execute(text("INSERT INTO load_learned_rules (tenant_id, target_table, target_field, value_digest) "
                   "VALUES (:t, 'LFB1', 'ZTERM', '\\x00')"), k)
    c.execute(text("INSERT INTO load_predictor_stats (tenant_id, predictor) VALUES (:t, 'SL-CT')"), k)
    c.execute(text("INSERT INTO wave_stage_plan (tenant_id, wave_id, stage) VALUES (:t, :w, 'mock1')"), k)
    c.execute(text("INSERT INTO readiness_snapshots (tenant_id, wave_id, taken_on, dimension, ref) "
                   "VALUES (:t, :w, current_date, 'object', 'vendor')"), k)
    c.execute(text("INSERT INTO readiness_forecasts (tenant_id, wave_id, taken_on, module, status) "
                   "VALUES (:t, :w, current_date, 'vendor', 'ready')"), k)
    step = c.execute(text("INSERT INTO cutover_steps (tenant_id, wave_id, seq, name, kind) "
                          "VALUES (:t, :w, 1, 'extract', 'extract') RETURNING id::text"), k).scalar()
    c.execute(text("INSERT INTO cutover_step_runs (tenant_id, wave_id, step_id, stage, source, started_at) "
                   "VALUES (:t, :w, :s, 'mock1', 'manual', now())"), {**k, "s": step})
    c.execute(text("INSERT INTO cutover_simulations (tenant_id, wave_id, verdict) VALUES (:t, :w, 'fits')"), k)
    key = c.execute(text("INSERT INTO signing_keys (tenant_id, public_key, fingerprint, private_key_enc) "
                         "VALUES (:t, decode(repeat('ab', 32), 'hex'), 'f', '\\x01') RETURNING id::text"), k).scalar()
    pack = str(uuid.uuid4())
    c.execute(text("INSERT INTO evidence_packs (id, tenant_id, edition, run_id, export_id, manifest, manifest_sha256, "
                   "signature, key_id, key_fingerprint) VALUES (:p, :t, 'handover', :r, gen_random_uuid(), '{}'::jsonb, "
                   "'h', decode(repeat('cd', 64), 'hex'), :k, 'f')"), {**k, "p": pack, "k": key})
    c.execute(text("INSERT INTO evidence_verifications (tenant_id, pack_id, ok) VALUES (:t, :p, true)"), {**k, "p": pack})


def test_every_new_table_has_forced_rls_and_isolates_tenants(eng):
    a, b = _tenant(eng), _tenant(eng)
    with eng.begin() as c:
        _as(c, a)
        _seed(c, a)
        flags = c.execute(text("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                               "WHERE relname = ANY(:n) AND relnamespace = 'public'::regnamespace"),
                          {"n": list(NEW_TABLES)}).fetchall()
    assert {r[0] for r in flags} == set(NEW_TABLES)
    assert all(r[1] and r[2] for r in flags), [r for r in flags if not (r[1] and r[2])]
    with eng.connect() as c:
        c.execute(text("SET ROLE meridian_app"))
        try:
            for who, expect in ((b, 0), (a, 1)):
                c.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": who})
                for table in NEW_TABLES:
                    n = c.execute(text(f"SELECT count(*) FROM {table}")).scalar()
                    # wave_stage_events holds the first-stage row the wave insert trigger wrote
                    assert n == expect, (table, who == a, n)
        finally:
            c.execute(text("RESET ROLE"))
            c.rollback()


def test_run_and_log_stage_is_stamped_from_the_wave(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        w = _wave(c, t, "mock2")
        with_wave, without = _run(c, t, w), _run(c, t, None)
        got = dict(c.execute(text("SELECT id::text, stage FROM migration_runs WHERE id = ANY(CAST(:i AS uuid[]))"),
                             {"i": [with_wave, without]}).fetchall())
        assert got[with_wave] == "mock2" and got[without] is None
        c.execute(text("INSERT INTO load_logs (tenant_id, run_id, wave_id, source) VALUES (:t, :r, :w, 'upload')"),
                  {"t": t, "r": with_wave, "w": w})
        assert c.execute(text("SELECT stage FROM load_logs WHERE run_id = :r"), {"r": with_wave}).scalar() == "mock2"
        c.execute(text("UPDATE migration_waves SET stage = 'dress' WHERE id = :w"), {"w": w})
        assert c.execute(text("SELECT stage FROM migration_runs WHERE id = :r"), {"r": with_wave}).scalar() == "mock2"


def test_a_stage_change_writes_one_event_and_a_new_wave_its_first(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        w = _wave(c, t, "plan")
        c.execute(text("UPDATE migration_waves SET stage = 'mock1' WHERE id = :w"), {"w": w})
        c.execute(text("UPDATE migration_waves SET name = name || 'x' WHERE id = :w"), {"w": w})  # not a stage change
        rows = c.execute(text("SELECT from_stage, to_stage FROM wave_stage_events WHERE wave_id = :w "
                              "ORDER BY changed_at, to_stage"), {"w": w}).fetchall()
    assert sorted(rows, key=lambda r: (r[0] or "")) == [(None, "plan"), ("plan", "mock1")]


def test_stage_plan_window_is_checked(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        w = _wave(c, t)
    with pytest.raises(IntegrityError), eng.begin() as c:
        _as(c, t)
        c.execute(text("INSERT INTO wave_stage_plan (tenant_id, wave_id, stage, planned_start, planned_end) "
                       "VALUES (:t, :w, 'cutover', now(), now() - interval '1 hour')"), {"t": t, "w": w})


def test_cutover_step_may_depend_only_on_a_step_of_its_own_wave(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        w1, w2 = _wave(c, t), _wave(c, t)
        s1 = c.execute(text("INSERT INTO cutover_steps (tenant_id, wave_id, seq, name, kind) VALUES (:t, :w, 1, 'a', "
                            "'extract') RETURNING id::text"), {"t": t, "w": w1}).scalar()
        c.execute(text("INSERT INTO cutover_steps (tenant_id, wave_id, seq, name, kind, depends_on) VALUES (:t, :w, 2, "
                       "'b', 'load', ARRAY[CAST(:d AS uuid)])"), {"t": t, "w": w1, "d": s1})
    with pytest.raises(DBAPIError), eng.begin() as c:
        _as(c, t)
        c.execute(text("INSERT INTO cutover_steps (tenant_id, wave_id, seq, name, kind, depends_on) VALUES (:t, :w, 1, "
                       "'c', 'load', ARRAY[CAST(:d AS uuid)])"), {"t": t, "w": w2, "d": s1})


def test_evidence_pack_is_write_once(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        _seed(c, t)
    for sql in ("UPDATE evidence_packs SET totals_agree = true", "DELETE FROM evidence_packs",
                "TRUNCATE evidence_packs"):
        with pytest.raises(DBAPIError), eng.begin() as c:
            _as(c, t)
            c.execute(text(sql))
    with eng.begin() as c:  # the tenant purge sets the purge flag and may delete
        _as(c, t)
        c.execute(text("SET LOCAL app.snapshot_purge = 'on'"))
        c.execute(text("DELETE FROM evidence_packs"))


def test_one_pack_per_export_edition_and_reconciliation(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        _seed(c, t)
        row = c.execute(text("SELECT run_id::text, export_id::text, key_id::text FROM evidence_packs WHERE tenant_id = :t"), {"t": t}).one()
    with pytest.raises(IntegrityError), eng.begin() as c:
        _as(c, t)
        c.execute(text("INSERT INTO evidence_packs (id, tenant_id, edition, run_id, export_id, manifest, "
                       "manifest_sha256, signature, key_id, key_fingerprint) VALUES (gen_random_uuid(), :t, "
                       "'handover', :r, :e, '{}'::jsonb, 'h', decode(repeat('cd', 64), 'hex'), :k, 'f')"),
                  {"t": t, "r": row[0], "e": row[1], "k": row[2]})


def test_signing_key_only_allows_retiring_it_once(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        _seed(c, t)
        kid = c.execute(text("SELECT id::text FROM signing_keys WHERE tenant_id = :t"), {"t": t}).scalar()
    with pytest.raises(DBAPIError), eng.begin() as c:
        _as(c, t)
        c.execute(text("UPDATE signing_keys SET fingerprint = 'x' WHERE id = :k"), {"k": kid})
    with pytest.raises(DBAPIError), eng.begin() as c:
        _as(c, t)
        c.execute(text("DELETE FROM signing_keys WHERE id = :k"), {"k": kid})
    with eng.begin() as c:
        _as(c, t)
        c.execute(text("UPDATE signing_keys SET retired_at = now() WHERE id = :k"), {"k": kid})
        # a second active key is now allowed; a second retirement is not
        c.execute(text("INSERT INTO signing_keys (tenant_id, public_key, fingerprint, private_key_enc) "
                       "VALUES (:t, decode(repeat('ef', 32), 'hex'), 'g', '\\x01')"), {"t": t})
    with pytest.raises(DBAPIError), eng.begin() as c:
        _as(c, t)
        c.execute(text("UPDATE signing_keys SET retired_at = now() + interval '1 day' WHERE id = :k"), {"k": kid})
    with pytest.raises(IntegrityError), eng.begin() as c:  # one active key per tenant and purpose
        _as(c, t)
        c.execute(text("INSERT INTO signing_keys (tenant_id, public_key, fingerprint, private_key_enc) "
                       "VALUES (:t, decode(repeat('01', 32), 'hex'), 'h', '\\x01')"), {"t": t})


def test_certificate_columns_exist(eng):
    with eng.connect() as c:
        cols = {r[0] for r in c.execute(text("SELECT column_name FROM information_schema.columns "
                                             "WHERE table_name = 'wave_certificates'")).fetchall()}
    assert {"signature", "key_id", "key_fingerprint"} <= cols


def test_zz_downgrade_and_upgrade_round_trip(eng):
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    for rev in ("224", "223", "222", "221"):
        _alembic(url, "downgrade", rev)
    with eng.connect() as c:
        left = {r[0] for r in c.execute(text("SELECT relname FROM pg_class WHERE relname = ANY(:n) "
                                             "AND relnamespace = 'public'::regnamespace"),
                                        {"n": list(NEW_TABLES)}).fetchall()}
        assert not left, left
        assert not c.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name = 'migration_runs' "
                                  "AND column_name = 'stage'")).first()
    _alembic(url, "upgrade", "head")
