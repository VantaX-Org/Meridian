"""Slice M2: the canonical material model, the SAP material pack, the material target map and the round trip
ECC -> canonical -> Migration Cockpit rows and BAPI_MATERIAL_SAVEDATA structures -> back.

Synthetic materials only (made-up numbers, plants and codes); staging table names are synthetic, their fields are
the DDIC bundle's. No system is called."""
from __future__ import annotations

import pandas as pd
import pytest

from api.services.migration import cockpit_templates as ct
from api.services.migration import mapping_packs as mp
from api.services.migration import material_move as mm
from api.services.migration.staging_load import StagingField
from sap import bapi_create as bc
from sap import bapi_writeback as bw
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")


def _pack() -> dict:
    return mp.shipped()["sap_material"]


def _df(cols: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=cols.split(), dtype=object)


def _ecc() -> dict[str, pd.DataFrame]:
    """Two synthetic materials as an ECC extract gives them (bare DDIC column names)."""
    return {
        "MARA": _df("MATNR MTART MBRSH MATKL MEINS BRGEW NTGEW GEWEI XCHPF LVORM",
                    ("000000000000000101", "ZRAW", "M", "G100", "EA", "2.5", "2.0", "KG", "X", ""),
                    ("000000000000000102", "ZFIN", "M", "G200", "KG", "", "", "", "", "")),
        "MAKT": _df("MATNR SPRAS MAKTX", ("000000000000000101", "E", "Synthetic bolt"),
                    ("000000000000000101", "D", "Synthetische Schraube"), ("000000000000000102", "E", "Synthetic oil")),
        "MARM": _df("MATNR MEINH UMREZ UMREN EAN11 NUMTP",
                    ("000000000000000101", "EA", "1", "1", "", ""),
                    ("000000000000000101", "BOX", "12", "1", "4000000000017", "HE")),
        "MEAN": _df("MATNR MEINH LFNUM EAN11 EANTP HPEAN",
                    ("000000000000000101", "BOX", "00002", "4000000000024", "HE", "")),
        "MARC": _df("MATNR WERKS DISMM DISPO EKGRP PLIFZ EISBE XCHPF MTVFP",
                    ("000000000000000101", "P100", "PD", "001", "E01", "10", "5", "X", "02"),
                    ("000000000000000101", "P200", "VB", "002", "E02", "", "", "X", "02"),
                    ("000000000000000102", "P100", "ND", "", "", "", "", "", "")),
        "MARD": _df("MATNR WERKS LGORT LGPBE", ("000000000000000101", "P100", "S001", "A-01-01")),
        "MVKE": _df("MATNR VKORG VTWEG DWERK MTPOS KTGRM",
                    ("000000000000000101", "S100", "10", "P100", "NORM", "01")),
        "MBEW": _df("MATNR BWKEY BWTAR BKLAS VPRSV VERPR STPRS PEINH",
                    ("000000000000000101", "P100", "", "3000", "V", "1.25", "", "1"),
                    ("000000000000000102", "P100", "", "7920", "S", "", "9.50", "1")),
        "MLAN": _df("MATNR ALAND TAXM1", ("000000000000000101", "DE", "1")),
        "MLGN": _df("MATNR LGNUM LTKZA LTKZE", ("000000000000000101", "W01", "FIF", "SHE")),
        "KLAH": _df("CLINT KLART CLASS STATU", ("0000001001", "001", "SYN_FASTENER", "1"),
                    ("0000001002", "022", "SYN_BATCH", "1")),
        "CABN": _df("ATINN ADZHL ATNAM ATFOR ANZST ANZDZ", ("0000000501", "0000", "SYN_LENGTH", "NUM", "5", "1"),
                    ("0000000501", "0001", "SYN_LENGTH_MM", "NUM", "5", "1")),
        "KSSK": _df("OBJEK MAFID KLART CLINT ADZHL STATU LKENZ",
                    ("000000000000000101", "O", "001", "0000001001", "0000", "1", ""),
                    ("000000000000000101", "O", "022", "0000001002", "0000", "1", "")),  # not a material class type
        "AUSP": _df("OBJEK ATINN ATZHL MAFID KLART ADZHL ATWRT ATFLV ATFLB ATAWE LKENZ",
                    ("000000000000000101", "0000000501", "001", "O", "001", "0000", "", "2.5E+01", "", "MM", "")),
    }


def _config() -> dict[str, list[dict]]:
    """The destination's configuration rows (synthetic): ZFIN is not a material type there."""
    return {"T134": [{"MTART": "ZRAW"}], "T001W": [{"WERKS": "P100"}, {"WERKS": "P200"}],
            "T025": [{"BKLAS": "3000"}, {"BKLAS": "7920"}]}


def _rows(res: dict) -> dict[str, list[dict]]:
    return {ent: [r for _, r, _ in recs] for ent, recs in res["rows"].items()}


def _frames(rows: dict[str, list[dict]]) -> dict[str, pd.DataFrame]:
    return {ent: pd.DataFrame(recs, dtype=object).fillna("") for ent, recs in rows.items()}


def _norm(c: mp.Canonical, skip: set[str] = frozenset()) -> dict[str, list[dict]]:
    return {t: sorted(df.drop(columns=[x for x in df.columns if f"{t}.{x}" in skip]).to_dict("records"),
                      key=lambda r: tuple(r.values()))
            for t, df in c.data.items() if len(df)}


# ── the model, the pack, the target map: every name resolves in the DDIC ──


def test_every_canonical_field_names_a_ddic_field():
    model = mp.canonical("material")["tables"]
    assert {"material", "material_description", "material_uom", "material_ean", "material_plant", "material_storage",
            "material_sales", "material_valuation", "material_tax", "material_warehouse", "material_class",
            "material_characteristic", "material_text"} <= set(model)
    for name, t in model.items():
        assert set(t["keys"]) <= set(t["fields"]), name
        for f, spec in t["fields"].items():
            if name == "material_text":
                assert "sap" not in spec  # SAPscript text, a written gap
                continue
            tb, fl = spec["sap"].split(".")
            assert DDIC.field(tb, fl) is not None, (name, f, spec["sap"])


def test_the_pack_reads_only_ddic_names_and_feeds_every_table_but_long_text():
    pack = _pack()
    assert pack["canonical"] == "material" and pack["target"] == "sap_material"
    fields = mp.source_fields_sap(DDIC, mp.source_tables(pack))
    assert set(fields) == set(mp.source_tables(pack))
    v = mp.validate(pack, fields)
    assert v["errors"] == [], v["errors"]
    assert v["canonical_unfed"] == ["material_text"]
    assert pack["value_maps"] == {}  # codes are the customer's: no shipped map


def test_the_target_map_names_only_ddic_fields_and_config_tables():
    tmap = mp._target_file("sap_material")
    for ent, spec in tmap["entities"].items():
        tables = spec.get("ddic") or [ent]
        have = {f for t in tables for f in DDIC.table(t).fields}
        assert set(spec["fields"]) <= have, (ent, set(spec["fields"]) - have)
        assert set(spec["fields"].values()) <= set(mp.model_fields(spec["from"], "material")), ent
    for key, cc in tmap["config_codes"].items():
        ent, _, f = key.partition(".")
        assert DDIC.field(ent, f) is not None and DDIC.field(cc["table"], cc["column"]) is not None, key
    for key in tmap["value_maps"]:
        assert DDIC.field(*key.split(".")) is not None, key
    ends = {x for e in tmap["load_order"] for x in (e["before"], e["after"])}
    assert ends | set(tmap["together"]) | set(tmap["together"].values()) <= set(tmap["entities"])


def test_the_target_map_is_the_inverse_of_the_pack():
    """Each target property is the DDIC field the pack reads the same canonical field from (so the Cockpit and
    BAPI rows read back through the same pack)."""
    tmap, pack = mp._target_file("sap_material"), _pack()
    back = {(m["to"], c): (m["from"], s) for m in pack["maps"] for c, s in m["fields"].items()}
    for ent, spec in tmap["entities"].items():
        if ent in ("KSSK", "AUSP"):
            continue  # names, not the source's internal numbers
        for prop, c in spec["fields"].items():
            assert back[(spec["from"], c)] == (ent, prop), (ent, prop)


# ── load order ──


def test_load_order_basic_before_plant_before_views_and_classification_last():
    o = mm.load_order(ewm=True)
    w, pos = o["wave"], {e: i for i, e in enumerate(o["order"])}
    assert w["MARA"] == w["MAKT"] == w["MARM"] == 1  # descriptions and units with the basic data
    assert pos["MARA"] < pos["MAKT"] < pos["MARC"]
    assert w["MARC"] < w["MARD"] and w["MARC"] < w["MBEW"] and w["MARC"] < w["MVKE"]
    assert w["MEAN"] > w["MARM"] and w["KSSK"] < w["AUSP"]
    assert w[mm.EWM_PRODUCT] > w["MARC"] and o["cycles"] == []


# ── ECC -> canonical -> Cockpit rows and BAPI structures -> back ──


def test_ecc_to_canonical_with_classification_names_and_flags():
    res = mp.apply(_pack(), _ecc())
    c = res["canonical"]
    assert res["report"]["rows"]["material"] == 2 and res["report"]["rows"]["material_plant"] == 3
    m = c.data["material"].set_index("material")
    assert m.loc["000000000000000101", "batch_managed"] == "true" and m.loc["000000000000000102", "batch_managed"] == ""
    cls = c.data["material_class"]
    assert cls[["class_type", "class_name"]].values.tolist() == [["001", "SYN_FASTENER"]]  # 022 is not a material type
    ch = c.data["material_characteristic"]
    assert ch[["char_name", "value_from", "unit"]].values.tolist() == [["SYN_LENGTH_MM", "2.5E+01", "MM"]]
    assert c.prov["material"].loc[0, "material_type"] == "source:MARA.MTART"


def test_canonical_to_target_rows_flags_and_config_codes():
    res = mp.apply(_pack(), _ecc(), config=_config())
    rows = _rows(res)
    mara = {r["MATNR"]: r for r in rows["MARA"]}
    assert mara["000000000000000101"]["XCHPF"] == "X" and "XCHPF" not in mara["000000000000000102"]
    assert {r["WERKS"] for r in rows["MARC"]} == {"P100", "P200"}
    assert rows["KSSK"] == [{"OBJEK": "000000000000000101", "KLART": "001", "CLASS": "SYN_FASTENER"}]
    assert rows["AUSP"][0]["ATNAM"] == "SYN_LENGTH_MM" and "ATINN" not in rows["AUSP"][0]
    # a material type the destination does not have is reported, never replaced
    assert res["report"]["unmapped_target_values"] == {"MARA.MTART": ["ZFIN"]}
    assert mara["000000000000000102"]["MTART"] == "ZFIN"


def _staging() -> dict[str, list[StagingField]]:
    """Synthetic staging tables of a Product migration object: one per structure, fields from the DDIC bundle."""
    out = {}
    for i, t in enumerate(("MARA", "MAKT", "MARM", "MEAN", "MARC", "MARD", "MVKE", "MBEW", "MLAN", "MLGN"), 1):
        out[f"/1LT/DSSYN{i:06d}"] = [StagingField(f.name, f.key, f.type, f.length) for f in DDIC.table(t).fields.values()]
    return out


def test_round_trip_through_the_cockpit_collection_workbook():
    """ECC -> canonical -> target rows -> Cockpit workbook (staging layout) -> read back -> the same pack -> the same
    canonical model (classification aside: the Cockpit resolves class and characteristic names itself)."""
    pack = _pack()
    first = mp.apply(pack, _ecc())
    rows = _rows(first)
    staging = _staging()
    data, summary = ct.build(ct.from_staging(staging), DDIC, prefill={e: r for e, r in rows.items()
                                                                       if e not in ("KSSK", "AUSP")},
                             marker=ct.marker_of(pack, basis="staging", migration_object="SYNTHETIC_PRODUCT"))
    paired = {table: s["entity"] for table, s in summary["sheets"].items()}
    assert sorted(paired.values()) == sorted(e for e in rows if e not in ("KSSK", "AUSP"))
    back = {paired[name]: df for name, df in ct.frames(data).items() if name in paired}
    back = {e: df[(df != "").any(axis=1)] for e, df in back.items()}
    src = {**back, **{k: v for k, v in _ecc().items() if k in ("KLAH", "CABN", "KSSK", "AUSP")}}
    again = mp.apply(pack, src)
    assert _norm(again["canonical"]) == _norm(first["canonical"])


def test_round_trip_through_bapi_material_savedata_structures():
    """ECC -> canonical -> target rows -> BAPI_MATERIAL_SAVEDATA calls -> back to TABLE.FIELD: every field a
    structure carries comes back with its value; every other field is listed for the export with a reason."""
    res = mp.apply(_pack(), _ecc())
    rows = _rows(res)
    texts = [{"material": "000000000000000101", "text_id": "GRUN", "language": "E", "text": "x" * 140 + "\nend"}]
    calls = bc.material_calls(rows, texts)
    one = calls["000000000000000101"]
    assert one["problems"] == []
    views = [v for v, _ in one["calls"]]
    assert views == ["basic", "MARC", "MARC", "MARD", "MVKE", "MBEW", "MEAN"]
    basic = one["calls"][0][1]
    assert basic["HEADDATA"] == {"MATERIAL": "000000000000000101", "MATL_TYPE": "ZRAW", "IND_SECTOR": "M",
                                 "BASIC_VIEW": "X"}
    assert sorted(r["LANGU"] for r in basic["MATERIALDESCRIPTION"]) == ["D", "E"]
    assert {r["ALT_UNIT"]: (r.get("NUMERATOR"), r.get("DENOMINATR")) for r in basic["UNITSOFMEASURE"]} == \
        {"BOX": ("12", "1"), "EA": ("1", "1")}
    assert [len(r["TEXT_LINE"]) for r in basic["MATERIALLONGTEXT"]] == [132, 8, 3]
    plant = one["calls"][1][1]
    assert plant["PLANTDATA"]["PLANT"] == "P100" and plant["PLANTDATAX"]["MRP_TYPE"] == "X"
    assert plant["HEADDATA"]["MRP_VIEW"] == "X"
    assert one["calls"][3][1]["STORAGELOCATIONDATA"] == {"PLANT": "P100", "STGE_LOC": "S001", "STGE_BIN": "A-01-01"}
    reasons = {e["field"].split(".")[0] for e in one["export"]}
    assert {"MLAN", "MLGN", "KSSK", "AUSP"} <= reasons
    # back: each structure field to its DDIC field
    inv = {(t.param, t.field): f for f, t in bw.MATERIAL.fields.items()}
    carried = {f"{e}.{k}": v for e, recs in rows.items() for r in recs if r.get("MATNR") == "000000000000000101"
               for k, v in r.items() if f"{e}.{k}" in bw.MATERIAL.fields}
    flat = {}
    for _, params in one["calls"]:
        for p, v in params.items():
            for rec in v if isinstance(v, list) else [v] if isinstance(v, dict) else []:
                for sf, val in rec.items():
                    if (p, sf) in inv:
                        flat.setdefault(inv[(p, sf)], set()).add(val)
    for f, v in carried.items():
        assert v in flat.get(f, set()), f
    exported = {e["field"] for e in one["export"]}
    for e, recs in rows.items():
        for r in recs:
            if r.get("MATNR") != "000000000000000101":
                continue
            for k in r:
                f = f"{e}.{k}"
                assert f in bw.MATERIAL.fields or f in exported or f in bc.MATERIAL_KEYS or f in (
                    "MARA.MATNR", "MARA.MTART", "MARA.MBRSH") or k == "MATNR", f


def test_a_material_without_the_create_header_is_a_problem_not_a_call():
    rows = {"MARA": [{"MATNR": "000000000000000109", "MTART": "ZRAW"}]}
    got = bc.material_calls(rows)["000000000000000109"]
    assert got["calls"] == [] and any("MARA.MBRSH" in p for p in got["problems"])


# ── cross-view consistency ──


def test_consistency_finds_the_cross_view_breaks():
    src = _ecc()
    src["MARD"] = _df("MATNR WERKS LGORT LGPBE", ("000000000000000101", "P900", "S001", "B-01"))  # plant not extended
    src["MVKE"] = _df("MATNR VKORG VTWEG DWERK", ("000000000000000102", "S100", "10", "P200"))
    src["MBEW"] = _df("MATNR BWKEY BWTAR BKLAS", ("000000000000000102", "P300", "", "7920"))
    src["MARM"] = _df("MATNR MEINH UMREZ UMREN", ("000000000000000101", "BOX", "12", "1"),
                      ("000000000000000101", "PAL", "", "0"))
    src["MAKT"] = src["MAKT"][src["MAKT"]["MATNR"] != "000000000000000102"]
    src["MARC"] = pd.concat([src["MARC"], _df("MATNR WERKS DISMM", ("000000000000000199", "P100", "PD"))])
    src["KSSK"] = src["KSSK"].iloc[0:0]
    c = mp.apply(_pack(), src)["canonical"]
    got = {(f["check"], tuple(f["key"])) for f in mm.consistency(c, {"valuation_level": "plant"})}
    assert got == {
        ("view_without_material", ("000000000000000199",)),
        ("storage_without_plant", ("000000000000000101", "P900")),
        ("delivering_plant_not_extended", ("000000000000000102", "P200")),
        ("valuation_without_plant", ("000000000000000102", "P300")),
        ("base_unit_missing", ("000000000000000101", "EA")),
        ("conversion_missing", ("000000000000000101", "PAL")),
        ("no_description", ("000000000000000102",)),
        ("value_without_class", ("000000000000000101", "001")),
    }
    assert mm.consistency(mp.apply(_pack(), _ecc())["canonical"]) == []


# ── S/4HANA Cloud: a written gap, a project pack still validates against the canonical model ──


def test_s4_cloud_ships_no_product_names_and_a_project_pack_is_checked():
    assert mp._target_file("s4hana_cloud")["entities"] == {}
    pack = {**_pack(), "target": "s4hana_cloud", "targets": {"SyntheticSet": {"from": "material",
                                                                             "fields": {"X": "no_such_field"}}}}
    v = mp.validate(pack)
    assert [e["name"] for e in v["errors"]] == ["material.no_such_field"]


@pytest.mark.parametrize("pid", ["generic_hr_csv", "sap_hcm_infotypes", "sf_to_sf", "spreadsheet_sf_import"])
def test_hr_packs_keep_the_hr_model(pid):
    assert mp.model_of(mp.shipped()[pid]) == "hr"
