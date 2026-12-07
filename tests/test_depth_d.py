"""Direction D depth: by-country fold, clean-cycle steps and their routes (no database)."""
from __future__ import annotations

from datetime import datetime, timezone

from api.services import depth_d


def test_fold_countries_never_defaults() -> None:
    rows = [("r1", {"LAND1": "ZA"}, 5), ("r1", {"LAND1": "BW"}, 2), ("r1", {"LAND1": "ZA", "x": "1"}, 1),
            ("r1", {}, 4), ("r2", {"LAND1": "NA"}, 3)]
    out = depth_d.fold_countries(rows)
    assert out["r1"]["total"] == 12 and out["r1"]["unknown"] == 4
    assert out["r1"]["countries"] == [{"country": "ZA", "rows": 6}, {"country": "BW", "rows": 2}]
    assert out["r2"]["countries"] == [{"country": "NA", "rows": 3}]


def test_by_country_sql_is_tenant_and_run_scoped() -> None:
    s = depth_d.BY_COUNTRY_SQL
    assert ":t" in s and ":v" in s and "GROUP BY fr.check_id, fr.context" in s and ":cap" in s


def test_cycle_sql_binds_only_the_tenant() -> None:
    assert "%%" not in depth_d.CYCLE_SQL and ":t" in depth_d.CYCLE_SQL
    assert "'/api/v1/work/import%'" in depth_d.CYCLE_SQL


def _t(d: int) -> datetime:
    return datetime(2026, 12, d, tzinfo=timezone.utc)


def test_cycle_before_anything_is_pull() -> None:
    c = depth_d.cycle_steps({})
    assert c["current"] == "pull" and all(s["state"] != "done" for s in c["steps"])


def test_cycle_after_a_pull_waits_on_the_fix() -> None:
    c = depth_d.cycle_steps({"pulled_at": _t(1), "to_fix": 3})
    assert c["current"] == "export" and [s["state"] for s in c["steps"]][0] == "done"


def test_cycle_rescore_needs_a_run_after_the_import() -> None:
    base = {"pulled_at": _t(1), "imported_at": _t(5), "scored_at": _t(4)}
    assert depth_d.cycle_steps(base)["current"] == "rescore"
    c = depth_d.cycle_steps({**base, "scored_at": _t(6)})
    assert c["current"] == "load" and c["steps"][4]["state"] == "done"
    assert depth_d.cycle_steps({**base, "scored_at": _t(6), "loaded_at": _t(7)})["current"] is None


def test_routes() -> None:
    from api.routes.load_plan import router as lp
    from api.routes.work_analytics import router as wa

    assert ("/api/v1/work/analytics/by-country", "GET") in {(r.path, m) for r in wa.routes for m in r.methods}
    assert ("/api/v1/migration/cycle", "GET") in {(r.path, m) for r in lp.routes for m in r.methods}
