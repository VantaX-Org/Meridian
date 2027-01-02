"""SAP Concur as a load destination (slice P4, docs/load/gaps.md [R13]): users through the User Provisioning Service v4 (SCIM
bulk), list items through List Item (Bulk) v4, and the 305/350 employee import file; their target rules, Meridian's
dry run, the loaders, per-record status and a read-back.

Sources (every endpoint, attribute, column, length and value below is cited to one of them):

* [UPS] User Provisioning Service v4, https://developer.concur.com/api-reference/user-provisioning/
  v4.user-provisioning.html: ``POST /profile/v4/Bulk/`` ("Create a new users with /Bulk endpoint", "Update users
  with /Bulk endpoint"; "Limited to 100 operations or record size of 400KB per request"; 202 with the provision
  request id), ``GET /profile/v4/provisions/{provision-id}/status?attributes=operations`` ("Retrieve a Detailed
  Provisioning Request Status"; poll "5+ seconds" with exponential backoff; operations carry ``bulkId``,
  ``status.completed``, ``status.success`` and ``resource.id``). Bulk body: ``schemas``
  ``urn:ietf:params:scim:api:messages:2.0:BulkRequest`` (plus ``...:PatchOp`` in the update example),
  ``Operations`` of ``method``, ``path``, ``bulkId`` ("Required for POST") and ``data``.
* [IDV4] Identity v4, https://developer.concur.com/api-reference/profile/v4.identity.html: the User and Enterprise
  User schemas (required: active, emails.value, name.familyName, name.givenName, userName, companyId; userName
  without ``% # ! & |``; startDate and terminationDate ``YYYY-MM-DD'T'hh:mm:ss'Z``; enum values), and the read-back
  ``GET /profile/identity/v4/Users/{UUID}``. The enterprise URN
  ``urn:ietf:params:scim:schemas:extension:enterprise:2.0:User``.
* [LIB] List Item Bulk v4, https://developer.concur.com/api-reference/common/list-item/v4.list-item-bulk.html:
  ``POST`` and ``PATCH /list/v4/lists/{listId}/bulk``, "up to 250" request parts in ``requests``; create parts
  ``shortCode``, ``value`` (required), ``parentCode`` (the parent's long code); update parts ``code`` (required),
  ``value``, ``deleted``; the response ``status`` (SUCCESS, PARTIAL_SUCCESS, FAILURE) with ``errors`` of the failed
  parts only (``id``, ``message``, ``listItem``). The long code joins the ancestors' short codes with hyphens.
* [LI] List Item v4, https://developer.concur.com/api-reference/common/list-item/v4.list-item.html: "Hyphens are
  not supported and should not be used in item names or item codes"; the read-back ``GET
  /list/v4/lists/{listId}/children`` and ``GET /list/v4/items/{itemId}/children`` with the ``shortCode`` filter,
  answering ``content`` items with ``id``, ``code``, ``shortCode``, ``value``, ``isDeleted``.
* [EMP] Shared: Employee Import Specification, last revised 2021-09-21 (the community-hosted copy docs/load/gaps.md R13
  cites, https://community.concur.com/marav43842/attachments/marav43842/Support/157/1/Employee_Import.pdf): file
  format p.3 (CSV, UTF-8 with BOM, comma, CRLF), file name p.4, "all fields must be represented" p.4, record 100
  p.5-7, record 305 p.20-33, record 350 p.39-45, "The 350-level record is used with either the 305-level ... or the
  user must already exist" p.39.
* UPS and the flat file for the same users: SAP states they must not be mixed (docs/load/gaps.md R13, the migration blog
  https://blogs.sap.com/t5/enterprise-resource-planning-blogs-by-sap/migrating-to-user-provisioning-service-v4-api-
  from-user-v1-and-bulk-v3x/ba-p/13580971; a Concur community answer says "clients should do one or the other").
  Meridian enforces it: a user, by employee ID or login, belongs to one route per destination
  (``route_conflicts``; the claims are kept per system, migration 257).

Gaps (written, not guessed):

* No maximum length is documented for any UPS or List Item attribute: those rules are required, value and format
  only.
* The flat file goes to Concur by the customer's own file transfer; no API takes it. Meridian writes the file and
  claims its users; it sends nothing.
* [EMP] gives no file extension; the name is the documented ``employee_<entity code><YYYYMMDDHHMMSS>``.
* The 350 Employee ID "Must match a 305-level record in this file" or an existing user: one not in the file is a
  warning, as the user may exist.
* A provision request runs up to 120 minutes [UPS]: operations not complete within the load's wait stay
  ``pending`` and the reconcile polls again.
* The UPS user maps to the 305 record by ``employeeNumber`` = Employee ID and ``userName`` = Login ID for the
  mixing check (both unique across Concur per [IDV4] and [EMP] p.21); SAP names no such join.
* userName: [IDV4] lists ``% # ! & |`` as examples ("such as"); only those are checked.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sap.cloud_layouts import _blank, csv_text, record_key

UPS = "User Provisioning Service v4"
IDV4 = "Identity v4 schema"
LIB = "List Item Bulk v4"
LI = "List Item v4"
EMP = "Shared: Employee Import Specification (2021-09-21)"
PREFIX, AUTHORITY = "CNQ", "target_api_schema"
ENT = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
BULK_REQUEST = "urn:ietf:params:scim:api:messages:2.0:BulkRequest"
PATCH_OP = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
MAX_OPERATIONS = 100   # [UPS]
MAX_LIST_PARTS = 250   # [LIB]
POLL_SECONDS = 60      # Meridian's wait in the request; the rest is polled by the reconcile
UUID = r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\Z"
YN = ["Y", "N"]
_LOGIN_BAD = "%\\[#!*&()~`'{^}\\\\|/?><,;:\"+=\\]"  # [EMP] p.21


def _c(name: str, src: str, required: Any = False, max_length: int = 0, values: Optional[list] = None,
       pattern: Optional[str] = None, fmt: Optional[str] = None, note: str = "") -> dict:
    return {"name": name, "required": required, "max_length": max_length or None, "values": values,
            "pattern": pattern, "format": fmt, "source": src, "note": note}


_ISO_TS = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z"


def _users() -> dict:
    u = f"{IDV4}, User"
    e = f"{IDV4}, Enterprise User"
    return {
        "object": "Users", "label": "Users (UPS v4)", "source": f"{UPS}; {IDV4}", "keys": ["userName"],
        "update_key": "id",
        "columns": [
            _c("id", u, note="the Concur UUID: given, the user is updated (PATCH), else created"),
            _c("userName", u, "create", pattern=r"^[^%#!&|]*\Z", fmt="free of % # ! & |",
               note="unique across all SAP Concur products"),
            _c("active", u, "create", values=["true", "false"]),
            _c("externalId", u),
            _c("name.givenName", u, "create"), _c("name.familyName", u, "create"), _c("name.middleName", u),
            _c("name.middleInitial", u), _c("name.honorificPrefix", u), _c("name.honorificSuffix", u),
            _c("name.academicTitle", u), _c("name.familyNamePrefix", u),
            _c("displayName", u), _c("nickName", u, note="Preferred Name in the UI"), _c("title", u),
            _c("emails.value", u, "create", note="sent as the user's one work email"),
            _c("preferredLanguage", u, note="default en-US"), _c("timezone", u, note="Olson format"),
            _c("dateOfBirth", u, pattern=r"^\d{4}-\d{2}-\d{2}\Z", fmt="a date YYYY-MM-DD"),
            _c("entitlements", u, pattern=r"^(Expense|Invoice|Request|Travel)(,(Expense|Invoice|Request|Travel))*\Z",
               fmt="Expense, Invoice, Request or Travel, comma-separated"),
            _c(f"{ENT}:companyId", e, "create", note="immutable"),
            _c(f"{ENT}:employeeNumber", e, note="unique within the company"),
            _c(f"{ENT}:costCenter", e), _c(f"{ENT}:department", e), _c(f"{ENT}:division", e),
            _c(f"{ENT}:manager.value", e, pattern=UUID, fmt="the manager's Concur UUID"),
            _c(f"{ENT}:startDate", e, pattern=_ISO_TS, fmt="YYYY-MM-DDThh:mm:ssZ",
               note="1900-01-01 to 2079-06-06"),
            _c(f"{ENT}:terminationDate", e, pattern=_ISO_TS, fmt="YYYY-MM-DDThh:mm:ssZ"),
        ],
    }


def _list_layouts() -> dict:
    return {
        "ListItemCreate": {
            "object": "ListItemCreate", "label": "List items, create (List Item Bulk v4)", "source": LIB,
            "keys": ["listId", "parentCode", "shortCode"],
            "columns": [_c("listId", LIB, True, pattern=UUID, fmt="the list's UUID (SYNC_GUID)"),
                        _c("shortCode", LIB, True, pattern=r"^[^-]*\Z", fmt="free of hyphens",
                           note=f"{LI}: hyphens are not supported in item codes"),
                        _c("value", LIB, True),
                        _c("parentCode", LIB, note="the parent's long code; blank for a first-level item")]},
        "ListItemUpdate": {
            "object": "ListItemUpdate", "label": "List items, update (List Item Bulk v4)", "source": LIB,
            "keys": ["listId", "code"],
            "columns": [_c("listId", LIB, True, pattern=UUID, fmt="the list's UUID (SYNC_GUID)"),
                        _c("code", LIB, True, note="the item's long code"), _c("value", LIB),
                        _c("deleted", LIB, values=["true", "false"])]},
    }


def _emp(n: int, name: str, page: int, required: Any = False, max_length: int = 0, values: Optional[list] = None,
         pattern: Optional[str] = None, fmt: Optional[str] = None, note: str = "") -> dict:
    return _c(name, f"{EMP} p.{page}, column {n}", required, max_length, values, pattern, fmt, note)


def _record_100() -> list[dict]:
    return [_emp(1, "Transaction Type", 5, True, values=["100"]),
            _emp(2, "Error Threshold", 5, True, pattern=r"^\d+\Z", fmt="a whole number of 0 or more",
                 note="no longer used but cannot be blank"),
            _emp(3, "Password Generation", 6, True, values=["EMPID", "LOGINID", "TEXT", "WELCOME", "SSO"]),
            _emp(4, "Existing Record Handling", 7, True, values=["REPLACE", "UPDATE", "WARN", "IGNORE"]),
            _emp(5, "Language Code", 7, True), _emp(6, "Validate Expense Group", 7, True, values=YN),
            _emp(7, "Validate Payment Group", 7, True, values=YN)]


_YN_305 = {43: ("Send email when the cash advance status changes", 24),
           44: ("Send email when a cash advance is awaiting approval", 25),
           45: ("Send email when the report status changes", 25), 46: ("Send email when a report is awaiting approval", 25),
           47: ("Prompt for approver when submitting a report", 25),
           48: ("Send email when the request status changes", 25),
           49: ("Send email when a request is awaiting approval", 25),
           50: ("Prompt for approver when submitting a request", 25),
           51: ("Send email when the payment status changes", 25),
           52: ("Send email when a payment is awaiting approval", 26),
           53: ("Prompt for approver when submitting a payment", 26),
           54: ("Prompt to add company card transactions to report", 26),
           55: ("Send email when new company card transactions arrive", 26),
           56: ("Send email when faxed receipts received", 26),
           57: ("Display instructional help on the application pages", 26),
           58: ("Display imaging introduction page", 26),
           63: ("Expense User", 27), 64: ("Expense and/or Cash Advance Approver", 27),
           65: ("Company Card Administrator", 28), 67: ("Receipt Processor", 28), 69: ("Import/Extract Monitor", 28),
           70: ("Company Info Administrator", 28), 71: ("Offline User", 28),
           72: ("Reporting Configuration administrator", 28), 73: ("Invoice User", 28), 74: ("Invoice Approver", 28),
           75: ("Invoice Vendor Manager", 29), 78: ("Request User", 29), 79: ("Request Approver", 29),
           81: ("A Payment Request has been Assigned", 30), 84: ("Tax Administrator", 30),
           85: ("FBT Administrator", 30), 86: ("Travel Wizard User", 30), 89: ("Is Non Employee", 31),
           95: ("Budget Owner", 32), 96: ("Budget Viewer", 32), 97: ("Budget Approver", 32), 98: ("Budget Admin", 32)}
_ID48_305 = {59: ("Employee ID of the Expense Report Approver", 27), 60: ("Employee ID of the Cash Advance Approver", 27),
             61: ("Employee ID of the Request Approver", 27), 62: ("Employee ID of the Invoice Approver", 27),
             77: ("BI Manager Employee ID", 29), 80: ("Expense Report Approver Employee ID 2", 29),
             87: ("Employee Custom 22", 30), 88: ("Request Approver Employee ID 2", 31),
             94: ("Budget Manager Employee ID", 32)}


def _record_305() -> list[dict]:
    login = f"^[^{_LOGIN_BAD}@]+@[^{_LOGIN_BAD}@]+\\Z"
    cols: dict[int, dict] = {
        1: _emp(1, "Transaction Type", 20, True, values=["305"]),
        2: _emp(2, "First Name", 20, True, 32), 3: _emp(3, "Middle Name", 20, False, 32),
        4: _emp(4, "Last Name", 20, True, 32),
        5: _emp(5, "Employee ID", 20, True, 48, note="unique; changed only by the 320 record"),
        6: _emp(6, "Login ID", 21, True, 64, pattern=login, fmt="user@domain, free of the special characters a Concur login refuses",
                note="unique across all Concur products"),
        7: _emp(7, "Password", 21, "when the 100 record's Password Generation is TEXT", 30),
        8: _emp(8, "Email Address", 22, "when the employee form requires it", 255),
        9: _emp(9, "Locale Code", 22, True, 5), 10: _emp(10, "Country Code", 22, True, 3),
        11: _emp(11, "Country Sub Code", 23, False, 6), 12: _emp(12, "Ledger Code", 23, True, 20),
        13: _emp(13, "Reimbursement Currency Code", 23, True, 3),
        14: _emp(14, "Cash Advance Account Code", 23, False, 20), 15: _emp(15, "Active", 23, True, values=YN),
        42: _emp(42, "Employee Custom 21", 24, "for a new employee", 48),
        66: _emp(66, "Future Use (column 66)", 28), 68: _emp(68, "Future Use (column 68)", 28),
        76: _emp(76, "Expense Audit Required", 29, values=["REQ", "ALW", "NVR"]),
        82: _emp(82, "Future Use (column 82)", 30), 83: _emp(83, "Future Use (column 83)", 30),
        90: _emp(90, "Reimbursement Type", 31, values=["ADPPAYR", "CNQRPAY", "APCHECK", "PMTSERV"]),
        91: _emp(91, "ADP Employee ID", 31, "with Reimbursement Type ADPPAYR"),
        92: _emp(92, "ADP Company Code", 31, "with Reimbursement Type ADPPAYR"),
        93: _emp(93, "ADP Deduction Code", 31, "with Reimbursement Type ADPPAYR")}
    for i in range(6):
        cols[16 + i] = _emp(16 + i, f"Organizational Unit {i + 1}", 23, False, 48)
    for i in range(20):
        cols[22 + i] = _emp(22 + i, f"Custom {i + 1}", 23, False, 48)
    for n, (name, page) in _YN_305.items():
        cols[n] = _emp(n, name, page, values=YN)
    for n, (name, page) in _ID48_305.items():
        cols[n] = _emp(n, name, page, max_length=48)
    for i in range(39):
        cols[99 + i] = _emp(99 + i, f"Future Use {12 + i}", 33, max_length=48)
    assert sorted(cols) == list(range(1, 138))
    return [cols[n] for n in range(1, 138)]


def _record_350() -> list[dict]:
    cols: dict[int, dict] = {
        1: _emp(1, "Transaction Type", 40, True, values=["350"]),
        2: _emp(2, "Employee ID", 40, True, 48, note="must match a 305 record in this file or an existing user"),
        3: _emp(3, "Name Prefix", 40, False, 60, values=["Lord", "Lady", "Sir", "Mr", "Miss", "Ms", "Mrs", "Dr", "Rev",
                                                           "Prof"]),
        4: _emp(4, "Name Suffix", 40, False, 60, values=["Jr.", "Sr.", "I", "II", "III", "IV", "V", "VI"]),
        5: _emp(5, "Nick Name", 40, False, 60), 6: _emp(6, "Redress Number", 40, False, 13, note="not active"),
        7: _emp(7, "Gender", 40, False, 1, values=["M", "F"]),
        8: _emp(8, "Date of Birth", 40, False, 10, pattern=r"^\d{8}\Z", fmt="a date YYYYMMDD"),
        9: _emp(9, "Employee ID of the Travel Approver", 40, False, 128),
        10: _emp(10, "Job Title", 40, False, 255),
        17: _emp(17, "Travel Name Remark", 41, False, 30), 18: _emp(18, "Travel Class Name", 41, False, 60),
        19: _emp(19, "GDS Profile Name", 42, False, 60), 20: _emp(20, "Org Unit/Division", 42, False, 60),
        31: _emp(31, "Email 2", 43, False, 255), 32: _emp(32, "Email 3", 43, False, 255),
        58: _emp(58, "XML Profile Synchronization ID", 44, False, 64),
        59: _emp(59, "Profile User Permission", 44, values=YN), 60: _emp(60, "Amadeus User Permission", 44, values=YN),
        61: _emp(61, "Open Booking User Permission", 45, values=YN)}
    for n, name in enumerate(["Work Phone", "Work Phone Extension", "Work Fax", "Home Phone", "Cell Phone",
                              "Pager Phone"], 11):
        cols[n] = _emp(n, name, 41, False, 60)
    for base, page, kind in ((21, 42, "Home"), (26, 43, "Work")):
        for j, (f, ln) in enumerate([("Street Address", 255), ("City", 30), ("State", 30), ("Postal Code", 20),
                                     ("Country", 2)]):
            cols[base + j] = _emp(base + j, f"{kind} {f}", page, False, ln)
    for i in range(25):
        cols[33 + i] = _emp(33 + i, f"Custom {i + 1}", 43, False, 255)
    for i in range(6):
        cols[62 + i] = _emp(62 + i, f"Future Use {5 + i}", 45)
    assert sorted(cols) == list(range(1, 68))
    return [cols[n] for n in range(1, 68)]


LAYOUTS: dict[str, dict] = {
    "Users": _users(), **_list_layouts(),
    "ImportSettings100": {"object": "ImportSettings100", "label": "Import Settings (record 100)", "header": False,
                          "source": f"{EMP} p.5-7", "keys": [], "columns": _record_100()},
    "Employee305": {"object": "Employee305", "label": "Employee Import (record 305)", "header": False,
                    "source": f"{EMP} p.20-33", "keys": ["Employee ID"], "columns": _record_305()},
    "Travel350": {"object": "Travel350", "label": "Travel Addendum Import (record 350)", "header": False,
                  "source": f"{EMP} p.39-45", "keys": ["Employee ID"], "columns": _record_350()},
}
API_OBJECTS = ("Users", "ListItemCreate", "ListItemUpdate")
FILE_OBJECTS = ("ImportSettings100", "Employee305", "Travel350")


def generate() -> dict:
    from sap.cloud_layouts import generate as gen
    return gen(LAYOUTS, PREFIX, AUTHORITY)


# ── one route per user ───────────────────────────────────────────────────────

def user_keys(records: dict[str, list[dict]]) -> dict[str, set[str]]:
    """{"ups": keys, "flat_file": keys} of the users ``records`` provision: ``emp:<employee ID>`` and
    ``login:<login, lower case>``."""
    def keys(rows: list[dict], emp: str, login: str) -> set[str]:
        out = set()
        for r in rows:
            if not _blank(r.get(emp)):
                out.add(f"emp:{str(r[emp]).strip()}")
            if not _blank(r.get(login)):
                out.add(f"login:{str(r[login]).strip().lower()}")
        return out
    return {"ups": keys(records.get("Users") or [], f"{ENT}:employeeNumber", "userName"),
            "flat_file": keys(records.get("Employee305") or [], "Employee ID", "Login ID")}


def route_conflicts(records: dict[str, list[dict]], claimed: dict[str, str]) -> list[str]:
    """The users that would be provisioned by both routes: within ``records`` (UPS and 305 rows for one user), or
    against ``claimed`` ({key: route} already held for the destination). Empty: no mixing."""
    k = user_keys(records)
    out = [f"{x} is in both the UPS users and the 305 records" for x in sorted(k["ups"] & k["flat_file"])]
    for route, keys in k.items():
        out += [f"{x} is provisioned by {claimed[x]} already; this is {route}" for x in sorted(keys)
                if claimed.get(x) not in (None, route)]
    return out


def dry_run(rules: list[dict], records: dict[str, list[dict]], claimed: Optional[dict[str, str]] = None) -> dict:
    """The layout rules (sap.cloud_layouts.dry_run), the route check, and the flat file's own dependencies:
    one 100 record, a 350 for a 305 of the file, a Password with TEXT generation."""
    from sap.cloud_layouts import dry_run as run
    out = run(LAYOUTS, rules, records)
    out["route_conflicts"] = route_conflicts(records, claimed or {})
    out["warnings"] = []
    if any(records.get(o) for o in ("Employee305", "Travel350")):
        s100 = records.get("ImportSettings100") or []
        if len(s100) != 1:
            out["route_conflicts"].append(f"the employee file needs exactly one 100 record ({EMP} p.5); "
                                          f"{len(s100)} given")
        elif str(s100[0].get("Password Generation") or "").upper() == "TEXT":
            blank = [r.get("Employee ID") for r in records.get("Employee305") or [] if _blank(r.get("Password"))]
            if blank:
                out["route_conflicts"].append(f"{len(blank)} 305 record(s) without a Password while Password "
                                              f"Generation is TEXT ({EMP} p.6)")
        ids = {str(r.get("Employee ID")) for r in records.get("Employee305") or []}
        extra = sorted({str(r.get("Employee ID")) for r in records.get("Travel350") or []} - ids)
        if extra:
            out["warnings"].append(f"{len(extra)} 350 record(s) name an Employee ID with no 305 record in this file; "
                                   f"each must exist in Concur already ({EMP} p.39)")
    if records.get("Users") and any(records.get(o) for o in FILE_OBJECTS):
        out["warnings"].append("UPS users and an employee file in one call: the load sends only the API objects")
    out["ok"] = out["ok"] and not out["route_conflicts"]
    return out


# ── the 305/350 employee import file ─────────────────────────────────────────

def employee_file(records: dict[str, list[dict]], entity_code: str, now: Optional[datetime] = None
                  ) -> tuple[str, bytes]:
    """(file name, bytes) of the employee import: the 100 record, then each 305 record followed by its 350; every
    field represented; UTF-8 with BOM, comma, CRLF ([EMP] p.3-4)."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d%H%M%S")
    t350: dict[str, list[dict]] = {}
    for r in records.get("Travel350") or []:
        t350.setdefault(str(r.get("Employee ID")), []).append(r)
    text = csv_text(LAYOUTS["ImportSettings100"], records.get("ImportSettings100") or [], line="\r\n")
    for r in records.get("Employee305") or []:
        text += csv_text(LAYOUTS["Employee305"], [r], line="\r\n")
        text += csv_text(LAYOUTS["Travel350"], t350.pop(str(r.get("Employee ID")), []), line="\r\n")
    for rows in t350.values():  # users that exist in Concur already
        text += csv_text(LAYOUTS["Travel350"], rows, line="\r\n")
    return f"employee_{entity_code}{stamp}", "\ufeff".encode() + text.encode("utf-8")


# ── UPS v4 ───────────────────────────────────────────────────────────────────

def to_scim(row: dict) -> dict:
    """The SCIM user of a flat Users row ([IDV4] names): dotted names nest, the enterprise attributes go under
    their URN, ``emails.value`` is the one work email, ``entitlements`` a list, ``active`` a boolean."""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if k == "id" or _blank(v):
            continue
        tgt, name = (out.setdefault(ENT, {}), k[len(ENT) + 1:]) if k.startswith(ENT + ":") else (out, k)
        if name == "emails.value":
            out["emails"] = [{"value": str(v), "type": "work"}]
        elif name == "active":
            out["active"] = str(v).lower() == "true"
        elif name == "entitlements":
            out["entitlements"] = [x.strip() for x in str(v).split(",") if x.strip()]
        elif "." in name:
            a, b = name.split(".", 1)
            tgt.setdefault(a, {})[b] = v
        else:
            tgt[name] = v
    return out


def from_scim(obj: dict) -> dict:
    """The flat Users row of a SCIM user, for the read-back."""
    flat: dict[str, Any] = {}
    for k, v in (obj or {}).items():
        if k == ENT and isinstance(v, dict):
            for a, b in v.items():
                if isinstance(b, dict):
                    flat.update({f"{ENT}:{a}.{x}": y for x, y in b.items()})
                else:
                    flat[f"{ENT}:{a}"] = b
        elif k == "emails" and isinstance(v, list) and v:
            flat["emails.value"] = next((e.get("value") for e in v if e.get("type") == "work"), v[0].get("value"))
        elif k == "entitlements" and isinstance(v, list):
            flat["entitlements"] = ",".join(str(x) for x in v)
        elif k == "active":
            flat["active"] = str(v).lower()
        elif isinstance(v, dict):
            flat.update({f"{k}.{x}": y for x, y in v.items()})
        else:
            flat[k] = v
    return flat


def _operation(i: int, row: dict) -> dict:
    data = to_scim(row)
    if not _blank(row.get("id")):
        return {"method": "PATCH", "path": f"/Users/{row['id']}", "bulkId": f"m{i}",
                "data": {"Operations": [{"op": "replace", "value": data}]}}
    return {"method": "POST", "path": "/Users", "bulkId": f"m{i}", "data": data}


def _json(text: str) -> Any:
    try:
        return json.loads(text) if text and text.strip() else None
    except ValueError:
        return None


def _messages(obj: Any) -> str:
    msgs = obj.get("messages") if isinstance(obj, dict) else None
    if isinstance(msgs, list):
        return "; ".join(str(m.get("message") or m.get("code") or m) if isinstance(m, dict) else str(m)
                         for m in msgs)[:1000]
    return ""


def provision_status(conn: Any, provision_id: str) -> dict:
    resp = conn.send("GET", f"/profile/v4/provisions/{provision_id}/status", params={"attributes": "operations"},
                     headers={"Accept": "application/json"})
    if resp.status_code >= 300:
        raise ValueError(f"provision status answered HTTP {resp.status_code}")
    return _json(resp.text) or {}


def _apply_status(rows_by_bulk: dict[str, dict], status: dict) -> bool:
    """Set each row from the provision status; True when the request is complete."""
    ops = status.get("operations") or []
    ops = ops if isinstance(ops, list) else [ops]
    for op in ops:
        row = rows_by_bulk.get(str(op.get("bulkId")))
        if row is None:
            continue
        st = op.get("status") or {}
        if not st.get("completed"):
            row.update(status="pending")
        elif st.get("success"):
            row.update(status="created" if row["op"] == "create" else "updated",
                       target_key=(op.get("resource") or {}).get("id") or row.get("target_key"), message="")
        else:
            row.update(status="failed", message=_messages(op) or "the provisioning operation failed")
    return bool((status.get("status") or {}).get("completed")) if isinstance(status.get("status"), dict) \
        else all(r["status"] != "pending" for r in rows_by_bulk.values())


def load_users(conn: Any, rows: list[dict], wait: int = POLL_SECONDS,
               sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    """Send the Users rows by ``POST /profile/v4/Bulk/``, ``MAX_OPERATIONS`` per request, and poll each provision
    request's status with a growing wait (5 s, doubled) up to ``wait`` seconds. Per row: create or update,
    status (created, updated, failed, pending, in_doubt), message, target_key (the user's UUID) and provision_id."""
    from sap.base import SAPConnectorError
    lay = LAYOUTS["Users"]
    out: list[dict] = []
    for b in range(0, len(rows), MAX_OPERATIONS):
        chunk = list(enumerate(rows[b:b + MAX_OPERATIONS], b))
        ops = [_operation(i, r) for i, r in chunk]
        mine = {f"m{i}": {"set": "Users", "key": record_key(lay, r, i), "op": "update" if not _blank(r.get("id"))
                          else "create", "status": "pending", "http_code": None, "message": "",
                          "target_key": None if _blank(r.get("id")) else str(r["id"]), "provision_id": None}
                for i, r in chunk}
        out += list(mine.values())
        schemas = [BULK_REQUEST] + ([PATCH_OP] if any(o["method"] == "PATCH" for o in ops) else [])
        try:
            resp = conn.send("POST", "/profile/v4/Bulk/", headers={"Content-Type": "application/json",
                                                                  "Accept": "application/json"},
                             content=json.dumps({"schemas": schemas, "Operations": ops}).encode())
        except SAPConnectorError as e:
            for r in mine.values():
                r.update(status="in_doubt", message=f"no answer, the outcome is unknown: read it back before "
                                                    f"resending ({e})"[:500])
            continue
        body = _json(resp.text) or {}
        if resp.status_code >= 300 or not body.get("id"):
            for r in mine.values():
                r.update(status="failed", http_code=resp.status_code,
                         message=(_messages(body) or resp.text.strip()[:500] or f"HTTP {resp.status_code}"))
            continue
        pid = str(body["id"])
        for r in mine.values():
            r.update(http_code=resp.status_code, provision_id=pid)
        spent, step = 0.0, 5.0
        while True:
            try:
                if _apply_status(mine, provision_status(conn, pid)):
                    break
            except (SAPConnectorError, ValueError) as e:
                for r in mine.values():
                    if r["status"] == "pending":
                        r["message"] = f"status not read yet: {e}"[:500]
            if spent + step > wait:
                break
            sleep(step)
            spent, step = spent + step, step * 2
    return out


# ── List Item Bulk v4 ────────────────────────────────────────────────────────

def long_code(row: dict) -> str:
    return f"{row['parentCode']}-{row['shortCode']}" if not _blank(row.get("parentCode")) else str(row["shortCode"])


def load_list_items(conn: Any, creates: list[dict], updates: list[dict]) -> list[dict]:
    """Create and update list items per list, ``MAX_LIST_PARTS`` per request; creates by level (a parent's code
    must exist before its children name it). A failed part is one of the response's ``errors``; the others of a
    2xx request succeeded ([LIB])."""
    from sap.base import SAPConnectorError
    out: list[dict] = []
    jobs: list[tuple[str, str, list[tuple[dict, dict]]]] = []
    for kind, rows in (("create", creates), ("update", updates)):
        obj = "ListItemCreate" if kind == "create" else "ListItemUpdate"
        by_list: dict[tuple[str, int], list[tuple[dict, dict]]] = {}
        for i, r in enumerate(rows):
            depth = long_code(r).count("-") if kind == "create" else 0
            row = {"set": obj, "key": record_key(LAYOUTS[obj], r, i), "op": kind, "status": "pending",
                   "http_code": None, "message": "", "provision_id": None,
                   "target_key": f"{r['listId']}|{long_code(r) if kind == 'create' else r['code']}"}
            out.append(row)
            by_list.setdefault((str(r["listId"]), depth), []).append((row, r))
        for (lid, _), items in sorted(by_list.items(), key=lambda x: (x[0][1], x[0][0])):
            for b in range(0, len(items), MAX_LIST_PARTS):
                jobs.append((kind, lid, items[b:b + MAX_LIST_PARTS]))
    for kind, lid, items in jobs:
        keys = ("shortCode", "value", "parentCode") if kind == "create" else ("code", "value", "deleted")
        parts = [{k: (str(r[k]).lower() == "true" if k == "deleted" else r[k]) for k in keys if not _blank(r.get(k))}
                 for _, r in items]
        try:
            resp = conn.send("POST" if kind == "create" else "PATCH", f"/list/v4/lists/{lid}/bulk",
                             headers={"Content-Type": "application/json", "Accept": "application/json"},
                             content=json.dumps({"requests": parts}).encode())
        except SAPConnectorError as e:
            for row, _ in items:
                row.update(status="in_doubt", message=f"no answer, the outcome is unknown ({e})"[:500])
            continue
        body = _json(resp.text) or {}
        errs = body.get("errors") or []
        failed: dict[str, str] = {}
        for err in errs:
            li = err.get("listItem") or {}
            ident = str(li.get("code") or (long_code(li) if li.get("shortCode") else ""))
            failed[ident] = f"{err.get('id') or ''}: {err.get('message') or ''}".strip(": ")
        whole = resp.status_code >= 300 and resp.status_code != 206 and not failed
        for row, r in items:
            ident = long_code(r) if kind == "create" else str(r["code"])
            row["http_code"] = resp.status_code
            if whole:
                row.update(status="failed", message=(str((body.get("error") or {}).get("message") or "")
                                                     or resp.text.strip()[:500] or f"HTTP {resp.status_code}"))
            elif ident in failed:
                row.update(status="failed", message=failed[ident][:1000])
            else:
                row.update(status="created" if kind == "create" else "updated")
    return out


def load(conn: Any, records: dict[str, list[dict]], wait: int = POLL_SECONDS,
         sleep: Callable[[float], None] = time.sleep) -> dict:
    """Send the API objects of ``records``; run only after the dry run passed and every guard let it through."""
    rows = load_users(conn, records.get("Users") or [], wait, sleep) if records.get("Users") else []
    if records.get("ListItemCreate") or records.get("ListItemUpdate"):
        rows += load_list_items(conn, records.get("ListItemCreate") or [], records.get("ListItemUpdate") or [])
    counts: dict[str, dict[str, int]] = {}
    for r in rows:
        c = counts.setdefault(r["set"], {})
        c[r["status"]] = c.get(r["status"], 0) + 1
    return {"sets": counts, "records": rows}


# ── reconcile ────────────────────────────────────────────────────────────────

def _child(conn: Any, list_id: str, parent_id: Optional[str], short: str) -> Optional[dict]:
    path = f"/list/v4/items/{parent_id}/children" if parent_id else f"/list/v4/lists/{list_id}/children"
    resp = conn.send("GET", path, params={"shortCode": short}, headers={"Accept": "application/json"})
    if resp.status_code >= 300:
        raise ValueError(f"list read answered HTTP {resp.status_code}")
    return next((c for c in (_json(resp.text) or {}).get("content") or [] if c.get("shortCode") == short), None)


def find_item(conn: Any, list_id: str, code: str) -> Optional[dict]:
    """The list item of a long code, level by level by short code ([LI]); None when a level is missing."""
    parent: Optional[str] = None
    item = None
    for short in code.split("-"):
        item = _child(conn, list_id, parent, short)
        if item is None:
            return None
        parent = item.get("id")
    return item


def reconcile(conn: Any, records: dict[str, list[dict]], loaded: dict[tuple[str, str], dict]) -> dict:
    """Read each loaded user and list item back and compare what was sent; a pending user's provision request is
    polled first. ``loaded``: {(object, record key): stored row}; rows whose status changes come back in
    ``updates``. Reads only."""
    from api.services.migration.sap_reconcile import Plan
    plan = Plan()
    updates: list[dict] = []
    lay = LAYOUTS["Users"]
    polled: dict[str, dict] = {}
    for i, r in enumerate(records.get("Users") or []):
        k = record_key(lay, r, i)
        st = dict(loaded.get(("Users", k)) or {})
        row: dict[str, Any] = {"record_key": k, "module": "Users", "sent_status": st.get("status"), "found": None,
                               "diff_fields": [], "unreadable_fields": []}
        plan.rows.append(row)
        if st.get("status") == "pending" and st.get("provision_id"):
            pid = st["provision_id"]
            try:
                polled.setdefault(pid, provision_status(conn, pid))
                mine = {str(st.get("bulk_id") or f"m{i}"): {**st, "op": st.get("op") or "create"}}
                _apply_status(mine, polled[pid])
                new = next(iter(mine.values()))
                if new["status"] != "pending":
                    st = new
                    updates.append({"set": "Users", "key": k, **{x: new.get(x) for x in (
                        "op", "status", "http_code", "message", "target_key", "provision_id")}})
                    row["sent_status"] = new["status"]
            except Exception:  # noqa: BLE001 - stays pending; the read below is skipped
                pass
        if st.get("status") not in ("created", "updated") or not st.get("target_key"):
            continue
        resp = conn.send("GET", f"/profile/identity/v4/Users/{st['target_key']}", headers={"Accept": "application/json"})
        if resp.status_code == 404:
            row["found"] = False
            continue
        if resp.status_code >= 300:
            row["unreadable_fields"] = sorted(x for x in r if x != "id")
            continue
        now = from_scim(_json(resp.text) or {})
        row["found"] = True
        row["diff_fields"] = sorted(x for x, v in r.items() if x != "id" and not _blank(v) and x in now
                                    and str(now[x]).lower() != str(v).lower())
    for obj in ("ListItemCreate", "ListItemUpdate"):
        for i, r in enumerate(records.get(obj) or []):
            k = record_key(LAYOUTS[obj], r, i)
            st = loaded.get((obj, k)) or {}
            row = {"record_key": k, "module": obj, "sent_status": st.get("status"), "found": None,
                   "diff_fields": [], "unreadable_fields": []}
            plan.rows.append(row)
            if st.get("status") not in ("created", "updated", "in_doubt"):
                continue
            try:
                item = find_item(conn, str(r["listId"]), long_code(r) if obj == "ListItemCreate" else str(r["code"]))
            except Exception:  # noqa: BLE001 - the answer is the result
                row["unreadable_fields"] = ["value"]
                continue
            row["found"] = item is not None
            if item is not None:
                if not _blank(r.get("value")) and str(item.get("value")) != str(r["value"]):
                    row["diff_fields"].append("value")
                if not _blank(r.get("deleted")) and bool(item.get("isDeleted")) != (str(r["deleted"]).lower() == "true"):
                    row["diff_fields"].append("deleted")
    out = plan.out("concur_api")
    out["updates"] = updates
    return out
