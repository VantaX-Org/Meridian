"""Slice M5: the canonical operations model (plant maintenance, production planning, quality management, project
system), the SAP operations pack, the operations target map, the cutover checks, the round trip ECC -> canonical ->
Migration Cockpit rows -> back, and the read-back.

Synthetic data only (made-up plants, equipment, materials, work centres and projects); staging table names are
synthetic, their fields are the DDIC bundle's. No system is called: the RFC reads are a fake."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from api.services.migration import cockpit_templates as ct
from api.services.migration import mapping_packs as mp
from api.services.migration import operations_move as om
from api.services.migration.staging_load import StagingField
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")
P, WC_ID, FG, RM = "P100", "10000001", "SYN-FG", "SYN-RM"
EQ1, EQ2, FL1, FL2 = "10000000", "10000001", "SYN-01", "SYN-01-A"
MATERIALS = [FG, RM]


def _pack() -> dict:
    return mp.shipped()["sap_operations"]


def _df(cols: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=cols.split(), dtype=object)


def _ecc() -> dict[str, pd.DataFrame]:
    """A synthetic plant as an ECC extract gives it (bare DDIC column names)."""
    return {
        "CRHD": _df("OBJTY OBJID ARBPL WERKS VERWE BEGDA ENDDA VERAN STEUS LVORM",
                    ("A", WC_ID, "SYNWC1", P, "0005", "20200101", "99991231", "001", "PM01", ""),
                    ("FH", "20000001", "SYNPRT", P, "", "20200101", "99991231", "", "", "")),  # a PRT: not read
        "CRTX": _df("OBJTY OBJID SPRAS KTEXT", ("A", WC_ID, "E", "Synthetic workshop")),
        "CRCO": _df("OBJTY OBJID LASET ENDDA LANUM BEGDA KOKRS KOSTL LSTAR",
                    ("A", WC_ID, "1", "99991231", "0001", "20200101", "SC01", "CC01", "SYNLAB")),
        "IFLOT": _df("TPLNR FLTYP TPLKZ TPLMA IWERK LGWID IEQUI EINZL ILOAN OBJNR DATAB",
                     (FL1, "M", "SYN", "", P, WC_ID, "", "", "000000000001", "IFSYN01", "20200101"),
                     (FL2, "M", "SYN", FL1, P, WC_ID, "X", "X", "000000000002", "IFSYN01A", "20200101")),
        "IFLOTX": _df("TPLNR SPRAS PLTXT", (FL1, "E", "Synthetic plant area"), (FL2, "E", "Synthetic line")),
        "ILOA": _df("ILOAN TPLNR SWERK KOSTL BUKRS", ("000000000001", FL1, P, "CC01", "S100"),
                    ("000000000002", FL2, P, "CC01", "S100"), ("000000000003", FL2, P, "CC01", "S100")),
        "EQUI": _df("EQUNR EQTYP EQART OBJNR HERST INBDT", (EQ1, "M", "SYNPUMP", "IE10000000", "Synthetic works", "20240101"),
                    (EQ2, "M", "SYNMOTOR", "IE10000001", "", "00000000")),
        "EQKT": _df("EQUNR SPRAS EQKTX", (EQ1, "E", "Synthetic pump"), (EQ2, "E", "Synthetic motor")),
        "EQUZ": _df("EQUNR DATBI EQLFN DATAB IWERK GEWRK HEQUI ILOAN",
                    (EQ1, "99991231", "001", "20240101", P, WC_ID, "", "000000000003"),
                    (EQ2, "99991231", "001", "20240101", P, "", EQ1, "")),
        "IMPTT": _df("POINT MPOBJ PSORT PTTXT ATINN MRNGU INDCT PYEAR CODGR",
                     ("000000000001", "IE10000000", "1", "Operating hours", "0000000123", "H", "X", "4000", "")),
        "MAST": _df("MATNR WERKS STLAN STLNR STLAL", (FG, P, "1", "00000001", "01")),
        "EQST": _df("EQUNR WERKS STLAN STLNR STLAL", (EQ1, P, "4", "00000002", "01")),
        "STKO": _df("STLTY STLNR STLAL STKOZ DATUV BMENG BMEIN LOEKZ",
                    ("M", "00000001", "01", "00000001", "20240101", "1", "EA", ""),
                    ("E", "00000002", "01", "00000001", "20240101", "1", "EA", "")),
        "STPO": _df("STLTY STLNR STLKN STPOZ DATUV POSNR POSTP IDNRK MENGE MEINS SANKA LKENZ",
                    ("M", "00000001", "00000001", "00000001", "20240101", "0010", "L", RM, "2", "EA", "X", ""),
                    ("E", "00000002", "00000001", "00000001", "20240101", "0010", "L", RM, "1", "EA", "", "")),
        "STAS": _df("STLTY STLNR STLAL STLKN STASZ DATUV LKENZ",
                    ("M", "00000001", "01", "00000001", "00000001", "20240101", ""),
                    ("E", "00000002", "01", "00000001", "00000001", "20240101", "")),
        "PLKO": _df("PLNTY PLNNR PLNAL ZAEHL DATUV KTEXT WERKS VERWE STATU ARBID LOEKZ",
                    ("N", "SYNR1", "01", "00000001", "20240201", "Old text", P, "1", "4", "", ""),
                    ("N", "SYNR1", "01", "00000002", "20240301", "Synthetic routing", P, "1", "4", "", ""),
                    ("E", "SYNE1", "01", "00000001", "20240101", "Synthetic pump service", P, "4", "4", WC_ID, ""),
                    ("Q", "SYNQ1", "01", "00000001", "20240101", "Synthetic inspection", P, "5", "4", "", ""),
                    ("A", "SYNA9", "01", "00000001", "20240101", "Deleted list", P, "4", "4", "", "X")),
        "PLAS": _df("PLNTY PLNNR PLNAL PLNFL PLNKN ZAEHL LOEKZ",
                    ("N", "SYNR1", "01", "000000", "00000001", "00000001", ""),
                    ("E", "SYNE1", "01", "000000", "00000001", "00000001", ""),
                    ("Q", "SYNQ1", "01", "000000", "00000001", "00000001", "")),
        "PLPO": _df("PLNTY PLNNR PLNKN ZAEHL VORNR STEUS ARBID WERKS LTXA1 VGW01 VGE01 LAR01 LOEKZ",
                    ("N", "SYNR1", "00000001", "00000001", "0010", "PP01", WC_ID, P, "Assemble", "10", "MIN", "SYNLAB", ""),
                    ("E", "SYNE1", "00000001", "00000001", "0010", "PM01", WC_ID, P, "Inspect seal", "", "", "", ""),
                    ("Q", "SYNQ1", "00000001", "00000001", "0010", "QM01", WC_ID, P, "Measure", "", "", "", "")),
        "MAPL": _df("MATNR WERKS PLNTY PLNNR PLNAL ZKRIZ ZAEHL DATUV LOEKZ",
                    (FG, P, "N", "SYNR1", "01", "00000001", "00000001", "20240201", ""),
                    (FG, P, "Q", "SYNQ1", "01", "00000001", "00000001", "20240101", "")),
        "PLMK": _df("PLNTY PLNNR PLNKN KZEINSTELL MERKNR ZAEHL VERWMERKM QPMK_ZAEHL MKVERSION PMETHODE QMTB_WERKS "
                    "PMTVERSION KURZTEXT LOEKZ",
                    ("Q", "SYNQ1", "00000001", "", "0010", "00000001", "SYNMIC", P, "000001", "SYNMTH", P, "000001",
                     "Diameter", "")),
        "QMTB": _df("WERKS PMTNR VERSION GUELTIGAB SORTFELD", (P, "SYNMTH", "000001", "20240101", "GAUGE")),
        "QPMK": _df("ZAEHLER MKMNR VERSION GUELTIGAB STEUERKZ STELLEN MASSEINHSW",
                    (P, "SYNMIC", "000001", "20240101", "X", "2", "MM")),
        "QPMT": _df("ZAEHLER MKMNR VERSION SPRACHE KURZTEXT", (P, "SYNMIC", "000001", "E", "Diameter")),
        "MKAL": _df("MATNR WERKS VERID TEXT1 ADATU BDATU STLAL STLAN PLNTY PLNNR ALNAL",
                    (FG, P, "0001", "Synthetic version", "20240301", "99991231", "01", "1", "N", "SYNR1", "01")),
        "MPLA": _df("WARPL WPTXT STRAT ANDOR", ("SYNPLAN1", "Synthetic pump plan", "", "")),
        "MMPT": _df("WARPL NUMMER ZYKL1 ZEIEH POINT", ("SYNPLAN1", "001", "500", "H", "000000000001")),
        "MPOS": _df("WAPOS WARPL PSTXT EQUNR PLNTY PLNNR PLNAL GEWRK IWERK ILOAN",
                    ("SYNITEM1", "SYNPLAN1", "Pump service", EQ1, "E", "SYNE1", "01", WC_ID, P, "000000000003")),
        "QINF": _df("MATNR ZAEHL LIEFERANT WERK FREI_DAT LOEKZ", (RM, "00000001", "V001", P, "20271231", "")),
        "PROJ": _df("PSPNR PSPID POST1 PROFL VBUKR PRCTR", ("00000001", "SYN.P1", "Synthetic project", "SYN0001",
                                                           "S100", "PC01")),
        "PRPS": _df("PSPNR POSID POST1 PSPHI STUFE PBUKR BELKZ",
                    ("00000010", "SYN.P1.1", "Phase 1", "00000001", "1", "S100", ""),
                    ("00000011", "SYN.P1.1.1", "Work package", "00000001", "2", "S100", "X")),
        "PRHI": _df("POSNR PSPHI UP DOWN LEFT RIGHT", ("00000010", "00000001", "00000000", "00000011", "00000000",
                                                       "00000000"),
                    ("00000011", "00000001", "00000010", "00000000", "00000000", "00000000")),
    }


def _templates() -> dict[str, pd.DataFrame]:
    """What the pack cannot read (EAPL/TAPL, QMTT): from the project's template."""
    return {"task_list_object": _df("task_list_type group equipment", ("E", "SYNE1", EQ1)),
            "inspection_method_text": _df("plant method version language text", (P, "SYNMTH", "000001", "E", "Gauge"))}


def _rows(res: dict) -> dict[str, list[dict]]:
    return {ent: [r for _, r, _ in recs] for ent, recs in res["rows"].items()}


def _norm(c: mp.Canonical) -> dict[str, list[dict]]:
    return {t: sorted(df.to_dict("records"), key=lambda r: tuple(r.values())) for t, df in c.data.items() if len(df)}


# ── the model, the pack, the target map: every name resolves in the DDIC ──


def test_every_canonical_field_names_a_ddic_field():
    model = mp.canonical("operations")["tables"]
    assert {"functional_location", "equipment", "measuring_point", "maintenance_plan", "maintenance_item",
            "task_list_header", "task_list_operation", "bom_header", "bom_item", "work_centre", "production_version",
            "inspection_method", "master_inspection_characteristic", "qm_info_record", "project", "wbs_element",
            "wbs_hierarchy"} <= set(model)
    for name, t in model.items():
        assert set(t["keys"]) <= set(t["fields"]), name
        for f, spec in t["fields"].items():
            if name in ("task_list_object", "inspection_method_text"):
                assert "sap" not in spec  # EAPL/TAPL and QMTT are not in the bundle: written gaps
                continue
            tb, fl = spec["sap"].split(".")
            assert DDIC.field(tb, fl) is not None, (name, f, spec["sap"])


def test_the_brief_s_tables_are_in_the_bundle_and_the_missing_ones_are_written_gaps():
    used = {s["sap"].split(".")[0] for t in mp.canonical("operations")["tables"].values()
            for s in t["fields"].values() if "sap" in s}
    assert {"IFLOT", "IFLOTX", "EQUI", "EQKT", "EQUZ", "ILOA", "MPLA", "MPOS", "PLKO", "PLPO", "PLAS", "IMPTT",
            "STKO", "STPO", "MAST", "CRHD", "CRTX", "MKAL", "QPMK", "QMTB", "QINF", "PROJ", "PRPS", "PRHI"} <= used
    for t in ("EAPL", "TAPL", "QMTT", "QPMZ", "PRTE", "TCJ41", "TPST"):
        assert DDIC.table(t) is None, t
    gaps = " ".join(om.GAPS.values())
    assert all(t in gaps for t in ("EAPL", "TAPL", "QMTT", "QPMZ", "PRTE", "TCJ41", "TPST"))


def test_the_pack_reads_only_ddic_names_and_feeds_every_table_but_the_two_gaps():
    pack = _pack()
    assert pack["canonical"] == "operations" and pack["target"] == "sap_operations"
    fields = mp.source_fields_sap(DDIC, mp.source_tables(pack))
    assert set(fields) == set(mp.source_tables(pack))
    v = mp.validate(pack, fields)
    assert v["errors"] == [], v["errors"]
    assert v["canonical_unfed"] == ["inspection_method_text", "task_list_object"]
    assert pack["value_maps"] == {}  # codes are the customer's: no shipped map


def test_the_target_map_names_only_ddic_fields_and_config_tables():
    tmap = mp._target_file("sap_operations")
    for ent, spec in tmap["entities"].items():
        tables = spec.get("ddic") or [ent]
        have = {f for t in tables for f in DDIC.table(t).fields}
        assert set(spec["fields"]) <= have, (ent, set(spec["fields"]) - have)
        assert set(spec["fields"].values()) <= set(mp.model_fields(spec["from"], "operations")), ent
    for key, cc in tmap["config_codes"].items():
        ent, _, f = key.partition(".")
        assert DDIC.field(ent, f) is not None and DDIC.field(cc["table"], cc["column"]) is not None, key
    for key in tmap["value_maps"]:
        assert DDIC.field(*key.split(".")) is not None, key
    assert tmap["catalogue"] == "ddic"
    ends = {x for e in tmap["load_order"] for x in (e["before"], e["after"])}
    assert ends | set(tmap["together"]) | set(tmap["together"].values()) <= set(tmap["entities"])


def test_config_codes_cover_the_brief_s_code_families():
    cc = mp._target_file("sap_operations")["config_codes"]
    assert {"EQUI.EQTYP": "T370T", "IFLOT.FLTYP": "T370F", "EQUZ.IWERK": "T399I", "MAST.STLAN": "T416",
            "CRHD.VERWE": "TC30", "PLKO.PLNTY": "TCA01"}.items() <= {k: v["table"] for k, v in cc.items()}.items()
    assert "PROJ.PROFL" not in cc and "project_profile" in om.GAPS  # TCJ41 is not in the bundle


def test_the_target_map_is_the_inverse_of_the_pack():
    tmap, pack = mp._target_file("sap_operations"), _pack()
    back = {(m["to"], c): (m["from"], s) for m in pack["maps"] for c, s in m["fields"].items()}
    derived = {r["set"] for r in pack["derive"]}
    for ent, spec in tmap["entities"].items():
        for prop, c in spec["fields"].items():
            if f"{spec['from']}.{c}" in derived:
                assert spec.get("ddic"), (ent, prop)  # a name the entity's own table holds only as a number
                continue
            assert back[(spec["from"], c)] == (ent, prop), (ent, prop)


def test_the_pack_validates_against_the_offline_ddic_catalogue_but_the_named_links():
    pack = _pack()
    cat = mp.offline_catalogue(pack)
    assert cat is not None and {"IFLOT", "EQUI", "STPO", "PLPO", "PRPS"} <= set(cat["sets"])
    v = mp.validate(pack, mp.source_fields_sap(DDIC, mp.source_tables(pack)), cat)
    # offline_catalogue reads the entity's own table: the names a `ddic` table holds are unknown to it
    assert sorted(i["name"] for i in v["errors"]) == sorted(
        ["IFLOT.ARBPL", "EQUZ.ARBPL", "IMPTT.EQUNR", "IMPTT.TPLNR", "MPOS.TPLNR", "MPOS.ARBPL", "PLKO.ARBPL",
         "PLPO.ARBPL", "PRPS.PSPID"])


# ── load order ──


def test_load_order_work_centres_locations_equipment_then_lists_plans_and_projects():
    o = om.load_order(external=True)
    w = o["wave"]
    assert w["CRHD"] < w["IFLOT"] < w["EQUI"] < w["IMPTT"]
    assert w["IFLOTX"] == w["ILOA"] == w["IFLOT"] and w["EQUZ"] == w["EQKT"] == w["EQUI"]
    assert w["material:MARC"] < w["MAST"] == w["STKO"] == w["STPO"] < w["PLKO"] < w["MKAL"]
    assert w["CRHD"] < w["PLKO"] == w["PLPO"] and w["EQUI"] < w["EQST"]
    assert w["QMTB"] < w["QPMK"] < w["PLKO"]
    assert max(w["PLKO"], w["EQUI"], w["IMPTT"]) < w["MPLA"] == w["MPOS"]
    assert w["finance:CEPC"] < w["PROJ"] < w["PRPS"] == w["PRHI"]
    assert w["finance:CSKS"] < w["CRHD"] and w["bp:supplier"] < w["QINF"]
    # the functional location and equipment name each other ([MO] p.90, p.103): the reverse edge is deferred
    assert [(e["before"], e["after"]) for e in o["deferred"]] == [("EQUI", "IFLOT")]


# ── ECC -> canonical -> target rows ──


def test_ecc_to_canonical_keeps_the_last_change_state_and_derives_the_names():
    c = mp.apply(_pack(), _ecc(), templates=_templates())["canonical"]
    d = c.data
    hdr = d["task_list_header"].set_index(["task_list_type", "group"])
    assert hdr.loc[("N", "SYNR1"), "description"] == "Synthetic routing" and ("A", "SYNA9") not in hdr.index
    assert list(d["work_centre"]["work_centre"]) == ["SYNWC1"]  # the PRT row is not a work centre
    seg = d["equipment_time_segment"].set_index("equipment")
    assert seg.loc[EQ1, "functional_location"] == FL2 and seg.loc[EQ1, "work_centre"] == "SYNWC1"
    assert d["measuring_point"].loc[0, "equipment"] == EQ1 and d["measuring_point"].loc[0, "counter"] == "true"
    assert set(d["bom_item"]["alternative"]) == {"01"}
    wbs = d["wbs_element"].set_index("wbs")
    assert wbs.loc["SYN.P1.1.1", "parent_wbs"] == "SYN.P1.1" and wbs.loc["SYN.P1.1", "parent_wbs"] == ""
    assert set(wbs["project"]) == {"SYN.P1"}
    assert d["task_list_operation"].set_index("task_list_type").loc["N", "work_centre"] == "SYNWC1"
    assert d["maintenance_item"].loc[0, "functional_location"] == FL2


def test_canonical_to_target_rows_flags_names_and_config_codes():
    config = {"T370T": [{"EQTYP": "M"}], "T416": [{"STLAN": "1"}], "TCA01": [{"PLNTY": t} for t in "ENQ"]}
    res = mp.apply(_pack(), _ecc(), templates=_templates(), config=config)
    rows = _rows(res)
    assert rows["IFLOT"][1]["IEQUI"] == "X" and rows["IFLOT"][1]["ARBPL"] == "SYNWC1"
    assert rows["IMPTT"][0]["EQUNR"] == EQ1 and rows["IMPTT"][0]["INDCT"] == "X"
    assert {r["PSPID"] for r in rows["PRPS"]} == {"SYN.P1"} and rows["PRPS"][1]["BELKZ"] == "X"
    assert rows["PLPO"][0]["ARBPL"] == "SYNWC1" and rows["PLPO"][0]["ARBID"] == WC_ID
    assert rows["STKO"][0]["DATUV"] == "20240101"
    # codes the destination does not have are reported, never replaced
    got = res["report"]["unmapped_target_values"]
    assert got == {"EQST.STLAN": ["4"]}  # only the configuration tables given are checked


def test_wbs_rows_superior_first():
    rows = om.wbs_order({"PRPS": [{"POSID": "B", "STUFE": "2"}, {"POSID": "A", "STUFE": "1"}], "PROJ": [{}]})
    assert [r["POSID"] for r in rows["PRPS"]] == ["A", "B"] and rows["PROJ"] == [{}]


# ── round trip through the Cockpit collection workbook ──


def _staging(entities: list[str]) -> dict[str, list[StagingField]]:
    """Synthetic staging tables, one per structure, fields from the DDIC bundle."""
    return {f"/1LT/DSSYN{i:06d}": [StagingField(f.name, f.key, f.type, f.length)
                                   for f in DDIC.table(t).fields.values()]
            for i, t in enumerate(entities, 1)}


def test_round_trip_through_the_cockpit_collection_workbook():
    """ECC -> canonical -> target rows -> Cockpit workbook (staging layout) -> read back -> the same pack -> the same
    canonical model (the names a `ddic` table holds are dropped by the staging layout and derived again)."""
    pack = _pack()
    first = mp.apply(pack, _ecc())
    rows = _rows(first)
    ents = list(rows)
    data, summary = ct.build(ct.from_staging(_staging(ents)), DDIC, prefill={e: rows[e] for e in ents},
                             marker=ct.marker_of(pack, basis="staging", migration_object="SYNTHETIC_OPERATIONS"))
    paired = {table: s["entity"] for table, s in summary["sheets"].items()}
    assert sorted(paired.values()) == sorted(ents)
    back = {paired[name]: df for name, df in ct.frames(data).items() if name in paired}
    back = {e: df[(df != "").any(axis=1)] for e, df in back.items()}
    again = mp.apply(pack, back)
    assert _norm(again["canonical"]) == _norm(first["canonical"])


# ── cutover consistency ──


def test_a_clean_synthetic_cutover_has_no_findings():
    c = mp.apply(_pack(), _ecc(), templates=_templates())["canonical"]
    assert om.consistency(c, {"materials": MATERIALS}) == []


def test_consistency_finds_the_cutover_breaks():
    src = _ecc()
    src["IFLOT"].loc[0, "TPLMA"] = FL2  # FL1 <-> FL2: a cycle
    src["IFLOT"].loc[1, "IEQUI"] = ""  # installation not allowed where EQ1 is installed
    src["EQUZ"].loc[1, "HEQUI"] = "99999999"  # a superordinate equipment nowhere
    src["IMPTT"].loc[0, ["PYEAR", "ATINN"]] = ["", ""]  # a counter without counter data, no characteristic
    src["STPO"] = pd.concat([src["STPO"], _df("STLTY STLNR STLKN STPOZ DATUV POSNR POSTP IDNRK MENGE MEINS",
                                              ("M", "00000001", "00000002", "00000001", "20240101", "0020", "K",
                                               "SYN-XX", "1", "EA"))])  # class item, not a material
    src["STAS"] = pd.concat([src["STAS"], _df("STLTY STLNR STLAL STLKN STASZ DATUV",
                                              ("M", "00000001", "01", "00000002", "00000001", "20240101"))])
    src["MAST"] = pd.concat([src["MAST"], _df("MATNR WERKS STLAN STLNR STLAL", (FG, P, "1", "00000003", "02"))])
    src["PLKO"].loc[1, "DATUV"] = "20231201"  # the routing before its BOM
    src["PLPO"].loc[0, "ARBID"] = "10009999"  # a work centre nowhere
    src["PLMK"].loc[0, "VERWMERKM"] = "NOMIC"
    src["MAPL"] = src["MAPL"].iloc[0:1]  # the inspection plan loses its material
    src["QPMT"] = src["QPMT"].iloc[0:0]
    src["CRCO"] = src["CRCO"].iloc[0:0]
    src["MKAL"].loc[0, "STLAL"] = "03"
    src["MPLA"].loc[0, "ANDOR"] = "1"
    src["MMPT"].loc[0, "POINT"] = "000000000099"
    src["MPOS"].loc[0, "PLNNR"] = "SYNE9"
    src["PRPS"].loc[1, "STUFE"] = "3"
    src["PRPS"] = pd.concat([src["PRPS"], _df("PSPNR POSID PSPHI STUFE", ("00000012", "SYN.P2.1", "00000002", "2"))])
    tpl = _templates()
    tpl.pop("task_list_object")
    c = mp.apply(_pack(), src, templates=tpl)["canonical"]
    got = {(f["check"], tuple(f["key"])) for f in om.consistency(c, {"materials": MATERIALS})}
    assert got == {
        ("hierarchy_cycle", (FL1,)),
        ("hierarchy_cycle", (FL2,)),
        ("installation_not_allowed", (EQ1, "9999-12-31", "001")),
        ("superior_missing", (EQ2, "9999-12-31", "001")),
        ("counter_data_missing", ("000000000001",)),
        ("measuring_point_result_missing", ("000000000001",)),
        ("bom_item_category_unsupported", ("M", "00000001", "00000002")),
        ("bom_component_not_material", ("M", "00000001", "00000002")),
        ("bom_alternatives", (FG, P, "1")),
        ("bom_header_missing", (FG, P, "1", "02")),
        ("routing_before_bom", (FG, P, "N", "SYNR1", "01")),
        ("work_centre_missing", ("N", "SYNR1", "00000001")),
        ("inspection_mic_missing", ("Q", "SYNQ1", "00000001", "0010")),
        ("task_list_without_material", ("Q", "SYNQ1", "01")),
        ("task_list_object_missing", ("E", "SYNE1", "01")),
        ("short_text_missing", (P, "SYNMIC", "000001")),
        ("work_centre_cost_centre_missing", (WC_ID,)),
        ("production_version_bom_missing", (FG, P, "0001")),
        ("multiple_counter_plan", ("SYNPLAN1",)),
        ("performance_counter_missing", ("SYNPLAN1", "001")),
        ("maintenance_item_task_list_missing", ("SYNITEM1",)),
        ("wbs_level_inconsistent", ("SYN.P1.1.1",)),
        ("wbs_project_missing", ("SYN.P2.1",)),
        ("wbs_orphan", ("SYN.P2.1",)),
    }


def test_the_destination_s_rows_satisfy_the_references():
    src = _ecc()
    src["PLPO"].loc[0, "ARBID"] = ""
    c = mp.apply(_pack(), src, templates=_templates())["canonical"]
    c.data["task_list_operation"].loc[0, "work_centre"] = "SYNWC9"  # named by the template, in the destination
    config = {"CRHD": [{"ARBPL": "SYNWC9"}], "MARA": [{"MATNR": FG}, {"MATNR": RM}]}
    assert om.consistency(c, config=config) == []
    assert {f["check"] for f in om.consistency(c, config={"MARA": [{"MATNR": FG}]})} == {"bom_component_not_material",
                                                                                          "info_record_material_missing",
                                                                                          "work_centre_missing"}


def test_bom_explosion_cycle():
    src = _ecc()
    src["MAST"] = pd.concat([src["MAST"], _df("MATNR WERKS STLAN STLNR STLAL", (RM, P, "1", "00000009", "01"))])
    src["STKO"] = pd.concat([src["STKO"], _df("STLTY STLNR STLAL DATUV BMENG", ("M", "00000009", "01", "20240101",
                                                                                  "1"))])
    src["STPO"] = pd.concat([src["STPO"], _df("STLTY STLNR STLKN POSTP IDNRK MENGE",
                                              ("M", "00000009", "00000001", "L", FG, "1"))])
    src["STAS"] = pd.concat([src["STAS"], _df("STLTY STLNR STLAL STLKN", ("M", "00000009", "01", "00000001"))])
    c = mp.apply(_pack(), src, templates=_templates())["canonical"]
    got = {(f["check"], tuple(f["key"])) for f in om.consistency(c, {"materials": MATERIALS})}
    assert got == {("hierarchy_cycle", (FG,)), ("hierarchy_cycle", (RM,))}


# ── read-back ──


class _FakeRfc:
    """RFC_READ_TABLE stand-in: serves frames per table and records each read (table, where)."""

    def __init__(self, tables: dict[str, pd.DataFrame]) -> None:
        self.tables, self.reads = tables, []

    def read_table_full(self, table, fields, key_fields, where=None, max_rows=0, **kw):
        self.reads.append((table, where))
        if table == "QINF":
            raise RuntimeError("no authorisation")
        df = self.tables.get(table, pd.DataFrame(columns=fields))
        return df[[f for f in fields if f in df.columns]]


def test_reconcile_masters_by_external_key_and_nothing_is_undoable():
    rows = _rows(mp.apply(_pack(), _ecc(), templates=_templates()))
    target = {e: pd.DataFrame(rows[e], dtype=object).fillna("") for e in om.MATCH if e in rows}
    target["EQUI"].loc[0, "HERST"] = "Someone else"
    target["CRHD"]["OBJID"] = "99999999"  # the target's own number: never compared
    target["PRPS"] = target["PRPS"].iloc[0:1]
    conn = _FakeRfc(target)
    out = om.reconcile_masters(conn, rows, DDIC)
    s = out["summary"]
    assert s["records"] == sum(len(rows[e]) for e in om.MATCH if e in rows) - len(rows["QINF"])
    assert s["missing"] == 1 and s["field_diffs"] == {"HERST": 1}
    assert s["unreadable_tables"] == {"QINF": "The table could not be read over RFC (RuntimeError)."}
    assert {"IMPTT", "MPOS", "STPO", "PLPO", "EQUZ"} <= set(s["not_compared"])
    assert out["undo"]["items"] == [] and out["undo"]["not_undoable"][0]["count"] == s["records"]
    assert om.NUMBERING in out["undo"]["notes"]
    assert ("CRHD", "ARBPL IN ('SYNWC1')") in conn.reads and ("PRPS", "POSID IN ('SYN.P1.1', 'SYN.P1.1.1')") in conn.reads


# ── S/4HANA Cloud: a written gap ──


def test_s4_cloud_ships_no_operations_names():
    assert mp._target_file("s4hana_cloud")["entities"] == {}
    assert "s4hana_cloud" in om.GAPS
    assert "Operations (slice M5)" in (Path(mp.ROOT) / "targets" / "s4hana_cloud.yaml").read_text()
    assert yaml.safe_load((Path(mp.ROOT) / "sap_operations.yaml").read_text())["canonical"] == "operations"
