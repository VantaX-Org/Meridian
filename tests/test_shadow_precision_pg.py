"""The precision floor (spec 5.7): a predictor measured under the floor over at least 50 predicted records is
provisional in the next run, and returns when its precision recovers."""
from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from tests._w4a_seed import PG, _as, engine, install, one, world

pytestmark = PG


@pytest.fixture(scope="module")
def eng():
    e = engine()
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    install(monkeypatch, tmp_path)


def _stats(eng, t, predicted, confirmed):
    with eng.begin() as c:
        _as(c, t)
        c.execute(text("INSERT INTO load_predictor_stats (tenant_id, predictor, predicted, confirmed, matches) VALUES "
                       "(CAST(:t AS uuid), 'SL-CT', :p, :c, 1) ON CONFLICT ON CONSTRAINT uq_load_predictor_stats "
                       "DO UPDATE SET predicted = :p, confirmed = :c"), {"t": t, "p": predicted, "c": confirmed})


def _floor(eng, t):
    with eng.begin() as c:
        _as(c, t)
        return sl.floor_provisional(Session(bind=c), t, None)


def test_a_weak_predictor_is_provisional_in_the_next_run_and_returns_when_it_recovers(eng):
    t = world(eng, ["0001"]).t
    _stats(eng, t, 60, 24)                                   # 0.4 over 60 records
    assert _floor(eng, t) == {"SL-CT"}
    w = world(eng, ["0001"] * 3, {0: "Z099", 1: "Z099"}, tenant=t, provisional=_floor(eng, t))
    assert one(eng, t, "SELECT provisional, basis FROM load_shadow_groups WHERE run_id = CAST(:r AS uuid)", r=w.r) == [(True, "live")]
    assert one(eng, t, "SELECT predicted_fail, predicted_provisional FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)",
               r=w.r) == [(0, 2)]                            # provisional predictions are not counted as firm
    _stats(eng, t, 120, 84)                                  # 0.7: recovered
    assert _floor(eng, t) == set()
    w2 = world(eng, ["0001"] * 3, {0: "Z099"}, tenant=t, provisional=_floor(eng, t))
    assert one(eng, t, "SELECT provisional FROM load_shadow_groups WHERE run_id = CAST(:r AS uuid)", r=w2.r) == [(False,)]


def test_under_fifty_predicted_records_the_floor_does_not_apply(eng):
    t = world(eng, ["0001"]).t
    _stats(eng, t, 49, 1)
    assert _floor(eng, t) == set()
