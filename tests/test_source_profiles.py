"""Source profiles (api/services/migration/source_profiles.py): a file or a read-only database, read under a profile
that is data, reaches the generic_hr_csv pack with no code change. Synthetic fixtures only."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from api.services.migration import mapping_packs as mp
from api.services.migration import source_profiles as sp
from api.services.migration.workbook_formats import WorkbookError

CSV = Path(__file__).parent / "fixtures" / "source_profiles" / "payroll_export.csv"

# the export's own headers to the pack's neutral columns: what a user types in the profile screen
CSV_COLUMNS = {
    "Emp No": "employee_id", "Title": "salutation", "Given name": "first_name", "Family name": "last_name",
    "Sex": "gender", "Date of birth": "birth_date", "Valid from": "effective_date", "Hired": "hire_date",
    "Company": "legal_entity", "Unit": "business_unit", "Division": "division", "Dept": "department",
    "Site": "location", "Cost centre": "cost_centre", "Grade": "pay_grade", "Job": "job_code",
    "Job title": "job_title", "Role class": "employee_class", "FTE": "fte", "Hours": "standard_hours",
    "Reason": "event_reason", "Street": "street", "Town": "city", "Post code": "postal_code", "Country": "country",
    "E-mail": "email", "Phone": "phone", "Dial code": "phone_country_code", "Pay code": "pay_component",
    "Amount": "pay_amount", "Cur": "pay_currency", "Freq": "pay_frequency", "Pay group": "pay_group",
    "IBAN": "iban", "BIC": "swift", "Bank country": "bank_country", "Pay method": "payment_method",
    "Nationality": "nationality", "Birth country": "birth_country", "Position": "position",
}
SQL_COLUMNS = {
    "staff_no": "employee_id", "salute": "salutation", "fname": "first_name", "lname": "last_name", "sex": "gender",
    "dob": "birth_date", "eff_dt": "effective_date", "start_dt": "hire_date", "co": "legal_entity",
    "bu": "business_unit", "divn": "division", "dept": "department", "loc": "location", "cc": "cost_centre",
    "grade": "pay_grade", "job": "job_code", "title": "job_title", "cls": "employee_class", "fte": "fte",
    "hrs": "standard_hours", "reason": "event_reason", "mail": "email", "nat": "nationality",
    "birth_ctry": "birth_country", "pos": "position",
}


def make_sqlite(path: str) -> str:
    """A synthetic HR database: one history table with its own column names and m/d/Y text dates."""
    con = sqlite3.connect(path)
    cols = list(SQL_COLUMNS)
    con.execute(f"CREATE TABLE staff_history ({', '.join(c + ' TEXT' for c in cols)})")
    con.execute("CREATE TABLE unrelated (x INTEGER)")
    rows = [
        ("S-7", "MR", "Alex", "Sample", "M", "04/23/1985", "03/01/2018", "03/01/2018", "C100", "BU1", "DIV1", "D10",
         "L1", "CC10", "G5", "J100", "Analyst", "1", "1", "40", "HIRNEW", "as@example.test", "GBR", "GBR", "P-7"),
        ("S-7", "MR", "Alex", "Sample", "M", "04/23/1985", "01/15/2022", "03/01/2018", "C100", "BU1", "DIV1", "D20",
         "L1", "CC10", "G6", "J200", "Lead analyst", "1", "1", "40", "DATACHG", "as@example.test", "GBR", "GBR", "P-8"),
        ("S-9", "MS", "Bea", "Example", "F", "12/01/1990", "06/30/2021", "06/30/2021", "C100", "BU1", "DIV1", "D10",
         "L1", "CC10", "G4", "J100", "Analyst", "1", "0.5", "20", "HIRNEW", "be@example.test", "IRL", "IRL", "P-9"),
    ]
    con.executemany(f"INSERT INTO staff_history VALUES ({', '.join('?' * len(cols))})", rows)
    con.commit()
    con.close()
    return path


def test_semicolon_cp1252_title_line_and_day_first_dates_are_profiled():
    got = sp.sniff(CSV.read_bytes(), CSV.name)
    assert len(got) == 1
    prof, rep = got[0]["profile"], got[0]["report"]
    assert prof["delimiter"] == ";" and prof["encoding"] == "cp1252" and prof["header_row"] == 2
    assert prof["date_format"] == "%d.%m.%Y"
    assert prof["date_columns"] == ["Date of birth", "Valid from", "Hired"]
    assert rep["rows"] == 3 and "Given name" in rep["columns"]


def test_profile_read_renames_converts_dates_and_decimals_and_counts_keys():
    prof = sp.sniff(CSV.read_bytes(), CSV.name)[0]["profile"]
    prof.update(table="hr_export", columns=CSV_COLUMNS, keys=["Emp No", "Valid from"], decimal=",")
    src, rep = sp.read_file(CSV.read_bytes(), CSV.name, [prof])
    df = src["hr_export"]
    assert list(df["effective_date"]) == ["2019-02-01", "2021-07-01", "2020-09-15"]
    assert df["first_name"].iloc[2] == "Zoë" and df["fte"].iloc[2] == "0.8"
    assert rep["hr_export"]["keys"] == {"columns": ["employee_id", "effective_date"], "blank": 0, "repeated": 0}
    assert rep["hr_export"]["date_cells_unparsed"] == 0


def test_ambiguous_day_and_month_first_is_reported():
    df = pd.DataFrame({"d": ["01/02/2020", "03/04/2021"]}, dtype=object)
    got = sp.sniff_dates(df)
    assert got["date_format"] == "%d/%m/%Y" and "%m/%d/%Y" in got["ambiguous"]
    # a day above 12 settles it; ids and amounts are never dates
    got = sp.sniff_dates(pd.DataFrame({"d": ["12/31/2020"], "id": ["10011001"], "amt": ["1.5"]}, dtype=object))
    assert got == {"date_format": "%m/%d/%Y", "date_columns": ["d"], "iso_columns": [], "ambiguous": []}


def test_an_odd_delimiter_is_sniffed_and_a_given_encoding_is_used():
    data = "id~name~since\n1~Ærø~2020-01-01\n".encode("latin-1")
    prof = sp.sniff(data, "x.txt")[0]["profile"]
    assert prof["delimiter"] == "~"
    src, _ = sp.read_file(data, "x.txt", [{**prof, "encoding": "latin-1"}])
    assert src["x"]["name"].iloc[0] == "Ærø"
    with pytest.raises(WorkbookError):
        sp.read_file("a;b\n1;2\n".encode("utf-16"), "y.csv", [{"encoding": "ascii", "delimiter": ";"}])


def test_generic_pack_reads_any_export_through_its_profile():
    prof = sp.sniff(CSV.read_bytes(), CSV.name)[0]["profile"]
    prof.update(table="hr_export", columns=CSV_COLUMNS, decimal=",")
    src, _ = sp.read_file(CSV.read_bytes(), CSV.name, [prof])
    pack = mp.shipped()["generic_hr_csv"]
    v = mp.validate(pack, mp.source_fields_file(src))
    assert v["valid"], v["errors"]
    # columns this export lacks are warnings, the fields blank
    assert any("absent_columns" in w["message"] for w in v["warnings"])
    res = mp.apply(pack, src)
    assert len(res["rows"]["EmpJob"]) == 3 and len(res["rows"]["PerPerson"]) == 2
    start = sorted(r["startDate"] for _, r, _ in res["rows"]["EmpJob"])
    assert start == ["2019-02-01", "2020-09-15", "2021-07-01"]


def test_without_absent_blank_a_missing_column_stays_an_error():
    pack = {**mp.shipped()["generic_hr_csv"], "source": {"type": "file"}}
    v = mp.validate(pack, {"hr_export": {"employee_id"}})
    assert not v["valid"]


def test_an_uploaded_sqlite_database_opens_read_only_and_reads_its_own_tables_only(tmp_path):
    data = Path(make_sqlite(str(tmp_path / "hr.db"))).read_bytes()
    got = sp.sniff(data, "hr.db")
    assert {g["profile"]["source_table"] for g in got} == {"staff_history", "unrelated"}
    hist = next(g for g in got if g["profile"]["source_table"] == "staff_history")
    assert hist["profile"]["date_format"] == "%m/%d/%Y"
    assert hist["profile"]["date_columns"] == ["dob", "eff_dt", "start_dt"]
    db = sp.SqliteFile(data)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly|read-only|query_only"):
            db.con.execute("INSERT INTO unrelated VALUES (1)")
        with pytest.raises(sp.ProfileError):
            db.read({"source_table": 'staff_history"; DROP TABLE unrelated; --'})
    finally:
        db.close()
    src, rep = sp.read_sqlite(data, [{"source_table": "staff_history", "table": "hr_export", "columns": SQL_COLUMNS,
                                      "date_format": "%m/%d/%Y", "date_columns": ["dob", "eff_dt", "start_dt"]}])
    assert rep["hr_export"]["rows"] == 3
    assert list(src["hr_export"]["effective_date"]) == ["2018-03-01", "2022-01-15", "2021-06-30"]
    with pytest.raises(sp.ProfileError):
        sp.SqliteFile(b"not a database")


def test_a_database_connection_is_read_through_the_external_db_guard(monkeypatch):
    from api.services import external_db as xdb
    seen = {}

    def fetch(conn, password, *, table, query, limit=xdb.MAX_ROWS):
        seen.update(table=table, query=query)
        return pd.DataFrame({"staff_no": ["S-1"], "eff_dt": [__import__("datetime").date(2020, 5, 1)]}), False

    monkeypatch.setattr(xdb, "fetch", fetch)
    src, rep = sp.read_connection({"host": "h"}, "pw", [{"source_table": "staff", "schema": "hr", "table": "hr_export",
                                                         "columns": {"staff_no": "employee_id"}}])
    assert seen == {"table": ("hr", "staff"), "query": None}  # a table, never SQL text
    assert src["hr_export"].to_dict("records") == [{"employee_id": "S-1", "eff_dt": "2020-05-01"}]
    monkeypatch.setattr(xdb, "fetch", lambda *a, **k: (pd.DataFrame({"x": ["1"]}), True))
    with pytest.raises(sp.ProfileError, match="rows"):
        sp.read_connection({}, "pw", [{"source_table": "staff"}])


def test_dry_run_of_a_profiled_file_is_clean_against_a_destination_catalogue():
    from sap.successfactors import catalogue
    from tests.test_mapping_packs import _edmx
    # a destination with every property the SF target map writes and the entity keys SAP documents
    keys = {"PerPerson": ["personIdExternal"], "PerPersonal": ["personIdExternal", "startDate"],
            "PerAddressDEFLT": ["personIdExternal", "addressType", "startDate"],
            "PerEmail": ["personIdExternal", "emailType"], "PerPhone": ["personIdExternal", "phoneType"],
            "EmpEmployment": ["personIdExternal", "userId"], "EmpJob": ["userId", "startDate", "seqNumber"],
            "EmpCompensation": ["userId", "startDate", "seqNumber"],
            "EmpPayCompRecurring": ["userId", "startDate", "payComponent", "seqNumber"],
            "PaymentInformationV3": ["worker", "effectiveStartDate"],
            "PaymentInformationDetailV3": ["PaymentInformationV3_worker", "PaymentInformationV3_effectiveStartDate",
                                           "externalCode"]}
    ents = {name.replace("*", "1"): {p: "Edm.String" for p in spec["fields"]}
            for name, spec in mp._target_file("successfactors")["entities"].items()}
    xml = _edmx(ents, keys)
    prof = sp.sniff(CSV.read_bytes(), CSV.name)[0]["profile"]
    prof.update(table="hr_export", columns=CSV_COLUMNS, decimal=",")
    src, _ = sp.read_file(CSV.read_bytes(), CSV.name, [prof])
    out = sp.dry_run(mp.shipped()["generic_hr_csv"], src, catalogue(xml), None, xml)
    assert out["validation"]["valid"] and out["clean"], out["errors_by_reason"]
    assert out["entities"]["EmpJob"] == {"records": 3, "failed": 0, "warnings": 0}
    assert any(c.startswith("target rules") for c in out["checks_run"])
    assert "target $metadata: entity, properties, required fields" in out["checks_run"]
    # a blank required value is found: the same export without its position column fails EmpJob
    bare = {"hr_export": src["hr_export"].drop(columns=["position"])}
    xml2 = xml.replace('<Property Name="position" Type="Edm.String" sap:required="false"',
                       '<Property Name="position" Type="Edm.String" sap:required="true"')
    out2 = sp.dry_run(mp.shipped()["generic_hr_csv"], bare, catalogue(xml2), None, xml2)
    assert not out2["clean"] and out2["entities"]["EmpJob"]["failed"] == 3


def test_sniff_route_profiles_an_upload(monkeypatch):
    import asyncio
    import uuid as _uuid

    from tests.m2_client import headers, make_client
    _, client = make_client(monkeypatch, str(_uuid.uuid4()))

    async def go():
        async with client as c:
            ok = await c.post("/api/v1/migration/source-profiles/sniff", headers=headers("viewer"),
                              files={"file": (CSV.name, CSV.read_bytes(), "text/csv")})
            bad = await c.post("/api/v1/migration/source-profiles/sniff", headers=headers("viewer"),
                               files={"file": ("x.csv", b"", "text/csv")})
            return ok, bad

    ok, bad = asyncio.run(go())
    assert ok.status_code == 200, ok.text
    assert ok.json()["tables"][0]["profile"]["date_format"] == "%d.%m.%Y"
    assert bad.status_code == 422


def test_dry_run_route_runs_a_file_through_a_pack_without_sending_anything(monkeypatch, tmp_path):
    import asyncio
    import json as _json
    import uuid as _uuid
    from contextlib import contextmanager

    from sap.successfactors import catalogue
    from tests.m2_client import headers, make_client
    from tests.test_mapping_packs import _edmx

    ents = {name.replace("*", "1"): {p: "Edm.String" for p in spec["fields"]}
            for name, spec in mp._target_file("successfactors")["entities"].items()}
    xml = _edmx(ents)

    class _Res:
        def first(self):
            return None  # no saved pack version: the shipped one

        def scalar(self):
            return xml

    class _Session:
        def execute(self, *_a, **_k):
            return _Res()

    @contextmanager
    def _sess(*_a, **_k):
        yield _Session()

    monkeypatch.setattr("workers.db.tenant_session", _sess)
    monkeypatch.setattr("workers.db.get_sync_engine", lambda: None)
    monkeypatch.setattr("api.services.migration.sf_templates.destination",
                        lambda s, t, g: (catalogue(xml), None, "h"))
    prof = sp.sniff(CSV.read_bytes(), CSV.name)[0]["profile"]
    prof.update(table="hr_export", columns=CSV_COLUMNS, decimal=",")
    spec = {"pack": "generic_hr_csv", "target_system_id": str(_uuid.uuid4()), "profiles": [prof]}
    db_bytes = Path(make_sqlite(str(tmp_path / "hr.db"))).read_bytes()
    sqlite_spec = {**spec, "profiles": [{"kind": "sqlite", "source_table": "staff_history", "table": "hr_export",
                                         "columns": SQL_COLUMNS, "date_format": "%m/%d/%Y",
                                         "date_columns": ["dob", "eff_dt", "start_dt"]}]}
    _, client = make_client(monkeypatch, str(_uuid.uuid4()))

    async def go():
        async with client as c:
            ok = await c.post("/api/v1/migration/source-profiles/dry-run", headers=headers("viewer"),
                              data={"spec": _json.dumps(spec)}, files={"file": (CSV.name, CSV.read_bytes(), "text/csv")})
            sqlite = await c.post("/api/v1/migration/source-profiles/dry-run", headers=headers("viewer"),
                                  data={"spec": _json.dumps(sqlite_spec)},
                                  files={"file": ("hr.db", db_bytes, "application/octet-stream")})
            return ok, sqlite

    ok, sq = asyncio.run(go())
    assert ok.status_code == 200, ok.text
    got = ok.json()
    assert got["validation"]["valid"] and got["entities"]["EmpJob"]["records"] == 3
    assert got["profiles"]["hr_export"]["rows"] == 3
    assert sq.status_code == 200, sq.text
    assert sq.json()["entities"]["EmpJob"]["records"] == 3 and sq.json()["profiles"]["hr_export"]["rows"] == 3
