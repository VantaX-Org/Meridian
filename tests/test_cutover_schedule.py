"""cutover.schedule is pure: critical path, slack, the load cap and cycles (W4 spec 7.4, lane C acceptance)."""
import pytest

from api.services import cutover


def step(i, seq, deps=(), kind="manual", in_window=True):
    return {"id": i, "name": f"step {i}", "kind": kind, "module": None, "seq": seq, "depends_on": list(deps),
            "in_window": in_window}


def d(**kw):
    return {k: {"p50": v, "low": v * 0.5, "high": v * 2} for k, v in kw.items()}


def by(res, i):
    return next(r for r in res["steps"] if r["step_id"] == i)


def test_chain():
    res = cutover.schedule([step("a", 1), step("b", 2, "a"), step("c", 3, "b")], d(a=10, b=20, c=30))
    assert res["critical_path"] == ["a", "b", "c"]
    assert (res["duration_p50"], res["duration_low"], res["duration_high"]) == (60, 30, 120)
    assert [(by(res, i)["start_offset"], by(res, i)["end_offset"]) for i in "abc"] == [(0, 10), (10, 30), (30, 60)]
    assert all(by(res, i)["slack"] == 0 and by(res, i)["critical"] for i in "abc")


def test_diamond_longer_branch_is_critical_and_shorter_has_slack():
    sts = [step("a", 1), step("long", 2, "a"), step("short", 3, "a"), step("z", 4, ["long", "short"])]
    res = cutover.schedule(sts, d(a=10, long=50, short=20, z=5))
    assert res["critical_path"] == ["a", "long", "z"]
    assert by(res, "short")["slack"] == 30 and not by(res, "short")["critical"]
    assert res["duration_p50"] == 65


def test_tie_is_broken_by_seq():
    sts = [step("a", 1), step("x", 3, "a"), step("y", 2, "a"), step("z", 4, ["x", "y"])]
    res = cutover.schedule(sts, d(a=1, x=5, y=5, z=1))
    assert res["critical_path"] == ["a", "y", "z"]  # y has the lower seq
    assert by(res, "x")["slack"] == 0 and not by(res, "x")["critical"]


def loads(n):
    return [step(f"l{i}", i, kind="load") for i in range(1, n + 1)]


def test_one_load_at_a_time_serialises_four_independent_loads():
    res = cutover.schedule(loads(4), d(l1=10, l2=10, l3=10, l4=10), parallel_loads=1)
    assert res["duration_p50"] == 40
    assert sorted(r["start_offset"] for r in res["steps"]) == [0, 10, 20, 30]
    assert len(res["critical_path"]) == 4


def test_two_loads_at_a_time_halves_them_and_no_cap_runs_all_at_once():
    t = d(l1=10, l2=10, l3=10, l4=10)
    assert cutover.schedule(loads(4), t, parallel_loads=2)["duration_p50"] == 20
    assert cutover.schedule(loads(4), t, parallel_loads=0)["duration_p50"] == 10


def test_cap_starts_the_load_with_the_longest_remaining_path_first():
    sts = [step("short", 1, kind="load"), step("long", 2, kind="load"), step("after", 3, ["long"])]
    res = cutover.schedule(sts, d(short=10, long=10, after=100), parallel_loads=1)
    assert by(res, "long")["start_offset"] == 0 and by(res, "short")["start_offset"] == 10
    assert res["duration_p50"] == 110  # long 0-10, then after 10-110 beside short 10-20


def test_cap_binds_only_loads():
    sts = [step("l1", 1, kind="load"), step("l2", 2, kind="load"), step("m", 3)]
    res = cutover.schedule(sts, d(l1=10, l2=10, m=10), parallel_loads=1)
    assert by(res, "m")["start_offset"] == 0 and res["duration_p50"] == 20


def test_cycle_is_refused_and_named():
    sts = [step("a", 1, "c"), step("b", 2, "a"), step("c", 3, "b")]
    with pytest.raises(cutover.CycleError) as e:
        cutover.schedule(sts, d(a=1, b=1, c=1))
    assert set(e.value.cycle) == {"step a", "step b", "step c"} and e.value.cycle[0] == e.value.cycle[-1]


def test_preparation_is_kept_out_of_the_window_duration():
    sts = [step("prep", 1, in_window=False), step("a", 2, "prep"), step("b", 3, "a")]
    res = cutover.schedule(sts, d(prep=1000, a=10, b=20))
    assert res["duration_p50"] == 30 and res["preparation_p50"] == 1000
    assert [r["step_id"] for r in res["preparation"]] == ["prep"] and by(res, "a")["start_offset"] == 0


def test_missing_duration_is_listed_and_counts_zero():
    res = cutover.schedule([step("a", 1), step("b", 2, "a")], {"a": {"p50": 5, "low": 5, "high": 5}})
    assert res["missing"] == [{"step_id": "b", "name": "step b"}] and res["duration_p50"] == 5


def test_biggest_critical_steps_with_shares():
    sts = [step(c, i + 1, [prev] if prev else []) for i, (c, prev) in enumerate(zip("abcd", [None, "a", "b", "c"]))]
    res = cutover.schedule(sts, d(a=10, b=60, c=20, d=10))
    assert [b["step_id"] for b in res["biggest"]] == ["b", "c", "a"]
    assert res["biggest"][0]["share"] == 0.6


def test_deterministic_and_empty():
    sts = [step("a", 1), step("b", 2), step("c", 3, ["a", "b"])]
    assert cutover.schedule(sts, d(a=3, b=3, c=1)) == cutover.schedule(list(reversed(sts)), d(a=3, b=3, c=1))
    assert cutover.schedule([], {})["duration_p50"] == 0


def test_500_steps_is_fast():
    import time
    sts = [step(f"s{i}", i, [f"s{i - 1}"] if i % 7 else []) for i in range(500)]
    t0 = time.perf_counter()
    cutover.schedule(sts, {s["id"]: {"p50": 3, "low": 2, "high": 5} for s in sts})
    assert time.perf_counter() - t0 < 0.5


@pytest.mark.parametrize("window,p50,high,missing,v", [
    (100, 50, 90, False, "fits"), (100, 90, 120, False, "tight"), (100, 130, 150, False, "over"),
    (None, 50, 90, False, "no_window"), (100, 50, 90, True, "incomplete"), (None, 1, 1, True, "incomplete")])
def test_verdicts(window, p50, high, missing, v):
    assert cutover.verdict_of(window, p50, high, missing) == v
