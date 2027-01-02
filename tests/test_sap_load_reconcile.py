"""P1.5: reconciliation and undo plan of loads into an ABAP target (api/services/migration/sap_reconcile.py).

Offline: a fake RFC connection holds small synthetic tables and answers RFC_READ_TABLE by key; the BAPIs are the
fake of tests/test_bapi_writeback.py. No SAP system is contacted.
"""
from __future__ import annotations

import re

import pandas as pd

from api.services.migration import sap_reconcile as sr
from api.services.migration.staging_load import StagingField
from sap import bapi_writeback as bw
from tests.test_bapi_writeback import FakeRFC

MAT = "MATNR=000000000000000042|WERKS=1000"
SYS = "sys-1"


class TableRFC(FakeRFC):
    """FakeRFC whose read_table answers from ``tables`` {TABLE: [row, ...]} by the WHERE's equalities."""

    def __init__(self, tables: dict[str, list[dict]], **kw):
        super().__init__(testrun=True, **kw)
        self.tables, self.reads = tables, []

    def read_table(self, table, fields, where="", max_rows=0):
        self.reads.append((table, where))
        if table not in self.tables:
            raise RuntimeError("TABLE_NOT_AVAILABLE")
        cond = dict(re.findall(r"(\w+) = '([^']*)'", where or ""))
        rows = [r for r in self.tables[table] if all(str(r.get(k, "")) == v for k, v in cond.items())]
        return pd.DataFrame([{f: r.get(f, "") for f in fields} for r in rows], columns=fields)

    def read_table_full(self, table, fields, key_fields, where=None, max_rows=0, **kw):
        return self.read_table(table, fields)


def _marc(plifz: str, minbe: str = "5", ekgrp: str = "001") -> dict:
    return {"MATNR": "000000000000000042", "WERKS": "1000", "PLIFZ": plifz, "MINBE": minbe, "EKGRP": ekgrp, "DISMM": "PD"}


# ── the before-image is taken by the write itself ───────────────────────────


def test_the_write_keeps_a_before_image_and_the_undo_puts_it_back():
    conn = TableRFC({"MARC": [_marc("3")]})
    res = bw.write_record(conn, "material_master", MAT, {"MARC.PLIFZ": "12"}, apply=True)
    assert res.committed and res.before == {"MARC.PLIFZ": "3"}
    conn.tables["MARC"] = [_marc("12")]  # SAP after the load
    out = sr.reconcile_changes(conn, SYS, [{"module": "material_master", "record_key": MAT,
                                            "changes": {"MARC.PLIFZ": "12"}, "state": "committed",
                                            "result": res.as_dict()}])
    assert out["summary"]["found"] == 1 and out["records"][0]["diff_fields"] == []
    [item] = out["undo"]["items"]
    assert (item["field"], item["current_value"], item["proposed_value"]) == ("MARC.PLIFZ", "12", "3")
    assert item["proposal_source"] == "undo" and item["scope"] == SYS
    # the undo item goes through the same guarded write path: based_on is the value the load wrote
    undo = bw.write_record(conn, item["module"], item["record_key"], {item["field"]: item["proposed_value"]},
                           apply=True, based_on={item["field"]: item["current_value"]})
    assert undo.committed and not undo.stale


def test_each_field_gets_its_reason_when_it_cannot_be_undone():
    conn = TableRFC({"MARC": [_marc("12", minbe="99", ekgrp="002")]})
    rec = {"module": "material_master", "record_key": MAT, "state": "committed",
           "changes": {"MARC.PLIFZ": "12", "MARC.MINBE": "7", "MARC.EKGRP": "002", "MARC.DISMM": "PD"},
           "result": {"before": {"MARC.PLIFZ": "", "MARC.MINBE": "1", "MARC.EKGRP": "002", "MARC.DISMM": None}}}
    out = sr.reconcile_changes(conn, SYS, [rec])
    stuck = {x["reason"]: x["keys"] for x in out["undo"]["not_undoable"]}
    assert stuck[sr.BLANK_BEFORE] == [f"{MAT}#MARC.PLIFZ"]      # empty before: a batch never sends empty
    assert stuck[sr.CHANGED_SINCE] == [f"{MAT}#MARC.MINBE"]     # SAP has 99, the load wrote 7
    assert stuck[sr.IMAGE_UNREAD] == [f"{MAT}#MARC.DISMM"]      # SAP gave nothing before the write
    assert out["undo"]["items"] == []                          # EKGRP was unchanged by the load
    assert out["records"][0]["diff_fields"] == ["MARC.MINBE"]


def test_records_without_a_before_image_in_doubt_or_never_written():
    conn = TableRFC({"MARC": [_marc("12")]})
    recs = [{"module": "material_master", "record_key": MAT, "changes": {"MARC.PLIFZ": "12"}, "state": s,
             "result": {}} for s in ("committed", "needs_check", "failed", "stale")]
    out = sr.reconcile_changes(conn, SYS, recs)
    stuck = {x["reason"]: x["count"] for x in out["undo"]["not_undoable"]}
    assert stuck == {sr.NO_IMAGE: 1, sr.IN_DOUBT: 1} and out["undo"]["items"] == []
    assert out["summary"]["by_status"] == {"committed": 1, "needs_check": 1, "failed": 1, "stale": 1}


def test_a_record_sap_no_longer_has_is_missing():
    conn = TableRFC({"MARC": []})
    out = sr.reconcile_changes(conn, SYS, [{"module": "material_master", "record_key": MAT, "state": "committed",
                                            "changes": {"MARC.PLIFZ": "12"}, "result": {"before": {"MARC.PLIFZ": "3"}}}])
    assert out["summary"]["missing"] == 1
    assert out["undo"]["not_undoable"][0]["reason"] == sr.UNREADABLE_NOW


# ── creates: the deletion or archiving flag ─────────────────────────────────


def test_a_created_material_is_flagged_for_deletion_through_savedata():
    conn = TableRFC({"MARA": [{"MATNR": "000000000000000077", "LVORM": "", "MTART": "FERT", "MBRSH": "M"}]})
    out = sr.reconcile_creates(conn, SYS, [{"id": "c1", "object": "material", "sap_key": "MATNR=000000000000000077",
                                            "payload": {"MARA.MTART": "FERT", "MARA.MBRSH": "M"}, "status": "created"}])
    assert out["summary"]["found"] == 1 and out["records"][0]["diff_fields"] == []
    [item] = out["undo"]["items"]
    assert (item["module"], item["record_key"], item["field"], item["proposed_value"]) == \
        ("material_master", "MATNR=000000000000000077", "MARA.LVORM", "X")
    # the flag goes as CLIENTDATA-DEL_FLAG with its X flag, verified against the interface before it is sent
    undo = bw.write_record(conn, item["module"], item["record_key"], {item["field"]: item["proposed_value"]},
                           apply=True, based_on={item["field"]: item["current_value"]})
    assert undo.committed
    sent = [p for n, p in conn.calls if n == "BAPI_MATERIAL_SAVEDATA"][-1]
    assert sent["CLIENTDATA"] == {"DEL_FLAG": "X"} and sent["CLIENTDATAX"] == {"DEL_FLAG": "X"}


def test_a_created_customer_gets_the_partner_archiving_flag_and_the_cvi_gap():
    conn = TableRFC({"BUT000": [{"PARTNER": "0000900001", "XDELE": ""}], "KNA1": [{"KUNNR": "0000100001",
                                                                                    "NAME1": "Other"}]})
    out = sr.reconcile_creates(conn, SYS, [{"id": "c2", "object": "customer",
                                            "sap_key": "PARTNER=0000900001|KUNNR=0000100001",
                                            "payload": {"KNA1.NAME1": "Acme"}, "status": "created"}])
    [item] = out["undo"]["items"]
    assert (item["module"], item["record_key"], item["field"]) == ("business_partner", "PARTNER=0000900001",
                                                                   "BUT000.XDELE")
    assert out["undo"]["notes"] == [sr.CVI_GAP] and out["records"][0]["diff_fields"] == ["KNA1.NAME1"]
    undo = bw.write_record(conn, item["module"], item["record_key"], {item["field"]: "X"}, apply=True,
                           based_on={item["field"]: ""})
    sent = [p for n, p in conn.calls if n == "BAPI_BUPA_CENTRAL_CHANGE"][-1]
    assert undo.committed and sent["CENTRALDATA"] == {"CENTRALARCHIVINGFLAG": "X"}


def test_an_already_flagged_or_unkeyed_create_plans_nothing():
    conn = TableRFC({"MARA": [{"MATNR": "1", "LVORM": "X"}]})
    out = sr.reconcile_creates(conn, SYS, [
        {"id": "a", "object": "material", "sap_key": "MATNR=1", "payload": {}, "status": "created"},
        {"id": "b", "object": "material", "sap_key": None, "payload": {}, "status": "created"}])
    assert out["undo"]["items"] == []
    assert out["undo"]["not_undoable"] == [{"reason": sr.NO_KEY, "keys": ["b"], "count": 1}]


# ── staging: read back by the staging table's key, never undoable ───────────


def test_staging_rows_are_found_by_key_and_listed_as_not_undoable():
    fields = [StagingField("MANDT", True, "CLNT", 3), StagingField("MATNR", True, "CHAR", 40),
              StagingField("MAKTX", False, "CHAR", 40), StagingField("DATAB", False, "DATS", 8)]
    st = "/1LT/DSQ01000001"
    conn = TableRFC({st: [{"MATNR": "A1", "MAKTX": "Bolt", "DATAB": "20270101"},
                          {"MATNR": "A2", "MAKTX": "Nut old", "DATAB": "20270101"}]})
    df = pd.DataFrame([{"MATNR": "A1", "MAKTX": "Bolt", "DATAB": "2027-01-01"},
                       {"MATNR": "A2", "MAKTX": "Nut", "DATAB": "2027-01-01"},
                       {"MATNR": "A3", "MAKTX": "Washer", "DATAB": "2027-01-01"}])
    out = sr.reconcile_staging(conn, {"MAT": st}, {"MAT": df}, {st: fields})
    s = out["summary"]
    assert (s["records"], s["found"], s["missing"], s["records_with_diffs"]) == (3, 2, 1, 1)
    assert s["field_diffs"] == {"MAKTX": 1}  # the DATS date compares in DDIC form
    assert out["undo"]["items"] == [] and out["undo"]["not_undoable"][0]["reason"] == sr.STAGING
    assert out["undo"]["not_undoable"][0]["count"] == 3


def test_a_staging_table_rfc_cannot_read_is_reported():
    fields = [StagingField("MATNR", True, "CHAR", 40)]
    out = sr.reconcile_staging(TableRFC({}), {"MAT": "/1LT/DSX"}, {"MAT": pd.DataFrame([{"MATNR": "A1"}])},
                               {"/1LT/DSX": fields})
    assert "could not be read" in out["summary"]["unreadable_tables"]["/1LT/DSX"]


def test_counts_carry_no_keys_or_values():
    conn = TableRFC({"MARC": [_marc("12")]})
    out = sr.reconcile_changes(conn, SYS, [{"module": "material_master", "record_key": MAT, "state": "committed",
                                            "changes": {"MARC.PLIFZ": "12"}, "result": {"before": {"MARC.PLIFZ": "3"}}}])
    c = sr.counts(out)
    assert c == {"items": 1, "not_undoable": 0, "reasons": [], "notes": []}


def test_undo_source_is_allowed_by_the_migration():
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "db/migrations/versions/250_undo_item_source.py").read_text()
    assert f"'{sr.PROPOSAL_SOURCE}')" in src


# ── routes: reads only; an undo is a draft batch, never a write ─────────────


def test_undo_route_refuses_when_nothing_can_be_undone_and_drafts_nothing(monkeypatch):
    import asyncio
    import uuid
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from api.routes import sap_load_reconcile as route

    fields = [StagingField("MATNR", True, "CHAR", 40)]
    st = "/1LT/DSX"
    res = sr.reconcile_staging(TableRFC({st: [{"MATNR": "A1"}]}), {"MAT": st},
                               {"MAT": pd.DataFrame([{"MATNR": "A1"}])}, {st: fields})
    monkeypatch.setattr(route, "_work", lambda *a: res)
    drafted = []
    monkeypatch.setattr(route, "_draft", lambda *a: drafted.append(a))
    with pytest.raises(HTTPException) as e:
        asyncio.run(route.draft_undo("staging", uuid.uuid4(), SimpleNamespace(), None,
                                     SimpleNamespace(id=uuid.uuid4())))
    assert e.value.status_code == 409 and e.value.detail["reasons"] == [sr.STAGING] and drafted == []
    out = route._public(res)
    assert out["summary"]["found"] == 1 and out["undo"]["items"] == 0
    assert out["not_undoable"] == [{"reason": sr.STAGING, "count": 1}]
