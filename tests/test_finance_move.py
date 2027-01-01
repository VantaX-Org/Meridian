"""Slice M3: the canonical finance model, the SAP finance pack, the finance target map, the cutover checks, the
round trip ECC -> canonical -> Migration Cockpit rows -> back, and the read-back and totals reconciliation.

Synthetic data only (made-up company codes, accounts, partners and amounts); staging table names are synthetic,
their fields are the DDIC bundle's. No system is called: the RFC reads are a fake."""
from __future__ import annotations

import pandas as pd

from api.services.migration import cockpit_templates as ct
from api.services.migration import finance_move as fm
from api.services.migration import mapping_packs as mp
from api.services.migration.staging_load import StagingField
from sap.ddic import get_dictionary

DDIC = get_dictionary("ecc6")
CC, COA, KOKRS = "S100", "SYN1", "SC01"
BANK, AR, AP, GRIR, EQUITY, CLEAR = "0000110000", "0000140000", "0000160000", "0000191000", "0000300000", "0000399990"


def _pack() -> dict:
    return mp.shipped()["sap_finance"]


def _df(cols: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=cols.split(), dtype=object)


def _ecc() -> dict[str, pd.DataFrame]:
    """A synthetic company code as an ECC extract gives it (bare DDIC column names)."""
    return {
        "SKA1": _df("KTOPL SAKNR XBILK KTOKS XSPEB", *[(COA, a, "X" if a != "0000400000" else "", "SYNG", "")
                                                       for a in (BANK, AR, AP, GRIR, EQUITY, "0000400000")]),
        "SKAT": _df("KTOPL SAKNR SPRAS TXT20 TXT50", (COA, BANK, "E", "Synthetic bank", "Synthetic bank account"),
                    (COA, BANK, "D", "Synth. Bank", ""), (COA, AR, "E", "Receivables", "")),
        "SKB1": _df("BUKRS SAKNR WAERS MITKZ XOPVW XKRES FSTAG",
                    (CC, BANK, "EUR", "", "", "X", "G001"), (CC, AR, "EUR", "D", "", "X", "G067"),
                    (CC, AP, "EUR", "K", "", "X", "G067"), (CC, GRIR, "EUR", "", "X", "X", "G001"),
                    (CC, EQUITY, "EUR", "", "", "X", "G001")),
        "CSKB": _df("KOKRS KSTAR DATBI DATAB KATYP", (KOKRS, "0000400000", "99991231", "20200101", "01")),
        "CEPC": _df("KOKRS PRCTR DATBI DATAB BUKRS SEGMENT WAERS", (KOKRS, "PC01", "99991231", "20200101", CC, "SEG1",
                                                                  "EUR")),
        "CSKS": _df("KOKRS KOSTL DATBI DATAB BUKRS KOSAR VERAK WAERS KHINR PRCTR BKZKP",
                    (KOKRS, "CC01", "99991231", "20200101", CC, "F", "Synthetic owner", "EUR", "SYNH", "PC01", "")),
        "CSKT": _df("KOKRS KOSTL DATBI SPRAS KTEXT LTEXT", (KOKRS, "CC01", "99991231", "E", "Synthetic CC", "")),
        "ANLA": _df("BUKRS ANLN1 ANLN2 ANLKL TXT50 AKTIV ZUGDT XLOEV",
                    (CC, "000000010000", "0000", "SYN100", "Synthetic press", "20240101", "20240101", "")),
        "ANLZ": _df("BUKRS ANLN1 ANLN2 BDATU ADATU KOSTL WERKS",
                    (CC, "000000010000", "0000", "99991231", "20240101", "CC01", "P100")),
        "ANLB": _df("BUKRS ANLN1 ANLN2 AFABE BDATU ADATU AFASL NDJAR NDPER AFABG",
                    (CC, "000000010000", "0000", "01", "99991231", "20240101", "LINA", "10", "0", "20240101"),
                    (CC, "000000010000", "0000", "15", "99991231", "20240101", "LINA", "5", "0", "20240101")),
        "ANLC": _df("BUKRS ANLN1 ANLN2 GJAHR AFABE KANSW KNAFA NAFAG AFBLPE",
                    (CC, "000000010000", "0000", "2026", "01", "1000", "-200", "-100", "12"),
                    (CC, "000000010000", "0000", "2026", "15", "1000", "-400", "-200", "12"),
                    (CC, "000000010000", "0000", "2025", "01", "1000", "-100", "-100", "12")),
        "BNKA": _df("BANKS BANKL BANKA SWIFT ORT01", ("DE", "10000000", "Synthetic Bank", "SYNTDEFFXXX", "Synthcity")),
        "T012": _df("BUKRS HBKID BANKS BANKL", (CC, "SYN01", "DE", "10000000")),
        "T012K": _df("BUKRS HBKID HKTID BANKN WAERS HKONT", (CC, "SYN01", "EUR01", "1234567", "EUR", BANK)),
        "BSIS": _df("BUKRS HKONT GJAHR BELNR BUZEI ZUONR BLART BLDAT BUDAT MONAT BSCHL SHKZG WAERS WRBTR DMBTR XOPVW "
                    "PRCTR",
                    (CC, GRIR, "2026", "5000000001", "002", "4500000001", "WE", "20261110", "20261110", "11", "50",
                     "H", "EUR", "300.00", "300.00", "X", "PC01"),
                    (CC, BANK, "2026", "1000000007", "001", "", "SA", "20261101", "20261101", "11", "40", "S", "EUR",
                     "99.00", "99.00", "", "")),  # a line item of an account without OI management: a balance
        "BSID": _df("BUKRS KUNNR UMSKZ GJAHR BELNR BUZEI BLART BLDAT BUDAT MONAT BSCHL SHKZG WAERS WRBTR DMBTR HKONT "
                    "ZFBDT ZTERM ZBD3T BSTAT",
                    (CC, "C001", "", "2026", "9000000001", "001", "DR", "20261201", "20261201", "12", "01", "S", "USD",
                     "550.00", "500.00", AR, "20261201", "SN30", "30", ""),
                    (CC, "C001", "", "2026", "9000000002", "001", "DR", "20261202", "20261202", "12", "09", "S", "EUR",
                     "10.00", "10.00", AR, "20261202", "", "", "S")),  # a noted item: not migrated
        "BSIK": _df("BUKRS LIFNR UMSKZ GJAHR BELNR BUZEI BLART BLDAT BUDAT MONAT BSCHL SHKZG WAERS WRBTR DMBTR HKONT "
                    "ZFBDT ZBD1T ZBD3T",
                    (CC, "V001", "", "2026", "5100000001", "001", "KR", "20261205", "20261205", "12", "31", "H", "EUR",
                     "400.00", "400.00", AP, "20261205", "14", "30")),
    }


def _balances() -> dict[str, pd.DataFrame]:
    """G/L balances as the project's template gives them (the pack has no source table for them)."""
    return {"gl_balance": _df("company_code gl_account currency debit_credit amount amount_local fiscal_year period "
                              "profit_centre segment",
                              (CC, BANK, "EUR", "S", "1200.00", "1200.00", "2026", "12", "", ""),
                              (CC, EQUITY, "EUR", "H", "1000.00", "1000.00", "2026", "12", "", "")),
            "profit_centre_text": _df("controlling_area profit_centre date_to language name",
                                      (KOKRS, "PC01", "9999-12-31", "E", "Synthetic PC"))}


def _rows(res: dict) -> dict[str, list[dict]]:
    return {ent: [r for _, r, _ in recs] for ent, recs in res["rows"].items()}


def _norm(c: mp.Canonical) -> dict[str, list[dict]]:
    return {t: sorted(df.to_dict("records"), key=lambda r: tuple(r.values())) for t, df in c.data.items() if len(df)}


# ── the model, the pack, the target map: every name resolves in the DDIC ──


def test_every_canonical_field_names_a_ddic_field():
    model = mp.canonical("finance")["tables"]
    assert {"gl_account", "gl_account_text", "gl_account_company", "cost_element", "cost_centre", "profit_centre",
            "fixed_asset", "asset_allocation", "asset_depreciation_area", "asset_value", "bank", "house_bank",
            "house_bank_account", "gl_open_item", "ar_open_item", "ap_open_item", "gl_balance"} <= set(model)
    for name, t in model.items():
        assert set(t["keys"]) <= set(t["fields"]), name
        for f, spec in t["fields"].items():
            if name == "profit_centre_text":
                assert "sap" not in spec  # CEPCT is not in the bundle: a written gap
                continue
            tb, fl = spec["sap"].split(".")
            assert DDIC.field(tb, fl) is not None, (name, f, spec["sap"])


def test_the_pack_reads_only_ddic_names_and_feeds_every_table_but_the_two_gaps():
    pack = _pack()
    assert pack["canonical"] == "finance" and pack["target"] == "sap_finance"
    fields = mp.source_fields_sap(DDIC, mp.source_tables(pack))
    assert set(fields) == set(mp.source_tables(pack))
    v = mp.validate(pack, fields)
    assert v["errors"] == [], v["errors"]
    assert v["canonical_unfed"] == ["gl_balance", "profit_centre_text"]
    assert pack["value_maps"] == {}  # codes are the customer's: no shipped map


def test_the_target_map_names_only_ddic_fields_and_config_tables():
    tmap = mp._target_file("sap_finance")
    for ent, spec in tmap["entities"].items():
        tables = [spec.get("entity", ent)]
        have = {f for t in tables for f in DDIC.table(t).fields}
        assert set(spec["fields"]) <= have, (ent, set(spec["fields"]) - have)
        assert set(spec["fields"].values()) <= set(mp.model_fields(spec["from"], "finance")), ent
    for key, cc in tmap["config_codes"].items():
        ent, _, f = key.partition(".")
        assert DDIC.field(ent, f) is not None and DDIC.field(cc["table"], cc["column"]) is not None, key
    for key in tmap["value_maps"]:
        assert DDIC.field(*key.split(".")) is not None, key
    assert tmap["catalogue"] == "ddic"
    ends = {x for e in tmap["load_order"] for x in (e["before"], e["after"])}
    assert ends | set(tmap["together"]) | set(tmap["together"].values()) <= set(tmap["entities"])


def test_the_target_map_is_the_inverse_of_the_pack():
    tmap, pack = mp._target_file("sap_finance"), _pack()
    back = {(m["to"], c): (m["from"], s) for m in pack["maps"] for c, s in m["fields"].items()}
    for ent, spec in tmap["entities"].items():
        if ent == "BSIS_BALANCE":
            continue  # the balance line: no source table in the bundle
        for prop, c in spec["fields"].items():
            assert back[(spec["from"], c)] == (ent, prop), (ent, prop)


def test_config_codes_cover_the_brief_s_code_families():
    tables = {v["table"] for v in mp._target_file("sap_finance")["config_codes"].values()}
    assert {"T004", "T001", "T077S", "ANKA", "T090NA", "T003", "TBSL", "TCURC"} <= tables


# ── load order ──


def test_load_order_accounts_centres_banks_assets_then_postings_last():
    o = fm.load_order(partners=True)
    w = o["wave"]
    assert w["SKA1"] == w["SKAT"] == w["SKB1"] == 1 and w["CSKS"] == w["CSKT"]
    assert w["CEPC"] < w["CSKS"] < w["ANLA"] < w["ANLB"] < w["ANLC"]
    assert w["BNKA"] < w["T012"] < w["T012K"]
    for p in ("BSIS", "BSID", "BSIK"):
        assert w[p] > max(w["SKA1"], w["CSKS"], w["CEPC"])
    assert w["BSIS_BALANCE"] == w["BSIS"] > max(w["BSID"], w["BSIK"], w["ANLC"])
    assert w["bp:customer"] < w["BSID"] and w["bp:supplier"] < w["BSIK"]
    assert max(w.values()) == w["BSIS"] and o["cycles"] == []


# ── ECC -> canonical -> target rows ──


def test_ecc_to_canonical_filters_noted_items_and_non_open_item_lines():
    c = mp.apply(_pack(), _ecc())["canonical"]
    assert len(c.data["ar_open_item"]) == 1 and len(c.data["gl_open_item"]) == 1
    assert c.data["gl_open_item"].loc[0, "gl_account"] == GRIR
    ar = c.data["ar_open_item"].iloc[0]
    assert ar["baseline_date"] == "2026-12-01" and ar["currency"] == "USD" and ar["amount_local"] == "500.00"
    assert fm.net_due_date(ar["baseline_date"], ar["net_days"]) == "2026-12-31"
    assert c.data["gl_account_company"].set_index("gl_account").loc[GRIR, "open_item_managed"] == "true"
    assert len(c.data["asset_value"]) == 3


def test_the_asset_transfer_year_parameter_keeps_one_year():
    pack = {**_pack(), "parameters": {"asset_transfer_year": "2026"}}
    c = mp.apply(pack, _ecc())["canonical"]
    assert set(c.data["asset_value"]["fiscal_year"]) == {"2026"}


def test_canonical_to_target_rows_flags_and_config_codes():
    config = {"T003": [{"BLART": "WE"}, {"BLART": "KR"}], "TCURC": [{"WAERS": "EUR"}]}
    res = mp.apply(_pack(), _ecc(), templates=_balances(), config=config)
    rows = _rows(res)
    assert rows["SKB1"][3]["XOPVW"] == "X" and rows["BSIS"][0]["XOPVW"] == "X"
    assert [r for r in rows["BSIS"] if not r.get("BELNR")][0] == {"BUKRS": CC, "HKONT": BANK, "GJAHR": "2026", "MONAT": "12", "WAERS": "EUR",
                               "SHKZG": "S", "WRBTR": "1200.00", "DMBTR": "1200.00"}
    assert rows["BSID"][0]["ZFBDT"] == "20261201"
    # codes the destination does not have are reported, never replaced
    assert res["report"]["unmapped_target_values"] == {"BSID.BLART": ["DR"], "BSID.WAERS": ["USD"]}


def test_signed_amounts_for_the_cockpit():
    rows = fm.signed({"BSIK": [{"SHKZG": "H", "WRBTR": "400.00", "DMBTR": "400.00"}],
                      "BSID": [{"SHKZG": "S", "WRBTR": "550.00", "DMBTR": "500.00"}],
                      "SKA1": [{"SAKNR": BANK}]})
    assert rows["BSIK"][0]["WRBTR"] == "-400.00" and rows["BSID"][0]["DMBTR"] == "500.00"
    assert rows["SKA1"] == [{"SAKNR": BANK}]


# ── round trip through the Cockpit collection workbook ──


def _staging(entities: list[str]) -> dict[str, list[StagingField]]:
    """Synthetic staging tables, one per structure, fields from the DDIC bundle."""
    return {f"/1LT/DSSYN{i:06d}": [StagingField(f.name, f.key, f.type, f.length)
                                   for f in DDIC.table(t).fields.values()]
            for i, t in enumerate(entities, 1)}


def test_round_trip_through_the_cockpit_collection_workbook():
    """ECC -> canonical -> target rows -> Cockpit workbook (staging layout) -> read back -> the same pack -> the same
    canonical model (balances aside: they have no source table, the template supplies them)."""
    pack = _pack()
    first = mp.apply(pack, _ecc())
    rows = _rows(first)
    ents = list(rows)
    data, summary = ct.build(ct.from_staging(_staging(ents)), DDIC, prefill={e: rows[e] for e in ents},
                             marker=ct.marker_of(pack, basis="staging", migration_object="SYNTHETIC_FINANCE"))
    paired = {table: s["entity"] for table, s in summary["sheets"].items()}
    assert sorted(paired.values()) == sorted(ents)
    back = {paired[name]: df for name, df in ct.frames(data).items() if name in paired}
    back = {e: df[(df != "").any(axis=1)] for e, df in back.items()}
    again = mp.apply(pack, back)
    assert _norm(again["canonical"]) == _norm(first["canonical"])


# ── cutover consistency ──


def test_a_clean_synthetic_cutover_has_no_findings():
    c = mp.apply(_pack(), _ecc(), templates=_balances())["canonical"]
    assert fm.consistency(c, config={"T001": [{"BUKRS": CC, "WAERS": "EUR"}]}) == []


def test_consistency_finds_the_cutover_breaks():
    src = _ecc()
    src["BSID"] = pd.concat([src["BSID"], _df("BUKRS KUNNR UMSKZ GJAHR BELNR BUZEI SHKZG WAERS WRBTR DMBTR HKONT ZFBDT",
                                              (CC, "C002", "", "2026", "9000000003", "001", "S", "EUR", "5.00",
                                               "5.00", BANK, ""))])  # not a recon account, no baseline date
    src["BSIK"].loc[0, "SHKZG"] = "X"
    src["BSIS"].loc[0, "HKONT"] = EQUITY  # a G/L item on an account without OI management
    src["CSKS"].loc[0, "PRCTR"] = "PC99"
    src["ANLC"] = _df("BUKRS ANLN1 ANLN2 GJAHR AFABE KANSW KNAFA",
                      (CC, "000000010000", "0000", "2026", "01", "1000", "-1200"),
                      (CC, "000000010000", "0000", "2026", "15", "900", "50"),
                      (CC, "000000010000", "0000", "2026", "20", "1000", "0"),
                      (CC, "000000099999", "0000", "2026", "01", "5", "0"))
    src["T012"] = src["T012"].iloc[0:0]
    bal = _balances()
    bal["gl_balance"] = pd.concat([bal["gl_balance"], _df("company_code gl_account currency debit_credit amount "
                                                          "amount_local", (CC, AR, "EUR", "S", "450", "450"),
                                                          (CC, "0000160100", "EUR", "S", "7", "7"))])
    bal.pop("profit_centre_text")
    c = mp.apply(_pack(), src, templates=bal)["canonical"]
    got = {(f["check"], tuple(f["key"])) for f in fm.consistency(
        c, config={"T001": [{"BUKRS": CC, "WAERS": "EUR"}], "T095": [{"KTANSW": "0000160100"}]})}
    assert got == {
        ("not_a_reconciliation_account", (CC, "C002", "2026", "9000000003", "001")),
        ("due_date_missing", (CC, "C002", "2026", "9000000003", "001")),
        ("amount_invalid", (CC, "V001", "2026", "5100000001", "001")),
        ("gl_item_not_open_item_managed", (CC, EQUITY, "2026", "5000000001", "002")),
        ("cost_centre_without_profit_centre", (KOKRS, "CC01", "9999-12-31")),
        ("profit_centre_text_missing", (KOKRS, "PC01", "9999-12-31")),
        ("depreciation_exceeds_acquisition", (CC, "000000010000", "0000", "2026", "01")),
        ("depreciation_positive", (CC, "000000010000", "0000", "2026", "15")),
        ("acquisition_differs_from_leading_area", (CC, "000000010000", "0000", "2026", "15")),
        ("value_without_area", (CC, "000000010000", "0000", "2026", "20")),
        ("asset_row_without_master", (CC, "000000099999", "0000")),
        ("house_bank_account_without_bank", (CC, "SYN01")),
        ("item_account_missing", (CC, "0000160100", "EUR", "", "")),
        ("asset_balance_in_gl", (CC, "0000160100", "EUR", "", "")),
        ("balance_from_items", (CC, AR)),
        ("items_off_balance", (CC, AR)),
        ("not_balanced", (CC, "EUR")),
    }


def test_clearing_accounts_are_left_out_of_the_balance_check():
    bal = _balances()
    bal["gl_balance"] = pd.concat([bal["gl_balance"], _df("company_code gl_account currency debit_credit amount "
                                                          "amount_local", (CC, CLEAR, "EUR", "H", "25", "25"))])
    c = mp.apply(_pack(), _ecc(), templates=bal)["canonical"]
    checks = {f["check"] for f in fm.consistency(c)}
    assert "not_balanced" in checks
    assert "not_balanced" not in {f["check"] for f in fm.consistency(c, {"clearing_accounts": [CLEAR]})}


# ── read-back: masters per record, postings as totals ──


class _FakeRfc:
    """RFC_READ_TABLE stand-in: serves frames per table and records each read (table, where)."""

    def __init__(self, tables: dict[str, pd.DataFrame]) -> None:
        self.tables, self.reads = tables, []

    def read_table_full(self, table, fields, key_fields, where=None, max_rows=0, **kw):
        self.reads.append((table, where))
        df = self.tables.get(table, pd.DataFrame(columns=fields))
        return df[[f for f in fields if f in df.columns]]


def test_reconcile_masters_reads_back_per_record_and_nothing_is_undoable():
    rows = _rows(mp.apply(_pack(), _ecc()))
    target = {e: pd.DataFrame(rows[e], dtype=object).fillna("") for e in fm.MASTERS if e in rows}
    target["CSKS"].loc[0, "VERAK"] = "Someone else"
    target["BNKA"] = target["BNKA"].iloc[0:0]
    conn = _FakeRfc(target)
    out = fm.reconcile_masters(conn, rows, DDIC)
    s = out["summary"]
    assert s["records"] == sum(len(rows[e]) for e in fm.MASTERS if e in rows)
    assert s["missing"] == 1 and s["field_diffs"] == {"VERAK": 1}
    assert out["undo"]["items"] == [] and out["undo"]["not_undoable"][0]["count"] == s["records"]
    assert ("SKB1", "BUKRS IN ('S100')") in conn.reads


def test_reconcile_totals_by_company_code_account_and_currency():
    res = mp.apply(_pack(), _ecc(), templates=_balances())
    rows = _rows(res)
    found_bsid = pd.DataFrame([{"BUKRS": CC, "HKONT": AR, "WAERS": "USD", "SHKZG": "S", "WRBTR": "550.00",
                                "DMBTR": "500.00"}])
    found_bsik = pd.DataFrame([{"BUKRS": CC, "HKONT": AP, "WAERS": "EUR", "SHKZG": "H", "WRBTR": "400.00",
                                "DMBTR": "399.00"}])  # one unit off in local currency
    found_bsis = pd.DataFrame([{"BUKRS": CC, "HKONT": GRIR, "WAERS": "EUR", "SHKZG": "H", "WRBTR": "300.00",
                                "DMBTR": "300.00"},
                               {"BUKRS": CC, "HKONT": BANK, "WAERS": "EUR", "SHKZG": "S", "WRBTR": "1200.00",
                                "DMBTR": "1200.00"}])
    conn = _FakeRfc({"BSID": found_bsid, "BSIK": found_bsik, "BSIS": found_bsis})
    out = fm.reconcile_totals(conn, rows, key_date="2026-12-31")
    by = {(r["module"], r["record_key"]): r for r in out["records"]}
    assert by[("BSID", f"BUKRS={CC}|HKONT={AR}|WAERS=USD")]["diff_fields"] == []
    assert by[("BSIK", f"BUKRS={CC}|HKONT={AP}|WAERS=EUR")]["diff_fields"] == ["DMBTR"]
    assert by[("BSIS", f"BUKRS={CC}|HKONT={EQUITY}|WAERS=EUR")]["found"] is False
    assert out["summary"]["by_entity"]["BSIK"]["expected_local"] == -400.0
    assert out["undo"]["items"] == [] and fm.NO_TOTALS_TABLE in out["undo"]["notes"]
    assert ("BSIS", "BUKRS IN ('S100') AND BUDAT = '20261231'") in conn.reads


# ── S/4HANA Cloud: a written gap ──


def test_s4_cloud_ships_no_finance_names():
    assert mp._target_file("s4hana_cloud")["entities"] == {}
    assert "s4hana_cloud" in fm.GAPS


def test_the_pack_validates_against_the_offline_ddic_catalogue():
    pack = _pack()
    cat = mp.offline_catalogue(pack)
    assert cat is not None and {"SKA1", "BSIS", "ANLC", "T012K"} <= set(cat["sets"])
    v = mp.validate(pack, mp.source_fields_sap(DDIC, mp.source_tables(pack)), cat)
    assert v["errors"] == [], v["errors"]
