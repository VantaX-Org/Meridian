"""Seeding the runbook from the load plan (W4 spec 7.1, lane C acceptance). Needs MERIDIAN_TEST_DB_URL."""
from api.services import cutover
from tests import workflow_seed as seed
from tests.cutover_pg_support import PG, new_wave, session, step_ids

pytestmark = PG
MODS = ["fi_gl", "sd_customer_master", "accounts_payable"]  # G/L is required by customers and vendors


def test_seed_in_plan_order_with_the_required_edge_then_again_adds_nothing_and_keeps_a_manual_step():
    eng = seed.engine()
    w, wid, wave = new_wave(eng, MODS)
    with session(eng, w["tid"]) as s:
        assert cutover.seed(s, w["tid"], wave) == 18
        s.commit()
        rows = cutover.steps(s, w["tid"], wid)
        assert [x["seq"] for x in rows] == sorted(x["seq"] for x in rows)
        assert [x["name"] for x in rows[:6]] == [f"fi_gl: {k}" for k in cutover.CHAIN]  # the plan's first object first
        ids = {x["name"]: x["id"] for x in rows}
        load = next(x for x in rows if x["name"] == "sd_customer_master: load")
        assert set(load["depends_on"]) == {ids["sd_customer_master: export"], ids["fi_gl: load"]}
        assert next(x for x in rows if x["name"] == "fi_gl: extract")["depends_on"] == []
        assert all(x["auto"] for x in rows) and all(x["kind"] in cutover.KINDS for x in rows)

        manual = cutover.upsert_step(s, w["tid"], wid, {"name": "Freeze the legacy system", "kind": "manual",
                                                       "fixed_minutes": 30, "in_window": False}, None)
        s.commit()
        assert cutover.seed(s, w["tid"], wave) == 0
        names = [x["name"] for x in cutover.steps(s, w["tid"], wid)]
        assert manual["name"] in names and len(names) == 19
    assert len(step_ids(eng, w["tid"], wid)) == 19
