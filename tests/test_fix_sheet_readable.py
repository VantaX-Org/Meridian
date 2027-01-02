"""The fix sheet in business words (api/services/fix_sheet.py, api/routes/work.py _readable): key columns named by
SAP with their technical names, the record's name under its object's heading, the field's description beside its
SAP name, possible values with meanings, and the ids the import reads kept at the end."""
import io

import openpyxl

from api.routes.work import _readable
from api.services.branded_xlsx import SheetSpec, build_workbook
from api.services.fix_sheet import possible_values, readable_key, split_key


def _row(key: str, module: str = "material_master", **kw) -> dict:
    return {"module": module, "record_key": key, "name": "Hex bolt M8", "check_id": "MM014", "severity": "high",
            "message": "Unit is not valid", "field": "MARA.MEINS", "rule_module": module,
            "valid_values": {"EA": "each", "KG": "kilogram"}, "current_value": "ST", "suggested_value": "EA",
            "new_value": None, "decision": None, "reason": None, **kw}


def test_one_object_gets_sap_named_key_columns_and_readable_values():
    cols, rows = _readable([_row("MATNR=000000000000000101|WERKS=3000")])
    headers = [c.header for c in cols]
    assert headers[:14] == ["Material number (MATNR)", "Plant (WERKS)", "Material name", "Country", "Country source",
                            "Employee status code", "Employee status", "Active?", "Why active or inactive", "Currency",
                            "Currency source", "Record context", "Field description", "SAP field"]
    assert ["Where to fix in SAP", "Rule", "Problem"] == headers[14:17]
    assert ["How to fix", "Why it matters", "Rule source"] == headers[18:21]
    assert headers.index("Suggestion basis") == headers.index("Suggested value") + 1
    assert headers[-6:] == ["Object", "Record", "Check", "Row check", "Current code", "Also fixes"]  # the import's headers, unchanged
    r = rows[0]
    assert (r["key:MATNR"], r["key:WERKS"]) == ("000000000000000101", "3000")
    assert (r["field_name"], r["sap_field"]) == ("Base unit of measure", "MARA-MEINS")
    assert r["possible"] == "EA (each), KG (kilogram)"
    assert (r["current_text"], r["suggested_text"]) == ("ST", "EA (each)")


def test_mixed_objects_keep_the_record_as_one_readable_text():
    cols, rows = _readable([_row("MATNR=1|WERKS=3000"), _row("LIFNR=7|BUKRS=1000", module="accounts_payable")])
    headers = [c.header for c in cols]
    assert headers[:3] == ["Object name", "Key", "Material name"]
    assert rows[1]["record_text"] == "Vendor number 7, Company code 1000"
    assert rows[1]["object_name"] != "accounts_payable"


def test_workbook_keeps_leading_zeros_and_offers_the_decisions():
    cols, rows = _readable([_row("MATNR=000000000000000101|WERKS=3000")])
    wb = openpyxl.load_workbook(io.BytesIO(build_workbook(
        tenant_name="T", run_label=None, run_id="r", title="Fix sheet", sheets=[SheetSpec("Fix sheet", cols, rows)])))
    ws = wb["Fix sheet"]
    assert ws["A2"].value == "000000000000000101"
    assert any('"fix,not an issue,accept risk"' in (dv.formula1 or "") for dv in ws.data_validations.dataValidation)


def test_long_value_lists_are_capped_and_keys_split():
    assert possible_values([{"value": str(i), "label": None} for i in range(25)]).endswith("and 5 more")
    assert split_key("000101") == [("", "000101")] and readable_key("000101") == "000101"


def test_record_context_gives_country_how_to_fix_and_suggestion_basis():
    """A missing currency on a legal entity is only fixable when the sheet says which country the record is in."""
    cols, rows = _readable([_row("EXTERNALCODE=KMT_BW", module="employee_central",
                                 context={"FO_LEGAL_ENTITY_LOCAL.COUNTRY": "BWA", "EMPJOB.COMPANY": "KMT_BW"},
                                 rule_fix="Set the legal entity currency.", record_fix=None, value_fix=None,
                                 why_it_matters="Payroll cannot post.", sap_impact="EC Payroll stops.",
                                 rule_authority="SAP note 1", suggestion_source="rule", confidence="high")])
    r = rows[0]
    assert r["country"] == "BWA" and r["country_source"] == "Record field FO_LEGAL_ENTITY_LOCAL.COUNTRY"
    assert "BWA" in r["record_context"] and "KMT_BW" in r["record_context"]
    assert r["how_to_fix"] == "Set the legal entity currency."
    assert r["why"] == "Payroll cannot post. SAP impact: EC Payroll stops."
    assert r["suggestion_basis"] == "Rule fix, high confidence"


def test_country_from_pay_scale_prefix_and_nothing_guessed():
    from api.routes.work import _record_context
    assert _record_context({"COMPINFO.PAY_SCALE_TYPE": "BWA/01"})[1] == "BWA"
    assert _record_context({"COMPINFO.PAY_COMPONENT_TYPE": "BASE"})[1] is None
    assert _record_context(None) == (None, None)


def test_rule_yaml_fills_how_to_fix_and_why_when_the_finding_has_none():
    """Prod findings carry no fix text; the sheet takes the rule's fix_map entry, why and SAP impact from YAML."""
    from api.routes.work import _sheet_detail
    d = _sheet_detail({"check_id": "BEN001", "current_value": "", "module": "benefits"})
    assert d["how_to_fix"] and "USERID" in d["how_to_fix"]
    assert d["why"] and "SAP impact:" in d["why"]
    assert d["authority"].startswith("Meridian practice: ")  # checks.rule_sources: the rule's source with its reason
    assert _sheet_detail({"check_id": "NO_SUCH_RULE"})["how_to_fix"] is None


def test_employee_status_and_country_columns_with_help():
    """Every SF exception row names the employee's latest status (code and text) and country; a record with
    neither says country unknown and leaves the country blank, never a default."""
    cols, rows = _readable([
        _row("USERID=u1|START_DATE=2024-01-01|SEQ_NUMBER=1", module="employee_central",
             context={"employee.status": "T", "employee.country": "ZAF",
                      "employee.country_source": "EmpJob company country"}),
        _row("USERID=u2|START_DATE=2024-01-01|SEQ_NUMBER=1", module="employee_central", context={}),
    ])
    by_key = {c.key: c for c in cols}
    for k in ("country", "country_source", "status_code", "status_text"):
        assert by_key[k].help, k  # shown in the Instructions sheet
    assert (rows[0]["status_code"], rows[0]["status_text"], rows[0]["country"]) == ("T", "Terminated", "ZAF")
    assert rows[1]["country"] is None and rows[1]["country_source"] == "country unknown"


def test_full_record_fields_follow_the_import_columns():
    """Every extracted field of the record (rec:...) rides along, the ones no rule reads included; the import's
    exact-header columns stay unchanged before them."""
    cols, rows = _readable([_row("MATNR=1|WERKS=3000", **{"rec:MARA.MTART": "HAWA", "rec:MARA.MEINS": "ST"})])
    headers = [c.header for c in cols]
    assert headers[-8:] == ["Object", "Record", "Check", "Row check", "Current code", "Also fixes",
                            "MARA.MTART (Material type)",
                            "MARA.MEINS (Base unit of measure)"]
    assert rows[0]["rec:MARA.MTART"] == "HAWA"  # a field the failing MEINS rule does not read


def test_sf_location_names_the_screen_to_fix_in():
    # 2026-12-03: stewards asked where in SuccessFactors each flagged field lives
    from api.services.fix_sheet import sf_location

    assert sf_location("COMPINFO.PAY_COMPONENT").startswith("People Profile › Employment Information › Compensation Information")
    assert sf_location("FOCOMPANY.COUNTRY").startswith("Admin Center › Manage Organization, Pay and Job Structures")
    assert sf_location("MARA.MATNR") is None and sf_location(None) is None


def test_customer_location_names_the_sap_transaction_and_tab():
    # every customer row says where in SAP to fix it, like the SuccessFactors screens; fields are real DDIC fields
    from api.services.fix_sheet import CUSTOMER_FIELD_LOCATIONS, CUSTOMER_LOCATIONS, customer_location
    from sap.ddic import get_dictionary

    assert customer_location("KNA1.STCD1") == "XD02 (S/4: BP) › General data › Control data"
    assert customer_location("KNVP.KUNN2").endswith("Sales area data › Partner functions")
    assert customer_location("KNKK.KLIMK").startswith("FD32")
    assert customer_location("KNVV.AUFSD").startswith("VD05")
    assert customer_location("ADR6.SMTP_ADDR", "sd_customer_master").endswith("Communication (e-mail)")
    assert customer_location("ADR6.SMTP_ADDR", "accounts_payable") is None  # vendors share addresses
    assert customer_location("MARA.MATNR") is None and customer_location(None) is None
    ecc = get_dictionary("ecc")
    assert [k for k in CUSTOMER_FIELD_LOCATIONS if not ecc.field(*k.split("."))] == []
    assert [t for t in CUSTOMER_LOCATIONS if not ecc.table(t)] == []


def test_customer_sheet_gets_where_to_fix_in_sap_column_material_does_not():
    customer = _row("KUNNR=0000100001", module="sd_customer_master", field="KNA1.STCD1", check_id="SDCM001")
    cols, rows = _readable([customer])
    assert "Where to fix in SAP" in [c.header for c in cols]
    assert rows[0]["sap_location"].endswith("Control data")
    _, rows = _readable([_row("MATNR=1|WERKS=3000")])
    assert rows[0]["sap_location"].startswith("MM02")  # material rows name the MM02 view instead


def test_mm_location_names_the_material_view_to_fix_in():
    """Material rows say which MM02 view holds the field; the column only shows when a row has one."""
    from api.services.fix_sheet import mm_location

    assert mm_location("MARA.MATKL") == "MM02 › Basic data 1"
    assert mm_location("MARC.EKGRP") == "MM02 › Purchasing"  # field view wins over the table default
    assert mm_location("MARC.DISMM") == "MM02 › MRP 1"
    assert mm_location("MBEW.ZPLP1") == "MM02 › Costing 2"
    assert mm_location("KNA1.KUNNR") is None and mm_location(None) is None
    cols, rows = _readable([_row("MATNR=1|WERKS=3000")])
    assert "Where to fix in SAP" in [c.header for c in cols]
    assert rows[0]["sap_location"].startswith("MM02 › ")
