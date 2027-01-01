"""Slice M4: open purchasing and sales documents, info records, source lists, conditions and customer-material info
to the canonical documents model, on to an S/4HANA on-premise destination (the Migration Cockpit's template and
staging shape), and back.

Synthetic documents only: the numbers, codes (NB, MK, LP, OR, CQ, PR00, PB00, S100, P100) and cutover date are made
up for the test and stand for a project's own configuration rows. No system is called.
"""
from __future__ import annotations

import pandas as pd
import pytest

from api.services.migration import cockpit_templates as ct
from api.services.migration import documents_move as dm
from api.services.migration import mapping_packs as mp
from api.services.migration.staging_load import StagingField
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")
CUT = "2027-01-01"


def _df(cols: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=cols.split(), dtype=object)


def _pack(**params) -> dict:
    p = mp.shipped()["sap_documents"]
    return {**p, "parameters": {**p["parameters"], "cutover_date": CUT, **params}}


PO1, PO2, K1, K2, LA = "4500000001", "4500000002", "4600000001", "4600000002", "5500000001"
SO1, SO2, SO3, SC1 = "0000010001", "0000010002", "0000010003", "0000040001"

ECC = {
    "EINA": _df("INFNR LIFNR MATNR MEINS UMREZ UMREN LOEKZ", ("5300000001", "V1", "M1", "EA", "1", "1", ""),
                ("5300000002", "V1", "M2", "EA", "1", "1", "X")),
    "EINE": _df("INFNR EKORG ESOKZ WERKS WAERS NETPR PEINH APLFZ WEBRE LOEKZ",
                ("5300000001", "P100", "0", "", "EUR", "5.00", "1", "10", "X", "")),
    "EORD": _df("MATNR WERKS ZEORD VDATU BDATU LIFNR FLIFN EKORG",
                ("M1", "P100", "00001", "20260101", "99991231", "V1", "X", "P100"),
                ("M1", "P100", "00002", "20250101", "20260630", "V1", "", "P100")),   # ended before the cutover
    "KONH": _df("KNUMH KAPPL KVEWE KOTABNR KSCHL DATAB DATBI",
                ("0000000101", "V", "A", "004", "PR00", "20260101", "99991231"),
                ("0000000102", "M", "A", "017", "PB00", "20250101", "20260331"),     # ended
                ("0000000103", "M", "A", "018", "PB00", "20260101", "99991231")),
    "KONP": _df("KNUMH KOPOS KAPPL KSCHL KBETR KONWA KPEIN KMEIN KRECH LOEVM_KO",
                ("0000000101", "01", "V", "PR00", "2.00", "EUR", "1", "EA", "C", ""),
                ("0000000102", "01", "M", "PB00", "4.00", "EUR", "1", "EA", "C", ""),
                ("0000000103", "01", "M", "PB00", "5.00", "EUR", "1", "EA", "C", "")),
    "A004": _df("KAPPL KSCHL VKORG VTWEG MATNR DATBI DATAB KNUMH", ("V", "PR00", "S100", "10", "M1", "99991231",
                                                                    "20260101", "0000000101")),
    "A017": _df("KAPPL KSCHL LIFNR MATNR EKORG WERKS ESOKZ DATBI DATAB KNUMH",
                ("M", "PB00", "V1", "M1", "P100", "P100", "0", "20260331", "20250101", "0000000102")),
    "A018": _df("KAPPL KSCHL LIFNR MATNR EKORG ESOKZ DATBI DATAB KNUMH",
                ("M", "PB00", "V1", "M1", "P100", "0", "99991231", "20260101", "0000000103")),
    "KNMT": _df("VKORG VTWEG KUNNR MATNR KDMAT POSTX UEBTK", ("S100", "10", "C1", "M1", "CUST-M1", "Bolt", "X")),
    "EKKO": _df("EBELN BSTYP BSART BUKRS EKORG EKGRP LIFNR WAERS BEDAT KDATB KDATE ZTERM LOEKZ",
                (PO1, "F", "NB", "1000", "P100", "001", "V1", "EUR", "20261201", "", "", "Z030", ""),
                (PO2, "F", "NB", "1000", "P100", "001", "V1", "EUR", "20261115", "", "", "Z030", ""),
                (K1, "K", "MK", "1000", "P100", "001", "V1", "EUR", "20260101", "20260101", "20271231", "", ""),
                (K2, "K", "MK", "1000", "P100", "001", "V1", "EUR", "20250101", "20250101", "20260630", "", ""),
                (LA, "L", "LP", "1000", "P100", "001", "V9", "USD", "20260101", "20260101", "20271231", "", "")),
    "EKPO": _df("EBELN EBELP PSTYP KNTTP MATNR WERKS MENGE MEINS KTMNG NETPR PEINH INFNR KONNR KTPNR ELIKZ WEPOS LOEKZ",
                (PO1, "00010", "0", "K", "M1", "P100", "10", "EA", "0", "5.00", "1", "5300000001", K1, "00010", "",
                 "X", ""),
                (PO1, "00020", "0", "", "M1", "P100", "4", "EA", "0", "5.00", "1", "", "", "", "", "X", ""),
                (PO2, "00010", "0", "", "M1", "P100", "3", "EA", "0", "5.00", "1", "", "", "", "X", "X", ""),
                (K1, "00010", "0", "", "M1", "P100", "0", "EA", "100", "4.50", "1", "", "", "", "", "", ""),
                (K2, "00010", "0", "", "M1", "P100", "0", "EA", "50", "4.50", "1", "", "", "", "", "", ""),
                (LA, "00010", "0", "", "M1", "P100", "0", "EA", "0", "2.00", "10", "", "", "", "", "X", "")),
    "EKET": _df("EBELN EBELP ETENR EINDT MENGE WEMNG",
                (PO1, "00010", "0001", "20261210", "6", "6"), (PO1, "00010", "0002", "20270115", "4", "1"),
                (PO1, "00020", "0001", "20261210", "4", "4"), (PO2, "00010", "0001", "20261120", "3", "3"),
                (LA, "00010", "0001", "20270201", "100", "40")),
    "EKKN": _df("EBELN EBELP ZEKKN VPROZ SAKTO KOSTL KOKRS LOEKZ", (PO1, "00010", "01", "100", "400000", "CC1", "1000", "")),
    "EKBE": _df("EBELN EBELP ZEKKN VGABE GJAHR BELNR BUZEI MENGE SHKZG",
                (PO1, "00010", "00", "1", "2026", "5000000001", "0001", "6", "S"),
                (PO1, "00010", "00", "2", "2026", "5100000001", "0001", "5", "S"),
                (PO1, "00020", "00", "2", "2026", "5100000002", "0001", "4", "S")),
    "EKAB": _df("KONNR KTPNR EBELN EBELP MENGE NETWR LOEKZ", (K1, "00010", PO1, "00010", "10", "50.00", "")),
    "VBAK": _df("VBELN VBTYP AUART VKORG VTWEG SPART KUNNR AUDAT WAERK BSTNK GUEBG GUEEN",
                (SO1, "C", "OR", "S100", "10", "00", "C1", "20261205", "EUR", "PO-77", "", ""),
                (SO2, "C", "OR", "S100", "10", "00", "C1", "20261101", "EUR", "", "", ""),
                (SO3, "C", "OR", "S100", "10", "00", "C1", "20261101", "EUR", "", "", ""),
                (SC1, "G", "CQ", "S100", "10", "00", "C1", "20260101", "EUR", "", "20260101", "20271231"),
                ("0080000001", "J", "LF", "S100", "10", "00", "C1", "20261206", "EUR", "", "", "")),  # a delivery
    "VBUK": _df("VBELN GBSTK", (SO1, "B"), (SO2, "C")),
    "VBKD": _df("VBELN POSNR ZTERM INCO1 INCO2", (SO1, "000000", "Z030", "EXW", "Springfield"),
                (SO1, "000010", "Z045", "", "")),
    "VBAP": _df("VBELN POSNR MATNR PSTYV ABGRU KWMENG ZMENG VRKME WERKS NETPR KPEIN WAERK VGBEL VGPOS",
                (SO1, "000010", "M1", "TAN", "", "10", "0", "EA", "P100", "2.00", "1", "EUR", SC1, "000010"),
                (SO1, "000020", "M1", "TAN", "", "5", "0", "EA", "P100", "2.00", "1", "EUR", "", ""),
                (SO2, "000010", "M1", "TAN", "", "3", "0", "EA", "P100", "2.00", "1", "EUR", "", ""),
                (SO3, "000010", "M1", "TAN", "01", "8", "0", "EA", "P100", "2.00", "1", "EUR", "", ""),
                (SC1, "000010", "M1", "WK1", "", "0", "100", "EA", "P100", "1.80", "1", "EUR", "", "")),
    "VBUP": _df("VBELN POSNR GBSTA LFSTA", (SO1, "000010", "B", "B"), (SO1, "000020", "C", "C"),
                (SO2, "000010", "C", "C")),
    "VBEP": _df("VBELN POSNR ETENR ETTYP EDATU WMENG BMENG VRKME",
                (SO1, "000010", "0001", "CP", "20270120", "4", "4", "EA"),
                (SO1, "000010", "0002", "CP", "20261210", "6", "6", "EA"),
                (SO1, "000020", "0001", "CP", "20261210", "5", "5", "EA"),
                (SO2, "000010", "0001", "CP", "20261105", "3", "3", "EA")),
    "VBPA": _df("VBELN POSNR PARVW KUNNR", (SO1, "000000", "AG", "C1"), (SO1, "000000", "WE", "C2"),
                (SO2, "000000", "AG", "C1"), (SO1, "000020", "WE", "C1")),
    "LIPS": _df("VBELN POSNR VGBEL VGPOS VGTYP LFIMG VRKME", ("0080000001", "000010", SO1, "000010", "C", "7", "EA"),
                ("0080000001", "000020", SO1, "000020", "C", "5", "EA"),
                ("0080000002", "000010", SO2, "000010", "C", "3", "EA")),
}
CONFIG = {"T161": [{"BSTYP": "F", "BSART": "NB"}, {"BSTYP": "K", "BSART": "MK"}, {"BSTYP": "L", "BSART": "LP"}],
          "TVAK": [{"AUART": "OR", "VBTYP": "C"}, {"AUART": "CQ", "VBTYP": "G"}],
          "T024E": [{"EKORG": "P100"}], "TVKO": [{"VKORG": "S100"}], "T685": [{"KSCHL": "PR00"}, {"KSCHL": "PB00"}],
          "TVAP": [{"PSTYV": "TAN"}, {"PSTYV": "WK1"}]}
KNOWN = {"business_partner.supplier.supplier_id": {"V1"}, "business_partner.customer.customer_id": {"C1", "C2"},
         "material.material.material": {"M1", "M2"}}


def _rows(res: dict, ent: str) -> list[dict]:
    return [r for _, r, _ in res["rows"].get(ent, [])]


# ── names: nothing invented ──────────────────────────────────────────────────


def test_every_canonical_field_names_a_ddic_field_or_says_it_is_derived():
    model = mp.canonical("documents")["tables"]
    for name, t in model.items():
        assert set(t["keys"]) <= set(t["fields"]), name
        for f, spec in t["fields"].items():
            if "sap" not in spec:
                assert spec["description"].startswith("Derived"), (name, f)
                continue
            tb, fl = spec["sap"].split(".")
            assert DDIC.field(tb, fl) is not None, (name, f, spec["sap"])
    for ref, target in mp.canonical("documents")["references"].items():
        t, f = ref.split(".")
        m, mt, mf = target.split(".")
        assert f in model[t]["fields"] and mf in mp.canonical(m)["tables"][mt]["fields"], ref


@pytest.mark.parametrize("release", ["ecc6", "s4hana"])
def test_source_pack_and_target_map_resolve_in_the_ddic(release):
    d, pack = get_dictionary(release), _pack()
    v = mp.validate(pack, mp.source_fields_sap(d, mp.source_tables(pack)), mp.offline_catalogue(pack, release))
    assert v["valid"], v["errors"]
    assert v["counts"]["unknown_target"] == 0
    tmap = mp._target_file("sap_documents")
    for ent, spec in tmap["entities"].items():
        names = set(spec["fields"]) | set(spec.get("values") or {})
        assert names <= set(d.table(ent).fields), (ent, names - set(d.table(ent).fields))
    for key, cc in tmap["config_codes"].items():
        assert d.resolve(key) is not None and d.field(cc["table"], cc["column"]) is not None, key
    for key in tmap["value_maps"]:
        assert d.resolve(key) is not None, key
    ents = set(tmap["entities"])
    assert {x for e in tmap["load_order"] for x in (e["before"], e["after"])} <= ents
    assert set(tmap["together"]) | set(tmap["together"].values()) <= ents
    for rule in pack["derive"]:
        for s in rule["from"]:
            if "config" in s:
                assert d.field(s["config"], s["take"]) and all(d.field(s["config"], c) for c in s["match"].values())
    # every Cockpit object names entities of the map
    assert all(set(o["entities"]) <= ents for o in dm.OBJECTS.values())


# ── open, the SAP way ────────────────────────────────────────────────────────


def test_open_documents_keep_what_is_still_to_deliver():
    c, rep = mp.to_canonical(_pack(), ECC, config=CONFIG)
    assert rep["open"]["cutover_date"] == CUT
    po = c.data["purchase_item"].set_index(["document", "item"])
    # PO1/10: 6+4 scheduled, 6+1 received: 3 open; PO1/20 and PO2 fully received or completed: gone
    assert sorted(po.index) == sorted([(K1, "00010"), (PO1, "00010"), (LA, "00010")])
    assert po.loc[(PO1, "00010"), "open_quantity"] == "3" and po.loc[(PO1, "00010"), "open_value"] == "15"
    assert po.loc[(PO1, "00010"), "delivered_quantity"] == "7" and po.loc[(PO1, "00010"), "invoiced_quantity"] == "5"
    assert po.loc[(K1, "00010"), "open_target_quantity"] == "90" and po.loc[(K1, "00010"), "open_quantity"] == ""
    assert po.loc[(LA, "00010"), "open_quantity"] == "60" and po.loc[(LA, "00010"), "open_value"] == "12"
    assert sorted(c.data["purchase_document"]["document"]) == sorted([PO1, K1, LA])   # K2 expired, PO2 done
    sl = c.data["purchase_schedule_line"]
    assert sorted(zip(sl["document"], sl["schedule_line"], sl["open_quantity"])) == [(PO1, "0002", "3"),
                                                                                      (LA, "0001", "60")]
    assert list(c.data["purchase_account_assignment"]["cost_center"]) == ["CC1"]
    assert rep["open"]["received_not_invoiced"] == 3   # PO1/10 7 vs 5, PO2 3 vs 0, LA 40 vs 0
    so = c.data["sales_item"].set_index(["document", "item"])
    assert sorted(so.index) == [(SO1, "000010"), (SC1, "000010")]
    assert so.loc[(SO1, "000010"), "open_quantity"] == "3" and so.loc[(SO1, "000010"), "delivered_quantity"] == "7"
    assert so.loc[(SC1, "000010"), "open_target_quantity"] == "90"   # SO1/10 called off 10 of 100
    ss = c.data["sales_schedule_line"]
    # 7 delivered taken off in date order: the 2026-12-10 line (6) first, then 1 of the 2027-01-20 line
    assert list(zip(ss["schedule_line"], ss["open_quantity"])) == [("0001", "3")]
    hdr = c.data["sales_document"].set_index("document")
    assert sorted(hdr.index) == sorted([SO1, SC1]) and hdr.loc[SO1, "payment_terms"] == "Z030"
    assert hdr.loc[SO1, "overall_status"] == "B"
    assert sorted(zip(c.data["sales_partner"]["item"], c.data["sales_partner"]["partner_function"])) == \
        [("000000", "AG"), ("000000", "WE")]                   # SO1/20 is closed: its partner goes with it
    assert sorted(c.data["condition_record"]["condition_record"]) == ["0000000101", "0000000103"]
    cr = c.data["condition_record"].set_index("condition_record")
    assert cr.loc["0000000101", "material"] == "M1" and cr.loc["0000000103", "supplier"] == "V1"
    assert list(c.data["source_list"]["seq"]) == ["00001"] and list(c.data["info_record"]["info_record"]) == \
        ["5300000001"]


def test_s4_source_without_vbup_decides_by_quantity():
    src = {k: v for k, v in ECC.items() if k not in ("VBUP", "VBUK")}
    c, rep = mp.to_canonical(_pack(), src, config=CONFIG)
    assert "VBUP" in rep["missing_sources"]
    assert sorted(c.data["sales_item"]["document"]) == sorted([SO1, SC1])


def test_category_derived_from_the_destinations_document_type():
    src = {**ECC, "VBAK": ECC["VBAK"].assign(VBTYP="").iloc[:4]}
    pack = {**_pack(), "maps": [{**m, "where": ""} if m["from"] == "VBAK" else m for m in _pack()["maps"]]}
    c, _ = mp.to_canonical(pack, src, config=CONFIG)
    assert dict(zip(c.data["sales_document"]["document"], c.data["sales_document"]["category"])) == {SO1: "C",
                                                                                                     SC1: "G"}


# ── consistency ──────────────────────────────────────────────────────────────


def test_consistency_passes_on_clean_data_and_names_what_breaks():
    res = dm.apply(_pack(), ECC, config=CONFIG, known=KNOWN)
    got = {r["id"]: r for r in res["report"]["consistency"]}
    # LA is a supplier V9 the move does not hold; everything else is consistent
    assert {k: r["keys"] for k, r in got.items() if r["failed"]} == {"DOC-REF-PURCHASE-DOCUMENT-SUPPLIER": [LA]}
    assert got["DOC-PO-SCHEDULE-SUM"]["checked"] == 3 and got["DOC-SO-ITEM-CURRENCY"]["checked"] == 2
    # without the other models' keys the reference checks say they did not run
    bare = {r["id"]: r for r in dm.consistency(res["canonical"], params={"cutover_date": CUT})}
    assert "not_run" in bare["DOC-REF-SALES-ITEM-MATERIAL"]
    # a template row that breaks the rules: a closed item, another currency, an expired condition, no date
    c = res["canonical"]
    c.data["sales_item"].loc[0, "currency"] = "USD"
    c.data["purchase_schedule_line"].loc[0, "delivery_date"] = ""
    c.data["purchase_item"].loc[c.data["purchase_item"]["document"] == PO1, "open_quantity"] = "0"
    c.data["condition_record"].loc[0, "valid_to"] = "2026-12-31"
    got = {r["id"]: r["failed"] for r in dm.consistency(c, KNOWN, params={"cutover_date": CUT})}
    assert got["DOC-SO-ITEM-CURRENCY"] == 1 and got["DOC-PO-SCHEDULE-DATE"] == 1 and got["DOC-PO-OPEN-QTY"] == 1
    assert got["DOC-PO-SCHEDULE-SUM"] == 1 and got["DOC-COND-EXPIRED"] == 1


def test_known_keys_come_from_the_business_partner_and_material_moves():
    mat = mp.Canonical("material")
    mat.append("material", _df("material", ("M1",)), _df("material", ("source",)))
    bp = mp.Canonical("business_partner")
    bp.append("supplier", _df("supplier_id", ("V1",)), _df("supplier_id", ("source",)))
    known = dm.known_keys(mat, bp)
    assert known == {"material.material.material": {"M1"}, "business_partner.supplier.supplier_id": {"V1"}}


# ── canonical to the destination's rows ──────────────────────────────────────


def test_to_s4_rows_carry_the_open_quantity_and_codes_are_checked():
    pack = _pack()
    res = mp.apply(pack, ECC, cat=mp.offline_catalogue(pack), config=CONFIG)
    ekpo = {(r["EBELN"], r["EBELP"]): r for r in _rows(res, "EKPO")}
    assert ekpo[(PO1, "00010")]["MENGE"] == "3" and ekpo[(K1, "00010")]["KTMNG"] == "93"  # 90 open + PO1's 3 releasing again
    assert ekpo[(PO1, "00010")]["WEPOS"] == "X"
    assert {(r["EBELN"], r["ETENR"], r["MENGE"], r["EINDT"]) for r in _rows(res, "EKET")} == \
        {(PO1, "0002", "3", "20270115"), (LA, "0001", "60", "20270201")}
    assert [r["KWMENG"] for r in _rows(res, "VBAP") if r["VBELN"] == SO1] == ["3"]
    assert [r for r in _rows(res, "VBKD") if r["VBELN"] == SO1] == [
        {"VBELN": SO1, "ZTERM": "Z030", "INCO1": "EXW", "INCO2": "Springfield", "POSNR": "000000"}]
    assert [r["ZMENG"] for r in _rows(res, "VBAP") if r["VBELN"] == SC1] == ["93"]
    assert [r["KNUMH"] for r in _rows(res, "A004")] == ["0000000101"] and "A017" not in res["rows"]
    assert _rows(res, "A018")[0]["LIFNR"] == "V1" and _rows(res, "KONH")[0]["DATBI"] == "99991231"
    assert _rows(res, "KNMT")[0]["UEBTK"] == "X"
    assert res["report"].get("unmapped_target_values", {}) == {}
    # a code the destination does not configure is reported, never changed
    odd = mp.apply(pack, {**ECC, "EKKO": ECC["EKKO"].assign(BSART="ZZNB")}, config=CONFIG)
    assert odd["report"]["unmapped_target_values"]["EKKO.BSART"] == ["ZZNB"]
    assert {r["BSART"] for r in _rows(odd, "EKKO")} == {"ZZNB"}


def test_load_order_after_partner_and_material_then_records_then_documents():
    got = dm.load_order()
    pos = got["order"].index
    assert pos("LFA1") < pos("EINA") < pos("EINE") < pos("EKPO") and pos("MARA") < pos("EINA")
    assert pos("EORD") < pos("EKKO") < pos("EKPO") < pos("EKET") and pos("EKPO") < pos("EKKN")
    assert pos("KONH") < pos("VBAK") < pos("VBAP") < pos("VBEP") and pos("KNMT") < pos("VBAP")
    assert pos("KNVV") < pos("VBAK") and pos("MVKE") < pos("VBAP")
    w = got["wave"]
    assert w["KONP"] == w["A004"] == w["KONH"] and w["VBPA"] == w["VBKD"] == w["VBAK"]
    assert any(e["after"] == "EORD" for c in got["cycles"] for e in c["deferred"])   # agreement-named entries
    alone = dm.load_order(prerequisites=False)["order"]
    assert "LFA1" not in alone and alone.index("EKKO") < alone.index("EKPO")


def test_cockpit_template_prefilled_with_open_documents_only():
    staging = {f"/1LT/DSSYN{n:04d}": [StagingField(f.name, f.key, f.type or "", f.length)
                                      for f in DDIC.table(t).fields.values()]
               for n, t in enumerate(("EKKO", "EKPO", "EKET"), start=1)}
    prefill, report = ct.prefill_rows(_pack(), ECC, CONFIG)
    # the project's Cockpit object: its entities only (documents_move.OBJECTS), paired by field names
    prefill = {e: prefill[e] for e in dm.OBJECTS["purchase_order"]["entities"] if e in prefill}
    assert report["open"]["purchase_item"] == {"rows": 6, "kept": 3}
    data, summary = ct.build(ct.from_staging(staging), DDIC, prefill=prefill, config=CONFIG,
                             marker=ct.marker_of(_pack(), version_id="run-1", migration_object="SYNTHETIC_PO"))
    assert summary["sheets"]["/1LT/DSSYN0002"]["entity"] == "EKPO"
    frames, _ = ct.filled(data)
    ekpo = frames["/1LT/DSSYN0002"]
    got = dict(zip(ekpo["EBELN"], zip(ekpo["MENGE"].astype(str), ekpo["KTMNG"].astype(str))))
    assert got[PO1][0] == "3" and got[LA][0] == "60" and got[K1][1] == "93"


# ── back: the destination's tables to the canonical model, reconciled ────────


def _destination(rows: dict) -> dict[str, pd.DataFrame]:
    """A fake destination: the Cockpit created every staged record as sent (no goods received yet), and an order
    item that names a contract wrote its release documentation (EKAB), as SAP does on creating a release order."""
    out = {ent: pd.DataFrame([r for _, r, _ in recs], dtype=object).fillna("") for ent, recs in rows.items()}
    rel = out["EKPO"][out["EKPO"].get("KONNR", pd.Series("", index=out["EKPO"].index)).fillna("") != ""]
    out["EKAB"] = pd.DataFrame({"KONNR": rel["KONNR"], "KTPNR": rel["KTPNR"], "EBELN": rel["EBELN"],
                                "EBELP": rel["EBELP"], "MENGE": rel["MENGE"], "LOEKZ": ""})
    return out


def test_round_trip_ecc_to_s4_and_back_reconciles():
    pack = _pack()
    res = dm.apply(pack, ECC, cat=mp.offline_catalogue(pack), config=CONFIG, known=KNOWN)
    dest = _destination(res["rows"])
    after, rep = mp.to_canonical(pack, dest, config=CONFIG)
    before = res["canonical"]

    def same(c, table: str, cols: list[str]) -> list:
        return sorted(map(tuple, c.data[table][cols].values.tolist()))

    for table, cols in {"purchase_document": ["document", "category", "document_type", "supplier", "currency"],
                        "purchase_item": ["document", "item", "material", "open_quantity", "open_target_quantity",
                                          "load_target_quantity", "open_value"],
                        "purchase_schedule_line": ["document", "item", "schedule_line", "delivery_date",
                                                   "open_quantity"],
                        "purchase_account_assignment": ["document", "item", "cost_center"],
                        "sales_document": ["document", "category", "sold_to", "currency", "payment_terms"],
                        "sales_item": ["document", "item", "material", "open_quantity", "open_target_quantity",
                                       "load_target_quantity"],
                        "sales_schedule_line": ["document", "item", "schedule_line", "open_quantity"],
                        "sales_partner": ["document", "item", "partner_function", "customer"],
                        "condition_record": ["condition_record", "condition_type", "material", "supplier"],
                        "condition_item": ["condition_record", "rate", "rate_unit"],
                        "info_record_org": ["info_record", "purchasing_org", "net_price", "currency"],
                        "source_list": ["material", "plant", "seq", "supplier"],
                        "customer_material": ["customer", "material", "customer_material"]}.items():
        assert same(after, table, cols) == same(before, table, cols), table
    checks = {r["id"]: r for r in dm.consistency(after, KNOWN | {"business_partner.supplier.supplier_id": {"V1", "V9"}},
                                                  CONFIG, {"cutover_date": CUT})}
    assert not [k for k, r in checks.items() if r["failed"]]
    rec = dm.reconcile(res["rows"], dest)
    assert rec["ok"] and rec["missing"] == {}
    g = {(x["entity"], x["group"]): x["sent"] for x in rec["groups"]}
    assert g[("EKKO", "NB|P100|EUR")] == {"documents": 1.0, "items": 1.0, "open_quantity": 3.0, "open_value": 15.0}
    assert g[("VBAK", "OR|S100|EUR")]["open_value"] == 6.0
    # the destination lost an item and a document: both show
    short = {**dest, "EKPO": dest["EKPO"][dest["EKPO"]["EBELN"] != LA], "VBAK": dest["VBAK"][dest["VBAK"]["VBELN"] != SC1]}
    bad = dm.reconcile(res["rows"], short)
    assert not bad["ok"] and bad["missing"] == {"VBAK": 1}
    assert {(x["entity"], x["group"]): x["diff"] for x in bad["groups"] if x["diff"]} == {
        ("EKKO", "LP|P100|USD"): {"items": -1.0, "open_quantity": -60.0, "open_value": -12.0},
        ("VBAK", "CQ|S100|EUR"): {"documents": -1.0, "items": -1.0}}


def test_undo_plan_is_not_undoable_and_names_how_sap_closes_each_record():
    res = mp.apply(_pack(), ECC, config=CONFIG)
    plan = dm.undo_plan(res["rows"])
    assert plan["items"] == [] and plan["not_undoable"][0]["count"] == sum(len(v) for v in res["rows"].values())
    close = {x["entity"]: x for x in plan["close"]}
    assert "EKPO.LOEKZ" in close["EKPO"]["close"] and "VBAP.ABGRU" in close["VBAP"]["close"]
    assert close["EKET"]["close"] == dm.NOT_CLOSABLE and close["EKPO"]["count"] == 3


class _Conn:
    def __init__(self, tables: dict[str, pd.DataFrame]) -> None:
        self.tables, self.calls = tables, []

    def read_table_full(self, table, fields, key_fields, where=None, max_rows=0, **kw):
        self.calls.append((table, where))
        return self.tables[table][[f for f in fields if f in self.tables[table].columns]]


def test_read_back_reads_the_sent_key_range():
    res = mp.apply(_pack(), ECC, config=CONFIG)
    conn = _Conn(_destination(res["rows"]))
    got = dm.read_back(conn, res["rows"])
    assert ("EKKO", f"EBELN BETWEEN '{PO1}' AND '{LA}'") in conn.calls
    assert len(got["EKPO"]) == 3 and dm.reconcile(res["rows"], got)["ok"]
