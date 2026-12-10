"""checks/record_context.py: the context stored with each flagged record holds only known codes."""

import re
from types import SimpleNamespace
from collections import defaultdict

import pandas as pd

from checks import lifecycle, record_context
from checks.profiling import is_sensitive
from checks.types.null_check import NullCheck


def test_every_code_column_is_read_by_a_shipped_rule_of_its_module():
    seen: dict[str, set[str]] = defaultdict(set)
    for rule, _ in lifecycle.shipped_rules().values():
        seen[rule.get("module") or ""] |= set(re.findall(r"\b([A-Z][A-Z0-9_/]+\.[A-Z][A-Z0-9_]+)\b", str(rule)))
    missing = {m: [c for c in cols if c not in seen[m]] for m, cols in record_context.CODES.items()}
    assert not {m: c for m, c in missing.items() if c}


def test_no_code_column_is_sensitive():
    for cols in record_context.CODES.values():
        for col in cols:
            table, _, field = col.rpartition(".")
            assert not is_sensitive(table, field), col


def test_snapshot_keeps_only_allowed_codes_capped():
    rule = {"module": "material_master", "field": "MARA.MAKTX",  # free text the rule checks: not kept
            "applies_when": {"MBEW.STPRS": {"gt": 0}, "MARA.MTART": ["FERT"]}}  # amount: not kept
    df = pd.DataFrame({"MARA.MATNR": ["1", "2"], "MARA.MAKTX": ["Pump", "Valve"], "MBEW.STPRS": [10.5, 2.0],
                       "MARA.MTART": ["FERT", "  "], "MARA.MATKL": ["X" * 60, None], "PA0002.GESCH": ["1", "2"],
                       **{c: ["C", "C"] for c in record_context.CODES["material_master"][2:]}})
    snap = record_context.snapshot(df, rule)
    assert len(snap) == 2
    assert all(set(row) <= set(record_context.CODES["material_master"]) for row in snap)
    assert all(len(row) <= record_context.MAX_FIELDS for row in snap)
    assert snap[0]["MARA.MTART"] == "FERT" and snap[0]["MARA.MATKL"] == "X" * record_context.MAX_CHARS
    assert "MARA.MTART" not in snap[1] and "MARA.MATKL" not in snap[1]  # blanks left out
    assert record_context.columns(rule)[0] == "MARA.MTART"  # the rule's own code column first


def test_unknown_module_and_sensitive_columns_store_nothing():
    df = pd.DataFrame({"PERINFO.GENDER": ["M"], "PA0000.STAT2": ["3"]})
    assert record_context.snapshot(df, {"module": "employee_central", "field": "PERINFO.GENDER"}) == [{}]
    assert record_context.columns({"module": "nope", "field": "PA0000.STAT2"}) == []


def test_check_result_context_contains_only_allowed_fields():
    rule = {"id": "MM1", "module": "material_master", "field": "MARC.DISMM", "severity": "high",
            "dimension": "completeness", "message": "MRP type missing"}
    df = pd.DataFrame({"MARC.DISMM": [None, "PD", ""], "MARA.MTART": ["DIEN", "FERT", "HAWA"],
                       "MARA.MAKTX": ["Service", "Pump", "Valve"], "LFA1.NAME1": ["A", "B", "C"]})
    result = NullCheck(rule).run(df)
    assert result.failing_record_context == [{"MARA.MTART": "DIEN"}, {"MARA.MTART": "HAWA"}]


def _frames():
    return {
        "EMPJOBHIST": pd.DataFrame({
            "EMPJOBHIST.USERID": ["u1", "u1", "u2", "u3", "u4"],
            "EMPJOBHIST.START_DATE": ["2020-01-01", "2024-06-01", "2023-01-01", "2023-01-01", "2023-01-01"],
            "EMPJOBHIST.SEQ_NUMBER": ["1", "1", "1", "1", "1"],
            "EMPJOBHIST.STATUS": ["A", "T", "A", "U", "A"],
            "EMPJOBHIST.COUNTRY_OF_COMPANY": ["", "ZAF", "", "", ""],
            "EMPJOBHIST.COMPANY": ["", "", "KMT_BW", "", ""],
            "EMPJOBHIST.LOCATION": ["", "", "", "LOC_MZ", "LOC_X"],
        }),
        "FOCOMPANY": pd.DataFrame({"FOCOMPANY.EXTERNAL_CODE": ["KMT_BW", "KMT_MZ"],
                                   "FOCOMPANY.COUNTRY": ["BWA", "MOZ"]}),
        "FOLOCATION": pd.DataFrame({"FOLOCATION.EXTERNAL_CODE": ["LOC_MZ", "LOC_X"],
                                    "FOLOCATION.LEGAL_ENTITY": ["KMT_MZ", ""]}),
        "EMPEMPLOYMENT": pd.DataFrame({"EMPEMPLOYMENT.PERSON_ID": ["p2"], "EMPEMPLOYMENT.USERID": ["u2"]}),
    }


def test_employee_index_takes_latest_status_and_country_chain_without_default():
    idx = record_context.employee_index(_frames())
    assert idx["u1"] == {"employee.status": "T", "employee.country": "ZAF",
                         "employee.country_source": "Company country (EmpJob)"}
    assert idx["u2"]["employee.country"] == "BWA"
    assert idx["u3"]["employee.country"] == "MOZ"
    assert idx["u4"] == {"employee.status": "A"}  # no country resolvable: none invented
    assert record_context.employee_index({}) == {}


def test_enrich_adds_employee_context_by_user_or_person_and_keeps_record_codes():
    f = _frames()
    result = SimpleNamespace(
        failing_record_keys=["USERID=u1|START_DATE=2024-06-01|SEQ_NUMBER=1", "PERSON_ID=p2", "MATNR=1"],
        failing_record_context=[{"EMPJOBHIST.STATUS": "T", "employee.status": "kept"}],
    )
    record_context.enrich(result, record_context.employee_index(f), record_context.person_users(f))
    c = result.failing_record_context
    assert c[0]["employee.status"] == "kept" and c[0]["employee.country"] == "ZAF"
    assert c[1]["employee.country"] == "BWA" and c[1]["employee.status"] == "A"
    assert c[2] == {}


def test_resolve_country_order_status_label_and_unknown():
    r = record_context.resolve
    assert r({"T001W.LAND1": "ZA", "employee.country": "BWA"})["country"] == "ZA"
    got = r({"employee.country": "NAM", "employee.country_source": "Company country (FOCompany)",
             "employee.status": "S"})
    assert got == {"country": "NAM", "country_source": "Company country (FOCompany)",
                   "status_code": "S", "status_text": "Suspended",
                   "active": "Active", "status_reason": "Employee status S Suspended (EmpJob)",
                   "currency": None, "currency_source": "currency unknown"}
    assert r({"EMPPAYCOMPRECURRING.PAY_SCALE_AREA": "BWA/01"})["country"] == "BWA"
    assert r({"EMPJOBHIST.STATUS": "Q"})["status_text"] is None  # unknown code: no invented label
    assert r(None) == {"country": None, "country_source": "country unknown",
                       "status_code": None, "status_text": None,
                       "active": None, "status_reason": "status unknown",
                       "currency": None, "currency_source": "currency unknown"}


def test_state_from_flags_deletion_beats_block_blank_means_active_none_means_unknown():
    s = record_context.state
    assert s({"LFA1.LOEVM": "X", "LFA1.SPERR": "X"})[0] == "Inactive"
    assert s({"LFA1.LOEVM": "", "LFA1.SPERR": "X"}) == ("Blocked", "posting block (LFA1.SPERR = X)")
    assert s({"MARA.LVORM": ""})[0] == "Active"
    assert s({"MATNR": "1"}) == (None, "status unknown")  # no flag read: never assumed active
    assert s({}, "T")[0] == "Inactive" and s({}, "U")[0] == "Active"


def test_currency_from_record_field_then_employee_company():
    r = record_context.resolve
    assert r({"KNVV.WAERS": "ZAR", "employee.currency": "USD"})["currency"] == "ZAR"
    got = r({"employee.currency": "BWP", "employee.currency_source": "Company currency (FOCompany)"})
    assert (got["currency"], got["currency_source"]) == ("BWP", "Company currency (FOCompany)")


def test_status_columns_include_header_flags_and_blocks_and_snapshot_keeps_blank_flags():
    cols = record_context.status_columns(["LFB1"])
    assert {"LFB1.LOEVM", "LFA1.LOEVM", "LFB1.SPERR"} <= set(cols)
    df = pd.DataFrame({"LFA1.LAND1": ["ZA"], "LFA1.LOEVM": [None], "LFA1.SPERR": ["X"]})
    snap = record_context.snapshot(df, {"object_type": "vendor_master", "fields": ["LFA1.LAND1"]})
    assert snap == [{"LFA1.LAND1": "ZA", "LFA1.LOEVM": "", "LFA1.SPERR": "X"}]


def test_org_codes_give_country_and_currency_from_sap_customising_with_source():
    from checks import record_context as r

    org = r.org_index([
        ("T001", [{"BUKRS": "2000", "LAND1": "ZA", "WAERS": "ZAR"}, {"BUKRS": "4000", "LAND1": "BW", "WAERS": "BWP"}]),
        ("T001W", [{"WERKS": "4001"}]), ("T001W", [{"WERKS": "4001", "LAND1": "BW", "BWKEY": "4001"}]),
        ("T001K", [{"BWKEY": "4001", "BUKRS": "4000"}]),
        ("TVKO", [{"VKORG": "2000", "BUKRS": "2000", "WAERS": "ZAR"}]),
    ])
    plant = r.resolve(r.org_fields(r.org_codes("MATNR=7|WERKS=4001", {}), org))
    assert (plant["country"], plant["currency"]) == ("BW", "BWP")
    assert plant["country_source"] == "Plant 4001 country (T001W)"
    assert "T001K" in plant["currency_source"]
    # The record's own field wins; a code missing from customising gives nothing.
    own = r.resolve({"KNVV.WAERS": "USD", **r.org_fields({"VKORG": "2000"}, org)})
    assert (own["currency"], own["country"]) == ("USD", "ZA")
    assert r.org_fields({"BUKRS": "9999"}, org) == {}
    assert r.org_codes("KUNNR=1", {"KNB1.BUKRS": "2000", "org.BUKRS": "x"}) == {"BUKRS": "2000"}


def test_blank_currency_field_gets_derived_suggestion_filled_field_never():
    from api.services.fix_sheet import derived_suggestion

    ctx = {"org.currency": "ZAR", "org.currency_source": "Sales organisation 2000 currency (TVKO)"}
    row = {"field": "KNVV.WAERS", "current_value": "", "suggested_value": None, "context": ctx}
    derived_suggestion(row)
    assert (row["suggested_value"], row["suggestion_source"]) == ("ZAR", "Sales organisation 2000 currency (TVKO)")
    kept = {"field": "KNVV.WAERS", "current_value": "USD", "suggested_value": None, "context": ctx}
    derived_suggestion(kept)
    assert kept["suggested_value"] is None
    other = {"field": "MARA.MEINS", "current_value": "", "suggested_value": None, "context": ctx}
    derived_suggestion(other)
    assert other["suggested_value"] is None


def test_customer_vendor_material_and_sf_states_with_severity_order():
    s = record_context.state
    assert s({"KNVV.LIFSD": "01"}) == ("Blocked", "delivery block in the sales area (KNVV.LIFSD = 01)")
    assert s({"LFB1.ZAHLS": "A"})[0] == "Blocked"
    assert s({"MARC.MMSTA": "Z1"}) == ("Restricted", "plant-specific material status (T141) (MARC.MMSTA = Z1)")
    assert s({"MARC.MMSTA": "Z1", "MARC.LVORM": "X"})[0] == "Inactive"  # deletion beats material status
    assert s({"MARA.MSTAE": "", "MARA.LVORM": ""})[0] == "Active"
    assert s({"FOCOMPANY.STATUS": "I"})[0] == "Inactive"
    assert s({"USERACCOUNT.STATUS": "inactive"})[0] == "Inactive"  # text status, any case
    assert s({"POSITION.EFFECTIVE_STATUS": "A"})[0] == "Active"
    assert {"KNVV.AUFSD", "MVKE.VMSTA", "FOLOCATION.STATUS"} <= set(
        record_context.status_columns(["KNVV", "MVKE", "FOLOCATION"]))


def test_purchasing_org_and_country_currency_fallback():
    from checks import record_context as r

    org = r.org_index([
        ("T001", [{"BUKRS": "2000", "LAND1": "ZA", "WAERS": "ZAR"}]),
        ("T024E", [{"EKORG": "2000", "BUKRS": "2000"}]),
        ("T005", [{"LAND1": "NA", "WAERS": "NAD"}, {"LAND1": "ZA", "WAERS": "ZAR"}]),
    ])
    po = r.org_fields(r.org_codes("LIFNR=1|EKORG=2000", {}), org)
    assert (po["org.country"], po["org.currency"]) == ("ZA", "ZAR")
    assert "T024E" in po["org.currency_source"]
    # No organisation code: the record's own country gives the country currency (T005).
    own = r.resolve({"KNA1.LAND1": "NA", **r.org_fields(r.org_codes("KUNNR=1", {"KNA1.LAND1": "NA"}), org)})
    assert (own["country"], own["currency"], own["currency_source"]) == ("NA", "NAD", "Country NA currency (T005)")
    assert r.org_fields({"LAND1": "XX"}, org) == {}


def test_employee_index_ignores_future_dated_rows_until_they_take_effect():
    f = {"EMPJOBHIST": pd.DataFrame({
        "EMPJOBHIST.USERID": ["u1", "u1", "u2", "u2"],
        "EMPJOBHIST.START_DATE": ["2020-01-01", "2999-01-01", "2998-01-01", "2999-01-01"],
        "EMPJOBHIST.SEQ_NUMBER": ["1", "1", "1", "1"],
        "EMPJOBHIST.STATUS": ["A", "T", "A", "T"]})}
    idx = record_context.employee_index(f)
    assert idx["u1"]["employee.status"] == "A"  # future termination not yet in effect
    assert idx["u2"]["employee.status"] == "A"  # hire not yet started: first future row
    assert not idx["u1"].get("employee.not_started")
    assert idx["u2"]["employee.not_started"] == "1"  # ...and never counted active
    assert record_context.inactive_employee(idx["u2"]) and not record_context.inactive_employee(idx["u1"])
    assert record_context.state({"employee.not_started": "1"}, "A")[0] == "Inactive"
    # the snapshot date, not the wall clock, decides: as of 2998-06-01 the u2 hire has started
    assert not record_context.employee_index(f, "2998-06-01")["u2"].get("employee.not_started")


def test_blank_or_missing_status_is_never_assumed_inactive():
    assert not record_context.inactive_employee(None)
    assert not record_context.inactive_employee({"employee.country": "ZAF"})
    assert record_context.inactive_employee({"employee.status": "T"})


def test_inactive_records_and_clean_record_tracker_are_active_only():
    from api.services.scoring import CleanRecords
    f = {"EMPJOBHIST": pd.DataFrame({"EMPJOBHIST.USERID": ["u1", "u2", "u3", "u4"],
                                     "EMPJOBHIST.START_DATE": ["2020-01-01", "2020-01-01", "2020-01-01", "2999-01-01"],
                                     "EMPJOBHIST.SEQ_NUMBER": ["1"] * 4, "EMPJOBHIST.STATUS": ["A", "T", "A", "A"]}),
         "EMPEMPLOYMENT": pd.DataFrame({"EMPEMPLOYMENT.USERID": ["u1", "u2", "u3", "u4"]})}
    idx = record_context.employee_index(f)
    gone, n = record_context.inactive_records(f, "EMPEMPLOYMENT", ("USERID",), idx)
    assert gone == {("u2",), ("u4",)} and n == 2
    assert record_context.inactive_records(f, "EMPEMPLOYMENT", ("USERID",), {}) == (set(), 0)
    t = CleanRecords("EMPEMPLOYMENT", ("USERID",), 4)
    t.exclude, t.records = gone, 4 - n
    t.add("R1", pd.Series(["USERID=u1", "USERID=u2", "USERID=u4"]))
    r = t.result()
    assert r["clean_records"]["failing_records"] == 1 and r["clean_record_pct"] == 50.0


def test_termination_row_without_country_keeps_the_last_known_country():
    f = {"EMPJOBHIST": pd.DataFrame({
        "EMPJOBHIST.USERID": ["u1", "u1"],
        "EMPJOBHIST.START_DATE": ["2020-01-01", "2024-06-01"],
        "EMPJOBHIST.SEQ_NUMBER": ["1", "1"],
        "EMPJOBHIST.STATUS": ["A", "T"],
        "EMPJOBHIST.COUNTRY_OF_COMPANY": ["NAM", ""],
        "EMPJOBHIST.COMPANY": ["", ""],
        "EMPJOBHIST.LOCATION": ["", ""]})}
    idx = record_context.employee_index(f)
    assert idx["u1"]["employee.status"] == "T"
    assert idx["u1"]["employee.country"] == "NAM"
