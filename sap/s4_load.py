"""Load target-shaped records into an S/4HANA Cloud Public Edition destination through its released OData APIs
(slice P2.3, the S/4 analogue of the SuccessFactors loader, api/services/migration/instance_move.load), and read the
value-help collections its target rules need (sap/s4_target_rules.value_lists). Every service, set, property and
key comes from the destination's stored service documents (sap/s4_catalogue.merge); nothing here names one.

What is sent, and where SAP or OASIS documents it:

* **Value lists.** The collection named by a property's Common.ValueList ``CollectionPath`` is read in the same
  service (no ``CollectionRoot``: SAP Common vocabulary, ValueListType, https://github.com/SAP/odata-vocabularies/
  blob/main/vocabularies/Common.md), its ``ValueListProperty`` only (``$select``). GET only.
* **Create or update.** Decided per record by a key read: ``GET <set>(<key>)`` answering 200 is an update, 404 a
  create. A record without every key property is a create (the destination numbers it). Key predicates: OData
  4.01 URL Conventions 4.3.1 and the ABNF ``keyPredicate`` (https://docs.oasis-open.org/odata/odata/v4.01/
  odata-v4.01-part2-url-conventions.html); V2 literal forms, OData V2 overview section 6 (Primitive Data Types,
  https://www.odata.org/documentation/odata-version-2-0/overview/).
* **Properties sent.** Only what ``sap.s4_catalogue.loadability`` allows: ``creatable`` on a create, ``updatable``
  on an update (never a key on an update: it is in the URL). The rest is reported per record, never sent.
* **Update.** V4 ``PATCH`` (OData 4.01 Protocol 11.4.3, https://docs.oasis-open.org/odata/odata/v4.01/
  odata-v4.01-part1-protocol.html); V2 ``MERGE``, which "updates only the properties indicated in the request
  body" (OData V2 Operations 2.6, https://www.odata.org/documentation/odata-version-2-0/operations/).
* **ETag.** The key read's ETag (the ``ETag`` header, else ``@odata.etag`` or V2 ``__metadata.etag``) goes in the
  update's ``If-Match``: the update applies only while the entity is unchanged since the read (Protocol 8.2.4,
  8.3.2; V2 Operations 3.1). ``*`` when the destination gave none.
* **CSRF token.** SAP Gateway refuses a modifying request without a token: a GET with ``X-CSRF-Token: Fetch``
  returns it, it goes on the modifying request, and a wrong one is answered 403 (SAP Gateway, CSRF Protection,
  https://help.sap.com/doc/saphelp_gateway20sp12/2.0/en-US/e6/cae27d5e8d4996add4067280c8714e/content.htm; a
  $batch with a change needs it too, KBA 2419995, https://userapps.support.sap.com/sap/support/knowledge/en/
  2419995). It goes on the outer $batch request only. The client keeps the session cookie the token is bound
  to. A 403 answering ``X-CSRF-Token: Required`` fetches a new one once; the refused request was not processed.
* **$batch.** One POST ``<service>/$batch`` per ``batch_records`` records, the records in change sets of
  ``changeset_size`` (default 1: one record's failure does not fail another's, as SF's strictTransactionIsolate).
  A change set is atomic: all or none (Protocol 11.7.7.4; V2 Batch Processing 3).

  - **multipart/mixed** (V2 always; V4 by default): Protocol 11.7.7.1, each part ``application/http``, every
    change set operation with a ``Content-ID`` unique in the batch; a failed change set is answered by one
    ``application/http`` error response in its place (11.7.7.5; V2: https://www.odata.org/documentation/
    odata-version-2-0/batch-processing/ 2.2, 4.2). SAP's own S/4HANA Cloud $batch examples use this format.
  - **JSON** (V4, ``fmt="json"``): OData JSON Format 4.01 section 19 (https://docs.oasis-open.org/odata/
    odata-json-format/v4.01/odata-json-format-v4.01.html): ``requests`` with ``id``, ``method``, ``url``,
    ``atomicityGroup``; ``responses`` with ``id`` and ``status``; "If any response within an atomicity group
    returns a failure code, all requests within that atomicity group are considered failed" (19.5). **Gap:** no
    SAP document found says S/4HANA Cloud accepts the JSON batch format, so it is opt-in.

  A $batch is never sent twice (``S4HanaCloudConnector.send``): a request with no answer leaves its records
  ``in_doubt``, to be read back (``reconcile``) before anything is resent.
* **No test run.** SAP documents no test-run (simulate) mode for the released OData APIs of S/4HANA Cloud Public
  Edition (docs/load/gaps.md [R10]; the Migration Cockpit's "Prepare and Simulate" is a Cockpit step, P2.4). The dry run is
  Meridian's own: the destination's target rules, with its value lists, on the records, and nothing is sent.
"""
from __future__ import annotations

import email
import email.policy
import hashlib
import json
import uuid
from typing import Any, Optional

from sap.s4_catalogue import loadability

CHANGESET_SIZE = 1
MAX_CHANGESET = 100  # Meridian's bound; SAP states no change set limit for these APIs that was found
BATCH_RECORDS = 100  # records per $batch call (Meridian's bound, keeps one call short)
MAX_VALUES = 100_000  # per value list; a value help over master data stays unread, its rules say not_run
NO_TEST_RUN = ("SAP documents no test-run mode for the released OData APIs of S/4HANA Cloud Public Edition "
               "(docs/load/gaps.md R10). This dry run is Meridian's own: the destination's target rules and value lists on "
               "the records. Nothing was sent.")
OK = ("created", "updated")
CRLF = "\r\n"


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, float) and v != v) or str(v).strip() == ""


def service_paths(docs: list[dict]) -> dict[str, str]:
    """{service: its path} of the stored documents that have one."""
    return {d["service"]: d["service_path"].rstrip("/") for d in docs if d.get("service_path")}


# ── value lists ──────────────────────────────────────────────────────────────


def value_list_refs(rules: list[dict]) -> dict[str, list[str]]:
    """{service: [Collection.Property]} the value_list rules need read; a rule's module is its service."""
    out: dict[str, set[str]] = {}
    for r in rules:
        if r["family"] == "value_list":
            out.setdefault(r["module"], set()).add(r["reference_set"])
    return {s: sorted(v) for s, v in sorted(out.items())}


def read_value_lists(conn: Any, cat: dict, paths: dict[str, str], refs: list[str], service: str,
                     cap: int = MAX_VALUES) -> dict:
    """{codes: {Collection.Property: {code, start, end, status, rows}}, errors: {ref: why}} of one service, read
    with ``conn.read_entity_set`` (GET). The rows have no dates or status: a value help has none, so every value is
    in force (checks/types/in_force_check.py)."""
    out: dict = {"codes": {}, "errors": {}}
    for ref in refs:
        coll, _, prop = ref.rpartition(".")
        meta = cat["sets"].get(coll)
        if meta is None or meta.get("service") != service:
            out["errors"][ref] = f"{coll} is not a set of the stored document of {service}"
            continue
        if service not in paths:
            out["errors"][ref] = f"{service} has no service path to read from"
            continue
        try:
            df = conn.read_entity_set(coll, select=[prop], top=cap + 1, service_path=paths[service])
        except Exception as e:  # noqa: BLE001 - the destination's answer is the result; secrets are masked
            out["errors"][ref] = str(e)[:300]
            continue
        if len(df) > cap:
            out["errors"][ref] = f"more than {cap} values: not kept"
            continue
        vals = sorted({str(v).strip() for v in (df[prop] if prop in df.columns else []) if not _blank(v)})
        out["codes"][ref] = {"code": prop, "start": None, "end": None, "status": None,
                             "rows": [{"code": v, "start": None, "end": None, "status": None} for v in vals]}
    return out


def merged_values(stored: list[tuple[str, Optional[str], Optional[str]]]) -> dict:
    """The value lists of every service read against its current document: ``stored`` is [(service, current
    metadata_hash, target_values json)]; a list read against an older document is left out."""
    out: dict = {"codes": {}, "errors": {}}
    for _, h, raw in stored:
        got = json.loads(raw) if raw else None
        if got and got.get("metadata_hash") == h:
            for k in ("codes", "errors"):
                for ref, v in got["values"].get(k, {}).items():
                    out[k].setdefault(ref, v)
    return out


# ── records ──────────────────────────────────────────────────────────────────


def _types(cat: dict, s: str) -> dict:
    return ((cat["types"].get(cat["sets"][s]["type"]) or {}).get("properties")) or {}


def record_key(cat: dict, s: str, payload: dict, i: int) -> str:
    keys = cat["sets"][s]["keys"]
    if keys and all(not _blank(payload.get(k)) for k in keys):
        return "|".join(f"{k}={payload[k]}" for k in keys)
    return f"row:{i + 1}"


def shape(cat: dict, s: str, payload: dict, op: str) -> tuple[dict, list[str]]:
    """(body, properties not sent) of one record for ``op`` create or update."""
    load = loadability(cat, s)
    flag = "creatable" if op == "create" else "updatable"
    body, dropped = {}, []
    for p, v in payload.items():
        if p in load and load[p][flag]:
            body[p] = v
        elif not (op == "update" and p in cat["sets"][s]["keys"]):
            dropped.append(p)
    return body, sorted(dropped)


def dry_run(cat: dict, rules: list[dict], records: dict[str, list[dict]], values: Optional[dict]) -> dict:
    """Meridian's dry run of ``records`` ({set: [payload]}): the stored target rules with the value lists, and what
    each set and record may be sent. Nothing is sent. ``ok`` is False on any error (a high rule, a set the
    catalogue does not have, or one that takes neither insert nor update); warnings do not block."""
    from sap.sf_target_rules import dry_run as rules_run
    out: dict = {"sets": {}, "records": {}, "not_run": {}, "ok": True, "test_run": NO_TEST_RUN}
    keyed = {}
    for s, payloads in records.items():
        meta = cat["sets"].get(s)
        if meta is None or not (meta["creatable"] or meta["updatable"]):
            why = "not in the stored service documents" if meta is None else "takes neither insert nor update"
            out["sets"][s] = {"records": len(payloads), "error": f"{s} {why}"}
            out["ok"] = False
            continue
        keyed[s] = [(record_key(cat, s, p, i), p) for i, p in enumerate(payloads)]
        props = _types(cat, s)
        unknown = sorted({p for r in payloads for p in r} - set(props))
        out["sets"][s] = {"records": len(payloads), "service": meta.get("service"), "creatable": meta["creatable"],
                          "updatable": meta["updatable"], "unknown_properties": unknown}
    got = rules_run(cat, rules, keyed, values)
    out["not_run"] = got["not_run"]
    for s, recs in got["records"].items():
        out["records"][s] = recs
    for s, recs in keyed.items():
        found = got["records"].get(s, {})
        errors = sum(1 for k, _ in recs if any(f["severity"] == "high" for f in found.get(k, [])))
        out["sets"][s].update(errors=errors, warnings=sum(1 for k, _ in recs if found.get(k)) - errors)
        dup = len(recs) - len({k for k, _ in recs})
        if dup:
            out["sets"][s]["duplicate_keys"] = dup
        out["ok"] = out["ok"] and not errors and not dup and not out["sets"][s]["unknown_properties"]
    return out


def records_hash(records: dict[str, list[dict]]) -> str:
    """What a four-eyes approval names: the records, canonical JSON."""
    return hashlib.sha256(json.dumps(records, sort_keys=True, default=str).encode()).hexdigest()


# ── key predicates ───────────────────────────────────────────────────────────


def _literal(v: Any, typ: str, version: str) -> str:
    s = str(v).strip()
    if typ in ("Edm.String",):
        return "'" + s.replace("'", "''") + "'"
    if version == "2.0":
        if typ == "Edm.Guid":
            return f"guid'{s}'"
        if typ == "Edm.DateTime":
            return f"datetime'{s if 'T' in s else s + 'T00:00:00'}'"
        if typ == "Edm.DateTimeOffset":
            return f"datetimeoffset'{s}'"
        if typ == "Edm.Time":
            return f"time'{s}'"
        if typ == "Edm.Int64":
            return f"{s}L"
        if typ == "Edm.Decimal":
            return f"{s}M"
        if typ in ("Edm.Int16", "Edm.Int32", "Edm.Byte", "Edm.SByte", "Edm.Boolean", "Edm.Double", "Edm.Single"):
            return s
        return "'" + s.replace("'", "''") + "'"
    if typ.startswith("Edm.") and typ not in ("Edm.Binary",):
        return s  # V4: numbers, Guid, Date, DateTimeOffset, TimeOfDay, Boolean are unquoted
    return "'" + s.replace("'", "''") + "'"  # an enum or type definition over a string


def key_path(cat: dict, s: str, values: dict, version: str) -> str:
    """``<set>(<key>)``: one key as its literal, several as ``name=literal`` pairs."""
    from urllib.parse import quote
    keys, props = cat["sets"][s]["keys"], _types(cat, s)
    lits = [_literal(values[k], (props.get(k) or {}).get("type", "Edm.String"), version) for k in keys]
    inner = lits[0] if len(keys) == 1 else ",".join(f"{k}={v}" for k, v in zip(keys, lits))
    return f"{s}({quote(inner, safe=chr(39) + '=,:-.')})"


# ── talking to the destination ───────────────────────────────────────────────


def _error_text(body: Any, text: str = "") -> str:
    """The destination's error message: OData V4 error.message, V2 error.message.value, and SAP's
    innererror.errordetails messages."""
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        e = body["error"]
        m = e.get("message")
        msg = m.get("value") if isinstance(m, dict) else m
        details = [d.get("message") for d in ((e.get("innererror") or {}).get("errordetails") or [])
                   if isinstance(d, dict) and d.get("message") and d.get("message") != msg]
        return "; ".join(str(x) for x in [msg, *details] if x)[:1000]
    return text.strip()[:500]


def _json(text: str) -> Any:
    try:
        return json.loads(text) if text and text.strip() else None
    except ValueError:
        return None


def _etag(resp: Any, body: Any) -> Optional[str]:
    if resp.headers.get("etag"):
        return resp.headers["etag"]
    row = body.get("d") if isinstance(body, dict) and isinstance(body.get("d"), dict) else body
    if isinstance(row, dict):
        return row.get("@odata.etag") or (row.get("__metadata") or {}).get("etag")
    return None


def csrf_token(conn: Any, path: str) -> Optional[str]:
    resp = conn.send("GET", f"{path}/", headers={"X-CSRF-Token": "Fetch", "Accept": "application/json"})
    return resp.headers.get("x-csrf-token")


def key_read(conn: Any, path: str, url: str, keys: list[str]) -> tuple[int, Optional[str], Any]:
    """(status, ETag, body) of ``GET <url>``, the keys only."""
    resp = conn.send("GET", f"{path}/{url}", headers={"Accept": "application/json"},
                     params={"$select": ",".join(keys)} if keys else None)
    body = _json(resp.text)
    return resp.status_code, _etag(resp, body), body


def _part_request(op: dict, version: str, cid: int) -> str:
    method = "POST" if op["op"] == "create" else ("PATCH" if version == "4.0" else "MERGE")
    head = [f"{method} {op['url']} HTTP/1.1", "Content-Type: application/json", "Accept: application/json"]
    if op["op"] == "update":
        head.append(f"If-Match: {op['etag'] or '*'}")
    return CRLF.join(["Content-Type: application/http", "Content-Transfer-Encoding: binary", f"Content-ID: {cid}",
                      "", *head, "", json.dumps(op["body"], default=str)])


def multipart_body(changesets: list[list[dict]], version: str) -> tuple[str, bytes]:
    """(Content-Type, body) of a multipart/mixed $batch, one change set per entry."""
    b = f"batch_{uuid.uuid4().hex}"
    out, cid = [], 0
    for cs in changesets:
        c = f"changeset_{uuid.uuid4().hex}"
        parts = []
        for op in cs:
            cid += 1
            parts.append(f"--{c}{CRLF}{_part_request(op, version, cid)}")
        out.append(f"--{b}{CRLF}Content-Type: multipart/mixed; boundary={c}{CRLF}{CRLF}"
                   + CRLF.join(parts) + f"{CRLF}--{c}--")
    return f"multipart/mixed; boundary={b}", (CRLF.join(out) + f"{CRLF}--{b}--{CRLF}").encode()


def json_body(changesets: list[list[dict]]) -> tuple[str, bytes]:
    reqs, n = [], 0
    for g, cs in enumerate(changesets, 1):
        for op in cs:
            n += 1
            r = {"id": str(n), "atomicityGroup": f"g{g}", "method": "post" if op["op"] == "create" else "patch",
                 "url": op["url"], "headers": {"content-type": "application/json"}, "body": op["body"]}
            if op["op"] == "update":
                r["headers"]["if-match"] = op["etag"] or "*"
            reqs.append(r)
    return "application/json", json.dumps({"requests": reqs}, default=str).encode()


def _http(text: str) -> tuple[int, Any, str]:
    """(status, JSON body or None, raw body) of one embedded HTTP response."""
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    line = head.strip().split("\n", 1)[0].split()
    status = int(line[1]) if len(line) > 1 and line[1].isdigit() else 0
    return status, _json(body), body


def parse_multipart(content_type: str, raw: bytes) -> list[Any]:
    """The top-level parts of a multipart $batch response: each a (status, body, text) for a single response (a
    failed change set's one error), or a list of them (a change set's responses)."""
    msg = email.message_from_bytes(f"Content-Type: {content_type}\r\n\r\n".encode() + raw,
                                   policy=email.policy.HTTP)

    def one(part: Any) -> Any:
        if part.is_multipart():
            return [one(p) for p in part.get_payload()]
        payload = part.get_payload(decode=True) or b""
        return _http(payload.decode("utf-8", "replace"))
    return [one(p) for p in msg.get_payload()] if msg.is_multipart() else []


def _outcome(op: dict, status: int, body: Any, text: str, version: str) -> dict:
    if 200 <= status < 300:
        row = body.get("d") if isinstance(body, dict) and isinstance(body.get("d"), dict) else body
        return {"status": "created" if op["op"] == "create" else "updated", "http_code": status, "message": "",
                "target": row if isinstance(row, dict) else None}
    return {"status": "failed", "http_code": status or None, "message": _error_text(body, text) or f"HTTP {status}"}


def send_batch(conn: Any, path: str, version: str, changesets: list[list[dict]], token: Optional[str],
               fmt: str = "multipart") -> tuple[list[list[dict]], Optional[str]]:
    """Send one $batch; (outcomes per change set and operation, the CSRF token in use). A change set that failed
    fails all its operations, each with the failure's message; a batch with no answer leaves them in_doubt."""
    use_json = fmt == "json" and version == "4.0"
    ctype, body = json_body(changesets) if use_json else multipart_body(changesets, version)
    from sap.base import SAPConnectorError

    def post(tok: Optional[str]) -> Any:
        h = {"Content-Type": ctype, "Accept": "application/json" if use_json else "multipart/mixed"}
        if tok:
            h["X-CSRF-Token"] = tok
        return conn.send("POST", f"{path}/$batch", headers=h, content=body)
    try:
        resp = post(token)
        if resp.status_code == 403 and (resp.headers.get("x-csrf-token") or "").lower() == "required":
            token = csrf_token(conn, path)  # the refused request was not processed: fetch and send once more
            resp = post(token)
    except SAPConnectorError as e:
        why = f"no answer to the $batch, the outcome is unknown: read it back before resending ({e})"[:500]
        return [[{"status": "in_doubt", "http_code": None, "message": why} for _ in cs] for cs in changesets], token
    if resp.status_code >= 300:
        why = _error_text(_json(resp.text), resp.text) or f"HTTP {resp.status_code}"
        return [[{"status": "failed", "http_code": resp.status_code, "message": f"$batch refused: {why}"}
                 for _ in cs] for cs in changesets], token
    if use_json:
        by_id = {str(r.get("id")): r for r in (_json(resp.text) or {}).get("responses", [])}
        out, n = [], 0
        for cs in changesets:
            got = []
            for op in cs:
                n += 1
                r = by_id.get(str(n)) or {}
                got.append(_outcome(op, int(r.get("status") or 0), r.get("body"), "", version))
            out.append(_fail_group(got))
        return out, token
    parts = parse_multipart(resp.headers.get("content-type", ""), resp.content)
    out = []
    for i, cs in enumerate(changesets):
        p = parts[i] if i < len(parts) else (0, None, "no response for this change set")
        if isinstance(p, list):
            answers = [p[j] if j < len(p) else (0, None, "no response") for j in range(len(cs))]
            got = [_outcome(op, a[0], a[1], a[2], version) for op, a in zip(cs, answers)]
            got = _fail_group(got)
        else:  # one error for the whole change set (Protocol 11.7.7.5, V2 Batch Processing 4.2)
            got = [_outcome(op, p[0], p[1], p[2], version) for op in cs]
            if len(cs) > 1:
                got = [{**g, "message": f"its change set failed, nothing of it applied: {g['message']}"[:1000]}
                       for g in got]
        out.append(got)
    return out, token


def _fail_group(got: list[dict]) -> list[dict]:
    """An atomic change set: one failure fails all (JSON Format 19.5, Protocol 11.7.7.4)."""
    bad = next((g for g in got if g["status"] != "created" and g["status"] != "updated"), None)
    if bad is None or len(got) == 1:
        return got
    return [g if g is bad else {"status": "failed", "http_code": bad["http_code"],
                                "message": f"not applied: another record of its change set failed ({bad['message']})"[:1000]}
            for g in got]


def load(conn: Any, cat: dict, paths: dict[str, str], records: dict[str, list[dict]],
         changeset_size: int = CHANGESET_SIZE, batch_records: int = BATCH_RECORDS, fmt: str = "multipart") -> dict:
    """Send ``records`` ({set: [payload]}); run only after the dry run passed and every guard let it through.
    Returns {"sets": {set: counts by status}, "records": [{set, key, op, status, http_code, message,
    target_key}]}. ``target_key`` is the key the destination holds the record under (a create's key from its
    answer, for reconcile)."""
    size = max(1, min(int(changeset_size), MAX_CHANGESET))
    per = max(size, int(batch_records))
    rows: list[dict] = []
    for s, payloads in records.items():
        meta = cat["sets"][s]
        svc = meta.get("service") or ""
        version = cat["services"].get(svc, {}).get("version") or "4.0"
        path = paths.get(svc)
        keys = meta["keys"]
        if path is None:
            rows += [{"set": s, "key": record_key(cat, s, p, i), "op": None, "status": "failed", "http_code": None,
                      "message": f"{svc} has no service path", "target_key": None} for i, p in enumerate(payloads)]
            continue
        token = csrf_token(conn, path)
        ops: list[dict[str, Any]] = []
        for i, p in enumerate(payloads):
            k = record_key(cat, s, p, i)
            row: dict[str, Any] = {"set": s, "key": k, "op": None, "status": "failed", "http_code": None,
                                   "message": "", "target_key": None}
            rows.append(row)
            url = key_path(cat, s, p, version) if not k.startswith("row:") else None
            etag = None
            if url:
                status, etag, _ = key_read(conn, path, url, keys)
                if status not in (200, 404):
                    row.update(http_code=status, message=f"the key read answered HTTP {status}")
                    continue
                op = "update" if status == 200 else "create"
            else:
                op = "create"
            if not meta["creatable" if op == "create" else "updatable"]:
                row.update(op=op, message=f"the record is a{'n update' if op == 'update' else ' create'} and "
                                          f"{s} takes no {'update' if op == 'update' else 'insert'}")
                continue
            body, dropped = shape(cat, s, p, op)
            note = f"not sent ({'not insertable' if op == 'create' else 'not updatable'}): {', '.join(dropped)}" \
                if dropped else ""
            row.update(op=op, message=note)
            if op == "update" and not body:
                row.update(status="skipped", message=("nothing updatable to send; " + note).strip("; "))
                continue
            ops.append({"row": row, "op": op, "url": url if op == "update" else s, "etag": etag, "body": body})
        for b in range(0, len(ops), per):
            chunk = ops[b:b + per]
            changesets = [chunk[i:i + size] for i in range(0, len(chunk), size)]
            got, token = send_batch(conn, path, version, changesets, token, fmt)
            for cs, res in zip(changesets, got):
                for sent, r in zip(cs, res):
                    target = r.pop("target", None)
                    done = sent["row"]
                    done.update(r, message="; ".join(x for x in (r["message"], done["message"]) if x)[:2000])
                    if r["status"] in OK:
                        src = {**sent["body"], **(target or {})}
                        done["target_key"] = ("|".join(f"{k}={src[k]}" for k in keys)
                                              if keys and all(not _blank(src.get(k)) for k in keys) else None)
                        if sent["op"] == "update":
                            done["target_key"] = done["key"]
    counts: dict[str, dict[str, int]] = {}
    for r in rows:
        c = counts.setdefault(r["set"], {})
        c[r["status"]] = c.get(r["status"], 0) + 1
    return {"sets": counts, "records": rows}


# ── reconcile ────────────────────────────────────────────────────────────────

NO_UNDO = ("An OData load into S/4HANA Cloud has no undo in Meridian yet: a created record is removed, and an updated "
           "one put back, in the destination (DELETE only where the set is Deletable).")


def reconcile(conn: Any, cat: dict, paths: dict[str, str], records: dict[str, list[dict]],
              loaded: dict[tuple[str, str], dict]) -> dict:
    """Read each loaded record back by the key the destination holds it under and compare what was sent, in the
    shape of the ABAP reconciliation (api/services/migration/sap_reconcile.Plan, slice P1.5). ``loaded``:
    {(set, record key): stored row (status, target_key, op)}. Reads only."""
    from api.services.migration.sap_reconcile import Plan
    plan = Plan()
    for s, payloads in records.items():
        meta = cat["sets"].get(s)
        if meta is None:
            continue
        svc = meta.get("service") or ""
        version = cat["services"].get(svc, {}).get("version") or "4.0"
        path = paths.get(svc)
        for i, p in enumerate(payloads):
            k = record_key(cat, s, p, i)
            st = loaded.get((s, k)) or {}
            row: dict[str, Any] = {"record_key": k, "module": s, "sent_status": st.get("status"), "found": None,
                                   "diff_fields": [], "unreadable_fields": []}
            plan.rows.append(row)
            tk = st.get("target_key")
            if st.get("status") not in OK + ("in_doubt",) or path is None or not tk:
                continue
            kv = dict(x.split("=", 1) for x in tk.split("|"))
            sent, _ = shape(cat, s, p, st.get("op") or "create")
            status, _, body = key_read(conn, path, key_path(cat, s, kv, version), sorted(set(sent) | set(kv)))
            if status == 404:
                row["found"] = False
                continue
            if status != 200:
                row["unreadable_fields"] = sorted(sent)
                continue
            now: dict = (body.get("d") if isinstance(body, dict) and isinstance(body.get("d"), dict) else body) or {}
            row["found"] = True
            row["diff_fields"] = sorted(f for f, v in sent.items() if f in now and str(now[f]) != str(v))
            plan.stick(NO_UNDO, f"{s}#{k}")
    return plan.out("odata")
