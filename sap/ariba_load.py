"""SAP Ariba as a load destination (slice P4, docs/load/gaps.md [R12]): the supplier data imports of SM Administration as CSV
files in SAP's documented import order, their target rules, Meridian's dry run, and the one write SAP documents in
the Supplier Data API with Pagination (qualification and preferred category status), with a read-back.

Sources (every layout, column, length, value, endpoint and name below is cited to one of them):

* [SLP] SAP Ariba Supplier Management Setup and Administration Guide, document version 2611 (2026-11),
  https://help.sap.com/doc/3d4a256ce5774f729b3c240187c0624a/2611/en-US/SlpSetup.pdf. "Data Imports for Supplier and
  Supplier-Related Data" p.121-127, "Importing Supplier Data" p.129-131, the file formats p.133-150, "Supplier
  Inactivation and Reactivation" p.584.
* [API] Supplier Data API with Pagination, document version 2611 (2026-12),
  https://help.sap.com/doc/63527aca54584ec19ae53a5b28d4b8f1/cloud/en-US/6e56c0b1fd1c49eb8e87befeae6c4ff2.pdf.
  Header parameters p.6-7, query parameters p.7-8, the endpoint table p.9-13, vendorDataRequests p.14-20, the
  vendors endpoint p.46-49.

What is built, and where SAP says so:

* **Imports.** Four SM Administration "Data import or export" file types ([SLP] p.121-124): Suppliers (p.133-136),
  Supplier contacts (p.138-141), Supplier qualification data (p.141-146) and Preferred supplier list data
  (p.147-150). Columns in the order of SAP's field table; a column SAP says is for export only and ignored on import
  (stateName, s4OrgSystemId, supplierName) is left out. Files are CSV in UTF-8, a supported encoding, with "no
  restriction on file naming" (p.130).
* **Import order** ([SLP] p.130): "The suppliers referenced by supplier data files, such as supplier contacts and
  supplier factory data, must already exist in the database before you import the files"; the qualification and
  preferred files "offer an option to create the suppliers" but "importing supplier data first is recommended".
  So Suppliers first. And p.584: "Before inactivating a supplier using data import, inactivate their contacts
  using the same active flag": contact rows that deactivate a contact of a supplier this package inactivates go in
  a file imported before Suppliers. A row naming a supplier the package does not hold is a warning: it must exist
  in the site already.
* **The one API write** ([API] p.46-48): ``PATCH {runtime_url}/supplierdatapagination/v4/prod/vendors`` with
  ``{"statusType": "Qualification"|"Preferred", "statusList": [...]}``; "A maximum of 1000 statusType arrays in a
  single PATCH operation" (p.48, read as 1000 entries per call). Headers ``apiKey`` and ``Authorization: Bearer``
  (p.7), query ``realm`` (p.7). The qualification and preferred rows go there, each mapped to the statusList names
  of p.47-48. Nothing else in the Supplier Data API writes supplier master data, so the Suppliers and contacts
  files have no API route.
* **Read-back** ([API] p.9, p.15-21): ``POST .../vendorDataRequests`` with ``erpVendorIds`` and ``outputFormat``
  CSV, whose output carries "ERP Vendor ID", "Qualification Status", "Preferred Status", "Category", "Region" and
  "Business Unit" (p.21). GET-like: it reads.

Gaps (written, not guessed):

* KBA 3652806 (import order) was not read: it needs an SAP login. The order above is the guide's.
* The vendors PATCH response is not documented, so a 2xx answers "accepted" for every entry of the call, not a
  per-entry result; the read-back confirms each entry.
* [API] p.48 spells the column ``requalificatoinEligibleDate``; it is sent as spelled there.
* The import's ``statusQualifier`` (CREATE, UPDATE) is not sent to the API, whose statusQualifier is "a string that
  provides additional information" (p.48): the guide does not say they are the same.
* Sample headers in [SLP] differ from the field tables (Suppliers omits smVendorId, contacts omits sourceSystem
  and writes "region" for "regions", preferred omits businessUnit). The field tables are used.
* The runtime URL comes from the Developer Portal per data centre ([API] p.9); the connector's base URL plus
  ``/api`` is used, the same convention as its read paths (sap/ariba.py).
* vendorDataRequests paging is by a body token ([API] p.7) whose field is not named: one page per request of at
  most ``READ_CHUNK`` vendors.
* Supplier factory, purchasing org, primary supplier manager, user matrix, process projects and the Site Manager
  Data Import/Export tasks of the Common Data Import guide (not downloaded) are not built.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from typing import Any

from sap.cloud_layouts import _blank, csv_text

SLP = "SAP Ariba Supplier Management Setup and Administration Guide 2611 (SlpSetup.pdf)"
API = "Supplier Data API with Pagination 2611"
PREFIX, AUTHORITY = "ARB", "target_import_file"
API_PATH = "/api/supplierdatapagination/v4/prod"
MAX_STATUS = 1000  # [API] p.48
READ_CHUNK = 100   # Meridian's bound per read-back request
BOOL = ["TRUE", "FALSE"]
DATE = r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\Z"
QUALIFICATION = ["NotQualified", "QualificationStarted", "InQualification", "PendingQualificationApproval",
                 "PendingResubmit", "QualificationRestricted", "QualificationRejected", "Disqualified", "Qualified",
                 "Expired", "Cancelled"]  # [SLP] p.142, [API] p.48


def _c(name: str, page: int, required: Any = False, max_length: int = 0, values: list | None = None,
       date: bool = False, note: str = "") -> dict:
    return {"name": name, "required": required, "max_length": max_length or None, "values": values,
            "pattern": DATE if date else None, "format": "a date YYYY-MM-DD" if date else None,
            "source": f"{SLP} p.{page}", "note": note}


LAYOUTS: dict[str, dict] = {
    "Suppliers": {
        "object": "Suppliers", "label": "Suppliers", "task": "Suppliers", "source": f"{SLP} p.133-136",
        "keys": ["erpVendorId", "sourceSystem", "countryCode"],
        "columns": [
            _c("erpVendorId", 133, True, 50, note="SAP ERP maximum is 10"),
            _c("smVendorId", 133, "to update erpVendorId", note="must be an existing SM vendor ID"),
            _c("masterVendorId", 133, False, 255, note="not currently used"),
            _c("sourceSystem", 133, True, 255, note="SM for SAP Ariba, SAP for SAP ERP"),
            _c("name1", 134, True, 125, note="SAP ERP maximum is 35"),
            _c("name2", 134, False, 125), _c("name3", 134, False, 125), _c("name4", 134, False, 125),
            _c("phone", 134, False, 40), _c("fax", 134, False, 40),
            _c("line1", 134, False, 125), _c("line2", 134, False, 255), _c("line3", 134, False, 255),
            _c("postalCode", 134, False, 10), _c("poBox", 135, False, 10), _c("city", 135, False, 40),
            _c("state", 135, False, 6), _c("countryCode", 136, False, 3, note="ISO code, minimum length 2"),
            _c("taxIdentificationNumberTypeCode", 136, False, 2), _c("partyTaxID", 136, False, 20),
            _c("longPartyTaxID", 136, False, 60), _c("dunsId", 136, False, 11),
            _c("active", 136, False, values=BOOL, note="empty means active"),
        ],
        "one_of": [(["line1", "line2", "line3", "city", "state", "postalCode", "countryCode"], f"{SLP} p.134"),
                   (["taxIdentificationNumberTypeCode", "countryCode"], f"{SLP} p.136")],
        "conditions": [
            {"name": "countryCode", "fail_when": "`countryCode`.notna() & (`countryCode`.str.len() < 2)",
             "message": "countryCode has fewer than 2 characters", "source": f"{SLP} p.136"},
            {"name": "partyTaxID", "fail_when": "`partyTaxID`.notna() & `taxIdentificationNumberTypeCode`.isna()",
             "message": "partyTaxID is given without taxIdentificationNumberTypeCode", "source": f"{SLP} p.136"}],
    },
    "SupplierContacts": {
        "object": "SupplierContacts", "label": "Supplier contacts", "task": "Supplier contacts",
        "source": f"{SLP} p.138-141", "keys": [],
        "columns": [
            _c("erpVendorId", 138, True), _c("sourceSystem", 138, True),
            _c("firstName", 138), _c("middleName", 138), _c("lastName", 138),
            _c("countryCode", 139), _c("telephone", 139), _c("mobileCountryCode", 139), _c("mobilePhone", 139),
            _c("email", 139, True, note="not case-sensitive"), _c("type", 139, note="a contact type of the site"),
            _c("locale", 139), _c("title", 139),
            _c("categories", 140, note="commodity master data"), _c("regions", 140, note="region master data"),
            _c("active", 140, False, values=BOOL, note="FALSE removes the contact from the supplier"),
            _c("timeZoneID", 140), _c("isPrimary", 141, True, values=BOOL),
        ],
        "one_of": [(["firstName", "lastName"], f"{SLP} p.138")],
    },
    "SupplierQualification": {
        "object": "SupplierQualification", "label": "Supplier qualification data",
        "task": "Supplier qualification data", "source": f"{SLP} p.141-146",
        "keys": ["sourceSystem", "vendorId", "category", "region", "businessUnit"],
        "columns": [
            _c("sourceSystem", 142, "for existing suppliers"), _c("vendorId", 142, True),
            _c("category", 142, True, note="commodity master data"), _c("region", 143, True),
            _c("businessUnit", 143, "when the department feature is on"),
            _c("status", 144, True, values=QUALIFICATION), _c("startDate", 145, date=True),
            _c("endDate", 144, date=True, note="for information only"),
            _c("name1", 145, "with Create supplier if necessary"),
            _c("requalificationEligibleDate", 145, date=True),
            _c("statusQualifier", 145, True, values=["CREATE", "UPDATE"], note="case-sensitive"),
        ],
    },
    "PreferredSupplier": {
        "object": "PreferredSupplier", "label": "Preferred supplier list data",
        "task": "Preferred supplier list data", "source": f"{SLP} p.147-150",
        "keys": ["sourceSystem", "vendorId", "category", "region", "businessUnit"],
        "columns": [
            _c("sourceSystem", 147, True), _c("vendorId", 148, True), _c("category", 148, True),
            _c("region", 148, True), _c("businessUnit", 149, "when the business unit matrix feature is on"),
            _c("startDate", 149, date=True), _c("endDate", 149, date=True),
            _c("level", 149, True, note="a UniqueName of the site's preferred supplier levels"),
            _c("active", 149, False, values=BOOL),
        ],
    },
}
ORDER = ["Suppliers", "SupplierContacts", "SupplierQualification", "PreferredSupplier"]
API_OBJECTS = {"SupplierQualification": "Qualification", "PreferredSupplier": "Preferred"}


def generate() -> dict:
    from sap.cloud_layouts import generate as gen
    return gen(LAYOUTS, PREFIX, AUTHORITY)


def _vendor(row: dict, obj: str) -> tuple[str, str]:
    vid = row.get("erpVendorId") if obj in ("Suppliers", "SupplierContacts") else row.get("vendorId")
    return (str(vid or "").strip(), str(row.get("sourceSystem") or "").strip())


def plan(records: dict[str, list[dict]]) -> dict:
    """The import order of ``records`` ({object: [row]}) and its warnings: [{step, object, task, file, rows,
    why}] and [text]."""
    suppliers = records.get("Suppliers") or []
    held = {_vendor(r, "Suppliers")[0] for r in suppliers}
    off = {_vendor(r, "Suppliers")[0] for r in suppliers if str(r.get("active") or "").upper() == "FALSE"}
    contacts = records.get("SupplierContacts") or []
    first = [r for r in contacts if str(r.get("active") or "").upper() == "FALSE" and _vendor(r, "SupplierContacts")[0]
             in off]
    rest = [r for r in contacts if r not in first]
    steps: list[tuple[str, list[dict], str]] = []
    if first:
        steps.append(("SupplierContacts", first, "contacts of suppliers this package inactivates go first "
                                                 f"({SLP} p.584)"))
    if suppliers:
        steps.append(("Suppliers", suppliers, f"referenced suppliers must exist before the other files ({SLP} p.130)"))
    for obj in ORDER[1:]:
        rows = rest if obj == "SupplierContacts" else records.get(obj) or []
        if rows:
            steps.append((obj, rows, f"after Suppliers ({SLP} p.130)"))
    warnings = []
    for obj in ORDER[1:]:
        missing = sorted({_vendor(r, obj)[0] for r in records.get(obj) or []} - held - {""})
        if missing:
            warnings.append(f"{LAYOUTS[obj]['label']}: {len(missing)} supplier(s) not in this package's Suppliers "
                            f"file must already exist in the site ({SLP} p.130), e.g. {', '.join(missing[:3])}")
    out = [{"step": i, "object": o, "task": LAYOUTS[o]["task"], "file": f"{i:02d}_{o}.csv", "rows": len(rows),
            "why": why} for i, (o, rows, why) in enumerate(steps, 1)]
    return {"steps": out, "warnings": warnings, "_rows": [rows for _, rows, _ in steps]}


def package(records: dict[str, list[dict]]) -> tuple[bytes, dict]:
    """(zip bytes, the plan without rows): one CSV per import step, numbered in import order, and
    ``IMPORT_ORDER.json`` naming each file's SM Administration file type and why it is where it is."""
    p = plan(records)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for step, rows in zip(p["steps"], p["_rows"]):
            z.writestr(step["file"], csv_text(LAYOUTS[step["object"]], rows).encode("utf-8"))
        z.writestr("IMPORT_ORDER.json", json.dumps(
            {"where": "SM Administration > Data import or export > Import, one file at a time in this order, "
                      f"encoding UTF-8 ({SLP} p.130-131)", "steps": p["steps"], "warnings": p["warnings"]},
            indent=2))
    return buf.getvalue(), {k: p[k] for k in ("steps", "warnings")}


# ── the Supplier Data API write ──────────────────────────────────────────────

def status_entry(obj: str, row: dict) -> dict:
    """One statusList entry ([API] p.47-48) from a qualification or preferred import row."""
    e: dict[str, Any] = {"erpVendorId": row.get("vendorId"), "sourceSystem": row.get("sourceSystem"),
                         "category": row.get("category"), "region": row.get("region")}
    if obj == "SupplierQualification":
        e.update(status=row.get("status"), active=True, startDate=row.get("startDate"), endDate=row.get("endDate"),
                 requalificatoinEligibleDate=row.get("requalificationEligibleDate"))
    else:
        e.update(status=row.get("level"), active=str(row.get("active") or "TRUE").upper() != "FALSE",
                 startDate=row.get("startDate"), endDate=row.get("endDate"))
    if not _blank(row.get("businessUnit")):
        e["businessUnit"] = row["businessUnit"]
    return {k: v for k, v in e.items() if not _blank(v) or isinstance(v, bool)}


def _query(conn: Any) -> dict:
    realm = getattr(getattr(conn, "_params", None), "company_id", None)
    return {"realm": realm} if realm else {}


def load(conn: Any, records: dict[str, list[dict]]) -> dict:
    """PATCH the qualification and preferred rows to the vendors endpoint, ``MAX_STATUS`` per call; run only after
    the dry run passed and every guard let it through. Returns {"sets": {object: counts by status}, "records":
    [{set, key, op, status, http_code, message, target_key}]}. A 2xx is ``accepted`` (the response is not
    documented); no answer leaves the call's rows ``in_doubt``."""
    from sap.base import SAPConnectorError
    from sap.cloud_layouts import record_key
    rows: list[dict] = []
    for obj, typ in API_OBJECTS.items():
        lay = LAYOUTS[obj]
        todo = [(record_key(lay, r, i), r) for i, r in enumerate(records.get(obj) or [])]
        for b in range(0, len(todo), MAX_STATUS):
            chunk = todo[b:b + MAX_STATUS]
            body = {"statusList": [status_entry(obj, r) for _, r in chunk], "statusType": typ}
            try:
                resp = conn.send("PATCH", f"{API_PATH}/vendors", params=_query(conn),
                                 headers={"Content-Type": "application/json", "Accept": "application/json"},
                                 content=json.dumps(body).encode())
                code, ok = resp.status_code, 200 <= resp.status_code < 300
                msg = "" if ok else (resp.text or "").strip()[:500] or f"HTTP {code}"
                status = "accepted" if ok else "failed"
            except SAPConnectorError as e:
                code, status = None, "in_doubt"
                msg = f"no answer, the outcome is unknown: read it back before resending ({e})"[:500]
            rows += [{"set": obj, "key": k, "op": typ.lower(), "status": status, "http_code": code, "message": msg,
                      "target_key": f"{r.get('vendorId')}|{r.get('sourceSystem')}"} for k, r in chunk]
    counts: dict[str, dict[str, int]] = {}
    for r in rows:
        c = counts.setdefault(r["set"], {})
        c[r["status"]] = c.get(r["status"], 0) + 1
    return {"sets": counts, "records": rows}


def read_status(conn: Any, vendor_ids: list[str]) -> list[dict]:
    """The vendorDataRequests CSV rows ([API] p.21) of ``vendor_ids``, ``READ_CHUNK`` per request. Reads only."""
    out: list[dict] = []
    for b in range(0, len(vendor_ids), READ_CHUNK):
        body = {"outputFormat": "CSV", "erpVendorIds": vendor_ids[b:b + READ_CHUNK]}
        resp = conn.send("POST", f"{API_PATH}/vendorDataRequests", params=_query(conn),
                         headers={"Content-Type": "application/json", "Accept": "text/csv"},
                         content=json.dumps(body).encode())
        if resp.status_code >= 300:
            raise ValueError(f"vendorDataRequests answered HTTP {resp.status_code}")
        out += list(csv.DictReader(io.StringIO(resp.text.lstrip("\ufeff"))))
    return out


def reconcile(conn: Any, records: dict[str, list[dict]], loaded: dict[tuple[str, str], dict]) -> dict:
    """Read the API-loaded rows back and compare each (vendor, category, region) status, in the shape of the ABAP
    reconciliation (api/services/migration/sap_reconcile.Plan). A row's several semicolon-separated categories or
    regions must each be found."""
    from api.services.migration.sap_reconcile import Plan
    from sap.cloud_layouts import record_key
    plan_ = Plan()
    wanted = sorted({str(r.get("vendorId")) for o in API_OBJECTS for r in records.get(o) or []})
    try:
        got = read_status(conn, wanted) if wanted else []
        error = None
    except Exception as e:  # noqa: BLE001 - the answer is the result; no secret is in it
        got, error = [], str(e)[:300]
    col = {"SupplierQualification": "Qualification Status", "PreferredSupplier": "Preferred Status"}
    for obj in API_OBJECTS:
        for i, r in enumerate(records.get(obj) or []):
            k = record_key(LAYOUTS[obj], r, i)
            st = loaded.get((obj, k)) or {}
            row: dict[str, Any] = {"record_key": k, "module": obj, "sent_status": st.get("status"), "found": None,
                                   "diff_fields": [], "unreadable_fields": []}
            plan_.rows.append(row)
            if st.get("status") not in ("accepted", "in_doubt"):
                continue
            if error:
                row["unreadable_fields"] = ["status"]
                continue
            want = str(r.get("status") if obj == "SupplierQualification" else r.get("level"))
            hits = []
            for cat in str(r.get("category") or "").split(";"):
                for reg in str(r.get("region") or "").split(";"):
                    hits.append([g for g in got if g.get("ERP Vendor ID") == str(r.get("vendorId"))
                                 and g.get("Category") == cat.strip() and g.get("Region") == reg.strip()])
            row["found"] = all(hits)
            if row["found"] and any(all(g.get(col[obj]) != want for g in h) for h in hits):
                row["diff_fields"] = ["status" if obj == "SupplierQualification" else "level"]
    return plan_.out("ariba_api")
