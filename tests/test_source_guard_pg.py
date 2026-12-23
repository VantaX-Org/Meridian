"""The source edit guard against real Postgres (docs/phase2 section 8; lane C acceptance tests).

Real: decision_current through the ledger triggers, decision_reviews through lane B's open_review, notifications,
source_guard_runs, audit_log. Faked (they need object storage): the sealed snapshot read, and the delta and change
document tables, as in-memory Arrow tables under real DuckDB (tests/test_replay_support.py)."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

MATNR = "000000000000000100"
DECIDED = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def eng():
    return sup.owner_engine()


@pytest.fixture
def tid(eng):
    return sup.tenant(eng)


def _scenario(eng, tid, monkeypatch, tables, *, compared=(), over=(), offset=0, mode="delta"):
    """A baseline and a delta version of system S1; returns the delta's id."""
    base = sup.version(eng, tid, {"system_id": "S1"})
    vid = sup.version(eng, tid, {"system_id": "S1", "sap_utc_offset_seconds": offset})
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        for table, rows in [(t, 10) for t in compared] + [(t, 3_000_000) for t in over]:
            c.execute(text("INSERT INTO extraction_changes (tenant_id, version_id, table_name, mode, rows_total) "
                           "VALUES (:t, :v, :n, 'full', :r)"), {"t": tid, "v": vid, "n": table, "r": rows})
    sup.fake_snapshot(monkeypatch, tables, mode=mode, baseline=base)
    return vid


def _run(eng, tid, vid):
    from api.services import source_guard
    with sup.session(eng, tid) as s:
        out = source_guard.run(s, tid, vid)
        s.commit()
    return out


def _reviews(eng, tid):
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        return [dict(r) for r in c.execute(text(
            "SELECT kind, status, timing, match, changed_by, changed_tcode, changed_at, change_count, record_key "
            "FROM decision_reviews WHERE tenant_id = :t ORDER BY record_key"), {"t": tid}).mappings()]


def _doc(user="JSMITH", udate="20261202", utime="120000", tcode="MM02", nr="0000000001", oid=MATNR, cls="MATERIAL"):
    return (cls, oid, nr, user, udate, utime, tcode, "U")


def _tables(delta_keys=((MATNR,),), ops=("U",), docs=()):
    return {("delta", "MARA"): sup.delta_table(("MATNR",), list(delta_keys), list(ops)),
            ("changedocs", "CDHDR"): sup.cdhdr_table(*docs)}


def test_changed_record_after_decision_is_flagged_with_user_and_tcode(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc()]), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    out = _run(eng, tid, vid)
    (r,) = _reviews(eng, tid)
    assert out["status"] == "done" and out["flagged"] == 1 and out["flagged_named"] == 1
    assert (r["kind"], r["status"], r["timing"], r["match"]) == ("source_edit", "open", "after_decision", "record")
    assert (r["changed_by"], r["changed_tcode"], r["change_count"]) == ("JSMITH", "MM02", 1)
    assert r["changed_at"] == datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def test_change_before_decision_is_flagged_as_before(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc(udate="20261130")]), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    assert [r["timing"] for r in _reviews(eng, tid)] == ["before_decision"]


def test_row_hash_change_without_change_document_is_unknown(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[]), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    (r,) = _reviews(eng, tid)
    assert (r["timing"], r["match"], r["changed_by"], r["changed_at"]) == ("unknown", "record", None, None)


def test_unchanged_record_is_not_flagged(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(delta_keys=(("000000000000000999",),)), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    assert _run(eng, tid, vid)["flagged"] == 0 and _reviews(eng, tid) == []


def test_subset_key_layout_matches(eng, tid, monkeypatch):
    tables = {("delta", "MARC"): sup.delta_table(("MATNR", "WERKS"), [(MATNR, "1000")], ["U"]),
              ("changedocs", "CDHDR"): sup.cdhdr_table()}
    vid = _scenario(eng, tid, monkeypatch, tables, compared=("MARC",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", grain="MARC", scope="S1", decided_at=DECIDED)
    assert _run(eng, tid, vid)["flagged"] == 1


def test_table_over_hash_limit_uses_object_match(eng, tid, monkeypatch):
    tables = {("changedocs", "CDHDR"): sup.cdhdr_table(_doc(cls="DEBI", oid="0000001234", user="KLEE", tcode="XD02"))}
    vid = _scenario(eng, tid, monkeypatch, tables, over=("KNA1",))
    sup.decision(eng, tid, key="KUNNR=0000001234", grain="KNA1", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    (r,) = _reviews(eng, tid)
    assert (r["match"], r["changed_by"], r["changed_tcode"]) == ("object", "KLEE", "XD02")


def test_uncovered_grain_is_reported_not_checked(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, {("changedocs", "CDHDR"): sup.cdhdr_table()})
    sup.decision(eng, tid, key="ID=1", grain="ZTAB", scope="S1", decided_at=DECIDED)
    out = _run(eng, tid, vid)
    assert out["tables_not_compared"] == ["ZTAB"] and _reviews(eng, tid) == []
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        row = c.execute(text("SELECT status, tables_not_compared FROM source_guard_runs WHERE version_id = :v"),
                        {"v": vid}).one()
    assert row[0] == "done" and list(row[1]) == ["ZTAB"]


def test_rerun_adds_nothing(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc()]), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    first = _reviews(eng, tid)
    again = _run(eng, tid, vid)
    assert _reviews(eng, tid) == first and again["flagged"] == 1
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        assert c.execute(text("SELECT count(*) FROM source_guard_runs WHERE version_id = :v"), {"v": vid}).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM notifications WHERE tenant_id = :t AND type = 'decision_review'"),
                         {"t": tid}).scalar() <= 1                       # told once, not again


def test_sap_local_time_uses_offset(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc(udate="20261202", utime="120000")]), compared=("MARA",),
                    offset=7200)
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    assert _reviews(eng, tid)[0]["changed_at"] == datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


def test_notification_holds_no_value_or_user_name(eng, tid, monkeypatch):
    vid = _scenario(eng, tid, monkeypatch, _tables(docs=[_doc(user="JSMITH")]), compared=("MARA",))
    sup.decision(eng, tid, key=f"MATNR={MATNR}", scope="S1", decided_at=DECIDED)
    _run(eng, tid, vid)
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        rows = c.execute(text("SELECT title, body, link FROM notifications WHERE tenant_id = :t "
                              "AND type = 'decision_review'"), {"t": tid}).fetchall()
        audit = c.execute(text("SELECT after_json::text FROM audit_log WHERE tenant_id = :t "
                               "AND action = 'source_guard.run'"), {"t": tid}).scalars().all()
    assert rows and all("JSMITH" not in " ".join(r[:2]) and MATNR not in " ".join(r[:2]) for r in rows)
    assert all(r[2] == "/work/queues?review=source_edit" for r in rows)
    assert audit and all("JSMITH" not in a for a in audit)
