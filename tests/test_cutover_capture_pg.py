"""Automatic capture of step timings (W4 spec 7.2, lane C acceptance). Needs MERIDIAN_TEST_DB_URL."""
from datetime import timedelta

from sqlalchemy import text

from api.services import cutover
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, T0, add_run, new_wave, session

pytestmark = PG


def test_a_mock1_run_export_log_and_reconciliation_time_mock1_steps_only_and_twice_adds_nothing():
    eng = seed.engine()
    w, wid, wave = new_wave(eng, ["fi_gl"])
    run = add_run(eng, w, wid, ["fi_gl"], "mock1", minutes=30, records=2000)
    undated = add_run(eng, w, wid, ["fi_gl"], "mock1", day=1)
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("UPDATE migration_runs SET stage = NULL WHERE id = :r"), {"r": undated})  # made before Wave 4
        c.execute(text("INSERT INTO migration_export_files (id, tenant_id, run_id, export_format, record_count, filename) "
                       "VALUES (gen_random_uuid(), :t, :r, 'csv', 2000, 'x.csv')"), {"t": w["tid"], "r": run})
        c.execute(text("INSERT INTO load_logs (tenant_id, run_id, source, target_table, started_at, finished_at, records) "
                       "VALUES (:t, :r, 'upload', 'SKA1', :a, :b, 2000)"),
                  {"t": w["tid"], "r": run, "a": T0, "b": T0 + timedelta(minutes=12)})
        c.execute(text("INSERT INTO migration_reconciliations (tenant_id, run_id, status, summary, completed_at) "
                       "VALUES (:t, :r, 'done', '{\"expected\": 2000}'::jsonb, now())"), {"t": w["tid"], "r": run})
    with session(eng, w["tid"]) as s:
        cutover.seed(s, w["tid"], wave)
        s.commit()
        first = cutover.capture(s, w["tid"], wid, "mock1")
        s.commit()
        assert first["captured"] >= 3  # analyse, export, load and reconcile are timed; extract and check need a version
        by = {x["name"]: x for x in cutover.steps(s, w["tid"], wid)}
        assert by["fi_gl: analyse"]["timings"][0]["seconds"] == 1800 and by["fi_gl: analyse"]["timings"][0]["records"] == 2000
        assert by["fi_gl: load"]["timings"][0]["seconds"] == 720 and by["fi_gl: load"]["timings"][0]["source"] == "log"
        assert by["fi_gl: export"]["timings"][0]["seconds"] is None  # finish only: no measured duration
        assert all(x["stage"] == "mock1" for st in by.values() for x in st["timings"])
        assert cutover.capture(s, w["tid"], wid, "mock1")["captured"] == 0  # idempotent
        assert cutover.capture(s, w["tid"], wid, "mock2")["captured"] == 0  # no mock2 run
        summary = {x["stage"]: x for x in cutover.stage_summary(s, w["tid"], wid)}
        assert summary["mock1"]["steps_timed"] >= 3 and summary["mock2"]["steps_timed"] == 0
