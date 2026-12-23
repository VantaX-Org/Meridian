"""The comparison of a prediction with a real load (spec 5.6, section 13 lane A): known tp, fp, fn and tn give exactly
those counts and rates; successes are inferred without a reconciliation and measured with one."""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from tests._w4a_seed import CMAP, PG, _as, compare_and_learn, engine, install, log_csv, one, upload, world

pytestmark = PG
OK = ["0001"] * 10


@pytest.fixture(scope="module")
def eng():
    e = engine()
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    install(monkeypatch, tmp_path)


def test_known_counts_rates_and_the_inferred_basis(eng):
    # ten records; R0 to R3 are predicted to fail; R0, R1 and R4 fail in the log
    w = world(eng, OK, {i: "Z099" for i in range(4)})
    lid = upload(eng, w, log_csv([(0, "E", "F2", "123", "Terms Z099 unknown"), (1, "E", "F2", "123", "Terms Z099 unknown"),
                                  (4, "E", "F2", "999", "Other"), (5, "W", "F2", "001", "Only a warning")]))
    assert one(eng, w.t, "SELECT status, lines, records, failed_records, unresolved_keys FROM load_logs WHERE id = :i",
               i=lid) == [("parsed", 4, 4, 3, 0)]
    m, _ = compare_and_learn(eng, w)
    assert (m["tp"], m["fp"], m["fn"], m["tn"], m["scope_records"]) == (2, 2, 1, 5, 10)
    assert m["match_rate"] == 0.7 and round(m["precision"], 4) == 0.5 and round(m["recall"], 4) == 0.6667
    assert m["successes"] == "inferred"
    assert [(p["predictor"], p["predicted"], p["confirmed"]) for p in m["by_predictor"]] == [("SL-CT", 4, 2)]
    assert {(u["msg_class"], u["msg_no"]) for u in m["unpredicted"]} == {("F2", "999")}
    assert one(eng, w.t, "SELECT status FROM load_logs WHERE id = :i", i=lid) == [("compared",)]
    assert one(eng, w.t, "SELECT count(*) FROM audit_log WHERE tenant_id = CAST(:t AS uuid) AND action = 'shadow.compared'",
               t=w.t) == [(1,)]


def test_a_reconciliation_makes_the_successes_measured_and_a_silent_miss_a_failure(eng):
    w = world(eng, OK, {0: "Z099", 1: "Z099"})
    with eng.begin() as c:
        _as(c, w.t)
        sl.store_reconciliation_log(Session(bind=c), w.t, w.r, "00000000-0000-0000-0000-000000000001", w.export, {
            "LFB1": {"missing": [("LIFNR=0000000000|BUKRS=1000", "LIFNR=S000")],      # no message, still a failure
                     "found": [f"LIFNR=S{i:03d}" for i in range(1, 10)]}})
    m, _ = compare_and_learn(eng, w)
    assert m["successes"] == "measured"
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (1, 1, 0, 8)


def test_a_log_key_the_export_does_not_hold_is_counted_not_guessed(eng):
    w = world(eng, OK, {})
    lid = upload(eng, w, b"LIFNR,BUKRS,Type,Class,No,Text\n0000000099,1000,E,F2,123,Nobody\n")
    assert one(eng, w.t, "SELECT records, failed_records, unresolved_keys FROM load_logs WHERE id = :i",
               i=lid) == [(0, 0, 1)]


def test_a_mapped_time_column_gives_the_log_its_span(eng):
    w = world(eng, OK, {})
    data = (b"LIFNR,BUKRS,Type,Class,No,Text,Time\n0000000001,1000,E,F2,1,a,2026-12-01 08:00:00\n"
            b"0000000002,1000,S,,,b,2026-12-01 09:30:00\n")
    lid = upload(eng, w, data, {**CMAP, "time": "Time"})
    got = one(eng, w.t, "SELECT status, finished_at - started_at FROM load_logs WHERE id = CAST(:i AS uuid)", i=lid)
    assert got[0][0] == "parsed" and got[0][1].total_seconds() == 5400
