"""Slice P4 (part 1): SAP Ariba and SAP Concur as load destinations (sap/ariba_load.py, sap/concur_load.py,
sap/cloud_layouts.py, api/services/migration/cloud_templates.py, api/routes/cloud_load.py). Every call goes to an
httpx MockTransport fake; no Ariba or Concur tenant is contacted. All values are synthetic."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import time
import uuid
import zipfile

import httpx
import pytest

from sap import ariba_load as al
from sap import cloud_layouts as cly
from sap import concur_load as cl
from sap.ariba import AribaConnector
from sap.base import CloudConnectionParams
from sap.concur import ConcurConnector

E = cl.ENT
LIST = "8f545a90-305f-441b-91cd-a69ad5f548f5"
ARULES = al.generate()["rules"]
CRULES = cl.generate()["rules"]


def _connect(cls, handler, realm="realm-t"):
    c = cls()
    c._params = CloudConnectionParams(base_url="https://x.example", company_id=realm, auth_type="oauth2",
                                      client_secret="s3cret", api_key="k3y")
    c._client = httpx.Client(base_url="https://x.example", transport=httpx.MockTransport(handler))
    c._token_expiry = time.time() + 3600
    return c


# ── layouts and rules ────────────────────────────────────────────────────────

@pytest.mark.parametrize("mod", [al, cl])
def test_every_column_is_cited_and_every_rule_is_generated_not_yaml(mod):
    for lay in mod.LAYOUTS.values():
        names = [c["name"] for c in lay["columns"]]
        assert len(names) == len(set(names)), lay["object"]
        assert all(c["source"] for c in lay["columns"])
    rules = mod.generate()["rules"]
    assert rules and all(r["generated"] and r["rule_authority"] == mod.AUTHORITY for r in rules)
    assert len({r["id"] for r in rules}) == len(rules)


def test_the_employee_records_have_every_documented_column():
    assert len(cl.LAYOUTS["Employee305"]["columns"]) == 137
    assert len(cl.LAYOUTS["Travel350"]["columns"]) == 67
    assert len(cl.LAYOUTS["ImportSettings100"]["columns"]) == 7


SUPPLIERS = [{"erpVendorId": "V1", "sourceSystem": "SAP", "name1": "Alpha", "countryCode": "US", "active": "TRUE"},
             {"erpVendorId": "V2", "sourceSystem": "SAP", "name1": "Beta", "city": "Town", "countryCode": "DE",
              "active": "FALSE"}]
CONTACTS = [{"erpVendorId": "V2", "sourceSystem": "SAP", "lastName": "Doe", "email": "d@b.example", "isPrimary": "TRUE",
             "active": "FALSE"},
            {"erpVendorId": "V1", "sourceSystem": "SAP", "firstName": "Ann", "email": "a@a.example",
             "isPrimary": "TRUE"}]
QUAL = [{"sourceSystem": "SAP", "vendorId": "V1", "category": "14", "region": "USA", "status": "Qualified",
         "statusQualifier": "CREATE", "startDate": "2026-01-01"},
        {"sourceSystem": "SAP", "vendorId": "V7", "category": "14;15", "region": "USA", "status": "Disqualified",
         "statusQualifier": "UPDATE"}]
PREF = [{"sourceSystem": "SAP", "vendorId": "V1", "category": "14", "region": "USA", "level": "1", "active": "TRUE"}]
ARIBA = {"Suppliers": SUPPLIERS, "SupplierContacts": CONTACTS, "SupplierQualification": QUAL, "PreferredSupplier": PREF}


def test_ariba_dry_run_passes_clean_rows_and_names_each_documented_breach():
    assert cly.dry_run(al.LAYOUTS, ARULES, ARIBA)["ok"]
    bad = {"Suppliers": [{"erpVendorId": "V3", "sourceSystem": "SAP", "name1": "x" * 126, "countryCode": "U",
                          "partyTaxID": "T1", "active": "yes"}],
           "SupplierContacts": [{"erpVendorId": "V3", "sourceSystem": "SAP", "email": "e@x.example",
                                 "isPrimary": "TRUE", "phone": "1"}],
           "SupplierQualification": [{**QUAL[0], "status": "Great", "startDate": "01/02/2026", "businessUnit": "B1"},
                                     {**QUAL[0], "businessUnit": "B1"}]}
    d = cly.dry_run(al.LAYOUTS, ARULES, bad)
    assert not d["ok"]
    got = {f["rule"] for recs in d["records"].values() for fs in recs.values() for f in fs}
    assert {"ARB-LEN-Suppliers-name1", "ARB-COND-Suppliers-countryCode", "ARB-COND-Suppliers-partyTaxID",
            "ARB-ENUM-Suppliers-active", "ARB-ONE-SupplierContacts-firstName",
            "ARB-ENUM-SupplierQualification-status", "ARB-FMT-SupplierQualification-startDate",
            "ARB-UNIQ-SupplierQualification-sourceSystem"} <= got
    assert d["sets"]["SupplierContacts"]["unknown_columns"] == ["phone"]
    assert cly.dry_run(al.LAYOUTS, ARULES, {"Invoices": [{}]})["sets"]["Invoices"]["error"]


def test_ariba_import_order_suppliers_first_contacts_of_inactivated_suppliers_before_them():
    p = al.plan(ARIBA)
    assert [(s["object"], s["rows"]) for s in p["steps"]] == [
        ("SupplierContacts", 1), ("Suppliers", 2), ("SupplierContacts", 1), ("SupplierQualification", 2),
        ("PreferredSupplier", 1)]
    assert any("V7" in w for w in p["warnings"])
    data, plan = al.package(ARIBA)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.namelist()[:5] == [s["file"] for s in plan["steps"]] and "IMPORT_ORDER.json" in z.namelist()
    head = next(csv.reader(io.StringIO(z.read("02_Suppliers.csv").decode())))
    assert head == [c["name"] for c in al.LAYOUTS["Suppliers"]["columns"]] and head[:2] == ["erpVendorId",
                                                                                            "smVendorId"]
    order = json.loads(z.read("IMPORT_ORDER.json"))
    assert order["steps"][0]["why"].endswith("p.584)")


# ── Ariba: the Supplier Data API ─────────────────────────────────────────────

class AribaFake:
    def __init__(self, fail_second=False, drop=False):
        self.seen: list[httpx.Request] = []
        self.fail_second, self.drop = fail_second, drop

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        assert req.url.params["realm"] == "realm-t"
        if req.method == "PATCH":
            if self.drop:
                raise httpx.ReadTimeout("timed out", request=req)
            n = sum(1 for r in self.seen if r.method == "PATCH")
            return httpx.Response(500, text="boom") if self.fail_second and n == 2 else httpx.Response(200, json={})
        body = json.loads(req.content)
        assert body["outputFormat"] == "CSV"
        rows = [["ERP Vendor ID", "Category", "Region", "Qualification Status", "Preferred Status"],
                ["V1", "14", "USA", "Qualified", "1"], ["V7", "14", "USA", "Disqualified", ""]]
        buf = io.StringIO()
        csv.writer(buf).writerows(rows)
        return httpx.Response(200, text=buf.getvalue())


def test_ariba_api_load_patches_documented_status_lists_in_chunks(monkeypatch):
    monkeypatch.setattr(al, "MAX_STATUS", 1)
    fake = AribaFake(fail_second=True)
    got = al.load(_connect(AribaConnector, fake), ARIBA)
    patches = [json.loads(r.content) for r in fake.seen if r.method == "PATCH"]
    assert [p["statusType"] for p in patches] == ["Qualification", "Qualification", "Preferred"]
    assert patches[0]["statusList"] == [{"erpVendorId": "V1", "sourceSystem": "SAP", "category": "14",
                                         "region": "USA", "status": "Qualified", "active": True,
                                         "startDate": "2026-01-01"}]
    assert patches[2]["statusList"][0]["status"] == "1" and patches[2]["statusList"][0]["active"] is True
    assert all(r.url.path == "/api/supplierdatapagination/v4/prod/vendors" for r in fake.seen)
    assert [r["status"] for r in got["records"]] == ["accepted", "failed", "accepted"]
    assert "Suppliers" not in got["sets"]


def test_ariba_lost_patch_is_in_doubt_and_never_resent():
    fake = AribaFake(drop=True)
    got = al.load(_connect(AribaConnector, fake), {"PreferredSupplier": PREF})
    assert [r["status"] for r in got["records"]] == ["in_doubt"] and len(fake.seen) == 1


def test_ariba_reconcile_reads_back_every_category_and_region():
    fake = AribaFake()
    loaded = {("SupplierQualification", cly.record_key(al.LAYOUTS["SupplierQualification"], r, i)): {
        "status": "accepted"} for i, r in enumerate(QUAL)}
    loaded[("PreferredSupplier", cly.record_key(al.LAYOUTS["PreferredSupplier"], PREF[0], 0))] = {"status": "failed"}
    out = al.reconcile(_connect(AribaConnector, fake), {"SupplierQualification": QUAL, "PreferredSupplier": PREF},
                       loaded)
    rows = {r["record_key"]: r for r in out["records"]}
    assert [r["found"] for r in out["records"]] == [True, False, None]  # V7 has no 15 row; a failed row is not read
    assert out["summary"]["missing"] == 1 and json.loads(fake.seen[0].content)["erpVendorIds"] == ["V1", "V7"]
    assert not any(r["diff_fields"] for r in rows.values())


# ── Concur: UPS v4 ───────────────────────────────────────────────────────────

USERS = [{"userName": "ann@a.example", "active": "true", "name.givenName": "Ann", "name.familyName": "Lee",
          "emails.value": "ann@a.example", f"{E}:companyId": "c1", f"{E}:employeeNumber": "E1",
          "entitlements": "Expense,Travel"},
         {"id": "11111111-2222-3333-4444-555555555555", "title": "Lead"}]


class ConcurFake:
    """Bulk answers 202 with provision P1; the status is incomplete on the first poll, then m0 created as U-NEW and m1
    failed. List bulk: a child named BAD fails (206). Identity and list reads for the read-back."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.polls = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        p = req.url.path
        if p == "/profile/v4/Bulk/":
            return httpx.Response(202, json={"id": "P1", "schemas": ["x"]})
        if p == "/profile/v4/provisions/P1/status":
            self.polls += 1
            if self.polls == 1:
                return httpx.Response(200, json={"status": {"completed": False}, "operations": [
                    {"bulkId": "m0", "status": {"completed": False}}]})
            return httpx.Response(200, json={"status": {"completed": True, "success": False}, "operations": [
                {"bulkId": "m0", "status": {"completed": True, "success": True}, "resource": {"id": "U-NEW"}},
                {"bulkId": "m1", "status": {"completed": True, "success": False},
                 "messages": [{"message": "title refused"}]}]})
        if p == f"/list/v4/lists/{LIST}/bulk":
            parts = json.loads(req.content)["requests"]
            bad = [x for x in parts if x.get("shortCode") == "BAD"]
            return httpx.Response(206 if bad else 201, json={
                "status": "PARTIAL_SUCCESS" if bad else "SUCCESS", "recordsSucceeded": len(parts) - len(bad),
                "recordsFailed": len(bad),
                "errors": [{"id": "item.duplicate.code", "message": "dup", "listItem": b} for b in bad]})
        if p == "/profile/identity/v4/Users/U-NEW":
            return httpx.Response(200, json={"id": "U-NEW", "userName": "ann@a.example", "active": True,
                                             "name": {"givenName": "Anne", "familyName": "Lee"},
                                             "emails": [{"value": "ann@a.example", "type": "work"}],
                                             E: {"companyId": "c1", "employeeNumber": "E1"},
                                             "entitlements": ["Expense", "Travel"]})
        if p == f"/list/v4/lists/{LIST}/children":
            return httpx.Response(200, json={"content": [{"id": "I-A", "code": "A", "shortCode": "A", "value": "Top"}]})
        if p == "/list/v4/items/I-A/children":
            return httpx.Response(200, json={"content": [{"id": "I-B", "code": "A-B", "shortCode": "B",
                                                          "value": "Child", "isDeleted": False}]})
        return httpx.Response(404, json={})


def test_ups_bulk_creates_and_patches_then_polls_the_provision_status():
    fake, waits = ConcurFake(), []
    rows = cl.load_users(_connect(ConcurConnector, fake), USERS, wait=60, sleep=waits.append)
    bulk = json.loads(next(r for r in fake.seen if r.url.path == "/profile/v4/Bulk/").content)
    assert bulk["schemas"] == [cl.BULK_REQUEST, cl.PATCH_OP]
    create, patch = bulk["Operations"]
    assert create["method"] == "POST" and create["path"] == "/Users" and create["bulkId"] == "m0"
    assert create["data"]["name"] == {"givenName": "Ann", "familyName": "Lee"}
    assert create["data"][E] == {"companyId": "c1", "employeeNumber": "E1"}
    assert create["data"]["active"] is True and create["data"]["entitlements"] == ["Expense", "Travel"]
    assert patch["method"] == "PATCH" and patch["path"].endswith("555555555555")
    assert patch["data"] == {"Operations": [{"op": "replace", "value": {"title": "Lead"}}]}
    assert waits == [5.0]
    assert [(r["op"], r["status"], r["target_key"]) for r in rows] == [
        ("create", "created", "U-NEW"), ("update", "failed", "11111111-2222-3333-4444-555555555555")]
    assert rows[1]["message"] == "title refused" and rows[0]["provision_id"] == "P1"


def test_ups_operations_not_done_within_the_wait_stay_pending_and_the_reconcile_finishes_them():
    fake = ConcurFake()
    conn = _connect(ConcurConnector, fake)
    rows = cl.load_users(conn, USERS[:1], wait=0, sleep=lambda s: None)
    assert rows[0]["status"] == "pending"
    loaded = {("Users", rows[0]["key"]): rows[0]}
    out = cl.reconcile(conn, {"Users": USERS[:1]}, loaded)
    assert out["updates"][0]["status"] == "created" and out["updates"][0]["target_key"] == "U-NEW"
    assert out["records"][0]["found"] is True and out["records"][0]["diff_fields"] == ["name.givenName"]


def test_list_items_go_by_level_and_a_failed_part_fails_alone():
    fake = ConcurFake()
    creates = [{"listId": LIST, "shortCode": "B", "value": "Child", "parentCode": "A"},
               {"listId": LIST, "shortCode": "A", "value": "Top"},
               {"listId": LIST, "shortCode": "BAD", "value": "x", "parentCode": "A"}]
    rows = cl.load_list_items(_connect(ConcurConnector, fake), creates, [{"listId": LIST, "code": "A", "value": "T2"}])
    bodies = [(r.method, json.loads(r.content)["requests"]) for r in fake.seen]
    assert bodies[0] == ("POST", [{"shortCode": "A", "value": "Top"}])  # the parent level first
    assert bodies[1][1] == [{"shortCode": "B", "value": "Child", "parentCode": "A"},
                            {"shortCode": "BAD", "value": "x", "parentCode": "A"}]
    assert bodies[2] == ("PATCH", [{"code": "A", "value": "T2"}])
    assert [(r["key"].split("|")[-1], r["status"]) for r in rows] == [
        ("shortCode=B", "created"), ("shortCode=A", "created"), ("shortCode=BAD", "failed"), ("code=A", "updated")]
    assert rows[2]["message"].startswith("item.duplicate.code")
    out = cl.reconcile(_connect(ConcurConnector, fake), {"ListItemCreate": creates[:1]},
                       {("ListItemCreate", rows[0]["key"]): {"status": "created"}})
    assert out["records"][0]["found"] is True and out["records"][0]["diff_fields"] == []


# ── Concur: the employee file and the one-route rule ─────────────────────────

S100 = {"Transaction Type": "100", "Error Threshold": "0", "Password Generation": "SSO",
        "Existing Record Handling": "UPDATE", "Language Code": "en", "Validate Expense Group": "Y",
        "Validate Payment Group": "Y"}
E305 = {"Transaction Type": "305", "First Name": "Bo", "Last Name": "Ng", "Employee ID": "E9", "Login ID": "bo@b.example",
        "Locale Code": "en_US", "Country Code": "US", "Ledger Code": "L1", "Reimbursement Currency Code": "USD",
        "Active": "Y"}
T350 = {"Transaction Type": "350", "Employee ID": "E9", "Gender": "F", "Date of Birth": "19900101"}


def test_employee_file_is_utf8_bom_crlf_with_every_field_and_each_350_after_its_305():
    recs = {"ImportSettings100": [S100], "Employee305": [E305], "Travel350": [T350]}
    d = cl.dry_run(CRULES, recs, {})
    assert d["ok"], d
    name, data = cl.employee_file(recs, "t0000123abcd")
    assert name.startswith("employee_t0000123abcd") and len(name) == len("employee_t0000123abcd") + 14
    assert data.startswith("\ufeff".encode())
    lines = data.decode("utf-8-sig").split("\r\n")
    assert [len(next(csv.reader([x]))) for x in lines[:3]] == [7, 137, 67]
    assert [x.split(",")[0] for x in lines[:3]] == ["100", "305", "350"] and lines[3] == ""


def test_the_flat_file_needs_one_100_record_and_a_password_with_text_generation():
    d = cl.dry_run(CRULES, {"Employee305": [E305]}, {})
    assert not d["ok"] and "100 record" in d["route_conflicts"][0]
    d = cl.dry_run(CRULES, {"ImportSettings100": [{**S100, "Password Generation": "TEXT"}], "Employee305": [E305],
                            "Travel350": [{**T350, "Employee ID": "E0"}]}, {})
    assert any("Password" in x for x in d["route_conflicts"]) and "E0" not in json.dumps(d["warnings"])
    assert "350 record(s)" in d["warnings"][0]


def test_ups_and_the_flat_file_are_never_mixed_for_one_user():
    user = {**USERS[0], f"{E}:employeeNumber": "E9"}
    d = cl.dry_run(CRULES, {"Users": [user], "ImportSettings100": [S100], "Employee305": [E305]}, {})
    assert not d["ok"] and d["route_conflicts"] == ["emp:E9 is in both the UPS users and the 305 records"]
    d = cl.dry_run(CRULES, {"Users": [USERS[0]]}, {"login:ann@a.example": "flat_file"})
    assert not d["ok"] and "provisioned by flat_file already" in d["route_conflicts"][0]
    assert cl.dry_run(CRULES, {"Users": [USERS[0]]}, {"login:ann@a.example": "ups"})["ok"]


def test_concur_rules_judge_the_documented_schema():
    bad = {"Users": [{"userName": "a|b", "active": "yes", f"{E}:startDate": "2026-01-01"}, USERS[1]],
           "ListItemCreate": [{"listId": "not-a-uuid", "shortCode": "A-B", "value": "v"}]}
    d = cl.dry_run(CRULES, bad, {})
    got = {f["rule"] for recs in d["records"].values() for fs in recs.values() for f in fs}
    assert {"CNQ-FMT-Users-userName", "CNQ-ENUM-Users-active", "CNQ-REQ-Users-name.givenName",
            f"CNQ-FMT-Users-{E}:startDate", "CNQ-FMT-ListItemCreate-listId",
            "CNQ-FMT-ListItemCreate-shortCode"} <= got
    assert "id=" not in json.dumps(d["records"].get("Users", {}))  # the update row (with id) needs no create fields
    assert d["sets"]["Users"]["errors"] == 1


# ── templates ────────────────────────────────────────────────────────────────

def test_template_round_trip_and_an_excel_error_refuses_its_row():
    from openpyxl import load_workbook

    from api.services.migration import cloud_templates as ct
    data, summary = ct.build(al.LAYOUTS, ["Suppliers", "SupplierQualification"], "ariba", {"version_id": "run-1"})
    assert summary == {"sheets": 2, "objects": {"Suppliers": 23, "SupplierQualification": 11}}
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Suppliers"]
    ws.append(["V1", None, None, "SAP", "Alpha"])
    ws.append(["V2", None, None, "SAP", "#REF!"])
    buf = io.BytesIO()
    wb.save(buf)
    got = ct.read_back(buf.getvalue(), "f.xlsx", al.LAYOUTS, "ariba")
    assert got["records"] == {"Suppliers": [{"erpVendorId": "V1", "sourceSystem": "SAP", "name1": "Alpha"}]}
    assert got["refused"][0]["row"] == 4 and got["marker"]["version_id"] == "run-1"
    from api.services.sf_roundtrip import RoundTripError
    with pytest.raises(RoundTripError):
        ct.read_back(buf.getvalue(), "f.xlsx", cl.LAYOUTS, "concur")


# ── routes: the guards ───────────────────────────────────────────────────────

class _Approval:
    def __init__(self, wb):
        self.workbook = wb


class _Wb:
    def __init__(self, **kw):
        self.kw = kw

    def model_dump(self):
        return self.kw


class _Db:
    async def execute(self, *a, **k):
        return None

    async def commit(self):
        return None


def test_live_load_needs_the_flag_a_second_users_approval_of_these_records_and_no_sandbox(monkeypatch):
    from datetime import datetime, timezone

    from fastapi import HTTPException

    from api.config import settings
    from api.deps import Tenant
    from api.routes import cloud_load as r
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr(r, "_set_rls", lambda *a: asyncio.sleep(0))
    monkeypatch.setattr(r, "_audit", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, False))
    monkeypatch.setattr(r, "current_user_id", lambda req: "starter")
    sent: list = []
    monkeypatch.setattr(r, "_load_work", lambda t, run, recs, starter=None: sent.append(recs) or {"status": "completed"})
    body = r.CloudRecords(records={"PreferredSupplier": PREF})
    sha = cly.records_hash(body.records)
    now = datetime.now(timezone.utc)

    def call(wb):
        async def appr(*a):
            return _Approval(wb)
        monkeypatch.setattr(r, "_load_approval", appr)
        return asyncio.run(r.cloud_load_live(uuid.uuid4(), body, None, _Db(), Tenant(uuid.uuid4(), "T", []), "admin"))
    with pytest.raises(HTTPException) as e:
        call(None)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        call(_Wb(sha256=sha, name="n", decision="approved", decided_by="starter", uploaded_at=now, decided_at=now))
    assert e.value.status_code == 403  # the approver starts it: four eyes
    ok = _Wb(sha256=sha, name="n", decision="approved", decided_by="other", uploaded_at=now, decided_at=now)
    assert call(ok) == {"status": "completed"} and len(sent) == 1
    monkeypatch.setattr("api.services.sandbox.held_back", lambda *a, **k: asyncio.sleep(0, True))
    assert call(ok) == {"status": "skipped", "reason": "sandbox"} and len(sent) == 1
    monkeypatch.setattr(settings, "live_writeback_enabled", False)
    with pytest.raises(HTTPException) as e:
        call(ok)
    assert e.value.status_code == 403 and len(sent) == 1


def test_file_only_records_have_no_api_route():
    from fastapi import HTTPException

    from api.routes import cloud_load as r
    with pytest.raises(HTTPException) as e:
        r._api_records("ariba", {"Suppliers": SUPPLIERS})
    assert e.value.status_code == 422
    assert r._api_records("concur", {"Users": USERS, "Employee305": [E305]}) == {"Users": USERS}


def test_target_rules_dispatch_uses_the_documented_layouts():
    from api.routes import sf_target_rules as tr
    from sap.sf_target_rules import summary
    got = tr.FILE_LAYOUTS["concur"]().generate()
    assert summary(got) and {r["module"] for r in got["rules"]} == set(cl.LAYOUTS)


def test_connector_send_is_never_retried_and_masks_secrets():
    from sap.base import SAPConnectorError
    calls = []

    def boom(req):
        calls.append(req)
        raise httpx.ConnectError("s3cret k3y refused", request=req)
    with pytest.raises(SAPConnectorError) as e:
        _connect(AribaConnector, boom).send("PATCH", "/x")
    assert len(calls) == 1 and "s3cret" not in str(e.value) and "k3y" not in str(e.value)
