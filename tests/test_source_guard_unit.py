"""The source edit guard's matching and timing (docs/phase2 section 8.2) with the snapshot, columnar and review
services faked: the column store is real DuckDB over in-memory tables, the rest is dictionaries. No database."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

import duckdb
import pyarrow as pa
import pytest

from api.services import columnar, decision_reviews, notifications, purge, snapshot_store
from api.services import source_guard as sg

T, V, BASE = "t-1", "v-2", "v-1"
DECIDED = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
MATNR = "000000000000000100"


def test_parse_key_and_times():
    assert sg.parse_key("BUKRS=1000|LIFNR=0000100001") == [("BUKRS", "1000"), ("LIFNR", "0000100001")]
    assert sg.parse_key("row:3") == [] and sg.parse_key(None) == [] and sg.parse_key("A B=1") == []
    # SAP local = UTC + offset: 12:00 local at +2h is 10:00 UTC
    assert sg.sap_local_to_utc("20261202", "120000", 7200) == datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    assert sg.sap_local_to_utc("20261202", None, None) == datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)
    assert sg.sap_local_to_utc("garbage", "1", 0) is None
    assert sg.utc_to_sap_local(datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc), 7200) == "20261202120000"
    assert sg.utc_to_sap_local(None, 7200) == "00000000000000"
    assert sg.timing_of(None, DECIDED) == "unknown"
    assert sg.timing_of(datetime(2026, 12, 2, tzinfo=timezone.utc), DECIDED) == "after_decision"
    assert sg.timing_of(datetime(2026, 11, 30, tzinfo=timezone.utc), DECIDED) == "before_decision"


class FakeColumnar:
    def __init__(self, tables):
        self.tables = tables

    @contextmanager
    def connect(self, **kw):
        con = duckdb.connect()
        try:
            yield con
        finally:
            con.close()

    def table_view(self, con, session, tenant_id, version_id, table, *, kind="table", columns=None, view=None):
        con.register(view, self.tables[(kind, table)])
        return view

    def register_rows(self, con, view, rows):
        con.register(view, rows)
        return view

    def stream(self, con, sql, params=None, batch_rows=50_000):
        yield from con.execute(sql, params or []).fetch_record_batch(batch_rows)


def _delta(table, keys, ops):
    cols = {k: [r[i] for r in keys] for i, k in enumerate(table)}
    return pa.table({**cols, "op": ops, "hash_before": ["a"] * len(ops), "hash_after": ["b"] * len(ops)})


def _cdhdr(*docs):
    names = ("OBJECTCLAS", "OBJECTID", "CHANGENR", "USERNAME", "UDATE", "UTIME", "TCODE", "CHANGE_IND")
    return pa.table({n: [d[i] for d in docs] for i, n in enumerate(names)})


def _decision(lid, grain, key, assignee="u-1", snapshot_at=None):
    return {"ledger_id": lid, "check_id": "R-1", "grain": grain, "record_key": key, "decided_at": DECIDED,
            "snap": BASE, "assignee": assignee, "snapshot_at": snapshot_at}


class Session:
    def __init__(self, meta):
        self.meta, self.sql = meta, []

    def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        meta = self.meta

        class R:
            def scalar(self_):
                return meta
        return R()


@pytest.fixture
def world(monkeypatch):
    """Returns configure(decisions, tables, compared=(), mode='delta', has_changedocs=True) -> run() outputs."""
    out = {"opened": [], "notes": [], "audit": [], "stored": []}

    def configure(decisions, tables, compared=(), mode="delta", cdhdr=True, meta=None):
        deltas = {t: {} for (k, t) in tables if k == "delta"}
        monkeypatch.setattr(columnar, "connect", FakeColumnar(tables).connect)
        fake = FakeColumnar(tables)
        for name in ("table_view", "register_rows", "stream"):
            monkeypatch.setattr(columnar, name, getattr(fake, name))
        monkeypatch.setattr(snapshot_store, "manifest", lambda s, t, v: {"extraction_mode": mode, "baseline_version_id": BASE})
        monkeypatch.setattr(snapshot_store, "current_objects",
                            lambda s, t, v, kind="table": deltas if kind == "delta" else ({"CDHDR": {}} if cdhdr else {}))
        monkeypatch.setattr(sg, "_decisions", lambda s, t, scope, v: decisions)
        monkeypatch.setattr(sg, "_compared_tables", lambda s, t, v: set(compared))
        monkeypatch.setattr(sg, "_store", lambda s, t, v, b, scope, status, vals, started:
                            out["stored"].append((status, vals)) or {"status": status, **vals})
        monkeypatch.setattr(decision_reviews, "open_review", lambda s, t, lid, kind, v, **kw:
                            out["opened"].append({"ledger_id": lid, "kind": kind, **kw}) or f"rev-{lid}")
        monkeypatch.setattr(notifications, "create_notification_sync",
                            lambda tid, user, typ, title, body, link, s: out["notes"].append((user, typ, title, body, link)))
        monkeypatch.setattr(purge, "write_audit_row", lambda *a: out["audit"].append(a))
        return sg.run(Session(meta if meta is not None else {"system_id": "S1", "sap_utc_offset_seconds": 7200}), T, V)

    out["run"] = configure
    return out


def test_changed_record_after_decision_names_user_and_transaction(world):
    tables = {("delta", "MARA"): _delta(("MATNR",), [(MATNR,), ("000000000000000200",)], ["U", "I"]),
              ("changedocs", "CDHDR"): _cdhdr(("MATERIAL", MATNR, "0000000001", "JSMITH", "20261201", "090000", "MM02", "U"),
                                              ("MATERIAL", MATNR, "0000000002", "ANOTHER", "20261202", "120000", "MM02", "U"))}
    r = world["run"]([_decision("L1", "MARA", f"MATNR={MATNR}"), _decision("L2", "MARA", "MATNR=000000000000000200")], tables)
    assert r["status"] == "done" and r["decisions_checked"] == 2 and r["flagged"] == 1 and r["flagged_named"] == 1
    (rev,) = world["opened"]
    assert rev["ledger_id"] == "L1" and rev["kind"] == "source_edit" and rev["match"] == "record"
    assert rev["timing"] == "after_decision"                    # the later of two change documents
    assert (rev["changed_by"], rev["changed_tcode"], rev["change_number"], rev["change_count"]) == ("ANOTHER", "MM02", "0000000002", 2)
    assert rev["changed_at"] == datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)    # 12:00 SAP local at +02:00


def test_change_before_decision_is_flagged_as_before(world):
    tables = {("delta", "MARA"): _delta(("MATNR",), [(MATNR,)], ["U"]),
              ("changedocs", "CDHDR"): _cdhdr(("MATERIAL", MATNR, "0000000001", "JSMITH", "20261130", "090000", "MM02", "U"))}
    world["run"]([_decision("L1", "MARA", f"MATNR={MATNR}")], tables)
    assert world["opened"][0]["timing"] == "before_decision"


def test_change_before_the_decisions_own_snapshot_is_not_news(world):
    """A change document older than the snapshot the decision was made on is already in what the steward saw."""
    tables = {("delta", "MARA"): _delta(("MATNR",), [(MATNR,)], ["U"]),
              ("changedocs", "CDHDR"): _cdhdr(("MATERIAL", MATNR, "0000000001", "JSMITH", "20261130", "090000", "MM02", "U"))}
    world["run"]([_decision("L1", "MARA", f"MATNR={MATNR}", snapshot_at="2026-11-30T12:00:00+00:00")], tables)
    (rev,) = world["opened"]
    assert rev["timing"] == "unknown" and rev["changed_by"] is None     # the row hash changed, no usable document


def test_row_hash_change_without_change_document_is_unknown(world):
    tables = {("delta", "T001"): _delta(("BUKRS",), [("1000",)], ["D"])}       # no class maps T001; no CDHDR object
    world["run"]([_decision("L1", "T001", "BUKRS=1000")], tables, cdhdr=False)
    (rev,) = world["opened"]
    assert (rev["timing"], rev["match"], rev["changed_by"], rev["changed_at"], rev["change_count"]) == ("unknown", "record", None, None, None)


def test_unchanged_record_is_not_flagged(world):
    tables = {("delta", "MARA"): _delta(("MATNR",), [("000000000000000999",)], ["U"]),
              ("changedocs", "CDHDR"): _cdhdr()}
    r = world["run"]([_decision("L1", "MARA", f"MATNR={MATNR}")], tables)
    assert r["flagged"] == 0 and world["opened"] == [] and world["notes"] == []


def test_subset_key_layout_matches(world):
    """A rule keyed on MATNR alone against a delta set keyed on MATNR and WERKS."""
    tables = {("delta", "MARC"): _delta(("MATNR", "WERKS"), [(MATNR, "1000"), (MATNR, "2000")], ["U", "I"]),
              ("changedocs", "CDHDR"): _cdhdr()}
    r = world["run"]([_decision("L1", "MARC", f"MATNR={MATNR}")], tables)
    assert r["flagged"] == 1 and world["opened"][0]["ledger_id"] == "L1"


def test_table_over_hash_limit_uses_object_match(world):
    tables = {("changedocs", "CDHDR"): _cdhdr(("DEBI", "0000001234", "0000000007", "KLEE", "20261202", "081500", "XD02", "U"),
                                              ("DEBI", "0000009999", "0000000008", "OTHER", "20261202", "081500", "XD02", "U"))}
    r = world["run"]([_decision("L1", "KNA1", "KUNNR=0000001234")], tables)      # KNA1: no delta set, not compared
    (rev,) = world["opened"]
    assert rev["match"] == "object" and rev["changed_by"] == "KLEE" and rev["changed_tcode"] == "XD02"
    assert rev["timing"] == "after_decision" and r["tables_not_compared"] == []


def test_uncovered_grain_is_reported_not_checked(world):
    r = world["run"]([_decision("L1", "ZTAB", "ID=1"), _decision("L2", "KNA1", "KUNNR=1")], {("changedocs", "CDHDR"): _cdhdr()},
                     compared=("KNA1",))              # KNA1 compared, nothing changed; ZTAB has no way to be checked
    assert r["tables_not_compared"] == ["ZTAB"] and r["tables_compared"] == 1 and world["opened"] == []


def test_notification_holds_no_value_or_user_name(world):
    tables = {("delta", "MARA"): _delta(("MATNR",), [(MATNR,)], ["U"]),
              ("changedocs", "CDHDR"): _cdhdr(("MATERIAL", MATNR, "0000000001", "JSMITH", "20261202", "090000", "MM02", "U"))}
    world["run"]([_decision("L1", "MARA", f"MATNR={MATNR}")], tables)
    (user, typ, title, body, link) = world["notes"][0]
    assert (user, typ, link) == ("u-1", "decision_review", "/work/queues?review=source_edit")
    assert "JSMITH" not in title + body and MATNR not in title + body and "1 standing decision" in body
    assert all("JSMITH" not in str(a) for a in world["audit"])


def test_skips(world):
    assert world["run"]([], {}, mode="full")["status"] == "skipped"
    assert world["run"]([], {}, meta={"system_id": "S1", "sandbox": True})["status"] == "skipped"
    assert world["stored"][0][0] == "skipped" and world["stored"][0][1]["detail"]["reason"] == "not a delta extraction"
