"""readiness_snapshots and readiness_forecasts: one set per wave per day, pruned after 400 days."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from api.services import readiness_forecast as rf
from tests._w4b_seed import issue, seed, session, today
from tests.test_ledger_support import PG, owner, q  # noqa: F401

pytestmark = PG


def test_two_snapshots_on_one_day_leave_one_set_of_rows(owner):
    s = seed(owner)
    issue(owner, s, "MATNR=1")
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
    issue(owner, s, "MATNR=2")
    with session(owner, s["tid"]) as ses:
        rf.snapshot(ses, s["tid"], s["wave"], today())
    rows = q(owner, s["tid"], "SELECT ref, records, open_rule FROM readiness_snapshots WHERE wave_id = :w "
                              "AND dimension = 'object'", w=s["wave"])
    assert rows == [("material_master", 1000, 2)]
    assert q(owner, s["tid"], "SELECT count(*) FROM readiness_forecasts WHERE wave_id = :w", w=s["wave"])[0][0] == 1


def test_pruning_removes_rows_older_than_400_days(owner):
    s = seed(owner)
    old, keep = today() - timedelta(days=401), today() - timedelta(days=399)
    for d in (old, keep):
        q(owner, s["tid"], "INSERT INTO readiness_snapshots (tenant_id, wave_id, taken_on, dimension, ref, module) "
                           "VALUES (:t, :w, :d, 'object', 'material_master', 'material_master')",
          t=s["tid"], w=s["wave"], d=d)
        q(owner, s["tid"], "INSERT INTO readiness_forecasts (tenant_id, wave_id, taken_on, module, status) "
                           "VALUES (:t, :w, :d, 'material_master', 'ready')", t=s["tid"], w=s["wave"], d=d)
    with session(owner, s["tid"]) as ses:
        assert rf.prune(ses, today()) == 2
    for t in ("readiness_snapshots", "readiness_forecasts"):
        assert q(owner, s["tid"], f"SELECT taken_on FROM {t} WHERE wave_id = :w", w=s["wave"]) == [(keep,)]
