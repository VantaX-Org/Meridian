"""api/services/readiness_forecast.py against Postgres (docs/phase2/W4-programme-spec.md section 13, lane B)."""
from __future__ import annotations

from datetime import timedelta

from api.services import readiness_forecast as rf
from tests._w4b_seed import (draft_batch_item, issue, ledger_row, predicted, pred, review, seed, session, today,
                             wave_row)
from tests.test_ledger_support import PG, owner  # noqa: F401

pytestmark = PG


def k(n: int) -> str:
    return f"MATNR={n:018d}"


def test_each_class_counts_a_record_once(owner, monkeypatch, tmp_path):
    s = seed(owner)
    issue(owner, s, k(1))                                       # an open critical rule result
    review(owner, s, k(2), "open")                              # an open decision review
    predicted(monkeypatch, tmp_path, [pred(k(3)), pred(k(4)), pred(k(6), provisional=True)])
    issue(owner, s, k(4))                                       # a record with all three
    review(owner, s, k(4), "open", check="MM005")
    issue(owner, s, k(5), status="accepted", resolution="accepted_risk")   # signed off: ready
    review(owner, s, k(7), "shadow")                            # observation mode does not block
    issue(owner, s, k(8), severity="medium")                    # not a blocking severity
    issue(owner, s, f"{k(9)}|WERKS=P1")                         # a MARC issue counts against its MARA record
    issue(owner, s, f"{k(9)}|WERKS=P2", check="MM005")          # and a second plant is the same record
    issue(owner, s, k(10), check="MM200")                       # advisory rule: left out
    with owner.begin() as c:
        c.execute(__import__("sqlalchemy").text("UPDATE findings SET advisory = true WHERE version_id = :v "
                                                "AND check_id = 'MM200'"), {"v": s["run"]})
    draft_batch_item(owner, s, k(11))                           # an item of a draft batch is an open decision
    with session(owner, s["tid"]) as ses:
        sets = rf.not_ready_sets(ses, s["tid"], wave_row(ses, s))["material_master"]
        assert sets["rule"] == {k(1), k(4), k(9)}
        assert sets["decision"] == {k(2), k(4), k(11)}
        assert sets["load"] == {k(3), k(4)}
        counts = {(d, m): c for d, m, c in rf.counts(ses, s["tid"], wave_row(ses, s))}
        c = counts[("object", "material_master")]
        assert (c.records, c.open_rule, c.open_decision, c.open_load) == (1000, 3, 3, 2)
        assert c.ready == 1000 - 6  # k1 k2 k3 k4 k9 k11 once each
        assert c.score == 99.4


def test_throughput_counts_only_work_done_in_the_window(owner):
    s = seed(owner)
    for n in (1, 2):
        ledger_row(owner, s, k(n), "steward")
    ledger_row(owner, s, k(3), "approval")
    ledger_row(owner, s, k(4), "review")
    for n in (5, 6, 7):
        ledger_row(owner, s, k(n), "carry")
    ledger_row(owner, s, k(8), "backfill")
    for n in (20, 21):
        issue(owner, s, k(n), days_ago=0)      # two arrivals this week
    issue(owner, s, k(22), days_ago=0, severity="low")
    with session(owner, s["tid"]) as ses:
        w = rf.weekly(ses, s["tid"], wave_row(ses, s), "material_master", today())
    assert len(w["rule"]["closed"]) == 4
    assert w["rule"]["closed"][-1] == 4 and sum(w["rule"]["closed"]) == 4   # carry and backfill are nobody's work
    assert w["rule"]["arrived"][-1] == 2


def test_exit_date_is_four_weeks_out_and_a_near_mock_will_miss(owner):
    s = seed(owner)
    for n in range(90):                        # 90 not ready; the 95 % threshold allows 50: 40 remain
        issue(owner, s, k(n), days_ago=60)
    for n in range(100, 140):                  # ten closed in each of the four weeks, none arrived: median net 10 a week
        ledger_row(owner, s, k(n), "steward", days_ago=1 + 7 * ((n - 100) // 10))
    now = rf.datetime.now(rf.timezone.utc)
    with owner.begin() as c:
        c.execute(rf.text("INSERT INTO wave_stage_plan (tenant_id, wave_id, stage, planned_start, planned_end) VALUES "
                          "(:t, :w, 'mock1', :a, :b)"),
                  {"t": s["tid"], "w": s["wave"], "a": now + timedelta(days=20), "b": now + timedelta(days=30)})
    with session(owner, s["tid"]) as ses:
        out = rf.snapshot(ses, s["tid"], s["wave"], today())
        assert out["forecasts"] == {"material_master": "will_miss"}
        f = rf.read(ses, s["tid"], s["wave"])["items"][0]["forecast"]
        assert f["exit_p50"] == (today() + timedelta(days=28)).isoformat() and f["deadline_stage"] == "mock1"
        assert f["deadline"] == (today() + timedelta(days=18)).isoformat()
    with owner.begin() as c:   # no future stage planned: dates are present and nothing is flagged
        c.execute(rf.text("DELETE FROM wave_stage_plan WHERE wave_id = :w"), {"w": s["wave"]})
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
        f = rf.read(ses, s["tid"], s["wave"])["items"][0]["forecast"]
        assert f["status"] == "no_deadline" and f["exit_p50"] == (today() + timedelta(days=28)).isoformat()


def test_the_process_row_pools_its_objects_and_names_the_weakest(owner):
    s = seed(owner)
    for n in range(100):
        issue(owner, s, k(n))
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
        r = rf.read(ses, s["tid"], s["wave"], dimension="process")
    ptp = next(i for i in r["items"] if i["ref"] == "PTP")
    assert ptp["records"] == 1000 and ptp["open_rule"] == 100 and ptp["weakest"] == "material_master"
    assert r["items"][0]["forecast"] is None   # a forecast sits on object rows only
