"""A subject erasure removes the subject's keys from the prediction and every actual file; deleting the run removes
the prefix (spec 5.4, section 13 lane A)."""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from api.services.migration import shadow_store as ss
from tests._w4a_seed import PG, _as, engine, install, log_csv, one, upload, world

pytestmark = PG


@pytest.fixture(scope="module")
def eng():
    e = engine()
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    install(monkeypatch, tmp_path)


def _keys(table) -> set[str]:
    return set(table.column("record_key").to_pylist())


def test_erasure_removes_the_keys_from_the_prediction_and_every_log_and_refreshes_the_hashes(eng):
    w = world(eng, ["0001"] * 6, {0: "Z099", 1: "Z099", 2: "Z099"})
    lid = upload(eng, w, log_csv([(0, "E", "F2", "1", "a"), (3, "E", "F2", "1", "b")]))
    h0 = one(eng, w.t, "SELECT sha256 FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)", r=w.r)
    with eng.begin() as c:
        _as(c, w.t)
        assert sl.erase_subject(Session(bind=c), w.t, w.r, {"LIFNR=S000"}) == 2     # one prediction row, one log row
    assert "LIFNR=S000" not in _keys(ss.read_table(ss.predicted_key(w.t, w.r)))
    assert "LIFNR=S000" not in _keys(ss.read_table(ss.actual_key(w.t, w.r, lid)))
    assert "LIFNR=S003" in _keys(ss.read_table(ss.actual_key(w.t, w.r, lid)))
    assert one(eng, w.t, "SELECT sha256 FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)", r=w.r) != h0
    assert one(eng, w.t, "SELECT sha256 FROM load_logs WHERE id = CAST(:i AS uuid)", i=lid)[0][0] == ss.sha256_of(
        ss.actual_key(w.t, w.r, lid))


def test_deleting_the_run_removes_the_prefix(eng):
    w = world(eng, ["0001"] * 3, {0: "Z099"})
    upload(eng, w, log_csv([(0, "E", "F2", "1", "a")]))
    assert ss.sha256_of(ss.predicted_key(w.t, w.r))
    ss.delete_run(w.t, w.r)
    assert ss.sha256_of(ss.predicted_key(w.t, w.r)) is None and not ss.object_keys(w.t, w.r)
