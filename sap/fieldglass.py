"""SAP Fieldglass as a load destination (phase P4, docs/load/gaps.md R14): its upload connectors' catalogue, target rules, upload
file writer, dry run, upload through the REST connector resource, and read-back through the download connectors.

Fieldglass has no $metadata. What a load may send is what SAP documents per connector in the public SAP Fieldglass
Connector Library (Integration Guide, 2026-11-06, [LIB]: https://help.sap.com/doc/e7d299ced5014db7bf04be1237c8efdc/
cloud/en-US/SAPFieldglassConnectorLibrary.pdf), transcribed for six connectors in sap/dictionaries/
fieldglass_connectors.yaml, overlaid per system with the tenant's own settings and the template downloaded from the
tenant (its connector names, version, column labels and [c] custom fields), which api/routes/fieldglass_load.py stores.

What is cited, and where:

* **File layout** [LIB] 2 "Connector Documents - General Information", p.5-6: a header of ``Name=Value`` lines
  (p.5; the example of p.553 reads ``Type=Pick List Value Upload``), then one blank line, then the column header row
  and the data rows; the standard delimiter is a comma, several values of one field are separated by ``~``;
  detail fields keep the order of the layout, custom fields go at the end, a column that is not required and has no
  value in the whole file may be left out, a header component that is not required may be left out. The header is
  not required for the API-A version (p.5).
* **Versions** [LIB] 3 "Connector Version Types", p.9-10: API and API-A take a modification type per record (A add,
  U update, D delete; some connectors I inactivate); BULK-DELTA likewise; **BULK-FULL** treats every record of the
  previous file missing from this one as a delete. Meridian never uploads through a BULK-FULL connector: a load of a
  part of the data would delete the rest.
* **Transaction** header (API-V1.0 only): left out, so the default applies, "True: If any record errors, the entire
  upload fails" ([LIB] p.150 and the Cost Center Upload p.101).
* **REST connector resource** (SAP Fieldglass REST API Integration General Reference Guide, 2026-11-06, [REST]:
  https://help.sap.com/doc/a5fdbd31ebe94832aef0eb79066a8087/cloud/en-US/
  SAPFieldglassRESTAPIIntegrationGeneralReferenceGuide.pdf): ``https://<environment>/api/vc/connector/<connector
  name>``; "Upload connectors submit an HTTP POST or PUT request", download connectors a GET (p.5). Token: POST
  ``/api/oauth2/v2.0/token?grant_type=client_credentials&response_type=token`` with ``Authorization: Basic
  base64(user:credential)`` (a Fieldglass user and its licence key), ``X-ApplicationKey`` optional for the Connector
  API (p.6); a token lives 7200 seconds and a new token invalidates the previous one (p.13).
* **What an upload answer means** [REST] 4 p.14: the response "is sent as soon as it's confirmed that SAP Fieldglass
  has successfully received the file, but it doesn't indicate the success or failure of processing individual data
  records"; failed records are shown in the Integration Audit Trail. So a 200 is ``received``, never ``loaded``; the
  read-back (``reconcile``) through the connector's download connector is what says a record landed.
* **Duplicate file check** [LIB] p.5: "prevents processing the same upload file repeatedly". Meridian never sends a
  file twice (no retry; a call without an answer is ``in_doubt``).

Gaps (not in any public SAP document found; written down, never guessed): ``GAPS``.
"""
from __future__ import annotations

import base64
import csv
import functools
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Optional

import httpx
import yaml

from sap.base import CloudConnectionParams, SAPConnectorError
from sap.rule_text import keyed as _keyed, msg as _msg
from sap.s4hana_cloud import S4HanaCloudConnector

LAYOUTS = Path(__file__).parent / "dictionaries" / "fieldglass_connectors.yaml"
BULK_FULL = "BULK-FULL-V1.0"
DATE_FORMAT = "YYYY-MM-DD"  # one of the three Date Format header values [LIB] p.12
CUSTOM = "[c]"  # custom field columns are prefixed "[c] " [LIB] p.153
PREFIX, AUTHORITY = "FGT", "target_fieldglass"
OK = ("received",)
NO_TEST_RUN = ("SAP documents no test or validate mode for Fieldglass upload connectors (docs/load/gaps.md R14). This dry run "
               "is Meridian's own: the connector layouts SAP documents, with the tenant's template, on the records. "
               "Nothing was sent.")
GAPS = [
    "The public guides do not say how the upload file goes in the POST body of /api/vc/connector/<name> (raw body or "
    "a multipart form field, and its content type). Meridian sends the file as the raw body, text/csv. KBA 3725801 "
    "(behind login) reports a multipart form upload answered 400, return code 106. Verify on a test tenant before a "
    "live upload.",
    "The file encoding is not stated in the public Connector Library. Meridian writes UTF-8 without a byte order "
    "mark.",
    "The Number Format header is left out: the tenant's default applies. Meridian writes numbers with a dot and no "
    "grouping, which matches the default \"#,##9.99\" ([LIB] p.150); a tenant with another default must set the "
    "connector to it.",
    "No public API reads the Integration Audit Trail (per-record upload errors, [REST] p.14). The read-back is the "
    "object's download connector: a record is found or missing, and its sent columns compared.",
    "The User Upload (15.18, [LIB] p.2511-2561), the predecessor of the Business Unit and Legal Entity uploads, and "
    "every other upload connector of the library are not transcribed in this slice.",
    "Conditional columns (a company configuration or header the guide names, such as Source of Buyer Bill-to or a "
    "System ID pick list) get no required rule: Meridian cannot see the tenant's configuration.",
    "The download connectors' column layouts are not transcribed: the read-back compares the columns whose header "
    "matches a sent column by name.",
]


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", str(name)).strip().casefold()


@functools.lru_cache(maxsize=1)
def layouts() -> dict:
    """The documented connector layouts, by object key (sap/dictionaries/fieldglass_connectors.yaml)."""
    return yaml.safe_load(LAYOUTS.read_text())["connectors"]


# ── files ────────────────────────────────────────────────────────────────────


def read_file(content: str | bytes) -> dict:
    """{header: {name: value}, columns: [...], rows: [{column: value}]} of an upload or download file: an optional
    header of Name=Value lines ended by a blank line, then the column header row and the data rows ([LIB] p.5-6)."""
    text = content.decode("utf-8-sig", "replace") if isinstance(content, bytes) else content.lstrip("\ufeff")
    lines = text.splitlines()
    header: dict[str, str] = {}
    i = 0
    if lines and "=" in lines[0] and not lines[0].lstrip().startswith(('"', ",")):
        while i < len(lines) and lines[i].strip():
            k, _, v = lines[i].partition("=")
            header[k.strip()] = v.strip()
            i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
    body = list(csv.reader(lines[i:]))
    columns = [c.strip() for c in body[0]] if body else []
    rows = [{c: (r[j] if j < len(r) else "") for j, c in enumerate(columns)} for r in body[1:] if any(x.strip()
                                                                                                        for x in r)]
    return {"header": header, "columns": columns, "rows": rows}


def write_file(meta: dict, rows: list[dict]) -> bytes:
    """The upload file of one connector: the Type header (and Date Format when the connector documents it and has a
    date column), a blank line, the column header row in the catalogue's order, the rows. Columns not required and
    blank in every row are left out ([LIB] p.6). UTF-8 (a gap: ``GAPS``)."""
    cols = [c for c in meta["columns"] if c["required"] == "yes" or isinstance(c["required"], list)
            or c["name"] == meta["modification_column"]
            or any(str(r.get(c["name"]) or "").strip() for r in rows)]
    out = io.StringIO()
    out.write(f"Type={meta['type_header']}\r\n")
    if "Date Format" in meta["header"] and any(c["type"] == "Date" for c in cols):
        out.write(f"Date Format={DATE_FORMAT}\r\n")
    out.write("\r\n")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow([c["name"] for c in cols])
    for r in rows:
        w.writerow(["" if r.get(c["name"]) is None else str(r.get(c["name"])) for c in cols])
    return out.getvalue().encode("utf-8")


# ── catalogue ────────────────────────────────────────────────────────────────


def catalogue(stored: dict[str, dict]) -> dict:
    """The destination's catalogue: per object of the library, its connector settings for this tenant (``stored``:
    {object: {connector_name, download_name, version, template}}) and its columns. With a stored template (the file
    downloaded from the tenant's Upload Data page) the template's column header row decides the columns and their
    order: a documented column it lacks is ``missing`` and not sent, a ``[c]`` column is a custom field (its type
    and rules are the tenant's: none generated), any other column is ``extra`` (not in the library; sent as given,
    judged by no rule). Without one, the library's layout, in the English labels the guide prints."""
    out: dict = {"sets": {}, "gaps": list(GAPS)}
    for key, lay in layouts().items():
        st = stored.get(key) or {}
        doc = {_norm(c["name"]): {**c, "source": f"[LIB] {lay['section']} p.{c['page']}"} for c in lay["columns"]}
        mod = lay["columns"][0]["name"]
        cols, custom, extra, missing = list(doc.values()), [], [], []
        if st.get("template"):
            t = read_file(st["template"])
            cols = []
            for name in t["columns"]:
                c = doc.get(_norm(name))
                if c:
                    cols.append({**c, "name": name})  # the tenant's label, as its template writes it
                elif name.startswith(CUSTOM):
                    custom.append(name)
                    cols.append({"name": name, "type": None, "required": "no", "source": "tenant template"})
                else:
                    extra.append(name)
                    cols.append({"name": name, "type": None, "required": "no", "source": "tenant template"})
            got = {_norm(n) for n in t["columns"]}
            missing = [c["name"] for k, c in doc.items() if k not in got]
            mod = next((c["name"] for c in cols if _norm(c["name"]) == _norm(lay["columns"][0]["name"])), mod)
        unique = next((c["name"] for c in cols if _norm(c["name"]) == _norm(lay["unique"])), lay["unique"])
        out["sets"][key] = {
            "object": key, "name": lay["name"], "type_header": st.get("type_header") or lay["type_header"],
            "section": lay["section"], "pages": lay["pages"], "versions": lay["versions"],
            "predecessors": lay["predecessors"], "header": lay["header"], "unique": unique,
            "modification_column": mod, "modification_types": lay["modification_types"],
            "connector": st.get("connector_name") or None, "download": st.get("download_name") or None,
            "download_standard": lay["download"]["name"], "version": st.get("version") or None,
            "columns": cols, "custom": custom, "extra": extra, "missing": missing,
            "template": bool(st.get("template"))}
    return out


def catalogue_hash(stored: dict[str, dict]) -> str:
    """What generated rules were made from: the library file and the tenant's stored settings and templates."""
    body = json.dumps({"lib": hashlib.sha256(LAYOUTS.read_bytes()).hexdigest(), "stored": stored}, sort_keys=True,
                      default=str)
    return hashlib.sha256(body.encode()).hexdigest()


# ── target rules ─────────────────────────────────────────────────────────────

FAMILIES = {"required": ("REQ", "high", "completeness"), "max_length": ("LEN", "high", "validity"),
            "type": ("TYPE", "high", "validity"), "enum": ("ENUM", "high", "validity"),
            "key_unique": ("UNIQ", "high", "uniqueness")}
_ISO_DAY = r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\Z"
_DECIMAL = r"^[+-]?(\d+\.?\d*|\.\d+)\Z"


def generate(cat: dict) -> dict:
    """{"rules", "gaps"} of every object, in the shape of the other target rules (sap/s4_target_rules.py; stored in
    sf_target_rules, run by sap.sf_target_rules.dry_run). A required rule holds ``ops``, the modification types it
    applies to (None: every record)."""
    rules: list[dict] = []
    gaps = list(cat["gaps"])
    for s, meta in cat["sets"].items():
        for c in meta["columns"]:
            if c.get("type") is None:
                continue
            p, src = c["name"], f"{c['source']}: {c['name']}"

            def add(fam: str, cls: str, msg: str, why: str, **body: Any) -> None:
                part, sev, dim = FAMILIES[fam]
                rules.append({"id": f"{PREFIX}-{part}-{s}-{p}", "module": s, "set": s, "field": f"{s}.{p}",
                              "check_class": cls, "severity": sev, "dimension": dim, "message": msg,
                              "source": f"{src} {why}".strip(), "rule_authority": AUTHORITY, "generated": True,
                              "family": fam, **_keyed(msg), **body})
            req = c["required"]
            if req == "yes" or isinstance(req, list):
                ops = None if req == "yes" else list(req)
                add("required", "null_check", _msg("{object}: {field} is required and blank", object=meta["name"], field=p)
                    if ops is None else _msg("{object}: {field} is required on modification type {ops} and blank",
                                             object=meta["name"], field=p, ops="/".join(ops)),
                    f"Required={'Yes' if ops is None else '/'.join(ops)}", ops=ops)
            elif req == "conditional":
                gaps.append(f"required {s}.{p}: conditional ({c.get('note') or 'per the guide'}); judged by "
                            f"Fieldglass only")
            if c.get("length"):
                add("max_length", "regex_check", _msg("{object}: {field} is longer than {n} characters", object=meta["name"], field=p, n=c["length"]),
                    f"Field Length={c['length']}", pattern=rf"^[\s\S]{{0,{int(c['length'])}}}\Z")
            if c.get("values"):
                add("enum", "domain_value_check", _msg("{object}: {field} is not one of {values}", object=meta["name"], field=p,
                                                            values=", ".join(c["values"])),
                    f"Valid values: {', '.join(c['values'])}", allowed_values=list(c["values"]))
            elif c["type"] == "Date":
                add("type", "regex_check", _msg("{object}: {field} is not a date {format}", object=meta["name"], field=p,
                                                  format=DATE_FORMAT),
                    f"Data Type=Date (written with Date Format={DATE_FORMAT})", pattern=_ISO_DAY)
            elif c["type"] == "Decimal":
                add("type", "regex_check", _msg("{object}: {field} is not a decimal number", object=meta["name"], field=p),
                    "Data Type=Decimal",
                    pattern=_DECIMAL)
        u = meta["unique"]
        if any(c["name"] == u for c in meta["columns"]):
            part, sev, dim = FAMILIES["key_unique"]
            rules.append({"id": f"{PREFIX}-{part}-{s}-{u}", "module": s, "set": s, "field": f"{s}.{u}",
                          "check_class": "uniqueness_check", "severity": sev, "dimension": dim,
                          "source": f"[LIB] {meta['section']} Unique Identifier: {u}", "rule_authority": AUTHORITY,
                          "generated": True, "family": "key_unique", "fields": [f"{s}.{u}"],
                          "message": (m := _msg("{object}: two records share {field}", object=meta["name"], field=u)),
                          **_keyed(m)})
    return {"rules": rules, "gaps": sorted(set(gaps))}


# ── dry run ──────────────────────────────────────────────────────────────────


def record_key(meta: dict, row: dict, i: int) -> str:
    v = str(row.get(meta["unique"]) or "").strip()
    return f"{meta['unique']}={v}" if v else f"row:{i + 1}"


def op_of(meta: dict, row: dict) -> str:
    return str(row.get(meta["modification_column"]) or "").strip().upper()


def dry_run(cat: dict, rules: list[dict], records: dict[str, list[dict]]) -> dict:
    """Meridian's dry run of ``records`` ({object: [row by column header]}); nothing is sent. Each row is judged by
    the rules of its modification type; a blank type ("an update when the code exists, else an add", [LIB] p.151)
    gets the add-only required rules as warnings. ``ok`` is False on any error: a high rule, an unknown object or
    column, a modification type the connector does not take, a duplicate key."""
    from sap.sf_target_rules import dry_run as rules_run
    out: dict = {"sets": {}, "records": {}, "not_run": {}, "ok": True, "test_run": NO_TEST_RUN}
    for s, rows in records.items():
        meta = cat["sets"].get(s)
        if meta is None:
            out["sets"][s] = {"records": len(rows), "error": f"{s} is not a Fieldglass connector Meridian loads"}
            out["ok"] = False
            continue
        names = {c["name"] for c in meta["columns"]}
        unknown = sorted({k for r in rows for k in r} - names)
        bad_ops = sorted({op_of(meta, r) for r in rows} - set(meta["modification_types"]) - {""})
        keyed = [(record_key(meta, r, i), r, op_of(meta, r)) for i, r in enumerate(rows)]
        found: dict[str, list[dict]] = {}
        mine = [r for r in rules if r["set"] == s]
        for op in sorted({o for _, _, o in keyed}):
            part = [(k, r) for k, r, o in keyed if o == op]
            use = []
            for r in mine:
                ops = r.get("ops")
                if r["family"] == "key_unique" or ops is None or op in ops:
                    use.append(r)
                elif op == "" and "A" in ops:
                    add_if_new = " (the record is an add if its code is new)"
                    use.append({**r, "severity": "medium", "message": r["message"] + add_if_new,
                                **({"message_key": r["message_key"] + add_if_new} if r.get("message_key") else {})})
            got = rules_run(None, use, {s: part}, None)
            out["not_run"].update(got["not_run"])
            for k, fs in got["records"].get(s, {}).items():
                found.setdefault(k, []).extend(fs)
        # uniqueness across the whole file, not per modification type
        dup = len(keyed) - len({k for k, _, _ in keyed})
        if found:
            out["records"][s] = found
        errors = sum(1 for k, _, _ in keyed if any(f["severity"] == "high" for f in found.get(k, [])))
        out["sets"][s] = {"records": len(rows), "connector": meta["connector"], "errors": errors,
                          "warnings": sum(1 for k, _, _ in keyed if found.get(k)) - errors,
                          "unknown_columns": unknown, "bad_modification_types": bad_ops,
                          "ops": {o or "blank": n for o, n in Counter(o for _, _, o in keyed).items()}}
        if dup:
            out["sets"][s]["duplicate_keys"] = dup
        out["ok"] = out["ok"] and not errors and not dup and not unknown and not bad_ops
    return out


# What a four-eyes approval names: one definition for every destination (sap/cloud_layouts.py).
from sap.cloud_layouts import records_hash  # noqa: E402,F401


def order(objects: list[str]) -> list[str]:
    """The objects in load order: the library's order, where every documented predecessor among the six comes first
    (Site before Location, [LIB] p.149)."""
    return [k for k in layouts() if k in objects]


def upload_refusal(meta: dict) -> Optional[str]:
    """Why this connector may not be uploaded to, or None."""
    if not meta.get("connector"):
        return f"{meta['name']}: the tenant's connector name is not set"
    if not meta.get("version"):
        return f"{meta['name']}: the connector's version is not set"
    if meta["version"] == BULK_FULL:
        return (f"{meta['name']}: a BULK-FULL connector treats every record missing from the file as a delete "
                f"([LIB] p.10); Meridian uploads through API, API-A or BULK-DELTA connectors only")
    if meta["version"] not in meta["versions"]:
        return f"{meta['name']}: {meta['version']} is not a version SAP documents for it ({', '.join(meta['versions'])})"
    return None


# ── the connector ────────────────────────────────────────────────────────────


class FieldglassConnector(S4HanaCloudConnector):
    """SAP Fieldglass REST API ([REST]): OAuth 2.0 client credentials with Basic authentication (a Fieldglass user
    as client id, its licence key as secret), the optional X-ApplicationKey, and the connector resource
    /api/vc/connector/<name>. Transport, secret masking and ``send`` (never retried) are S4HanaCloudConnector's."""

    INTERFACE_SYSTEM = "fieldglass"  # register entries are matched for this system type

    _LABEL = "SAP Fieldglass"
    MODULE_ENTITIES: dict[str, list[dict[str, Any]]] = {}
    TOKEN_PATH = "/api/oauth2/v2.0/token"

    def connect(self, params: CloudConnectionParams) -> None:
        super().connect(params)
        if params.api_key and self._client is not None:
            self._client.headers["X-ApplicationKey"] = params.api_key

    def _get_oauth_token(self, params: CloudConnectionParams) -> str:
        url = params.token_url or params.base_url.rstrip("/") + self.TOKEN_PATH
        basic = base64.b64encode(f"{params.client_id}:{params.client_secret}".encode()).decode()
        headers = {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"}
        if params.api_key:
            headers["X-ApplicationKey"] = params.api_key
        try:
            resp = self._token_post(url, headers)
            resp.raise_for_status()
            token = (resp.json() or {}).get("access_token")
        except (httpx.HTTPError, ValueError) as exc:
            msg = self._mask_secret(self._mask_secret(str(exc), params.client_secret), basic)
            raise SAPConnectorError(f"{self._LABEL} OAuth token request failed: {msg}") from exc
        if not token:
            raise SAPConnectorError(f"{self._LABEL} OAuth response missing 'access_token'.")
        return str(token)

    def _token_post(self, url: str, headers: dict[str, str]) -> httpx.Response:
        return httpx.post(url, params={"grant_type": "client_credentials", "response_type": "token"},
                          headers=headers, timeout=30.0)

    def ping(self) -> bool:
        """The token request answered (connect). No second token is asked for: it would invalidate the first
        ([REST] p.13), and the guide names no read-only ping resource."""
        return bool(self._client and self._access_token)

    def connector_path(self, name: str) -> str:
        from urllib.parse import quote
        return f"/api/vc/connector/{quote(name, safe='')}"

    def download(self, name: str) -> str:
        """GET a download connector; its file as text."""
        resp = self.send("GET", self.connector_path(name), headers={"Accept": "text/csv"})
        if resp.status_code >= 300:
            raise SAPConnectorError(f"{self._LABEL} download {name}: HTTP {resp.status_code}")
        return resp.text


def upload(conn: Any, meta: dict, content: bytes) -> dict:
    """POST one upload file to its connector; {status, http_code, message}. ``received``: Fieldglass has the file
    (its records are processed after the answer, [REST] p.14); ``failed``: refused; ``in_doubt``: no answer, not
    resent."""
    try:
        resp = conn.send("POST", conn.connector_path(meta["connector"]),
                         headers={"Content-Type": "text/csv; charset=utf-8", "Accept": "application/json"},
                         content=content)
    except SAPConnectorError as e:
        return {"status": "in_doubt", "http_code": None,
                "message": f"no answer: the file may have been received; read back before sending again ({e})"[:500]}
    if 200 <= resp.status_code < 300:
        return {"status": "received", "http_code": resp.status_code,
                "message": "received by Fieldglass; per-record results are in its Integration Audit Trail"}
    return {"status": "failed", "http_code": resp.status_code, "message": (resp.text or "").strip()[:500]}


# ── reconcile ────────────────────────────────────────────────────────────────

NO_UNDO = ("A Fieldglass upload has no undo in Meridian: a record added is closed, and one updated put back, by "
           "another upload with modification type D or U.")


def reconcile(conn: Any, cat: dict, records: dict[str, list[dict]], sent: dict[str, str]) -> dict:
    """Read each uploaded object back through its download connector (GET) and compare, per record, by the
    connector's unique identifier: found or missing, and the sent columns whose header the download also has.
    ``sent``: {object: upload status}. A delete is not compared (a closed record may still be downloaded)."""
    from api.services.migration.sap_reconcile import Plan
    plan = Plan()
    for s, rows in records.items():
        meta = cat["sets"].get(s)
        if meta is None:
            continue
        status = sent.get(s)
        table: Optional[dict] = None
        if status in OK + ("in_doubt",) and meta.get("download"):
            try:
                table = read_file(conn.download(meta["download"]))
            except SAPConnectorError as e:
                plan.notes.add(f"{s}: {e}"[:300])
        elif status in OK + ("in_doubt",):
            plan.notes.add(f"{s}: the tenant's download connector name is not set; nothing read back")
        by_key: dict[str, dict] = {}
        if table:
            ucol = next((c for c in table["columns"] if _norm(c) == _norm(meta["unique"])), None)
            for r in table["rows"] if ucol else []:
                by_key[str(r[ucol]).strip()] = r
        for i, r in enumerate(rows):
            k = record_key(meta, r, i)
            row: dict[str, Any] = {"record_key": k, "module": s, "sent_status": status, "found": None,
                                   "diff_fields": [], "unreadable_fields": []}
            plan.rows.append(row)
            if table is None or op_of(meta, r) == "D":
                continue
            now = by_key.get(str(r.get(meta["unique"]) or "").strip())
            if now is None:
                row["found"] = False
                continue
            row["found"] = True
            cols = {_norm(c): c for c in now}
            for f, v in r.items():
                if f == meta["modification_column"] or str(v or "").strip() == "":
                    continue
                c = cols.get(_norm(f))
                if c is None:
                    row["unreadable_fields"].append(f)
                elif str(now[c]).strip() != str(v).strip():
                    row["diff_fields"].append(f)
            plan.stick(NO_UNDO, f"{s}#{k}")
    return plan.out("fieldglass")
