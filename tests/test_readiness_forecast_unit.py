"""Readiness forecast without a database (docs/phase2/W4-programme-spec.md section 13, lane B): the anchor key, the
load series from snapshots, the forecast of one object and the certificate signature with a fake signing module."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta

import pytest

from api.services import readiness_certificate as rc
from api.services import readiness_forecast as rf

TODAY = date(2027, 3, 1)


def test_a_dependent_record_counts_against_its_anchor():
    assert rf.anchor_key("KUNNR=100|BUKRS=1000", ("KUNNR",)) == "KUNNR=100"
    assert rf.anchor_key("KUNNR=100", ("KUNNR",)) == "KUNNR=100"
    assert rf.anchor_key("MATNR=7|WERKS=A", ("MATNR",)) == "MATNR=7"
    assert rf.anchor_key("BUKRS=1000", ("KUNNR",)) == "BUKRS=1000"  # the anchor field is missing: left whole
    assert rf.anchor_key("row:3", ("KUNNR",)) == "row:3"
    assert rf.anchor_key("KUNNR=1|BUKRS=2", ()) == "KUNNR=1|BUKRS=2"


def test_load_series_spreads_a_change_over_the_days_between_snapshots():
    # 700 predicted failures on 02-15 and 0 on 03-01: 700 closed over 14 days, all inside the last two weeks
    closed, arrived = rf.load_weekly([(date(2027, 2, 15), 700), (TODAY, 0)], TODAY, 4)
    assert sum(arrived) == 0 and sum(closed) == pytest.approx(700) and closed[-1] == pytest.approx(350)
    assert closed[-2] == pytest.approx(350) and closed[0] == 0
    c2, a2 = rf.load_weekly([(date(2027, 2, 22), 10), (TODAY, 80)], TODAY, 4)
    assert sum(c2) == 0 and sum(a2) == pytest.approx(70)


def weekly(closed, arrived, cls="rule"):
    z = {"closed": [0.0] * len(closed), "arrived": [0.0] * len(closed)}
    return {"rule": z, "decision": z, "load": z, cls: {"closed": closed, "arrived": arrived}}


def forecast(open_rule=400, records=10_000, w=None, deadline=None, stage="mock2", min_readiness=96):
    # 10,000 records at 96 % allow 400 not ready; the object has open_rule + 400 so open_rule remain beyond it
    return rf.build_forecast({"rule": open_rule + 400, "decision": 0, "load": 0}, open_rule + 400, records,
                             min_readiness, w, TODAY, stage, deadline)


def test_four_hundred_remaining_at_a_net_of_a_hundred_is_four_weeks_out():
    f = forecast(w=weekly([110, 120, 130, 140], [10, 20, 30, 40]), deadline=TODAY + timedelta(weeks=8))
    assert f["by_class"]["rule"]["remaining"] == 400
    assert f["exit_p50"] == TODAY + timedelta(weeks=4) and f["status"] == "on_track"
    assert f["required_per_week"] == 50.0 and f["confidence"] == "medium"
    assert any("400 records with an open rule result" in r for r in f["reasons"])


def test_an_object_that_exits_after_the_next_mock_will_miss():
    f = forecast(w=weekly([110, 120, 130, 140], [10, 20, 30, 40]), deadline=TODAY + timedelta(weeks=2))
    assert f["status"] == "will_miss" and f["deadline_stage"] == "mock2"
    assert f["required_per_week"] == 200.0 and f["exit_p50"] > f["deadline"]


def test_at_risk_when_only_the_late_date_misses():
    f = forecast(w=weekly([60, 100, 100, 140], [0, 0, 0, 0]), deadline=TODAY + timedelta(days=30))
    assert f["exit_p50"] <= f["deadline"] < f["exit_late"] and f["status"] == "at_risk"


def test_no_future_stage_gives_no_deadline_and_dates_are_present():
    f = forecast(w=weekly([110, 120, 130, 140], [10, 20, 30, 40]), deadline=None, stage=None)
    assert f["status"] == "no_deadline" and f["exit_p50"] == TODAY + timedelta(weeks=4)
    assert f["required_per_week"] is None


def test_arrivals_above_closures_do_not_converge_and_promise_no_date():
    f = forecast(w=weekly([30, 40, 30, 20], [50, 60, 40, 50]), deadline=TODAY + timedelta(weeks=8))
    assert f["status"] == "not_converging" and f["exit_p50"] is None


def test_no_closure_is_no_history():
    f = forecast(w=weekly([0, 0, 0, 0], [0, 0, 0, 0]), deadline=TODAY + timedelta(weeks=8))
    assert f["status"] == "no_history" and f["exit_p50"] is None and f["confidence"] == "none"


def test_within_the_threshold_is_ready_today():
    f = rf.build_forecast({"rule": 300, "decision": 0, "load": 0}, 300, 10_000, 96, weekly([], []), TODAY, "mock1",
                          TODAY + timedelta(weeks=3))
    assert f["status"] == "ready" and f["exit_p50"] == TODAY


def test_the_latest_class_sets_the_object_exit():
    w = {"rule": {"closed": [100] * 4, "arrived": [0] * 4}, "decision": {"closed": [10] * 4, "arrived": [0] * 4},
         "load": {"closed": [0] * 4, "arrived": [0] * 4}}
    f = rf.build_forecast({"rule": 100, "decision": 100, "load": 0}, 200, 1000, 100, w, TODAY, "mock1",
                          TODAY + timedelta(weeks=30))
    assert f["by_class"]["rule"]["weeks"] == 1.0 and f["by_class"]["decision"]["weeks"] == 10.0
    assert f["exit_p50"] == TODAY + timedelta(weeks=10)


# ── the certificate signature, with the signing module faked ────────────────────────────────────────────────

class FakeDb:
    async def run_sync(self, fn):
        return fn(None)


def test_the_certificate_hash_is_signed_and_verifies(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import ed25519

    from api.services import signing

    key = ed25519.Ed25519PrivateKey.generate()
    seen = {}

    def sign(_session, tenant, tag, digest):
        seen.update(tenant=tenant, tag=tag, digest=digest)
        return key.sign(tag + digest), "11111111-1111-1111-1111-111111111111", "ab:cd"

    monkeypatch.setattr(signing, "sign", sign)
    sha = rc.content_hash({"a": 1})
    out = asyncio.run(rc.sign(FakeDb(), "t1", sha))
    assert out["fingerprint"] == "ab:cd" and seen["digest"] == bytes.fromhex(sha) and seen["tag"] == rc.SIGN_TAG
    key.public_key().verify(bytes.fromhex(out["signature"]), rc.SIGN_TAG + bytes.fromhex(sha))  # raises when wrong


def test_certificate_signature_round_trips_with_real_keys(monkeypatch):
    from api.services import signing

    monkeypatch.setattr(signing, "_seal", lambda seed: seed)
    monkeypatch.setattr(signing, "_unseal", lambda blob: bytes(blob))
    pub, enc = signing.new_material()
    sha = rc.content_hash({"a": 1})
    sig = signing.sign_with(enc, rc.SIGN_TAG, bytes.fromhex(sha))
    assert rc.verify(pub, sha, sig)
    assert not rc.verify(pub, rc.content_hash({"a": 2}), sig)
    assert not signing.verify(pub, b"meridian-evidence/1\n", bytes.fromhex(sha), sig)  # not interchangeable with a pack


def test_the_certificate_pdf_context_carries_the_signature():
    content = {"wave": {"name": "W", "stage": "mock1", "min_dqs": None}, "tenant": "T", "version": 1,
               "issued_at": "2027-03-01T08:00:00+00:00", "certificate_id": "c", "issued_by": None, "objects": []}
    ctx = rc.pdf_context(content, "ff" * 32, {"signature": "aa", "key_id": "k", "fingerprint": "fp"})
    assert ctx["signed"]["fingerprint"] == "fp" and ctx["sha256"] == "ff" * 32
    assert rc.pdf_context(content, "ff" * 32)["signed"] is None


# ── organisational units and the process row, with the snapshot and the database faked ───────────────────────

def _fake_snapshot(monkeypatch, tables: dict, tmp_path):
    import pyarrow as pa

    from api.config import settings
    from api.services import columnar

    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))

    monkeypatch.setattr(rf, "_run_and_records", lambda *_a: ("run-1", 1000))

    def view(con, _s, _t, _v, table, *, kind="table", columns=None, view=None):
        if table not in tables:
            raise LookupError(table)
        con.register(view, pa.table(tables[table]))
        return view

    monkeypatch.setattr(columnar, "table_view", view)


def test_a_material_with_two_plants_is_under_both_and_one_without_is_client_level(monkeypatch, tmp_path):
    _fake_snapshot(monkeypatch, {"MARA": {"MATNR": ["A", "B", "C"]},
                                 "MARC": {"MATNR": ["A", "A", "B"], "WERKS": ["P1", "P2", "P1"]}}, tmp_path)
    wave = type("W", (), {"modules": ["material_master"], "source_system_id": None})()
    units = rf.org_units_of(None, "t", wave, "material_master")
    assert units["plant:P1"] == {"MATNR=A", "MATNR=B"} and units["plant:P2"] == {"MATNR=A"}
    assert units[rf.CLIENT] == {"MATNR=C"}


def test_a_dependent_company_code_row_counts_under_the_right_company_code(monkeypatch, tmp_path):
    _fake_snapshot(monkeypatch, {"KNA1": {"KUNNR": ["1", "2"]},
                                 "KNB1": {"KUNNR": ["1", "1", "2"], "BUKRS": ["1000", "2000", "2000"]}}, tmp_path)
    wave = type("W", (), {"modules": ["sd_customer_master"], "source_system_id": None})()
    units = rf.org_units_of(None, "t", wave, "sd_customer_master")
    assert units == {"company_code:1000": {"KUNNR=1"}, "company_code:2000": {"KUNNR=1", "KUNNR=2"}}


def test_org_unit_counts_use_each_units_own_records_and_not_ready_set(monkeypatch):
    monkeypatch.setattr(rf, "org_units_of", lambda *_a: {"plant:P1": {"MATNR=A", "MATNR=B"}, "plant:P2": {"MATNR=A"}})
    meas = {"material_master": {"run_id": "r", "records": 3, "union": {"MATNR=A", "MATNR=C"},
                                "sets": {"rule": {"MATNR=A"}, "decision": {"MATNR=C"}, "load": set()}}}
    rows = {(d, c.ref): c for d, _m, c in rf._counts_from(None, "t", None, meas)}
    obj, p1, p2 = rows[("object", "material_master")], rows[("org_unit", "plant:P1")], rows[("org_unit", "plant:P2")]
    assert (obj.records, obj.ready) == (3, 1)
    assert (p1.records, p1.ready, p1.open_rule) == (2, 1, 1) and (p2.records, p2.ready) == (1, 0)
    ptp = rows[("process", "PTP")]   # material_master is one of the objects of Procure to Pay
    assert (ptp.records, ptp.ready) == (3, 1)
