"""Lane D: dormant record logic on DuckDB with fakes of the evidence snapshot (docs/phase2/W3-process-spec.md 10)."""
from __future__ import annotations

from datetime import date

import inspect
import duckdb
import pytest

from api.services import pruning
from sap.ddic import dictionary_for_system
from tests import w3d_support as w


def _compute(object_: str, *, totals=None, skip=(), partial=(), rows=None, run_over=None):
    con = duckdb.connect()
    views, masters = w.world(con, rows=rows, skip=skip)
    kinds = pruning._kinds_for("ecc").get(object_, {})
    by_oid: dict[str, list[dict]] = {}
    for t in totals or []:
        by_oid.setdefault(t["object_id"], []).append(t)
    rows_, _ = pruning.compute_object(con, object_, views, masters, w.coverage(skip, partial), w.CUTOFF, by_oid, kinds,
                                      w.run(coverage=w.coverage(skip, partial), **(run_over or {})))
    return {(c["level"], c["object_id"], c["org_key"]): c for c in rows_ if c.pop("_new")}


def test_inactive_record_without_documents_is_eligible():
    c = _compute("vendor")
    v1 = c[("record", "V1", "")]
    assert v1["eligible"] and v1["not_checked"] == [] and v1["blockers"] == {} and v1["last_activity_at"] is None
    assert c[("extension", "V1", "BUKRS=1000")]["eligible"] and c[("extension", "V1", "EKORG=P1")]["eligible"]
    # recently created: not a candidate at all; recent activity: not a candidate
    assert not any(k[1] in ("V2", "V4") and k[0] == "record" for k in c)
    # old purchase order outside the window of activity: a candidate that names its last activity
    v3 = c[("record", "V3", "")]
    assert v3["last_activity_at"] == date(2019, 1, 1) and v3["last_activity_kind"] == "purchase_order"


def test_record_with_open_document_is_not_eligible():
    c = _compute("vendor", totals=[w.total("V1", "ap_open_item", "BUKRS=1000", 3, {"EUR": 120.5})])
    rec = c[("record", "V1", "")]
    assert not rec["eligible"] and rec["open_documents"] == 3
    assert rec["blockers"] == {"ap_open_item": {"documents": 3, "by_currency": {"EUR": 120.5}}}
    # the extension of that company code is blocked, the other one is not; the record needs all of them
    assert not c[("extension", "V1", "BUKRS=1000")]["eligible"]
    assert c[("extension", "V1", "BUKRS=2000")]["eligible"]
    # a total that names no purchasing organisation cannot be told apart for LFM1: it weighs on it too (safe side)
    assert not c[("extension", "V1", "EKORG=P1")]["eligible"]


def test_missing_coverage_blocks_and_is_named():
    c = _compute("vendor", skip=("BSIK",))
    v1 = c[("record", "V1", "")]
    assert not v1["eligible"] and "BSIK" in v1["not_checked"] and "ap_open_item" in v1["not_checked"]
    c = _compute("vendor", partial=("EKKO",))
    assert not c[("record", "V1", "")]["eligible"] and "EKKO" in c[("record", "V1", "")]["not_checked"]
    # a window that does not reach the cut-off proves nothing
    c = _compute("vendor", run_over={"doc_from": date(2025, 12, 1)})
    assert pruning.WINDOW_GAP in c[("record", "V1", "")]["not_checked"] and not c[("record", "V1", "")]["eligible"]


def test_goods_movements_gap_is_stated_and_does_not_block():
    c = _compute("material")
    m1 = c[("record", "M1", "")]
    assert m1["not_checked"] == [pruning.GOODS_MOVEMENTS] and m1["eligible"]
    assert pruning.GOODS_MOVEMENTS_NOTE.startswith("Goods movements were not checked")
    assert pruning._item({**m1, "id": "x", "status": "candidate"})["gap_note"] == pruning.GOODS_MOVEMENTS_NOTE
    # M2 has a recent requisition (plant 1000): not dormant; its extension neither
    assert ("record", "M2", "") not in c and ("extension", "M2", "WERKS=1000") not in c
    # a material is blocked by stock
    c = _compute("material", totals=[w.total("M1", "stock", "WERKS=1000", 1)])
    assert not c[("record", "M1", "")]["eligible"] and "stock" in c[("record", "M1", "")]["blockers"]


def test_record_needs_all_extensions_eligible():
    # V3 has an old purchase order, so both of its extensions are dormant; one open document on one of them blocks
    c = _compute("vendor", totals=[w.total("V3", "po_open_item", "BUKRS=1000|EKORG=P1", 1)])
    assert not c[("extension", "V3", "BUKRS=1000")]["eligible"]
    assert c[("extension", "V3", "EKORG=P1")]["eligible"] is False  # the PO names its purchasing organisation too
    assert not c[("record", "V3", "")]["eligible"]
    c = _compute("vendor", totals=[w.total("V3", "po_open_item", "BUKRS=2000|EKORG=P9", 1)])
    assert c[("extension", "V3", "BUKRS=1000")]["eligible"] and c[("extension", "V3", "EKORG=P1")]["eligible"]
    assert not c[("record", "V3", "")]["eligible"]  # at record level any open document of the vendor counts
    assert _compute("vendor")[("record", "V3", "")]["eligible"]  # no document at all: all extensions eligible
    # an extension that is still active keeps the record: V2 is active, so V2 is no record candidate at all
    assert ("record", "V2", "") not in c


def test_a_flagged_record_is_still_listed_and_marked():
    c = _compute("vendor")
    assert c[("record", "V5", "")]["flagged"] is True and c[("record", "V1", "")]["flagged"] is False


def test_org_matching_is_conservative():
    assert pruning._org_applies({"BUKRS": "1000"}, {"BUKRS": "1000", "EKORG": "P1"})
    assert not pruning._org_applies({"BUKRS": "1000"}, {"BUKRS": "2000"})
    assert pruning._org_applies({"BUKRS": "1000"}, {})  # a total with no organisation weighs on every extension
    assert pruning._org_dict("BUKRS=1000|EKORG=P1") == {"BUKRS": "1000", "EKORG": "P1"}


def test_months_back_and_window():
    assert pruning._months_back(date(2026, 12, 1), 24) == date(2024, 12, 1)
    assert pruning._months_back(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert pruning.window_gaps({"doc_from": date(2024, 12, 20), "changedoc_from": date(2024, 12, 1)}, w.CUTOFF) == []
    assert pruning.window_gaps({"doc_from": None, "changedoc_from": date(2024, 12, 1)}, w.CUTOFF) == [pruning.WINDOW_GAP]


def test_dormant_config_value_with_open_document_is_blocked():
    con = duckdb.connect()
    views, _ = w.world(con, rows={
        "VBAK": [["0000000001", "C1", "1000", "10", "00", w.OLD, "ZOLD", "C"],
                 ["0000000002", "C1", "1000", "10", "00", w.OLD, "ZOPEN", "A"],
                 ["0000000003", "C1", "1000", "10", "00", w.RECENT, "ZLIVE", "C"]]})
    assert pruning._open_of_type(con, "VBAK.AUART", views, "ZOLD") == 0
    assert pruning._open_of_type(con, "VBAK.AUART", views, "ZOPEN") == 1
    # an order type whose last order is recent is no candidate; the open one is, and it is blocked by its order
    class S:  # a session that returns the variants discovery classified as dormant
        def execute(self, *_a, **_k):
            class R:
                def fetchall(self):
                    return [("VBAK.AUART", "ZOLD"), ("VBAK.AUART", "ZOPEN"), ("VBAK.AUART", "ZLIVE")]
            return R()

    out = {c["object_id"]: c for c in pruning._config_candidates(con, S(), w.run(), views, w.coverage(), w.CUTOFF)}
    assert set(out) == {"ZOLD", "ZOPEN"}
    assert out["ZOLD"]["eligible"] and out["ZOLD"]["level"] == "config_value" and out["ZOLD"]["org_key"] == "AUART"
    assert not out["ZOPEN"]["eligible"] and out["ZOPEN"]["blockers"] == {"open_document": {"documents": 1}}
    # status not readable (no GBSTK column and no VBUK): named, not guessed
    views2 = {k: v for k, v in views.items() if k != "VBAK"}
    assert not pruning._config_candidates(con, S(), w.run(), views2, w.coverage(skip=("VBAK",)), w.CUTOFF)[0]["eligible"]


def test_objects_and_activity_fields_are_in_the_dictionary():
    ddic = dictionary_for_system("ecc")
    bad = []
    for spec in pruning.OBJECTS.values():
        for t in [spec["record"], *spec["extensions"]]:
            cols = [*t["key"], t["flag"], *([t["created"]] if t.get("created") else [])]
            bad += [f"{t['table']}.{c}" for c in cols if ddic.field(t["table"], c) is None]
    for srcs in pruning.ACTIVITY.values():
        for s in srcs:
            import re
            bad += [m for m in re.findall(r'"([A-Z0-9]+\.[A-Z0-9_]+)"', s["sql"]) if ddic.resolve(m) is None]
    for cf in pruning.CONFIG_FIELDS.values():
        bad += [f"{cf['table']}.{c}" for c in (cf["field"], cf["date"]) if ddic.field(cf["table"], c) is None]
    assert not bad, bad
    assert {"LFA1.LOEVM", "LFB1.LOEVM", "LFM1.LOEVM", "KNA1.LOEVM", "KNB1.LOEVM", "KNVV.LOEVM", "MARA.LVORM",
            "MARC.LVORM"} == {f"{t['table']}.{t['flag']}" for s in pruning.OBJECTS.values()
                              for t in [s["record"], *s["extensions"]]}


def test_catalogue_kinds_name_dictionary_tables():
    ddic = dictionary_for_system("ecc")
    kinds = pruning._kinds_for("ecc")
    assert kinds["vendor"]["ap_open_item"] and kinds["customer"]["so_open_item"]
    assert all(ddic.table(t) for k in kinds.values() for tabs in k.values() for t in tabs)


def test_config_value_open_conditions_agree_with_the_catalogue():
    """The header-grain conditions of the document type checks name the same fields as blast.catalogue (spec 5.4);
    sales orders and POs are counted per header here, the catalogue per item."""
    from api.services import blast

    def fields(object_, kind):
        e = blast.entry("ecc", object_, kind)
        return {c["f"] for c in e["open"]}

    assert fields("customer", "delivery_open") == {"WADAT_IST"}
    assert fields("customer", "billing_not_posted") == {"RFBSK", "FKSTO"}
    assert {"LOEKZ", "ELIKZ", "EKKO.LOEKZ", "EKKO.BSTYP"} == fields("vendor", "po_open_item")
    src = inspect.getsource(pruning._open_of_type)
    for f in ("WADAT_IST", "RFBSK", "FKSTO", "ELIKZ", "BSTYP", "GBSTK"):
        assert f in src
