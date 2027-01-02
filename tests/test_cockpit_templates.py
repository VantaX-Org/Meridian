"""Slice P1.3: collection templates in a Migration Cockpit object's layout, offline on a synthetic Cockpit template
and the static ECC 6 DDIC bundle. Structure and sheet names here are synthetic; DDIC names come from the bundle."""
import io

import pandas as pd
import pytest
from openpyxl import load_workbook

from api.services import sf_roundtrip as rt
from api.services.migration import cockpit_templates as ct
from api.services.migration import mapping_packs as mp
from api.services.migration import staging_load as sl
from api.services.migration import workbook_formats as wf
from sap.ddic import get_dictionary

SS = "urn:schemas-microsoft-com:office:spreadsheet"
FIELD_LIST = ["Sheet Name", "Group Name", "Field Description", "Importance", "Type", "Length", "Decimal",
              "SAP Structure", "SAP Field"]


def _xml(*sheets) -> bytes:
    def row(cells):
        return "<Row>" + "".join(f'<Cell><Data ss:Type="String">{c}</Data></Cell>' for c in cells) + "</Row>"

    body = "".join(f'<Worksheet ss:Name="{n}"><Table ss:ExpandedRowCount="99">{"".join(map(row, rows))}</Table>'
                   f"</Worksheet>" for n, rows in sheets)
    return (f'<?xml version="1.0"?><?mso-application progid="Excel.Sheet"?><Workbook xmlns="{SS}" xmlns:ss="{SS}">'
            f"{body}</Workbook>").encode()


def template() -> bytes:
    return _xml(
        ("Introduction", [["Synthetic template"]]),
        ("Field List", [
            FIELD_LIST,
            ["Personal Data", "Key", "Personnel number", "Mandatory for sheet", "Text", "8", "", "S_PERSONAL", "PERNR"],
            ["", "Key", "Start date", "Mandatory for sheet", "Date", "8", "", "S_PERSONAL", "BEGDA"],
            ["", "", "Last name", "Mandatory for sheet", "Text", "40", "", "S_PERSONAL", "NACHN"],
            ["", "", "First name", "", "Text", "40", "", "S_PERSONAL", "VORNA"],
            ["", "", "Gender", "", "Text", "1", "", "S_PERSONAL", "GESCH"],
            ["", "", "Form of address", "", "Text", "1", "", "S_PERSONAL", "ANRED"],
            ["", "", "Nobody holds it", "", "Text", "4", "", "S_PERSONAL", "ZZNONE"],
            ["", "", "Not on the sheet", "", "Text", "4", "", "S_PERSONAL", "RUFNM"],
        ]),
        ("Personal Data", [
            ["Personnel number*", "Start date*", "Last name*", "First name", "Gender", "Form of address",
             "Nobody holds it"],
            ["PERNR", "BEGDA", "NACHN", "VORNA", "GESCH", "ANRED", "ZZNONE"],
        ]),
    )


def _prefill():
    pack = {**mp.shipped()["sap_hcm_infotypes"], "target": "sap_hcm", "targets": {}, "value_maps": {}}
    src = {"PA0002": pd.DataFrame({"PERNR": ["00000001", "00000002"], "BEGDA": ["20200101", "20210301"],
                                   "ENDDA": ["99991231", "99991231"], "VORNA": ["Ann", "Bo"],
                                   "NACHN": ["Example", ""], "GESCH": ["2", "1"]})}
    rows, report = ct.prefill_rows(pack, src)
    return pack, rows, report


def _help(book) -> dict[str, dict]:
    rows = list(book["Help"].iter_rows(values_only=True))
    return {r[2]: dict(zip(rows[0], r)) for r in rows[1:]}


def _lists(ws) -> dict[str, str]:
    return {str(dv.sqref).split(":")[0].rstrip("0123456789"): dv.formula1 for dv in ws.data_validations.dataValidation}


def test_template_layout_wins_with_help_dropdowns_prefill_and_marker():
    pack, rows, _ = _prefill()
    sheets = ct.from_template(template(), "employee.xml")
    assert [s.name for s in sheets] == ["Personal Data"]
    data, summary = ct.build(sheets, get_dictionary("ecc6"), prefill=rows,
                             marker=ct.marker_of(pack, basis="template", template_file="employee.xml",
                                                 migration_object="SYNTHETIC_OBJECT"))
    book = load_workbook(io.BytesIO(data))
    ws = book["Personal Data"]
    # the template's own two header rows, unchanged; data from row 3
    assert [c.value for c in ws[1]][:7] == ["Personnel number*", "Start date*", "Last name*", "First name", "Gender",
                                            "Form of address", "Nobody holds it"]
    assert [c.value for c in ws[2]][:7] == ["PERNR", "BEGDA", "NACHN", "VORNA", "GESCH", "ANRED", "ZZNONE"]
    assert ws.cell(1, 8).value == ct.STATUS
    # prefill through the sap_hcm pack, paired by shared field names; a date in its DDIC form
    assert [c.value for c in ws[3]][:5] == ["00000001", "20200101", "Example", "Ann", "2"]
    assert ws.cell(3, 8).value == ct.FROM_SOURCE and ws.cell(4, 8).value == ct.TO_FILL  # NACHN blank, mandatory
    assert ws.cell(3, 6).value is None  # ANRED: the pack gave nothing, so it stays blank
    # dropdowns: GESCH's domain fixed values (DD07L) without the blank value; no check-table values read
    assert _lists(ws) == {"E": '"1,2"'}
    h = _help(book)
    assert h["GESCH"]["DDIC field"] == "PA0002.GESCH" and h["GESCH"]["Fixed values"] == "1 (Male), 2 (Female)"
    assert h["ANRED"]["Check table"] == "T522G.ANRED" and "not read" in h["ANRED"]["Note"]
    assert h["PERNR"]["Required"] == "yes" and h["VORNA"]["Required"] is None
    assert h["ZZNONE"]["DDIC field"] is None and "not in the DDIC" in h["ZZNONE"]["Note"]
    assert "not on the sheet" in h["RUFNM"]["Note"]
    assert summary["sheets"]["Personal Data"] == {"sheet": "Personal Data", "columns": 7, "required": 3, "lists": 1,
                                                 "prefilled": 2, "required_blank": 1, "entity": "PA0002", "ddic": 7}
    assert book["_meridian"].sheet_state == "hidden"
    marker = {r[0]: r[1] for r in book["_meridian"].iter_rows(values_only=True)}
    assert marker["layout"] == ct.KIND and marker["migration_object"] == "SYNTHETIC_OBJECT" and "sha256" in marker["pack"]


def test_check_table_values_become_a_dropdown_when_read():
    sheets = ct.from_template(template(), "employee.xml")
    data, _ = ct.build(sheets, get_dictionary("ecc6"), ddic={"S_PERSONAL": "PA0002"},
                       config={"T522G": [{"MOLGA": "99", "ANRED": "2"}, {"MOLGA": "99", "ANRED": "1"}]})
    lists = _lists(load_workbook(io.BytesIO(data))["Personal Data"])
    assert lists["F"] == '"1,2"' and lists["E"] == '"1,2"'  # ANRED from T522G, GESCH from its domain


def test_a_column_no_ddic_table_holds_is_never_guessed():
    sheets = ct.from_template(template(), "employee.xml")
    data, summary = ct.build(sheets, get_dictionary("ecc6"))  # no pack, no ddic: S_PERSONAL is not a DDIC table
    assert summary["sheets"]["Personal Data"]["ddic"] == 0 and summary["dropdowns"] == 0
    assert _help(load_workbook(io.BytesIO(data)))["GESCH"]["DDIC field"] is None


def test_filled_workbook_goes_back_into_the_cockpit_xml_template():
    _, rows, _ = _prefill()
    sheets = ct.from_template(template(), "employee.xml")
    data, _ = ct.build(sheets, get_dictionary("ecc6"), prefill=rows, marker={"basis": "template"})
    book = load_workbook(io.BytesIO(data))
    book["Personal Data"]["C4"] = "Sample"  # the customer fills the blank mandatory cell
    buf = io.BytesIO()
    book.save(buf)
    out, ext = ct.to_cockpit(buf.getvalue(), template(), "employee.xml")
    assert ext == "xml" and b"mso-application" in out
    back = wf.read_source(out, "employee.xml")
    assert [n for n, _ in back.sheets] == ["Introduction", "Field List", "Personal Data"]
    got = dict(back.sheets)["Personal Data"]
    assert [list(r)[:5] for r in got[2:]] == [["00000001", "20200101", "Example", "Ann", "2"],
                                              ["00000002", "20210301", "Sample", "Bo", "1"]]


def test_an_excel_error_is_refused_with_its_cell():
    sheets = ct.from_template(template(), "employee.xml")
    data, _ = ct.build(sheets, get_dictionary("ecc6"))
    book = load_workbook(io.BytesIO(data))
    book["Personal Data"]["A3"] = "00000009"
    book["Personal Data"]["C3"] = "#N/A"  # a formula is read as its (absent) value, never evaluated
    buf = io.BytesIO()
    book.save(buf)
    with pytest.raises(rt.InvalidValues) as e:
        ct.read_rows(buf.getvalue())
    assert e.value.rows == [{"sheet": "Personal Data", "row": 3, "field": "NACHN", "reason": e.value.rows[0]["reason"]}]


def test_not_a_cockpit_template_is_refused():
    with pytest.raises(ct.WorkbookError):
        ct.from_template(_xml(("Data", [["A"]])), "x.xml")


def test_without_a_template_the_staging_structures_give_the_layout():
    stg = "/1LT/DSXYZ000009"
    fields = [sl.StagingField("MANDT", True, "CLNT", 3), sl.StagingField("PERNR", True, "NUMC", 8),
              sl.StagingField("BEGDA", True, "DATS", 8), sl.StagingField("NACHN", False, "CHAR", 40),
              sl.StagingField("GESCH", False, "CHAR", 1)]
    _, rows, _ = _prefill()
    data, summary = ct.build(ct.from_staging({stg: fields}), get_dictionary("ecc6"), prefill=rows,
                             marker={"basis": "staging"})
    book = load_workbook(io.BytesIO(data))
    ws = book["_1LT_DSXYZ000009"]
    assert [c.value for c in ws[1]] == ["PERNR", "BEGDA", "NACHN", "GESCH", ct.STATUS]  # no client field
    assert [c.value for c in ws[2]][:4] == ["Personnel number", "Start Date", "Last Name", "Gender Key"]
    assert summary["sheets"][stg]["entity"] == "PA0002" and _lists(ws) == {"D": '"1,2"'}
    df = ct.frames(data)[stg]
    assert list(df.columns) == ["PERNR", "BEGDA", "NACHN", "GESCH"] and len(df) == 2
    df.loc[1, "NACHN"] = "Sample"
    assert sl.validate(df, fields)["ok"]


# ── the route's worker ──

def _route(monkeypatch, env):
    import api.services.migration.export as ex
    import sap.ddic_target_rules as dtr
    from api.routes import staging_load as route
    from tests.test_staging_load import GOOD, _route_work

    _, conn, opened, rid = _route_work(monkeypatch, env)
    monkeypatch.setattr(ex, "load_run_tables", lambda s, run: ({"MARA": GOOD}, get_dictionary("ecc6")))
    monkeypatch.setattr(dtr, "config_rows", lambda s, sid: {})
    return route._template_work, opened, rid


def test_route_staging_layout_reads_the_target_and_prefills_the_run(monkeypatch):
    from tests.test_staging_load import GOOD, STG

    work, opened, rid = _route(monkeypatch, "QAS")
    data, summary = work("t", rid, "Z_MATERIAL", None)
    assert opened == ["tgt"] and summary["sheets"][STG]["entity"] == "MARA"
    assert summary["prefilled_rows"] == len(GOOD)
    assert ct.frames(data)[STG]["MATNR"].tolist() == GOOD["MATNR"].tolist()


def test_route_never_reads_a_production_target(monkeypatch):
    from fastapi import HTTPException

    work, opened, rid = _route(monkeypatch, "PRD")
    with pytest.raises(HTTPException) as e:
        work("t", rid, None, None)
    assert e.value.status_code == 409 and opened == []


def test_route_with_a_template_connects_to_nothing(monkeypatch):
    work, opened, rid = _route(monkeypatch, "PRD")
    data, summary = work("t", rid, None, (template(), "employee.xml"))
    assert opened == [] and list(summary["sheets"]) == ["Personal Data"]
