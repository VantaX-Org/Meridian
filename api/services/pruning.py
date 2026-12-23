"""Dormant records and variant pruning (docs/phase2/W3-process-spec.md section 10).

Stage ``dormant`` reads the process evidence snapshot with DuckDB and keeps one row per dormant record, extension
or configuration value in ``dormant_candidates``. A person decides; an approved candidate is scoped out and nothing
is written to SAP. ``draft_batch`` is the one explicit way to turn an approval into a deletion flag, and it only
makes a draft that goes through the normal approval.

Gaps are stated, never hidden: a table that was not read, a document window shorter than the dormancy window and
the goods movements (not read in Wave 3, open decision 8) all appear in ``not_checked``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

GOODS_MOVEMENTS = "goods_movements"
GOODS_MOVEMENTS_NOTE = ("Goods movements were not checked. Stock is zero and no order, requisition or production "
                        "order is open.")
WINDOW_GAP = "document_window"
CREATED_GAP = "creation_date"
WINDOW_SLACK_DAYS = 31  # a document window that starts within a month of the dormancy cut-off still covers it
INSERT_CHUNK = 1000
# remediation_items.ck_remediation_items_source (migration 194) does not allow 'dormant' and lane D adds no
# migration, so the draft items carry 'manual'; the batch filter and the check id say where they came from.
PROPOSAL_SOURCE = "manual"
CHECK_ID = "DORMANT_DELETION_FLAG"
FLAG_VALUE = "X"

# object -> master tables. keys: key fields (first is the object id); org: the organisational part of the key
OBJECTS: dict[str, dict[str, Any]] = {
    "vendor": {
        "class": "KRED", "modules": ("business_partner", "accounts_payable"),
        "record": {"table": "LFA1", "key": ("LIFNR",), "created": "ERDAT", "flag": "LOEVM"},
        "extensions": (
            {"table": "LFB1", "key": ("LIFNR", "BUKRS"), "org": ("BUKRS",), "created": "ERDAT", "flag": "LOEVM"},
            {"table": "LFM1", "key": ("LIFNR", "EKORG"), "org": ("EKORG",), "created": "ERDAT", "flag": "LOEVM"}),
    },
    "customer": {
        "class": "DEBI", "modules": ("business_partner", "accounts_receivable", "sd_customer_master"),
        "record": {"table": "KNA1", "key": ("KUNNR",), "created": "ERDAT", "flag": "LOEVM"},
        "extensions": (
            {"table": "KNB1", "key": ("KUNNR", "BUKRS"), "org": ("BUKRS",), "created": "ERDAT", "flag": "LOEVM"},
            {"table": "KNVV", "key": ("KUNNR", "VKORG", "VTWEG", "SPART"), "org": ("VKORG", "VTWEG", "SPART"),
             "created": "ERDAT", "flag": "LOEVM"}),
    },
    "material": {
        "class": "MATERIAL", "modules": ("material_master",),
        "record": {"table": "MARA", "key": ("MATNR",), "created": "ERSDA", "flag": "LVORM"},
        "extensions": (
            {"table": "MARC", "key": ("MATNR", "WERKS"), "org": ("WERKS",), "created": None, "flag": "LVORM"},),
    },
}
ORG_FIELDS = ("BUKRS", "EKORG", "VKORG", "VTWEG", "SPART", "WERKS")


def _c(table: str, field: str) -> str:
    """A stored column: every column of a snapshot is named TABLE.FIELD."""
    return f'"{table}.{field}"'


def _d(expr: str) -> str:
    """A SAP date (YYYYMMDD or ISO) as a DuckDB DATE, NULL when blank or initial."""
    return (f"CAST(COALESCE(try_strptime(CAST({expr} AS VARCHAR), '%Y%m%d'), "
            f"try_strptime(CAST({expr} AS VARCHAR), '%Y-%m-%d')) AS DATE)")


def _sel(oid: str, d: str, kind: str, **orgs: str) -> str:
    cols = ", ".join(f"trim({orgs[f]}) AS {f}" if f in orgs else f"CAST(NULL AS VARCHAR) AS {f}" for f in ORG_FIELDS)
    return f"SELECT trim({oid}) AS oid, {cols}, {_d(d)} AS d, '{kind}' AS kind"


# Activity sources. tables: every table that must have been read; sql: a SELECT of oid, ORG_FIELDS, d, kind with
# {TABLE} replaced by the view. A source without an org column attributes its activity to every extension of the
# record (the safe side: it can only keep an extension from being pruned).
ACTIVITY: dict[str, tuple[dict[str, Any], ...]] = {
    "vendor": (
        {"tables": ("CDHDR",), "kind": "change_document", "sql": _sel(
            _c("CDHDR", "OBJECTID"), _c("CDHDR", "UDATE"), "change_document") + " FROM {CDHDR} "
            f"WHERE {_c('CDHDR', 'OBJECTCLAS')} = 'KRED'"},
        {"tables": ("EKKO",), "sql": _sel(_c("EKKO", "LIFNR"), _c("EKKO", "BEDAT"), "purchase_order",
                                          BUKRS=_c("EKKO", "BUKRS"), EKORG=_c("EKKO", "EKORG")) + " FROM {EKKO}"},
        {"tables": ("EKKO", "EKBE"), "sql": _sel(_c("EKKO", "LIFNR"), _c("EKBE", "BUDAT"), "purchase_history",
                                                 BUKRS=_c("EKKO", "BUKRS"), EKORG=_c("EKKO", "EKORG")) +
         f" FROM {{EKBE}} JOIN {{EKKO}} ON trim({_c('EKBE', 'EBELN')}) = trim({_c('EKKO', 'EBELN')})"},
        {"tables": ("RBKP",), "sql": _sel(_c("RBKP", "LIFNR"), _c("RBKP", "BUDAT"), "invoice",
                                          BUKRS=_c("RBKP", "BUKRS")) + " FROM {RBKP}"},
        {"tables": ("BSIK",), "sql": _sel(_c("BSIK", "LIFNR"), _c("BSIK", "BUDAT"), "open_item",
                                          BUKRS=_c("BSIK", "BUKRS")) + " FROM {BSIK}"},
    ),
    "customer": (
        {"tables": ("CDHDR",), "sql": _sel(_c("CDHDR", "OBJECTID"), _c("CDHDR", "UDATE"), "change_document") +
         f" FROM {{CDHDR}} WHERE {_c('CDHDR', 'OBJECTCLAS')} = 'DEBI'"},
        {"tables": ("VBAK",), "sql": _sel(_c("VBAK", "KUNNR"), _c("VBAK", "ERDAT"), "sales_order",
                                          VKORG=_c("VBAK", "VKORG"), VTWEG=_c("VBAK", "VTWEG"),
                                          SPART=_c("VBAK", "SPART")) + " FROM {VBAK}"},
        {"tables": ("LIKP",), "sql": _sel(_c("LIKP", "KUNNR"), _c("LIKP", "ERDAT"), "delivery") + " FROM {LIKP}"},
        {"tables": ("VBRK",), "sql": _sel(_c("VBRK", "KUNAG"), _c("VBRK", "FKDAT"), "billing",
                                          BUKRS=_c("VBRK", "BUKRS")) + " FROM {VBRK}"},
        {"tables": ("BSID",), "sql": _sel(_c("BSID", "KUNNR"), _c("BSID", "BUDAT"), "open_item",
                                          BUKRS=_c("BSID", "BUKRS")) + " FROM {BSID}"},
    ),
    "material": (
        {"tables": ("CDHDR",), "sql": _sel(_c("CDHDR", "OBJECTID"), _c("CDHDR", "UDATE"), "change_document") +
         f" FROM {{CDHDR}} WHERE {_c('CDHDR', 'OBJECTCLAS')} = 'MATERIAL'"},
        {"tables": ("EKKO", "EKPO"), "sql": _sel(_c("EKPO", "MATNR"), _c("EKKO", "BEDAT"), "purchase_order",
                                                 WERKS=_c("EKPO", "WERKS")) +
         f" FROM {{EKPO}} JOIN {{EKKO}} ON trim({_c('EKPO', 'EBELN')}) = trim({_c('EKKO', 'EBELN')})"},
        {"tables": ("VBAK", "VBAP"), "sql": _sel(_c("VBAP", "MATNR"), _c("VBAK", "ERDAT"), "sales_order",
                                                 WERKS=_c("VBAP", "WERKS")) +
         f" FROM {{VBAP}} JOIN {{VBAK}} ON trim({_c('VBAP', 'VBELN')}) = trim({_c('VBAK', 'VBELN')})"},
        {"tables": ("LIKP", "LIPS"), "sql": _sel(_c("LIPS", "MATNR"), _c("LIKP", "ERDAT"), "delivery",
                                                 WERKS=_c("LIPS", "WERKS")) +
         f" FROM {{LIPS}} JOIN {{LIKP}} ON trim({_c('LIPS', 'VBELN')}) = trim({_c('LIKP', 'VBELN')})"},
        {"tables": ("VBRK", "VBRP"), "sql": _sel(_c("VBRP", "MATNR"), _c("VBRK", "FKDAT"), "billing") +
         f" FROM {{VBRP}} JOIN {{VBRK}} ON trim({_c('VBRP', 'VBELN')}) = trim({_c('VBRK', 'VBELN')})"},
        {"tables": ("EBAN",), "sql": _sel(_c("EBAN", "MATNR"), _c("EBAN", "ERDAT"), "requisition",
                                          WERKS=_c("EBAN", "WERKS")) + " FROM {EBAN}"},
        {"tables": ("AUFK", "AFKO"), "sql": _sel(_c("AFKO", "PLNBEZ"), _c("AUFK", "ERDAT"), "production_order",
                                                 WERKS=_c("AUFK", "WERKS")) +
         f" FROM {{AFKO}} JOIN {{AUFK}} ON trim({_c('AFKO', 'AUFNR')}) = trim({_c('AUFK', 'AUFNR')})"},
    ),
}

# Open-document kinds of spec 5.4, used when the catalogue (lane C, blast.catalogue) is not available: id -> (objects,
# tables the kind needs read).
FALLBACK_KINDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "ap_open_item": (("vendor",), ("BSIK",)), "ar_open_item": (("customer",), ("BSID",)),
    "po_open_item": (("vendor", "material"), ("EKPO", "EKKO")), "pr_open_item": (("material",), ("EBAN",)),
    "invoice_in_process": (("vendor",), ("RBKP",)), "so_open_item": (("customer", "material"), ("VBAP", "VBAK")),
    "delivery_open": (("customer", "material"), ("LIKP", "LIPS")), "billing_not_posted": (("customer",), ("VBRK",)),
    "prod_order_open": (("material",), ("AUFK", "AFKO")), "stock": (("material",), ("MARD",)),
    "stock_value": (("material",), ("MBEW",)),
}

# Configuration values (level config_value): the document type fields the evidence holds. open: how a document of
# the type is still open, as DuckDB over the views; need: the tables that must have been read.
CONFIG_FIELDS: dict[str, dict[str, Any]] = {
    "VBAK.AUART": {"object": "customer", "table": "VBAK", "field": "AUART", "date": "ERDAT", "need": ("VBAK",)},
    "EKKO.BSART": {"object": "vendor", "table": "EKKO", "field": "BSART", "date": "BEDAT", "need": ("EKKO", "EKPO")},
    "LIKP.LFART": {"object": "customer", "table": "LIKP", "field": "LFART", "date": "ERDAT", "need": ("LIKP",)},
    "VBRK.FKART": {"object": "customer", "table": "VBRK", "field": "FKART", "date": "FKDAT", "need": ("VBRK",)},
}


@dataclass
class Actor:
    user_id: Optional[str] = None
    label: Optional[str] = None


def _actor(actor: Any) -> tuple[Optional[str], str]:
    uid = getattr(actor, "user_id", None) or getattr(actor, "id", None)
    label = getattr(actor, "label", None) or getattr(actor, "email", None) or "system"
    return (str(uid) if uid else None), str(label)


def _months_back(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    m += 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - date(y, m, 1)).days
    return date(y, m, min(d.day, last))


def _fingerprint(object_: str, level: str, table: str, object_id: str, org_key: str) -> str:
    return hashlib.sha256("|".join((object_, level, table, object_id, org_key)).encode()).hexdigest()[:32]


def _org_dict(org_key: str) -> dict[str, str]:
    return dict(p.partition("=")[::2] for p in (org_key or "").split("|") if p)


def _org_applies(ext_org: dict[str, str], total_org: dict[str, str]) -> bool:
    """A total weighs on an extension unless it names the same organisational field with another value."""
    return all(ext_org[f] == total_org[f] for f in ext_org.keys() & total_org.keys())


def _merge_currency(into: dict[str, float], add: Optional[dict]) -> None:
    for cur, amt in (add or {}).items():
        into[cur] = round(into.get(cur, 0) + float(amt), 2)


def _blockers(totals: list[dict], ext_org: Optional[dict[str, str]]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for t in totals:
        if ext_org is not None and not _org_applies(ext_org, _org_dict(t["org_key"])):
            continue
        b = out.setdefault(t["kind"], {"documents": 0, "by_currency": {}})
        b["documents"] += int(t["doc_count"])
        _merge_currency(b["by_currency"], t["by_currency"])
    for b in out.values():
        if not b["by_currency"]:
            del b["by_currency"]
    return out


def _tables_of(entry: dict) -> list[str]:
    out = [str(entry["table"])] if entry.get("table") else []
    h = entry.get("header")
    if isinstance(h, dict):
        h = h.get("table")
    return out + ([str(h)] if h else [])


def _kinds_for(system_type: str) -> dict[str, dict[str, tuple[str, ...]]]:
    """object -> {kind id: tables}, from the catalogue of lane C or, until it is built, the fallback of spec 5.4."""
    from api.services import blast

    try:
        entries = [e for e in blast.catalogue(system_type) if e.get("id")]
        out: dict[str, dict[str, tuple[str, ...]]] = {}
        for e in entries:
            for o in e.get("objects") or [e.get("object")]:
                out.setdefault(str(o), {})[str(e["id"])] = tuple(_tables_of(e))
        return out
    except NotImplementedError:
        out = {}
        for kid, (objs, tabs) in FALLBACK_KINDS.items():
            for o in objs:
                out.setdefault(o, {})[kid] = tabs
        return out


def _ok(coverage: dict, table: str) -> bool:
    return (coverage.get(table) or {}).get("status") == "ok"


def _activity_union(object_: str, views: dict[str, str], coverage: dict) -> tuple[Optional[str], list[str]]:
    """(UNION ALL of the sources whose tables were read, labels of the sources that could not be)."""
    parts, missing = [], []
    for src in ACTIVITY[object_]:
        bad = [t for t in src["tables"] if t not in views or not _ok(coverage, t)]
        if bad:
            missing += bad
            continue
        parts.append("(" + src["sql"].format_map(views) + ")")
    return (" UNION ALL ".join(parts) if parts else None), sorted(set(missing))


def window_gaps(run: dict, cutoff: date) -> list[str]:
    """The window gap, when the evidence does not reach back to the cut-off."""
    slack = WINDOW_SLACK_DAYS
    for k in ("doc_from", "changedoc_from"):
        v = run.get(k)
        if v is None or (v - cutoff).days > slack:
            return [WINDOW_GAP]
    return []


def _master_sql(spec: dict, view: str, rec: Optional[tuple[str, dict]] = None) -> str:
    t = spec["table"]
    oid = f"trim({_c(t, spec['key'][0])})"
    org = "".join(f", trim({_c(t, f)}) AS {f}" for f in spec.get("org", ()))
    created = _d(_c(t, spec["created"])) if spec.get("created") else "CAST(NULL AS DATE)"
    flag = f"COALESCE(trim({_c(t, spec['flag'])}), '') <> ''"
    return f"SELECT {oid} AS oid{org}, {created} AS created, {flag} AS flagged FROM {view}"


def _read_rows(con, sql: str, params: list) -> list[dict]:
    cur = con.execute(sql, params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def compute_object(con, object_: str, views: dict[str, str], masters: dict[str, Optional[str]], coverage: dict,
                   cutoff: date, totals: dict[str, list[dict]], kinds: dict[str, tuple[str, ...]],
                   run: dict) -> tuple[list[dict], list[str]]:
    """Record and extension candidates of one object. Returns (candidates, levels evaluated)."""
    spec = OBJECTS[object_]
    union, act_missing = _activity_union(object_, views, coverage)
    not_checked_common = set(act_missing)
    for kid, tabs in kinds.items():
        if any(t not in views or not _ok(coverage, t) for t in tabs):
            not_checked_common.add(kid)
    not_checked_common |= set(window_gaps(run, cutoff))
    if object_ == "material":
        not_checked_common.add(GOODS_MOVEMENTS)
    act = f"act_{object_}"
    if union:
        con.execute(f"CREATE OR REPLACE TEMP VIEW {act} AS {union}")
    else:
        con.execute(f"CREATE OR REPLACE TEMP VIEW {act} AS SELECT CAST(NULL AS VARCHAR) AS oid, "
                    + ", ".join(f"CAST(NULL AS VARCHAR) AS {f}" for f in ORG_FIELDS)
                    + ", CAST(NULL AS DATE) AS d, CAST(NULL AS VARCHAR) AS kind WHERE false")
    levels: list[str] = []
    out: list[dict] = []
    rec_view = masters.get(spec["record"]["table"])
    rec_created: dict[str, Optional[date]] = {}
    rec_rows: list[dict] = []
    if rec_view:
        m = _master_sql(spec["record"], rec_view)
        rec_rows = _read_rows(con, (
            f"SELECT m.oid, m.created, m.flagged, max(a.d) AS last_at, arg_max(a.kind, a.d) AS last_kind "
            f"FROM ({m}) m LEFT JOIN {act} a ON a.oid = m.oid GROUP BY m.oid, m.created, m.flagged "
            f"HAVING max(a.d) IS NULL OR max(a.d) < ?"), [cutoff])
        rec_created = {r["oid"]: r["created"] for r in _read_rows(con, f"SELECT oid, created FROM ({m})", [])} \
            if any(e.get("created") is None for e in spec["extensions"]) else {}
        levels.append("record")
    ext_rows: dict[str, list[dict]] = {}
    ext_total: dict[str, int] = {}
    for e in spec["extensions"]:
        v = masters.get(e["table"])
        if not v:
            continue
        m = _master_sql(e, v)
        cond = " AND ".join(f"(a.{f} IS NULL OR a.{f} = m.{f})" for f in e["org"])
        rows = _read_rows(con, (
            f"SELECT m.*, max(a.d) AS last_at, arg_max(a.kind, a.d) AS last_kind FROM ({m}) m "
            f"LEFT JOIN {act} a ON a.oid = m.oid AND {cond} "
            f"GROUP BY ALL HAVING max(a.d) IS NULL OR max(a.d) < ?"), [cutoff])
        ext_rows[e["table"]] = rows
        for r in _read_rows(con, f"SELECT oid, count(*) AS n FROM ({m}) GROUP BY oid", []):
            ext_total[r["oid"]] = ext_total.get(r["oid"], 0) + r["n"]
        levels.append("extension")
    for e in spec["extensions"]:
        for r in ext_rows.get(e["table"], []):
            org = {f: str(r[f] or "").strip() for f in e["org"]}
            created = r["created"] or rec_created.get(r["oid"])
            out.append(_candidate(object_, "extension", e["table"], r["oid"], "|".join(f"{f}={v}" for f, v in org.items()),
                                  created, r, totals.get(r["oid"], []), org, not_checked_common, cutoff))
    # a record is eligible only when every one of its extensions is
    eligible_ext: dict[str, int] = {}
    for c in out:
        if c["eligible"]:
            eligible_ext[c["object_id"]] = eligible_ext.get(c["object_id"], 0) + 1
    for r in rec_rows:
        c = _candidate(object_, "record", spec["record"]["table"], r["oid"], "", r["created"], r,
                       totals.get(r["oid"], []), None, not_checked_common, cutoff)
        missing_ext = [e["table"] for e in spec["extensions"] if not masters.get(e["table"])]
        if missing_ext:
            c["not_checked"] = sorted(set(c["not_checked"]) | set(missing_ext))
            c["eligible"] = False
        if c["eligible"] and eligible_ext.get(r["oid"], 0) != ext_total.get(r["oid"], 0):
            c["eligible"] = False
        out.append(c)
    return out, levels


def _candidate(object_: str, level: str, table: str, oid: str, org_key: str, created: Optional[date], row: dict,
               totals: list[dict], ext_org: Optional[dict[str, str]], not_checked: set[str], cutoff: date) -> dict:
    blockers = _blockers(totals, ext_org)
    nc = set(not_checked)
    if created is None:
        nc.add(CREATED_GAP)
    docs = sum(b["documents"] for b in blockers.values())
    older = created is not None and created <= cutoff
    return {"object": object_, "level": level, "table_name": table, "object_id": oid, "org_key": org_key,
            "created_on": created, "last_activity_at": row["last_at"], "last_activity_kind": row["last_kind"],
            "open_documents": docs, "blockers": blockers, "not_checked": sorted(nc), "flagged": bool(row["flagged"]),
            "eligible": older and not blockers and not (nc - {GOODS_MOVEMENTS}),
            "_new": created is None or older}


def _config_candidates(con, session, run: dict, views: dict[str, str], coverage: dict, cutoff: date) -> list[dict]:
    rows = session.execute(text(
        "SELECT pv.sap_table || '.' || pv.sap_field AS f, pv.value FROM process_variants pv "
        "JOIN analysis_versions av ON av.id = pv.version_id AND av.tenant_id = pv.tenant_id "
        "WHERE pv.tenant_id = CAST(:t AS uuid) AND av.metadata->>'system_id' = :s AND pv.classification = 'dormant' "
        "AND pv.sap_table || '.' || pv.sap_field = ANY(:fs) AND pv.version_id = ("
        "  SELECT p2.version_id FROM process_variants p2 JOIN analysis_versions a2 ON a2.id = p2.version_id "
        "  WHERE p2.tenant_id = pv.tenant_id AND a2.metadata->>'system_id' = :s AND p2.classification = 'dormant' "
        "  AND p2.sap_table || '.' || p2.sap_field = pv.sap_table || '.' || pv.sap_field "
        "  ORDER BY a2.created_at DESC LIMIT 1)"),
        {"t": str(run["tenant_id"]), "s": str(run["system_id"]), "fs": list(CONFIG_FIELDS)}).fetchall()
    out: list[dict] = []
    for f, value in rows:
        cf = CONFIG_FIELDS[f]
        t, fld = cf["table"], cf["field"]
        missing = [x for x in cf["need"] if x not in views or not _ok(coverage, x)]
        nc = set(missing) | set(window_gaps(run, cutoff))
        last = kind = None
        open_docs = 0
        if t in views:
            col, dcol = _c(t, fld), _c(t, cf["date"])
            r = con.execute(f"SELECT max({_d(dcol)}) FROM {views[t]} WHERE trim({col}) = ?", [value]).fetchone()
            last = r[0] if r else None
            kind = "document" if last else None
            if not missing:
                open_docs = _open_of_type(con, f, views, str(value))
                if open_docs is None:
                    nc.add("status")
                    open_docs = 0
        if last is not None and last >= cutoff:
            continue
        blockers = {"open_document": {"documents": open_docs}} if open_docs else {}
        out.append({"object": cf["object"], "level": "config_value", "table_name": t, "object_id": str(value),
                    "org_key": fld, "created_on": None, "last_activity_at": last, "last_activity_kind": kind,
                    "open_documents": open_docs, "blockers": blockers, "not_checked": sorted(nc), "flagged": False,
                    "eligible": not blockers and not nc, "_new": True})
    return out


def _open_of_type(con, field: str, views: dict[str, str], value: str) -> Optional[int]:
    """Documents of the type that are still open (spec 5.4 conditions, header grain). None: status not readable."""
    if field == "VBAK.AUART":
        cols = {r[0] for r in con.execute(f"DESCRIBE {views['VBAK']}").fetchall()}
        if _c("VBAK", "GBSTK").strip('"') in cols:
            sql = (f"SELECT count(*) FROM {views['VBAK']} WHERE trim({_c('VBAK', 'AUART')}) = ? "
                   f"AND COALESCE(trim({_c('VBAK', 'GBSTK')}), '') <> 'C'")
        elif "VBUK" in views:
            sql = (f"SELECT count(*) FROM {views['VBAK']} k JOIN {views['VBUK']} u "
                   f"ON trim(k.{_c('VBAK', 'VBELN')}) = trim(u.{_c('VBUK', 'VBELN')}) "
                   f"WHERE trim(k.{_c('VBAK', 'AUART')}) = ? AND COALESCE(trim(u.{_c('VBUK', 'GBSTK')}), '') <> 'C'")
        else:
            return None
    elif field == "EKKO.BSART":
        sql = (f"SELECT count(DISTINCT k.{_c('EKKO', 'EBELN')}) FROM {views['EKKO']} k JOIN {views['EKPO']} p "
               f"ON trim(k.{_c('EKKO', 'EBELN')}) = trim(p.{_c('EKPO', 'EBELN')}) "
               f"WHERE trim(k.{_c('EKKO', 'BSART')}) = ? AND trim(k.{_c('EKKO', 'BSTYP')}) = 'F' "
               f"AND COALESCE(trim(k.{_c('EKKO', 'LOEKZ')}), '') = '' AND COALESCE(trim(p.{_c('EKPO', 'LOEKZ')}), '') = '' "
               f"AND COALESCE(trim(p.{_c('EKPO', 'ELIKZ')}), '') = ''")
    elif field == "LIKP.LFART":
        sql = (f"SELECT count(*) FROM {views['LIKP']} WHERE trim({_c('LIKP', 'LFART')}) = ? "
               f"AND {_d(_c('LIKP', 'WADAT_IST'))} IS NULL")
    else:  # VBRK.FKART
        sql = (f"SELECT count(*) FROM {views['VBRK']} WHERE trim({_c('VBRK', 'FKART')}) = ? "
               f"AND COALESCE(trim({_c('VBRK', 'RFBSK')}), '') <> 'C' AND COALESCE(trim({_c('VBRK', 'FKSTO')}), '') = ''")
    return int(con.execute(sql, [value]).fetchone()[0])


def _load_totals(session, run: dict, object_: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in session.execute(text(
            "SELECT object_id, org_key, kind, doc_count, by_currency FROM open_document_totals "
            "WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid) AND object = :o"),
            {"t": str(run["tenant_id"]), "r": str(run["id"]), "o": object_}).mappings():
        out.setdefault(str(r["object_id"]).strip(), []).append(dict(r))
    return out


def _upsert(session, run: dict, cands: list[dict]) -> int:
    sql = text("""
        INSERT INTO dormant_candidates (tenant_id, system_id, evidence_run_id, object, level, table_name, object_id,
            org_key, created_on, last_activity_at, last_activity_kind, open_documents, blockers, not_checked, flagged,
            eligible, fingerprint, updated_at)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), CAST(:r AS uuid), :object, :level, :table_name, :object_id,
            :org_key, :created_on, :last_activity_at, :last_activity_kind, :open_documents, CAST(:blockers AS jsonb),
            CAST(:not_checked AS text[]), :flagged, :eligible, :fp, clock_timestamp())
        ON CONFLICT (tenant_id, system_id, fingerprint) DO UPDATE SET
            evidence_run_id = EXCLUDED.evidence_run_id, created_on = EXCLUDED.created_on,
            last_activity_at = EXCLUDED.last_activity_at, last_activity_kind = EXCLUDED.last_activity_kind,
            open_documents = EXCLUDED.open_documents, blockers = EXCLUDED.blockers,
            not_checked = EXCLUDED.not_checked, flagged = EXCLUDED.flagged, eligible = EXCLUDED.eligible,
            status = CASE WHEN dormant_candidates.status = 'approved' AND NOT EXCLUDED.eligible THEN 'superseded'
                          WHEN dormant_candidates.status = 'superseded' THEN 'candidate'
                          ELSE dormant_candidates.status END,
            updated_at = clock_timestamp()""")
    rows = [{"t": str(run["tenant_id"]), "s": str(run["system_id"]), "r": str(run["id"]),
             **{k: c[k] for k in ("object", "level", "table_name", "object_id", "org_key", "created_on",
                                  "last_activity_at", "last_activity_kind", "open_documents", "not_checked",
                                  "flagged", "eligible")},
             "blockers": json.dumps(c["blockers"]),
             "fp": _fingerprint(c["object"], c["level"], c["table_name"], c["object_id"], c["org_key"])}
            for c in cands]
    for i in range(0, len(rows), INSERT_CHUNK):
        session.execute(sql, rows[i:i + INSERT_CHUNK])
    return len(rows)


def build(con, session, run: dict) -> dict:
    """Stage "dormant". Replaces the candidates of the objects whose evidence was readable; a candidate that is no
    longer dormant (or an approved one that gained a blocker) becomes ``superseded``."""
    from api.services import automation_settings, process_evidence

    tenant_id, system_id = str(run["tenant_id"]), str(run["system_id"])
    started = session.execute(text("SELECT clock_timestamp()")).scalar()
    months = int(automation_settings.load_sync(session, tenant_id)["process_evidence"]["dormant_months"])
    cutoff = _months_back(run.get("evidence_date") or date.today(), months)
    coverage = run.get("coverage") or {}
    system_type = session.execute(text("SELECT system_type FROM sap_systems WHERE id = CAST(:s AS uuid)"),
                                  {"s": system_id}).scalar() or ""
    all_tables = sorted({t for o in ACTIVITY.values() for s in o for t in s["tables"]}
                        | {t for cf in CONFIG_FIELDS.values() for t in cf["need"]} | {"VBUK"})
    views = process_evidence.views(con, session, run, all_tables)
    kinds = _kinds_for(system_type)
    counts: dict[str, int] = {}
    evaluated: list[tuple[str, str]] = []
    skipped: dict[str, str] = {}
    cands: list[dict] = []
    for object_, spec in OBJECTS.items():
        masters: dict[str, Optional[str]] = {}
        for t in [spec["record"], *spec["extensions"]]:
            cols = [*t["key"], *([t["created"]] if t.get("created") else []), t["flag"]]
            got = process_evidence.master_view(con, session, tenant_id, system_id, t["table"], cols)
            masters[t["table"]] = got[0] if got else None
        if not masters[spec["record"]["table"]]:
            skipped[object_] = "no data quality snapshot holds " + spec["record"]["table"]
            continue
        rows, levels = compute_object(con, object_, views, masters, coverage, cutoff,
                                      _load_totals(session, run, object_), kinds.get(object_, {}), run)
        cands += [c for c in rows if c.pop("_new")]
        evaluated += [(object_, lv) for lv in levels]
    cfg = _config_candidates(con, session, run, views, coverage, cutoff)
    cands += [c for c in cfg if c.pop("_new")]
    evaluated += sorted({(c["object"], "config_value") for c in cfg})
    n = _upsert(session, run, cands)
    superseded = 0
    for object_, level in set(evaluated):
        superseded += session.execute(text(
            "UPDATE dormant_candidates SET status = 'superseded', updated_at = now() "
            "WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) AND object = :o AND level = :l "
            "AND updated_at < :started AND status IN ('candidate', 'proposed', 'approved')"),
            {"t": tenant_id, "s": system_id, "o": object_, "l": level, "started": started}).rowcount
    for c in cands:
        counts[c["level"]] = counts.get(c["level"], 0) + 1
    return {"rows": n, "by_level": counts, "eligible": sum(c["eligible"] for c in cands), "superseded": superseded,
            "dormant_months": months, "cutoff": cutoff.isoformat(), "skipped": skipped}


# ---------------------------------------------------------------- reads and decisions

_COLS = ("id::text AS id, object, level, table_name, object_id, org_key, created_on, last_activity_at, "
         "last_activity_kind, open_documents, blockers, not_checked, flagged, eligible, status, owner_user_id::text "
         "AS owner_user_id, decided_by_label, decided_at, decision_note, batch_id::text AS batch_id, "
         "evidence_run_id::text AS evidence_run_id")


def _item(r: dict) -> dict:
    r = dict(r)
    r["not_checked"] = list(r["not_checked"] or [])
    r["blockers"] = r["blockers"] or {}
    r["gap_note"] = GOODS_MOVEMENTS_NOTE if GOODS_MOVEMENTS in r["not_checked"] else None
    return r


def _uuids(ids: list[str]) -> list[str]:
    out = []
    for i in ids:
        try:
            out.append(str(uuid.UUID(str(i))))
        except ValueError:
            continue
    return out


def candidates(session, tenant_id: str, system_id: str, *, object: str | None, level: str | None,
               eligible: bool | None, status: str | None, limit: int, after: str | None) -> dict:
    from api.services import automation_settings, process_evidence

    run = process_evidence.current(session, tenant_id, system_id)
    evidence = None
    if run:
        months = automation_settings.load_sync(session, tenant_id)["process_evidence"]["dormant_months"]
        evidence = {"run_id": str(run["id"]), "evidence_date": run.get("evidence_date"),
                    "doc_from": run.get("doc_from"), "changedoc_from": run.get("changedoc_from"),
                    "dormant_months": int(months)}
    p = {"t": str(tenant_id), "s": str(system_id), "o": object, "l": level, "e": eligible, "st": status,
         "after": after if after and _uuids([after]) else None, "lim": max(1, min(int(limit), 500)) + 1}
    where = ("tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) "
             "AND (CAST(:o AS text) IS NULL OR object = :o) AND (CAST(:l AS text) IS NULL OR level = :l) "
             "AND (CAST(:e AS boolean) IS NULL OR eligible = :e) "
             "AND (CAST(:st AS text) IS NULL OR status = :st) AND status <> 'superseded'")
    rows = session.execute(text(
        f"SELECT {_COLS} FROM dormant_candidates WHERE {where} "
        "AND (CAST(:after AS uuid) IS NULL OR id > CAST(:after AS uuid)) ORDER BY id LIMIT :lim"), p).mappings().all()
    nxt = rows[p["lim"] - 2]["id"] if len(rows) == p["lim"] else None
    items = [_item(r) for r in rows[:p["lim"] - 1]]
    counts = session.execute(text(
        f"SELECT object, level, status, eligible, count(*) AS n FROM dormant_candidates WHERE {where} "
        "GROUP BY object, level, status, eligible"), p).mappings().all()
    summary = {"total": 0, "eligible": 0, "blocked": 0, "by_object": {}, "by_level": {}, "by_status": {}}
    for c in counts:
        n = int(c["n"])
        summary["total"] += n
        summary["eligible" if c["eligible"] else "blocked"] += n
        for k, v in (("by_object", c["object"]), ("by_level", c["level"]), ("by_status", c["status"])):
            summary[k][v] = summary[k].get(v, 0) + n
    return {"evidence": evidence, "items": items, "next": nxt, "counts": summary}


def _owners(session, tenant_id: str, object_: str) -> list[str]:
    from api.services.workflow import Assignee, resolve

    mods = list(OBJECTS[object_]["modules"]) if object_ in OBJECTS else [object_]
    return resolve(session, tenant_id, Assignee(rule="data_owner"), {"modules": mods}, None)


def _fetch(session, tenant_id: str, ids: list[str]) -> dict[str, dict]:
    ids = _uuids(ids)
    if not ids:
        return {}
    rows = session.execute(text(
        f"SELECT {_COLS}, system_id::text AS system_id FROM dormant_candidates "
        "WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:ids AS uuid[]))"),
        {"t": str(tenant_id), "ids": ids}).mappings().all()
    return {r["id"]: dict(r) for r in rows}


def propose(session, tenant_id: str, ids: list[str], actor) -> dict:
    """Eligible candidates become ``proposed`` and their owners are told."""
    from api.services.notifications import create_notification_sync

    found = _fetch(session, tenant_id, ids)
    proposed, skipped, told = 0, [], set()
    for i in dict.fromkeys(str(x) for x in ids):
        c = found.get(i)
        if c is None:
            skipped.append({"id": i, "reason": "unknown"})
        elif c["status"] != "candidate":
            skipped.append({"id": i, "reason": f"already {c['status']}"})
        elif not c["eligible"]:
            skipped.append({"id": i, "reason": "blocked: open documents or evidence missing"})
        else:
            owners = _owners(session, tenant_id, c["object"])
            session.execute(text(
                "UPDATE dormant_candidates SET status = 'proposed', owner_user_id = CAST(:o AS uuid), "
                "updated_at = now() WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                {"o": owners[0] if owners else None, "id": i, "t": str(tenant_id)})
            proposed += 1
            told.update((u, c["object"]) for u in owners)
    for u, obj in sorted(told):
        create_notification_sync(str(tenant_id), u, "dormant_proposed", "Dormant records waiting for you",
                                 f"Dormant {obj} records are proposed to be left out of scope. Approve or keep them.",
                                 "/work", session)
    return {"proposed": proposed, "skipped": skipped}


def _open_now(session, tenant_id: str, c: dict) -> Optional[int]:
    """Documents open for the candidate in the current evidence run; None when there is no evidence run."""
    from api.services import process_evidence

    run = process_evidence.current(session, tenant_id, c["system_id"])
    if run is None:
        return None
    if c["level"] == "config_value":
        return 0 if c["eligible"] else 1  # re-checked by the evidence run only (needs DuckDB)
    rows = session.execute(text(
        "SELECT org_key, kind, doc_count, by_currency FROM open_document_totals "
        "WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid) AND object = :o "
        "AND object_id = :oid"),
        {"t": str(tenant_id), "r": str(run["id"]), "o": c["object"], "oid": c["object_id"]}).mappings().all()
    ext = _org_dict(c["org_key"]) if c["level"] == "extension" else None
    return sum(b["documents"] for b in _blockers([dict(r) for r in rows], ext).values())


def decide(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict:
    """The owner approves (scope out, a note is required) or keeps (reject) a proposed candidate. Approval checks the
    open documents again, against the current evidence run, and refuses a candidate that gained one."""
    uid, label = _actor(actor)
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if decision == "approve" and not (note or "").strip():
        raise ValueError("A note is required to approve")
    found = _fetch(session, tenant_id, ids)
    updated, skipped = 0, []
    for i in dict.fromkeys(str(x) for x in ids):
        c = found.get(i)
        if c is None:
            skipped.append({"id": i, "reason": "unknown"})
            continue
        if c["status"] not in ("candidate", "proposed") or (decision == "approve" and c["status"] != "proposed"):
            skipped.append({"id": i, "reason": f"not open for a decision ({c['status']})"})
            continue
        owners = _owners(session, tenant_id, c["object"])
        if owners and uid not in owners:
            skipped.append({"id": i, "reason": "not the owner of this object"})
            continue
        if decision == "approve":
            n = _open_now(session, tenant_id, c)
            if n is None:
                skipped.append({"id": i, "reason": "no evidence run to check against"})
                continue
            if n or not c["eligible"]:
                skipped.append({"id": i, "reason": f"{n} open documents now" if n else "no longer eligible",
                                "open_documents": n})
                continue
        session.execute(text(
            "UPDATE dormant_candidates SET status = :st, decided_by = CAST(:u AS uuid), decided_by_label = :l, "
            "decided_at = now(), decision_note = :n, updated_at = now() "
            "WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
            {"st": "approved" if decision == "approve" else "rejected", "u": uid, "l": label,
             "n": (note or "").strip() or None, "id": i, "t": str(tenant_id)})
        updated += 1
    return {"updated": updated, "skipped": skipped}


def _flag_field(c: dict) -> Optional[str]:
    spec = OBJECTS.get(c["object"])
    if spec is None or c["level"] == "config_value":
        return None
    for t in [spec["record"], *spec["extensions"]]:
        if t["table"] == c["table_name"]:
            return f"{t['table']}.{t['flag']}"
    return None


def draft_batch(session, tenant_id: str, ids: list[str], actor) -> dict:
    """A draft fix batch that sets only the deletion flag of approved candidates. It still needs the normal approval
    (a second person), where the open-document gate runs once more."""
    uid, label = _actor(actor)
    found = _fetch(session, tenant_id, ids)
    picked, skipped = [], []
    for i in dict.fromkeys(str(x) for x in ids):
        c = found.get(i)
        field = _flag_field(c) if c else None
        if c is None:
            skipped.append({"id": i, "reason": "unknown"})
        elif c["status"] != "approved":
            skipped.append({"id": i, "reason": "only an approved candidate can be drafted"})
        elif c["batch_id"]:
            skipped.append({"id": i, "reason": "already in a batch", "batch_id": c["batch_id"]})
        elif field is None:
            skipped.append({"id": i, "reason": "a configuration value has no deletion flag"})
        else:
            picked.append((c, field))
    if not picked:
        return {"batch_id": None, "items": [], "skipped": skipped}
    bid = str(uuid.uuid4())
    session.execute(text(
        "INSERT INTO remediation_batches (id, tenant_id, name, filter, created_by, created_by_label) "
        "VALUES (CAST(:b AS uuid), CAST(:t AS uuid), :n, CAST(:f AS jsonb), CAST(:u AS uuid), :l)"),
        {"b": bid, "t": str(tenant_id), "u": uid, "l": label,
         "n": f"Dormant records: deletion flag ({datetime.now():%Y-%m-%d})",
         "f": json.dumps({"source": "dormant", "system_id": picked[0][0]["system_id"]})})
    items = []
    for c, field in picked:
        key = c["object_id"] + (f"|{c['org_key']}" if c["org_key"] else "")
        session.execute(text(
            "INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key, grain, field, "
            "current_value, proposed_value, proposal_source) VALUES (CAST(:t AS uuid), CAST(:b AS uuid), :scope, :m, "
            ":chk, :k, :g, :f, '', :v, :src)"),
            {"t": str(tenant_id), "b": bid, "scope": c["system_id"], "m": OBJECTS[c["object"]]["modules"][0],
             "chk": CHECK_ID, "k": key, "g": c["level"], "f": field, "v": FLAG_VALUE, "src": PROPOSAL_SOURCE})
        session.execute(text("UPDATE dormant_candidates SET batch_id = CAST(:b AS uuid), updated_at = now() "
                             "WHERE id = CAST(:id AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                        {"b": bid, "id": c["id"], "t": str(tenant_id)})
        items.append({"id": c["id"], "record_key": key, "field": field, "proposed_value": FLAG_VALUE})
    return {"batch_id": bid, "items": items, "skipped": skipped}


def scoped_out(session, tenant_id: str, system_id: str, object: str) -> set[tuple[str, str]]:
    """Approved (object_id, org_key)."""
    return {(r[0], r[1]) for r in session.execute(text(
        "SELECT object_id, org_key FROM dormant_candidates WHERE tenant_id = CAST(:t AS uuid) "
        "AND system_id = CAST(:s AS uuid) AND object = :o AND status = 'approved'"),
        {"t": str(tenant_id), "s": str(system_id), "o": object}).fetchall()}
