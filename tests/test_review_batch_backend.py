"""Review batch: lock refresh logging, cancelled status, failed module map, delta baseline, empty-clean DELETEs,
active-only fix sheets and the cached /health/llm probe."""
import logging
from unittest.mock import MagicMock

import workers.tasks.run_cleaning as rc
import workers.tasks.run_extraction as rx


def test_redis_client_is_cached_per_factory():
    calls = []
    f = lambda url: calls.append(url) or object()  # noqa: E731
    assert rx._redis_client(f, "u") is rx._redis_client(f, "u") and calls == ["u"]


def test_touch_failure_is_logged(monkeypatch, caplog):
    import redis

    def boom(url):
        raise RuntimeError("down")

    monkeypatch.setattr(redis, "from_url", boom)
    with caplog.at_level(logging.WARNING):
        rx._touch_system_lock("s1")
    assert "not refreshed" in caplog.text


def test_mark_failed_keeps_row_count(monkeypatch):
    seen = []
    monkeypatch.setattr(rx, "Session", lambda e: MagicMock(__enter__=lambda s: MagicMock(), __exit__=lambda *a: False))
    monkeypatch.setattr(rx, "_mark_modules", lambda *a: seen.append(a[-2:]))
    rx._mark_failed(object(), "t", "s", ["m"], None)
    rx._mark_failed(object(), "t", "s", ["m"], "purpose")
    assert seen == [("failed", None)]


def test_delta_baseline_skips_incomplete():
    session = MagicMock()
    session.execute.return_value.fetchone.return_value = None
    rx.delta_baseline(session, "t", "s", ["m"])
    assert "extraction_complete" in str(session.execute.call_args[0][0])


def test_clear_prior_runs_both_deletes():
    s = MagicMock()
    rc._clear_prior(s, "t", "v", "o")
    sql = [str(c[0][0]) for c in s.execute.call_args_list]
    assert len(sql) == 2 and "cleaning_queue" in sql[0] and "dedup_candidates" in sql[1]


def test_active_only_drops_inactive_hr_only():
    from api.services.fix_sheet import active_only

    rows = [{"module": "successfactors_employee_job", "record_key": k, "context": {"employee.status": s}}
            for k, s in (("a", "A"), ("t", "T"), ("none", None))]
    rows.append({"module": "material_master", "record_key": "m", "context": {"employee.status": "T"}})
    from sap.extraction_plan import MODULES_BY_SYSTEM
    hr = MODULES_BY_SYSTEM["successfactors"][0]
    for r in rows[:3]:
        r["module"] = hr
    assert [r["record_key"] for r in active_only(rows)] == ["a", "none", "m"]


def test_llm_health_is_cached(monkeypatch):
    import asyncio

    from api.routes import health

    n = []
    import llm.provider as lp
    monkeypatch.setattr(lp, "test_llm_connection", lambda: n.append(1) or True)
    monkeypatch.setitem(health._LLM_CACHE, "body", None)
    a, b = asyncio.run(health.llm_health()), asyncio.run(health.llm_health())
    assert a == b == {"llm_available": True} and len(n) == 1
