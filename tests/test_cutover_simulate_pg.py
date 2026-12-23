"""Simulation verdicts and what-ifs (W4 spec 7.4, lane C acceptance). Needs MERIDIAN_TEST_DB_URL."""
from datetime import timedelta

from sqlalchemy import text

from api.services import cutover
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, T0, add_run, new_wave, session

pytestmark = PG


def _plan(eng, w, wid, window_minutes, loads=0):
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO wave_stage_plan (tenant_id, wave_id, stage, planned_start, planned_end, parallel_loads) "
                       "VALUES (:t, :w, 'cutover', :a, :b, :p)"),
                  {"t": w["tid"], "w": wid, "a": T0, "b": T0 + timedelta(minutes=window_minutes), "p": loads})


def _build(eng):
    """Three manual steps in a chain: 60, 120 and 30 minutes, each timed once in mock1; one more in preparation."""
    w, wid, wave = new_wave(eng, ["fi_gl"], stage="cutover")
    s = session(eng, w["tid"])
    a = cutover.upsert_step(s, w["tid"], wid, {"name": "A", "kind": "manual"}, None)
    b = cutover.upsert_step(s, w["tid"], wid, {"name": "B", "kind": "manual", "depends_on": [a["id"]]}, None)
    c = cutover.upsert_step(s, w["tid"], wid, {"name": "C", "kind": "manual", "depends_on": [b["id"]]}, None)
    p = cutover.upsert_step(s, w["tid"], wid, {"name": "Prep", "kind": "manual", "in_window": False}, None)
    for st, mins in ((a, 60), (b, 120), (c, 30), (p, 500)):
        cutover.record_manual(s, w["tid"], st["id"], "mock1", T0, T0 + timedelta(minutes=mins), True, None, None)
    s.commit()
    return w, wid, wave, s, (a, b, c)


def test_verdicts_fits_tight_over_no_window_and_incomplete():
    eng = seed.engine()
    w, wid, wave, s, (a, b, c) = _build(eng)
    assert cutover.simulate(s, w["tid"], wave)["verdict"] == "no_window"
    sim = cutover.simulate(s, w["tid"], wave)
    assert sim["duration_p50"] == 210 * 60 and sim["preparation_p50"] == 500 * 60  # preparation is kept out
    assert [x["step_id"] for x in sim["biggest"]][0] == b["id"] and sim["critical_path"] == [a["id"], b["id"], c["id"]]
    _plan(eng, w, wid, 240)
    assert cutover.simulate(s, w["tid"], wave)["verdict"] == "fits"
    assert cutover.simulate(s, w["tid"], wave, {"durations": {b["id"]: 200 * 60}})["verdict"] == "over"
    with seed.tenant_conn(eng, w["tid"]) as cn:
        cn.execute(text("UPDATE wave_stage_plan SET planned_end = planned_start + interval '200 minutes' WHERE wave_id = :w"),
                   {"w": wid})
    over = cutover.simulate(s, w["tid"], wave)
    assert over["verdict"] == "over" and over["gap_p50"] == 10 * 60
    extra = cutover.upsert_step(s, w["tid"], wid, {"name": "No timing", "kind": "manual"}, None)
    assert cutover.simulate(s, w["tid"], wave)["verdict"] == "incomplete"
    assert cutover.simulate(s, w["tid"], wave)["missing"] == [{"step_id": extra["id"], "name": "No timing"}]
    s.close()


def test_a_what_if_is_not_stored_unless_saved():
    eng = seed.engine()
    w, wid, wave, s, (a, b, c) = _build(eng)
    _plan(eng, w, wid, 240)
    assert cutover.simulate(s, w["tid"], wave, {"exclude": [c["id"]]})["duration_p50"] == 180 * 60
    assert cutover.latest_simulation(s, w["tid"], wid) is None
    saved = cutover.simulate(s, w["tid"], wave, {"parallel_loads": 2}, save=True)
    s.commit()
    assert saved["id"] and cutover.latest_simulation(s, w["tid"], wid)["id"] == saved["id"]
    assert cutover.latest_simulation(s, w["tid"], wid)["critical_path"] == saved["critical_path"]
    s.close()
