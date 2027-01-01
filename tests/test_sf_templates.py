"""Data-collection templates for a SuccessFactors destination (slice L6, api/services/migration/sf_templates.py).

The destination is the synthetic $metadata of the target-rules tests (SAP's documented entity and property names)
plus one MDF custom object written here; every value and code is synthetic."""
import io

import pandas as pd
from openpyxl import load_workbook

from api.services.migration import mapping_packs as mp
from api.services.migration import sf_templates as st
from api.services.sf_roundtrip import read_upload
from sap.successfactors import catalogue
from tests.test_sf_target_rules import VALUES, meta

_UPS = 'sap:creatable="false" sap:updatable="false" sap:upsertable="true"'
_CUST = f"""<EntityType Name="cust_Skill">
   <Key><PropertyRef Name="externalCode"/></Key>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="128"/>
   <Property Name="cust_level" Type="Edm.String" {_UPS} MaxLength="32" sap:picklist="employee-status"/>
   <Property Name="cust_file" Type="Edm.Binary" {_UPS}/>
   <Property Name="mdfSystemRecordStatus" Type="Edm.String" sap:upsertable="false"/>
  </EntityType>
  <EntityContainer Name="EntityContainer">
   <EntitySet Name="cust_Skill" EntityType="SFOData.cust_Skill" {_UPS}/>"""
CAT = catalogue(meta().replace('<EntityContainer Name="EntityContainer">', _CUST, 1))
TODAY = "2026-01-01"


def _book(data: bytes):
    return load_workbook(io.BytesIO(data))


def _build(**kw):
    sets = st.writable_sets(CAT)
    return st.build(CAT, VALUES, sets, today=TODAY, **kw)


def test_every_writable_set_gets_a_sheet_and_read_only_sets_none():
    sets = st.writable_sets(CAT)
    assert "cust_Skill" in sets and "PickListValueV2" not in sets
    data, summary = _build()
    wb = _book(data)
    assert {summary["sets"][s]["sheet"] for s in sets} <= set(wb.sheetnames)
    assert wb.sheetnames[:2] == [st.COVER, st.HELP] and wb["_meridian"].sheet_state == "hidden"


def test_headers_equal_catalogue_names_with_labels_below():
    data, summary = _build()
    wb = _book(data)
    for s, x in summary["sets"].items():
        ws = wb[x["sheet"]]
        heads = [c.value for c in ws[1]][:-1]
        assert heads == st.columns(CAT, s)
        props = CAT["types"][CAT["sets"][s]["type"]]["properties"]
        assert all(h in props for h in heads)
        assert [c.value for c in ws[1]][-1] == st.STATUS
    job = [c.value for c in wb[summary["sets"]["EmpJob"]["sheet"]][1]]
    assert "endDate" not in job and "createdBy" not in job  # not upsertable
    assert "cust_file" in [c.value for c in wb[summary["sets"]["cust_Skill"]["sheet"]][1]]  # a file column (L12)
    assert st.file_columns(CAT, "cust_Skill") == ["cust_file"]
    assert any(r[2] == "cust_file" and r[-1] == st.FILE_NOTE for r in wb[st.HELP].iter_rows(values_only=True))


def test_picklist_and_reference_columns_get_list_validations_of_live_values():
    data, summary = _build()
    wb = _book(data)
    ws = wb[summary["sets"]["EmpJob"]["sheet"]]
    heads = [c.value for c in ws[1]]
    by_col = {}
    for dv in ws.data_validations.dataValidation:
        col = str(dv.sqref).split(":")[0].rstrip("0123456789")
        by_col[heads[ord(col) - ord("A")]] = dv.formula1
    assert by_col["emplStatus"] == '"A"'  # the inactive T is left out
    assert by_col["company"] == '"C2"'  # C1 is inactive on the day
    assert "userId" not in by_col


def test_long_list_goes_to_hidden_lists_sheet():
    many = {**VALUES, "picklists": {"employee-status": {f"V{i:04d}": {"status": "A"} for i in range(120)}}}
    data, summary = st.build(CAT, many, ["EmpJob"], today=TODAY)
    wb = _book(data)
    ws = wb[summary["sets"]["EmpJob"]["sheet"]]
    assert any(str(dv.formula1).startswith("Lists!") for dv in ws.data_validations.dataValidation)
    assert wb["Lists"].sheet_state == "hidden"


def test_help_flags_required_and_gives_an_example_from_the_target():
    data, _ = _build()
    df = pd.read_excel(io.BytesIO(data), sheet_name=st.HELP, dtype=str).fillna("")
    job = df[df["Entity set"] == "EmpJob"].set_index("Column")
    assert job.loc["userId", "Required"] == "yes" and job.loc["standardHours", "Required"] == "yes"
    assert job.loc["managerId", "Required"] == ""
    assert job.loc["emplStatus", "Picklist"] == "employee-status" and job.loc["emplStatus", "Example"] == "A"
    assert job.loc["company", "Reference set"] == "FOCompany" and job.loc["company", "Example"] == "C2"
    assert job.loc["standardHours", "Format"].startswith("number, up to 5 digits")
    assert job.loc["userId", "Max length"] == "100" and job.loc["userId", "Example"] == ""  # never invented


def test_no_values_read_means_no_dropdowns_but_a_note():
    data, summary = st.build(CAT, None, ["EmpJob"], today=TODAY)
    wb = _book(data)
    assert not wb[summary["sets"]["EmpJob"]["sheet"]].data_validations.dataValidation
    df = pd.read_excel(io.BytesIO(data), sheet_name=st.HELP, dtype=str).fillna("")
    assert (df[df["Column"] == "emplStatus"]["Note"] == "values not read from the destination yet").all()


def test_prefill_writes_only_mapped_cells_and_sets_the_status():
    pack = mp.sf_to_sf_pack()
    src = {"EmpJob": pd.DataFrame([
        {"userId": "u1", "seqNumber": "1", "startDate": "2024-01-01", "company": "C2", "eventReason": "NEWHIRE", "standardHours": "40"},
        {"userId": "u2", "seqNumber": "1", "startDate": "2024-02-01", "company": "C2", "eventReason": "NEWHIRE", "standardHours": ""}])}
    rows, report = st.prefill_rows(pack, src, CAT)
    assert set(rows["EmpJob"][0]) <= set(st.columns(CAT, "EmpJob"))
    data, summary = st.build(CAT, VALUES, ["EmpJob"], prefill=rows, today=TODAY)
    df = pd.read_excel(io.BytesIO(data), sheet_name=summary["sets"]["EmpJob"]["sheet"], dtype=str, skiprows=[1])
    df = df.fillna("")
    assert list(df["userId"]) == ["u1", "u2"] and list(df["company"]) == ["C2", "C2"]
    assert (df["isFulltimeEmployee"] == "").all()  # the pack does not map it: blank
    assert (df["managerId"] == "NO_MANAGER").all()  # the target map's default, through the pack
    assert list(df[st.STATUS]) == [st.FROM_SOURCE, st.TO_FILL]
    assert summary["sets"]["EmpJob"]["prefilled"] == 2 and summary["sets"]["EmpJob"]["required_blank"] == 1


def test_rebased_template_keeps_the_uploaded_headers():
    uploaded = [("EmpJob", [("userId", "company", "tenantOnlyColumn"), ("User", "Company", "Theirs")])]
    rebase = st.rebase_headers(CAT, ["EmpJob"], uploaded)
    assert rebase["EmpJob"][0] == ["userId", "company", "tenantOnlyColumn"]
    data, summary = st.build(CAT, VALUES, ["EmpJob"], rebase=rebase, today=TODAY, marker={"rebase_file": "t.xlsx"})
    ws = _book(data)[summary["sets"]["EmpJob"]["sheet"]]
    assert [c.value for c in ws[1]] == ["userId", "company", "tenantOnlyColumn", st.STATUS]
    assert [c.value for c in ws[2]][:3] == ["User", "Company", "Theirs"]
    # a sheet under another name is matched by the headers it shares with a set
    assert st.rebase_headers(CAT, ["EmpJob", "FOCompany"], [("Job info", [("userId", "eventReason")])])["EmpJob"]


def test_marker_names_pack_destination_and_columns_for_the_upload_back():
    pack = mp.sf_to_sf_pack()
    marker = st.marker_of(pack, version_id="v1", module="employee_central", destination_system_id="sys1",
                          metadata_hash="h1")
    data, summary = st.build(CAT, VALUES, ["EmpJob", "cust_Skill"], today=TODAY, marker=marker)
    got = read_upload(data, "t.xlsx")["marker"]
    assert got["version_id"] == "v1" and got["kind"] == "template" and got["layout"] == st.KIND
    assert got["metadata_hash"] == "h1" and '"id":"sf_to_sf"' in got["pack"]
    m = got["map"][summary["sets"]["cust_Skill"]["sheet"]]
    assert m["set"] == "cust_Skill" and m["columns"] == ["externalCode", "cust_level", "cust_file"] and m["header_rows"] == 2


def test_cover_lists_sets_in_load_order():
    data, summary = _build()
    order = summary["order"]
    assert order.index("FOCompany") < order.index("EmpJob") and order.index("Position") < order.index("EmpJob")
    cover = pd.read_excel(io.BytesIO(data), sheet_name=st.COVER, header=None, dtype=str)
    start = cover.index[cover[0] == "Step"][0]
    assert list(cover.loc[start + 1:, 3]) == order


def test_long_set_names_get_unique_sheet_names():
    long = "cust_" + "A" * 40
    edmx = meta().replace('<EntityContainer Name="EntityContainer">',
                          _CUST.replace("cust_Skill", long) + f'<EntitySet Name="{long}B" EntityType="SFOData.{long}" {_UPS}/>', 1)
    cat = catalogue(edmx)
    data, summary = st.build(cat, None, [long, long + "B"], today=TODAY)
    names = [summary["sets"][s]["sheet"] for s in (long, long + "B")]
    assert len(set(names)) == 2 and all(len(n) <= 31 for n in names)


# ── the route ─────────────────────────────────────────────────────────────────

class _DB:
    async def execute(self, *_a, **_k):
        return None

    async def commit(self):
        return None


def _client(monkeypatch):
    import contextlib
    import uuid

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import migration

    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr("api.middleware.licence.enforce_licensed_modules", lambda request, modules: None)
    monkeypatch.setattr(st, "destination", lambda s, t, sid: (CAT, VALUES, "h1"))
    monkeypatch.setattr("workers.db.get_sync_engine", lambda: None)
    monkeypatch.setattr("workers.db.tenant_session", lambda e, t: contextlib.nullcontext(None))

    async def audit(*a, **k):
        return None
    monkeypatch.setattr(migration, "write_audit", audit)
    api = FastAPI()
    api.include_router(migration.router)

    async def _db():
        yield _DB()
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(api)


def test_collection_route_builds_the_module_sets_of_the_destination(monkeypatch):
    c = _client(monkeypatch)
    r = c.get("/api/v1/migration/templates/employee_central/collection",
              params={"destination_system_id": "sys1"}, headers={"X-User-Role": "admin"})
    assert r.status_code == 200, r.text
    got = read_upload(r.content, "t.xlsx")["marker"]
    assert got["destination_system_id"] == "sys1" and got["metadata_hash"] == "h1"
    assert {m["set"] for m in got["map"].values()} == set(st.writable_sets(CAT, "employee_central"))
    assert r.headers["X-Meridian-Sheets"] == str(len(got["map"]))


def test_collection_route_needs_a_pack_to_prefill(monkeypatch):
    r = _client(monkeypatch).get("/api/v1/migration/templates/employee_central/collection",
                                 params={"destination_system_id": "sys1", "prefill_from_version": "v1"},
                                 headers={"X-User-Role": "admin"})
    assert r.status_code == 422 and "mapping pack" in r.text
