"""Slice M1: business partner, customer and supplier to the canonical master-data model and on to an S/4HANA
on-premise destination (the Migration Cockpit's template and staging shape), SAP Ariba, and back.

Synthetic accounts only: the numbers, names, account groups (KA01, VA01), groupings (G001, G002) and tax categories
(DE1, DE0) are made up for the test and stand for a project's own configuration rows. No system is called.
"""
from __future__ import annotations

import pandas as pd
import pytest

from api.services.migration import cockpit_templates as ct
from api.services.migration import mapping_packs as mp
from api.services.migration.staging_load import StagingField
from sap import ariba_load, cloud_layouts
from sap.ddic import get_dictionary

MODEL = "canonical_master_data"


def _df(cols: str, *rows: tuple) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=cols.split(), dtype=object)


# ECC before CVI: C1 an organisation, C2 a person; vendor V1 names C1 (one partner), V2 stands alone
ECC = {
    "KNA1": _df("KUNNR KTOKD NAME1 STKZN LAND1 REGIO ORT01 PSTLZ STRAS ADRNR SPRAS STCD1 STCEG LIFNR ERDAT SPERR",
                ("C1", "KA01", "Example Trading", "", "DE", "09", "Springfield", "11111", "1 Sample Road", "A1", "E",
                 "111", "DE999", "V1", "20200115", ""),
                ("C2", "KA01", "Ann Example", "X", "DE", "", "Springfield", "11112", "2 Sample Road", "A2", "E",
                 "", "", "", "20210301", "X")),
    "ADRC": _df("ADDRNUMBER STREET HOUSE_NUM1 CITY1 POST_CODE1 COUNTRY REGION",
                ("A1", "Sample Road", "1", "Springfield", "11111", "DE", "09")),
    "ADR2": _df("ADDRNUMBER PERSNUMBER CONSNUMBER COUNTRY TEL_NUMBER R3_USER FLGDEFAULT",
                ("A1", "", "001", "DE", "0000 111", "", "X"), ("A1", "", "002", "DE", "0000 999", "3", ""),
                ("A1", "P9", "001", "DE", "0000 555", "", "X")),
    "ADR6": _df("ADDRNUMBER PERSNUMBER CONSNUMBER SMTP_ADDR FLGDEFAULT",
                ("A1", "", "001", "ap@example.invalid", "X"), ("A3", "", "001", "v2@example.invalid", "X")),
    "KNB1": _df("KUNNR BUKRS AKONT ZTERM", ("C1", "1000", "140000", "Z030"), ("C1", "2000", "140000", "Z030"),
                ("C2", "1000", "140000", "Z014")),
    "KNVV": _df("KUNNR VKORG VTWEG SPART WAERS INCO1 AUTLF", ("C1", "S100", "10", "00", "EUR", "EXW", "X")),
    "KNVP": _df("KUNNR VKORG VTWEG SPART PARVW PARZA KUNN2", ("C1", "S100", "10", "00", "WE", "000", "C1")),
    "KNVK": _df("PARNR KUNNR LIFNR NAMEV NAME1 TELF1", ("0000000001", "C1", "", "Bo", "Sample", "0000 222"),
                ("0000000002", "", "V2", "Cy", "Example", "")),
    "KNBK": _df("KUNNR BANKS BANKL BANKN BVTYP KOINH", ("C1", "DE", "10000000", "12345", "0001", "Example Trading")),
    "LFA1": _df("LIFNR KTOKK NAME1 STKZN LAND1 ORT01 PSTLZ STRAS ADRNR SPRAS STCD1 KUNNR ERDAT LOEVM",
                ("V1", "VA01", "Example Trading", "", "DE", "Springfield", "11111", "1 Sample Road", "A4", "E", "111",
                 "C1", "20200115", ""),
                ("V2", "VA01", "Sample Supplies", "", "FR", "Shelbyville", "22222", "9 Other Street", "A3", "F", "",
                 "", "20190610", "X")),
    "LFB1": _df("LIFNR BUKRS AKONT ZTERM REPRF", ("V1", "1000", "160000", "Z030", "X"),
                ("V2", "1000", "160000", "Z045", "")),
    "LFM1": _df("LIFNR EKORG WAERS EKGRP WEBRE PLIFZ", ("V2", "P100", "EUR", "001", "X", "5")),
    "LFBK": _df("LIFNR BANKS BANKL BANKN BVTYP", ("V2", "FR", "20000000", "67890", "")),
    "WYT3": _df("LIFNR EKORG PARVW PARZA LIFN2", ("V2", "P100", "BA", "000", "V2")),
}
# the destination's configuration rows, as ddic_target_rules.config_rows gives them
CONFIG = {
    "CVIC_CUST_TO_BP1": [{"ACCOUNT_GROUP": "KA01", "GROUPING": "G001", "SAME_NUMBER": "X"}],
    "CVIC_VEND_TO_BP1": [{"ACCOUNT_GROUP": "VA01", "GROUPING": "G002", "SAME_NUMBER": ""}],
    "TB001": [{"BU_GROUP": "G001"}, {"BU_GROUP": "G002"}],
    "TB003": [{"ROLE": r} for r in ("FLCU00", "FLCU01", "FLVN00", "FLVN01")],
    "TFKTAXNUMTYPE_C": [{"TAXTYPE": t} for t in ("DE0", "DE1")],
    "T005": [{"LAND1": c} for c in ("DE", "FR")],
}
# the project's map of the source's tax fields to the partner's tax categories (TFKTAXNUMTYPE)
TAX = {"bp_tax_number.tax_type": {"DE:STCD1": "DE1", "DE:STCEG": "DE0"}}


def _pre(target: str = "sap_master_data") -> dict:
    src = mp.shipped()["ecc_customer_vendor"]
    return {**src, "target": target, "value_maps": {**src["value_maps"], **TAX}}


def _rows(res: dict, ent: str) -> list[dict]:
    return [r for _, r, _ in res["rows"].get(ent, [])]


# ── names: nothing invented ──────────────────────────────────────────────────


@pytest.mark.parametrize("release", ["ecc6", "s4hana"])
def test_every_target_table_and_field_is_in_the_ddic(release):
    d, tmap = get_dictionary(release), mp._target_file("sap_master_data")
    assert tmap["model"] == MODEL
    for name, spec in tmap["entities"].items():
        t = d.table(spec.get("entity", name))
        assert t is not None, name
        names = set(spec["fields"]) | set(spec.get("values") or {}) | set(spec.get("lookup") or {})
        assert names <= set(t.fields), (name, names - set(t.fields))
    for key, cc in tmap["config_codes"].items():
        ent, _, f = key.partition(".")
        assert d.field(ent, f) is not None and d.field(cc["table"], cc["column"]) is not None, key
    for key in tmap["value_maps"]:
        assert d.resolve(key) is not None, key
    ents = {s.get("entity", n) for n, s in tmap["entities"].items()}
    assert {x for e in tmap["load_order"] for x in (e["before"], e["after"])} <= ents


def test_source_packs_validate_against_the_ecc_ddic_and_the_target():
    d = get_dictionary("ecc6")
    for pid in ("ecc_customer_vendor", "sap_business_partner"):
        pack = mp.shipped()[pid]
        assert mp.model_of(pack) == MODEL
        v = mp.validate(pack, mp.source_fields_sap(d, mp.source_tables(pack)), mp.offline_catalogue(pack))
        assert v["valid"], (pid, v["errors"])
        assert v["counts"]["unknown_target"] == 0 and v["counts"]["target_entities"] == 20
    # a field the bundle lacks is an error, never mapped through
    bad = {**mp.shipped()["ecc_customer_vendor"], "maps": [{"to": "supplier", "from": "LFA1",
                                                            "fields": {"supplier_id": "LIFNR", "scac": "STCD5"}}]}
    errs = mp.validate(bad, mp.source_fields_sap(d, ["LFA1"]))["errors"]
    assert [e["name"] for e in errs] == ["LFA1.STCD5"]


def test_config_tables_of_derive_and_consistency_are_in_the_ddic():
    d = get_dictionary("ecc6")
    for rule in mp.shipped()["ecc_customer_vendor"]["derive"]:
        for s in rule["from"]:
            if "config" in s:
                assert d.field(s["config"], s["take"]) and all(d.field(s["config"], c) for c in s["match"].values())
    model = mp.canonical(MODEL)
    for r in model["consistency"]:
        assert r["table"] in model["tables"], r["id"]
        if cf := r.get("config"):
            assert all(d.field(cf["table"], c) for c in cf["match"].values()), r["id"]


def test_ariba_target_names_are_documented_layout_columns():
    pack = _pre("ariba_supplier")
    v = mp.validate(pack, None, mp.offline_catalogue(pack))
    assert v["valid"] and v["counts"]["unknown_target"] == 0, v["errors"]
    cols = {o: {c["name"] for c in lay["columns"]} for o, lay in ariba_load.LAYOUTS.items()}
    for ent, spec in mp._target_file("ariba_supplier")["entities"].items():
        assert set(spec["fields"]) | set(spec.get("values") or {}) | set(spec.get("lookup") or {}) <= cols[ent]


def test_api_business_partner_is_a_written_gap():
    tmap = mp._target_file("api_business_partner")
    assert tmap["entities"] == {} and tmap["model"] == MODEL
    res = mp.apply(_pre("api_business_partner"), ECC, config=CONFIG)
    assert res["rows"] == {} and len(res["canonical"].data["business_partner"]) == 3


# ── ECC (before CVI) to the canonical model ──────────────────────────────────


def test_pre_cvi_builds_one_partner_per_customer_and_joins_linked_vendors():
    c, rep = mp.to_canonical(_pre(), ECC, config=CONFIG)
    bp = c.data["business_partner"].set_index("bp_id")
    assert sorted(bp.index) == ["C-C1", "C-C2", "V-V2"]          # V1 names C1: one partner
    assert bp.loc["C-C1", "supplier_account_group"] == "VA01" and bp.loc["C-C1", "customer_account_group"] == "KA01"
    assert dict(bp["category"]) == {"C-C1": "organization", "C-C2": "person", "V-V2": "organization"}
    assert dict(bp["grouping"]) == {"C-C1": "G001", "C-C2": "G001", "V-V2": "G002"}   # from CVIC_*_TO_BP1
    assert (c.prov["business_partner"]["grouping"] == "derived:config:CVIC_CUST_TO_BP1.GROUPING").sum() == 2
    sup = c.data["supplier"].set_index("supplier_id")
    assert dict(sup["bp_id"]) == {"V1": "C-C1", "V2": "V-V2"}
    roles = set(map(tuple, c.data["bp_role"][["bp_id", "role"]].values.tolist()))
    assert roles == {("C-C1", "FLCU00"), ("C-C1", "FLCU01"), ("C-C2", "FLCU00"), ("C-C1", "FLVN00"),
                     ("V-V2", "FLVN00"), ("V-V2", "FLVN01")}
    addr = c.data["bp_address"].set_index("address_id")
    # ADRC wins where it holds the value; the account's own fields fill the rest
    assert addr.loc["A1", "street"] == "Sample Road" and addr.loc["A1", "house_number"] == "1"
    assert addr.loc["A2", "street"] == "2 Sample Road" and addr.loc["A3", "bp_id"] == "V-V2"
    com = c.data["bp_communication"]
    assert sorted(com["kind"]) == ["email", "email", "mobile", "phone"]      # the contact person's phone left out
    assert set(com["bp_id"]) == {"C-C1", "V-V2"}
    tax = set(map(tuple, c.data["bp_tax_number"][["bp_id", "tax_type", "tax_number"]].values.tolist()))
    assert tax == {("C-C1", "DE1", "111"), ("C-C1", "DE0", "DE999")}           # V1's STCD1 is its partner's own
    assert dict(c.data["bp_bank"].set_index("bp_id")["bank_id"]) == {"C-C1": "0001", "V-V2": ""}
    assert rep["unmapped_values"] == {}


def test_consistency_rules_pass_on_clean_data_and_catch_a_one_sided_link():
    c, _ = mp.to_canonical(_pre(), ECC, config=CONFIG)
    got = {r["id"]: r for r in mp.consistency(c, CONFIG)}
    assert {k: r["failed"] for k, r in got.items() if r["failed"]} == {"BP-NAME": 1}   # C2 is a person: no last name yet
    assert got["BP-NAME"]["keys"] == ["C-C2"] and got["CVI-SAME-NUMBER"]["checked"] == 2
    broken = {**ECC, "KNA1": ECC["KNA1"].assign(LIFNR=["V1", "V2"])}       # C2 names V2, V2 does not name C2
    got = {r["id"]: r for r in mp.consistency(mp.to_canonical(_pre(), broken, config=CONFIG)[0], CONFIG)}
    assert got["CVI-LINK-BOTH-WAYS"]["failed"] == 1 and got["CVI-LINK-BOTH-WAYS"]["keys"] == ["C2"]
    # without the destination's configuration the grouping is not derived and CVI-GROUPING says so
    bare = {r["id"]: r for r in mp.consistency(mp.to_canonical(_pre(), ECC)[0])}
    assert bare["CVI-GROUPING"]["failed"] == 3 and "not_run" in bare["CVI-SAME-NUMBER"]


# ── canonical to the S/4HANA on-premise rows ─────────────────────────────────


def test_to_sap_rows_in_ddic_form_with_codes_checked_against_the_destination():
    pack = _pre()
    res = mp.apply(pack, ECC, cat=mp.offline_catalogue(pack), config=CONFIG)
    but000 = {r["BPEXT"]: r for r in _rows(res, "BUT000")}
    assert but000["C1"]["TYPE"] == "2" and but000["C2"]["TYPE"] == "1" and but000["C1"]["BU_GROUP"] == "G001"
    assert but000["C1"]["NAME_ORG1"] == "Example Trading" and "NAME_ORG1" not in but000["C2"]
    assert but000["C2"]["XBLCK"] == "X" and "PARTNER" not in but000["C1"]      # the destination numbers it
    assert {k for k, _, _ in res["rows"]["BUT000"]} == {"bp_id=C-C1", "bp_id=C-C2", "bp_id=V-V2"}
    assert sorted((r["KUNNR"], r["BUKRS"]) for r in _rows(res, "KNB1")) == [("C1", "1000"), ("C1", "2000"),
                                                                              ("C2", "1000")]
    assert _rows(res, "KNVV")[0]["AUTLF"] == "X"
    assert {r["LIFNR"]: r.get("LOEVM") for r in _rows(res, "LFA1")} == {"V1": None, "V2": "X"}
    assert _rows(res, "LFB1")[0]["REPRF"] == "X"
    assert [r["R3_USER"] for r in _rows(res, "ADR2") if "R3_USER" in r] == ["2"]
    assert {r["TAXTYPE"] for r in _rows(res, "DFKKBPTAXNUM")} == {"DE0", "DE1"}
    assert res["report"].get("unmapped_target_values", {}) == {}
    # a code the destination does not configure is reported, never changed
    odd = mp.apply(pack, {**ECC, "KNB1": ECC["KNB1"].assign(BUKRS="9999")}, config={**CONFIG, "T001": [{"BUKRS": "1000"}]})
    assert odd["report"]["unmapped_target_values"]["KNB1.BUKRS"] == ["9999"]
    assert {r["BUKRS"] for r in _rows(odd, "KNB1")} == {"9999"}


def test_load_order_partner_then_roles_then_accounts_then_org_levels():
    order = mp.entity_order(_pre())["order"]
    pos = order.index
    assert pos("BUT000") < pos("BUT100") < pos("KNA1") < pos("KNB1")
    assert pos("KNA1") < pos("KNVV") < pos("KNVP") and pos("BUT100") < pos("LFA1") < pos("LFM1") < pos("WYT3")
    assert pos("ADRC") < pos("BUT020") and pos("BUT000") < pos("DFKKBPTAXNUM")


def test_cockpit_template_prefilled_from_the_pack_and_read_back():
    """The collection workbook of a Cockpit object whose staging tables (synthetic here; read from the destination
    by staging_load.discover) share the DDIC field names: rows land on the staging table they pair with."""
    d = get_dictionary("ecc6")
    staging = {f"/1LT/DSSYN{n:04d}": [StagingField(f.name, f.key, f.type or "", f.length)
                                      for f in d.table(t).fields.values()]
               for n, t in enumerate(("BUT000", "KNA1", "KNB1", "LFA1"), start=1)}
    prefill, report = ct.prefill_rows(_pre(), ECC, CONFIG)
    data, summary = ct.build(ct.from_staging(staging), d, prefill=prefill, config=CONFIG,
                             marker=ct.marker_of(_pre(), version_id="run-1", migration_object="SYNTHETIC_CUSTOMER"))
    assert summary["sheets"]["/1LT/DSSYN0003"]["entity"] == "KNB1" and summary["prefilled_rows"] >= 8
    frames, marker = ct.filled(data)
    assert marker["migration_object"] == "SYNTHETIC_CUSTOMER"
    knb1 = frames["/1LT/DSSYN0003"]
    assert sorted(zip(knb1["KUNNR"], knb1["BUKRS"], knb1["AKONT"])) == [("C1", "1000", "140000"),
                                                                         ("C1", "2000", "140000"),
                                                                         ("C2", "1000", "140000")]
    lfa1 = frames["/1LT/DSSYN0004"].set_index("LIFNR")
    assert lfa1.loc["V1", "KUNNR"] == "C1" and lfa1.loc["V2", "KTOKK"] == "VA01"


# ── back: the destination's tables (after CVI) to the canonical model ────────


def _destination(rows: dict) -> dict[str, pd.DataFrame]:
    """A fake destination: it numbers each partner (same number where CVIC_CUST_TO_BP1 says so), stamps a GUID and
    writes the CVI link rows, as CVI does on create. ADRC and BUT020 get the partner's number."""
    out = {ent: pd.DataFrame([r for _, r, _ in recs], dtype=object).fillna("") for ent, recs in rows.items()}
    keys = [k for k, _, _ in rows["BUT000"]]
    nums = {}
    for k, r in zip(keys, out["BUT000"].to_dict("records")):
        bp = k.split("=", 1)[1]
        nums[bp] = r["BPEXT"] if bp.startswith("C-") else f"9{len(nums):09d}"
    out["BUT000"]["PARTNER"] = [nums[k.split("=", 1)[1]] for k in keys]
    out["BUT000"]["PARTNER_GUID"] = [f"G{n}" for n in out["BUT000"]["PARTNER"]]
    for ent in ("BUT100", "BUT020", "BUT0BK", "DFKKBPTAXNUM"):
        out[ent]["PARTNER"] = [nums[dict(p.split("=") for p in k.split("|"))["bp_id"]] for k, _, _ in rows[ent]]
    guid = {f"C-{c}": f"G{nums['C-' + c]}" for c in out["KNA1"]["KUNNR"]}
    out["CVI_CUST_LINK"] = pd.DataFrame({"CUSTOMER": out["KNA1"]["KUNNR"],
                                         "PARTNER_GUID": [guid[f"C-{c}"] for c in out["KNA1"]["KUNNR"]]})
    vbp = {"V1": "C-C1", "V2": "V-V2"}
    out["CVI_VEND_LINK"] = pd.DataFrame({"VENDOR": out["LFA1"]["LIFNR"],
                                         "PARTNER_GUID": [f"G{nums[vbp[v]]}" for v in out["LFA1"]["LIFNR"]]})
    return out


def test_round_trip_ecc_to_s4_rows_and_back():
    pre = _pre()
    before, _ = mp.to_canonical(pre, ECC, config=CONFIG)
    res = mp.apply(pre, ECC, cat=mp.offline_catalogue(pre), config=CONFIG)
    dest = _destination(res["rows"])
    after, rep = mp.to_canonical(mp.shipped()["sap_business_partner"], dest)
    assert rep["missing_sources"] == ["BUT021_FS", "ADR3", "BUT0ID"]

    def same(table: str, cols: list[str], c) -> list:
        df = c.data[table]
        return sorted(map(tuple, df[cols].values.tolist()))

    for table, cols in {"customer": ["customer_id", "account_group", "supplier_id", "posting_block"],
                        "customer_company": ["customer_id", "company_code", "recon_account", "payment_terms"],
                        "customer_sales_area": ["customer_id", "sales_org", "currency", "incoterms", "complete_delivery"],
                        "customer_partner_function": ["customer_id", "partner_function", "partner_customer"],
                        "contact_person": ["contact_id", "customer_id", "supplier_id", "last_name", "phone"],
                        "supplier": ["supplier_id", "account_group", "customer_id", "deletion_flag"],
                        "supplier_company": ["supplier_id", "company_code", "check_double_invoice"],
                        "supplier_purchasing": ["supplier_id", "purchasing_org", "gr_based_iv", "planned_delivery_days"],
                        "supplier_partner_function": ["supplier_id", "partner_function", "partner_supplier"],
                        "bp_address": ["address_id", "street", "house_number", "city", "postal_code", "country"],
                        "bp_communication": ["address_id", "kind", "value"]}.items():
        assert same(table, cols, after) == same(table, cols, before), table
    bp_of = dict(zip(after.data["business_partner"]["bp_id"], after.data["business_partner"]["external_number"]))
    # each account is back on the partner it left on, now under the destination's number
    assert {s: bp_of[b] for s, b in zip(after.data["supplier"]["supplier_id"], after.data["supplier"]["bp_id"])} \
        == {"V1": "C1", "V2": "V2"}
    for table, cols in {"business_partner": ["category", "grouping", "name1", "is_blocked"],
                        "bp_role": ["role"], "bp_tax_number": ["tax_type", "tax_number"],
                        "bp_bank": ["bank_country", "bank_key", "account_number"]}.items():
        key = "external_number" if table == "business_partner" else "bp_id"
        conv = (lambda df: df) if table == "business_partner" else \
            (lambda df: df.assign(bp_id=df["bp_id"].map(lambda b: bp_of.get(b, b))))
        b = before.data[table].assign(bp_id=before.data[table]["bp_id"].str[2:]) if table != "business_partner" else \
            before.data[table].assign(name1=before.data[table]["name1"].where(before.data[table]["category"] !=
                                                                              "person", ""))  # sent as NAME_ORG1 only
        got = sorted(map(tuple, conv(after.data[table])[[key, *cols]].values.tolist()))
        want = sorted(map(tuple, b[[key, *cols]].values.tolist()))
        assert got == want, table
    # the destination numbered C1 with its customer number (SAME_NUMBER), V2 from its own range: all consistent
    checks = {r["id"]: r for r in mp.consistency(after, CONFIG)}
    assert checks["CVI-SAME-NUMBER"]["failed"] == 0 and checks["CVI-CUST-BP"]["failed"] == 0
    assert checks["CVI-LINK-ONE-BP"]["failed"] == 0


# ── canonical to SAP Ariba ───────────────────────────────────────────────────


def test_to_ariba_supplier_import_in_sap_order_dry_run_and_template():
    from api.services.migration import cloud_templates

    res = mp.apply(_pre("ariba_supplier"), ECC, config=CONFIG)
    sup = {r["erpVendorId"]: r for r in _rows(res, "Suppliers")}
    assert sup["V1"]["name1"] == "Example Trading" and sup["V1"]["sourceSystem"] == "SAP"
    assert sup["V1"]["line1"] == "Sample Road" and sup["V1"]["countryCode"] == "DE"
    assert sup["V2"]["active"] == "FALSE" and sup["V2"]["city"] == "Shelbyville"
    assert [r["erpVendorId"] for r in _rows(res, "SupplierContacts")] == ["V2"]
    records = {ent: _rows(res, ent) for ent in res["rows"]}
    rules = ariba_load.generate()["rules"]
    dry = cloud_layouts.dry_run(ariba_load.LAYOUTS, rules, records)
    # the contact's email and isPrimary are required and no source holds them: the template collects them
    assert dry["sets"]["Suppliers"]["errors"] == 0 and not dry["sets"]["Suppliers"]["unknown_columns"], dry
    assert dry["sets"]["SupplierContacts"]["errors"] == 1 and not dry["ok"]
    plan = ariba_load.plan(records)
    assert [s["object"] for s in plan["steps"]][:2] == ["Suppliers", "SupplierContacts"]
    data, summary = cloud_templates.build(ariba_load.LAYOUTS, ["Suppliers", "SupplierContacts"], "ariba",
                                          {"version_id": "run-1"})
    assert summary["sheets"] == 2
    assert cloud_templates.read_back(data, "t.xlsx", ariba_load.LAYOUTS, "ariba")["records"] == {}
