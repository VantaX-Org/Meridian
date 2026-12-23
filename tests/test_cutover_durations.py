"""Cutover step durations from rehearsal timings (W4 spec 7.3, lane C acceptance), with a fake session."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from api.services import cutover

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def timing(stage, seconds, records=None, ok=True, day=0):
    a = T0 + timedelta(days=day)
    return {"stage": stage, "started_at": a, "finished_at": a + timedelta(seconds=seconds), "seconds": seconds,
            "records": records, "ok": ok}


def step(timings=(), scales="none", fixed=None, module="customer"):
    return {"id": "s1", "name": "customer: load", "kind": "load", "module": module, "scales_with": scales,
            "fixed_minutes": fixed, "timings": list(timings)}


class FakeSession:
    """session.execute(...).scalars() yields the gap_summary of each finished run, newest first."""

    def __init__(self, gaps):
        self.gaps = gaps

    def execute(self, *_a, **_k):
        return SimpleNamespace(scalars=lambda: iter(self.gaps))


def run(s, gaps=()):
    return cutover.durations(FakeSession(list(gaps)), "t", SimpleNamespace(id="w"), [s])["s1"]


def test_records_step_is_rescaled_to_the_newest_run_volume_not_the_rehearsal():
    s = step([timing("mock1", 100, 1000, day=1), timing("mock2", 200, 2000, day=2)], scales="records")
    r = run(s, [{"customer": {"records": 100_000}}, {"customer": {"records": 5}}])
    assert r["p50"] == 10_000 and r["basis"] == "scaled to the cutover volume" and r["confidence"] == "low"
    assert r["low"] == r["high"] == 10_000  # both rehearsals ran at 0.1 s per record


def test_records_band_uses_the_rate_spread():
    s = step([timing("mock1", 100, 1000, day=1), timing("mock2", 300, 1000, day=2)], scales="records")
    r = run(s, [{"customer": {"records": 1000}}])
    assert r["low"] == 100 and r["high"] == 300 and r["low"] <= r["p50"] <= r["high"]


def test_fixed_step_median_and_band():
    s = step([timing("mock1", 60, day=1), timing("mock2", 120, day=2), timing("dress", 90, day=3)])
    r = run(s)
    assert (r["p50"], r["low"], r["high"]) == (90, 60, 120) and r["basis"] == "rehearsal median and band"


def test_failed_rehearsal_is_left_out_and_counted():
    s = step([timing("mock1", 60, day=1), timing("mock2", 9999, ok=False, day=2), timing("dress", 100, ok=False, day=3),
              timing("dress", 80, day=4)])
    r = run(s)
    assert r["p50"] == 70 and r["failed"] == 2 and r["runs"] == 2


def test_unfinished_timing_has_no_duration_and_is_not_used():
    open_ = {"stage": "mock1", "started_at": T0, "finished_at": None, "seconds": None, "records": None, "ok": None}
    r = run(step([open_], fixed=30))
    assert r["p50"] == 1800 and r["basis"] == "planned, not measured" and r["confidence"] == "none"


def test_no_rehearsal_uses_fixed_minutes_and_neither_is_unknown():
    r = run(step(fixed=45))
    assert (r["p50"], r["low"], r["high"], r["confidence"]) == (2700, 2700, 2700, "none")
    u = run(step())
    assert u["p50"] is None and u["basis"] == "unknown"


def test_unknown_step_makes_the_verdict_incomplete():
    sch = cutover.schedule([{**step(), "seq": 1, "depends_on": []}], {"s1": run(step())})
    assert sch["missing"] == [{"step_id": "s1", "name": "customer: load"}]


def test_records_step_without_a_run_volume_uses_the_rehearsal_median():
    s = step([timing("mock1", 100, 1000, day=1)], scales="records")
    r = run(s)
    assert r["p50"] == 100 and r["basis"] == "rehearsal median (no run volume)"


def test_find_cycle_names_the_loop():
    assert cutover.find_cycle({"a": ["b"], "b": ["a"], "c": []}, {"a": "A", "b": "B"}) == ["A", "B", "A"]
    assert cutover.find_cycle({"a": [], "b": ["a"]}) is None
