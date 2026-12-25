"""Open documents, blast radius assessments and the second approver (docs/phase2/W3-process-spec.md section 7).

One catalogue serves all three: the ``blast_radius`` block of sap/lineage_model.yaml, loaded by api/services/lineage.py
(``Graph.open_docs``). ``build`` aggregates it over the process evidence snapshot with DuckDB into
``open_document_totals`` (Postgres); ``assess`` reads those totals, never Parquet, and writes ``blast_assessments``.

An amount is only ever a stored document value, per currency, never converted and never added across kinds. A kind
whose tables were not read says so (``not_read``) and shows no amount.

Gate (MERIDIAN_BLAST_GATE): ``off`` does nothing, ``warn`` computes, stores, shows and writes ``blast.would_hold`` audit
rows, ``enforce`` also holds risky changes for a second approver. Audit rows carry counts and codes, never a value.
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("meridian.blast")

DOC_KINDS = ("ap_open_item", "ar_open_item", "po_open_item", "pr_open_item", "invoice_in_process", "so_open_item",
             "delivery_open", "billing_not_posted", "prod_order_open")  # "any open document" (stock is not a document)
MERGE_KINDS = ("ap_open_item", "ar_open_item", "po_open_item", "so_open_item", "invoice_in_process",
               "billing_not_posted")
_VENDOR_BANK = ("LFBK.BANKS", "LFBK.BANKL", "LFBK.BANKN", "LFBK.BKONT", "LFBK.BVTYP", "LFBK.KOINH", "LFB1.ZWELS",
                "LFB1.ZAHLS", "LFB1.HBKID", "LFB1.LNRZB", "LFA1.LNRZA")
_CUSTOMER_BANK = ("KNBK.BANKS", "KNBK.BANKL", "KNBK.BANKN", "KNBK.BKONT", "KNBK.BVTYP", "KNBK.KOINH", "KNB1.ZWELS",
                  "KNB1.KNRZB")
_BLOCKS = ("LFA1.LOEVM", "LFA1.SPERR", "LFA1.SPERM", "LFB1.LOEVM", "LFB1.SPERR", "LFM1.LOEVM", "LFM1.SPERM",
           "KNA1.LOEVM", "KNA1.SPERR", "KNA1.AUFSD", "KNB1.LOEVM", "KNB1.SPERR", "KNVV.LOEVM", "KNVV.AUFSD",
           "MARA.LVORM", "MARA.MSTAE", "MARC.LVORM", "MARC.MMSTA")

# Spec section 7.3, as data. ``when``: any = a listed kind has an open document; payable_due = an unblocked open payable
# is due within blast.payment_window_days (or already past). ``value``: the new value must be non-blank.
RISKS: tuple[dict, ...] = (
    {"code": "merge_open_documents", "level": "second_approver", "role": "merged", "kinds": MERGE_KINDS, "when": "any",
     "text": "The record that goes away has open documents."},
    {"code": "bank_change_before_payment", "level": "second_approver", "fields": _VENDOR_BANK,
     "kinds": ("ap_open_item",), "when": "payable_due",
     "text": "Bank details change while an unblocked payable is due within the payment window."},
    {"code": "customer_bank_change_open_items", "level": "second_approver", "fields": _CUSTOMER_BANK,
     "kinds": ("ar_open_item",), "when": "any", "text": "Bank details change on a customer with open items."},
    {"code": "block_with_open_documents", "level": "second_approver", "fields": _BLOCKS, "kinds": DOC_KINDS,
     "when": "any", "value": True, "text": "A block or deletion flag is set on a record with open documents."},
    {"code": "reconciliation_account_open_items", "level": "second_approver", "fields": ("LFB1.AKONT", "KNB1.AKONT"),
     "kinds": ("ap_open_item", "ar_open_item"), "when": "any",
     "text": "The reconciliation account changes on a record with open items."},
    {"code": "base_unit_open_documents", "level": "second_approver", "fields": ("MARA.MEINS",),
     "kinds": ("po_open_item", "so_open_item", "prod_order_open", "stock"), "when": "any",
     "text": "The base unit changes on a material with open orders or stock."},
    {"code": "payment_terms_open_items", "level": "info", "fields": ("LFB1.ZTERM", "KNB1.ZTERM"),
     "kinds": ("ap_open_item", "ar_open_item"), "when": "any", "text": "Payment terms change on a record with open items."},
)
UNCHECKED = "open_documents_unchecked"
_LEVEL_RANK = {"none": 0, "info": 1, "unknown": 2, "second_approver": 3}


class EvidenceError(Exception):
    """status: 404 no evidence, 410 the snapshot was purged."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def gate() -> str:
    from api.config import settings
    return settings.blast_gate


def _pe():
    from api.services import process_evidence
    return process_evidence


def _family(system_type: str | None) -> str:
    return "s4hana" if str(system_type or "").lower().startswith("s4") else "ecc"


# ── the catalogue ─────────────────────────────────────────────────────────────


def catalogue(system_type: str) -> list[dict]:
    """The entries of spec section 5.4 valid for the system type: every ``blast_radius`` entry with an ``id``, with the
    conditions and joins of the other system family dropped and the tables it needs listed. Entry keys are those of the
    YAML plus ``object`` and ``tables`` (every table it reads) and ``amount_tables`` (the ones only the amount needs)."""
    from api.services.lineage import graph

    fam = _family(system_type)
    out: list[dict] = []
    for oid, specs in graph().open_docs.items():
        for s in specs:
            if not s.get("id"):
                continue
            joins = {t: {k: v for k, v in on.items() if k != "systems"} for t, on in (s.get("joins") or {}).items()
                     if fam in (on.get("systems") or [fam])}
            conds = [c for c in s.get("open") or [] if c.get("system") in (None, fam)]
            used = {tab for tab, _f, _s in _core_refs(s)}
            amount_tables = [t for t in joins if t not in used]
            out.append({**s, "object": oid, "joins": joins, "open": conds, "amount_tables": amount_tables,
                        "tables": [s["table"], *[t for t in joins if t not in amount_tables]]})
    return out


def _core_refs(spec: dict) -> list[tuple[str, str, str | None]]:
    """The table references that make a document open and identify it (not the ones only the amount needs)."""
    from api.services.lineage import blast_refs

    slim = {k: v for k, v in spec.items() if k not in ("amount", "currency", "sign", "joins")}
    return blast_refs(slim)


def entry(system_type: str, object: str, kind: str) -> dict | None:
    return next((e for e in catalogue(system_type) if e["object"] == object and e["id"] == kind), None)


def _status(e: dict, cov: dict) -> str:
    """ok when every table the kind reads has coverage ok; partial or not_read otherwise (the worst one)."""
    worst = "ok"
    for t in e["tables"]:
        st = (cov.get(t) or {}).get("status") or "not_read"
        if st != "ok":
            worst = "not_read" if st == "not_read" or worst == "not_read" else "partial"
    return worst


def _amount_ok(e: dict, cov: dict) -> bool:
    return bool(e.get("amount")) and all((cov.get(t) or {}).get("status") == "ok" for t in e["amount_tables"])


# ── totals (stage open_documents) ─────────────────────────────────────────────

_BLANK_DATES = "('', '00000000', '0000-00-00')"


class _Sql:
    """DuckDB expressions of one catalogue entry. Entry table = alias e, a joined table = alias j_<TABLE>."""

    def __init__(self, e: dict, views: dict[str, str], with_amount: bool) -> None:
        if not with_amount:  # count only: the tables only the amount needs are not joined
            e = {**e, "joins": {t: on for t, on in e["joins"].items() if t not in e["amount_tables"]}}
        self.e, self.views, self.with_amount = e, views, with_amount
        self.alias = {e["table"]: "e", **{t: f"j_{t}" for t in e["joins"]}}

    def col(self, ref: str) -> str:
        tab, _, fld = ref.rpartition(".")
        return f'{self.alias[tab or self.e["table"]]}."{fld}"'

    def s(self, ref: str) -> str:
        return f"COALESCE(TRIM(CAST({self.col(ref)} AS VARCHAR)), '')"

    def d(self, ref: str) -> str:
        c = self.col(ref)
        return f"CAST(COALESCE(TRY_STRPTIME(CAST({c} AS VARCHAR), '%Y%m%d'), TRY_CAST({c} AS TIMESTAMP)) AS DATE)"

    def cond(self, c: dict) -> str:
        f, op, v = c["f"], c["op"], c.get("v")
        if op == "gt0_any":
            return "(" + " OR ".join(f"COALESCE(TRY_CAST({self.col(x)} AS DOUBLE), 0) > 0" for x in f) + ")"
        if op == "gt0":
            return f"COALESCE(TRY_CAST({self.col(f)} AS DOUBLE), 0) > 0"
        s = self.s(f)
        if op == "blank":
            return f"{s} = ''"
        if op == "initial_date":
            return f"{s} IN {_BLANK_DATES}"
        if op in ("eq", "ne"):
            return f"UPPER({s}) {'=' if op == 'eq' else '<>'} {_lit(str(v).upper())}"
        if op in ("in", "notin"):
            return f"UPPER({s}) {'IN' if op == 'in' else 'NOT IN'} ({', '.join(_lit(str(x).upper()) for x in (v or []))})"
        raise ValueError(f"unknown condition {op}")

    def source(self) -> str:
        e = self.e
        sql = f'FROM "{self.views[e["table"]]}" e'
        for t, on in e["joins"].items():
            kind = "LEFT" if t in e["amount_tables"] else "INNER"
            cond = " AND ".join(f'{self.col(l)} = j_{t}."{r}"' for l, r in on.items())
            sql += f' {kind} JOIN "{self.views[t]}" j_{t} ON {cond}'
        conds = [self.cond(c) for c in e["open"]]
        return sql + (" WHERE " + " AND ".join(conds) if conds else "")

    def source_and(self, extra: str) -> str:
        src = self.source()
        return src + (" AND " if " WHERE " in src else " WHERE ") + extra

    def keys(self) -> tuple[str, str]:
        join = list(self.e["join"].items())
        obj = self.s(join[0][0])
        org = " || '|' || ".join(f"'{k}=' || {self.s(f)}" for f, k in join[1:]) or "''"
        return obj, org

    def doc(self) -> str:
        fields = self.e.get("doc_key")
        if not fields:
            return "CAST(uuid() AS VARCHAR)"
        return " || '|' || ".join(self.s(f) for f in fields)

    def due(self) -> str | None:
        due = self.e.get("due")
        if not due:
            return None
        days = ", ".join(f"NULLIF(TRY_CAST({self.col(f)} AS INTEGER), 0)" for f in due["days"])
        return f"COALESCE({self.d(due['base'])}, {self.d(self.e['date'])}) + CAST(COALESCE({days}, 0) AS INTEGER)"

    def sign(self) -> str:
        sg = self.e.get("sign")
        if not sg:
            return "1"
        f = f"UPPER({self.s(sg['field'])})"
        return f"CASE WHEN {f} = {_lit(sg['positive'])} THEN 1 WHEN {f} IN ('S', 'H') THEN -1 ELSE 1 END"


def evidence_views(con, session, run: dict, tables: list[str]) -> dict[str, str]:
    """``process_evidence.views`` with plain field names. The stored columns are ``TABLE.FIELD``; ``_Sql`` writes
    ``alias."FIELD"``, so it reads the tables through this projection."""
    from api.services import columnar

    return {t: columnar.bare_view(con, v, f"{v}__plain") for t, v in _pe().views(con, session, run, tables).items()}


def _lit(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def totals_sql(e: dict, views: dict[str, str], *, amount: bool, window_end: date) -> tuple[str, str | None]:
    """(totals query, amount query or None). Both group by object id and the remaining join fields."""
    q = _Sql(e, views, amount)
    obj, org = q.keys()
    dt = q.d(e["date"]) if e.get("date") else "CAST(NULL AS DATE)"
    due = q.due()
    blocked = f"{q.s(e['blocked'])} <> ''" if e.get("blocked") else "FALSE"
    due_expr = due or "CAST(NULL AS DATE)"
    flags = ""
    if e.get("blocked"):
        flags = (f", COUNT(*) FILTER (WHERE {blocked}) AS payment_blocked"
                 f", COUNT(*) FILTER (WHERE NOT ({blocked}) AND {due_expr} <= DATE '{window_end.isoformat()}') AS due_in_window")
    head = (f"SELECT {obj} AS object_id, {org} AS org_key, COUNT(DISTINCT {q.doc()}) AS docs, COUNT(*) AS n, "
            f"MIN({dt}) AS oldest, MAX({dt}) AS newest, "
            f"MIN(CASE WHEN NOT ({blocked}) THEN {due_expr} END) AS next_due, "
            f"CAST(list_slice(list(DISTINCT {q.doc()}), 1, 5) AS VARCHAR[]) AS sample{flags} ")
    sql = head + q.source() + " GROUP BY 1, 2"
    asql = None
    if amount and e.get("amount"):
        cur = q.s(e["currency"])
        asql = (f"SELECT {obj} AS object_id, {org} AS org_key, {cur} AS cur, "
                f"SUM({q.sign()} * TRY_CAST({q.col(e['amount'])} AS DECIMAL(28, 4))) AS amt "
                + q.source_and(f"{cur} <> ''") + " GROUP BY 1, 2, 3")
    return sql, asql


def build(con, session, run: dict) -> dict:
    """Stage "open_documents": fills open_document_totals from the catalogue. Returns {"object/kind": {status, rows}}."""
    from api.services import automation_settings

    tid = str(run.get("tenant_id") or session.execute(text("SELECT current_setting('app.tenant_id')")).scalar())
    rid, sid = str(run["id"]), str(run["system_id"])
    system_type = run.get("system_type") or session.execute(
        text("SELECT system_type FROM sap_systems WHERE id = CAST(:s AS uuid)"), {"s": sid}).scalar()
    window = int(automation_settings.load_sync(session, tid)["blast"]["payment_window_days"])
    window_end = date.today() + timedelta(days=window)
    need = sorted({t for e in catalogue(system_type) for t in [*e["tables"], *e["amount_tables"]]})
    views = evidence_views(con, session, run, need)
    session.execute(text("DELETE FROM open_document_totals WHERE evidence_run_id = CAST(:r AS uuid) "
                         "AND tenant_id = CAST(:t AS uuid)"), {"r": rid, "t": tid})
    result: dict[str, dict] = {}
    for e in catalogue(system_type):
        label = f"{e['object']}/{e['id']}"
        missing = [t for t in e["tables"] if t not in views]
        if missing:
            result[label] = {"status": "not_read", "missing": missing, "rows": 0}
            continue
        amount = all(t in views for t in e["amount_tables"]) and bool(e.get("amount"))
        try:
            sql, asql = totals_sql(e, views, amount=amount, window_end=window_end)
            rows = con.execute(sql).fetchall()
            cols = [c[0] for c in con.description]
            amounts: dict[tuple, dict[str, float]] = {}
            for o, g, cur, amt in (con.execute(asql).fetchall() if asql else []):
                amounts.setdefault((o, g), {})[cur] = float(amt or 0)
            batch = []
            for r in rows:
                x = dict(zip(cols, r))
                if not x["object_id"]:
                    continue
                flags = {k: int(x[k]) for k in ("payment_blocked", "due_in_window") if k in x and x[k]}
                batch.append({"t": tid, "s": sid, "r": rid, "o": e["object"], "k": e["id"], "id": x["object_id"],
                              "g": x["org_key"] or "", "dc": int(x["docs"]), "rc": int(x["n"]),
                              "bc": json.dumps(amounts.get((x["object_id"], x["org_key"]), {})) if amount else None,
                              "od": x["oldest"], "nd": x["newest"], "xd": x["next_due"], "f": json.dumps(flags),
                              "sd": list(x["sample"] or [])})
            for i in range(0, len(batch), 5000):
                session.execute(text(
                    "INSERT INTO open_document_totals (tenant_id, system_id, evidence_run_id, object, kind, object_id, "
                    "org_key, doc_count, row_count, by_currency, oldest_date, newest_date, next_due_date, flags, "
                    "sample_docs) VALUES (CAST(:t AS uuid), CAST(:s AS uuid), CAST(:r AS uuid), :o, :k, :id, :g, :dc, "
                    ":rc, CAST(:bc AS jsonb), :od, :nd, :xd, CAST(:f AS jsonb), CAST(:sd AS text[])) "
                    "ON CONFLICT DO NOTHING"), batch[i:i + 5000])
            result[label] = {"status": "ok", "rows": len(batch), "amounts": bool(amount)}
        except Exception as ex:  # noqa: BLE001 - one kind failing never costs the others
            logger.warning("blast.build %s failed: %s", label, type(ex).__name__)
            result[label] = {"status": "failed", "error": type(ex).__name__, "rows": 0}
    return result


# ── reading ───────────────────────────────────────────────────────────────────


def _object_of(module: str | None, field: str | None = None) -> str | None:
    """vendor, customer or material: from the field's table, else from the module / domain."""
    from api.services import golden_keys
    from api.services.lineage import graph

    g = graph()
    if field and "." in field:
        o = g.table_object.get(field.split(".", 1)[0].upper())
        if o in ("vendor", "customer", "material"):
            return o
    ko = golden_keys.object_of(module or "")
    if ko and ko.object in ("vendor", "customer", "material"):
        return ko.object
    return module if module in ("vendor", "customer", "material") else None


_KEY = {"vendor": "LIFNR", "customer": "KUNNR", "material": "MATNR"}


def _record(change: dict) -> tuple[str, str, dict[str, str]] | None:
    """(object, object id, organisational fields of the key) of a change; None when the key cannot be read."""
    from api.services import golden_keys
    from api.services.lineage import parse_record_key

    obj = _object_of(change.get("module"), change.get("field"))
    if obj is None:
        return None
    rk = str(change.get("record_key") or "")
    if "=" in rk:
        parts = parse_record_key(rk) or {}
        oid = parts.get(_KEY[obj])
        return (obj, oid, {k: v for k, v in parts.items() if k != _KEY[obj]}) if oid else None
    return (obj, golden_keys.plain(rk), {}) if rk else None


def _org_match(org_key: str, org: dict[str, str]) -> bool:
    have = dict(p.split("=", 1) for p in org_key.split("|") if "=" in p)
    return all(have[k] == v for k, v in org.items() if k in have and v)


def _evidence(session, tenant_id: str, system_id: str | None) -> tuple[dict | None, dict, bool]:
    """(run, coverage, stale). No run: (None, {}, False)."""
    from api.config import settings

    pe = _pe()
    if not system_id or not settings.process_evidence:
        return None, {}, False
    run = pe.current(session, tenant_id, system_id)
    if run is None:
        return None, {}, False
    return run, pe.coverage(session, tenant_id, str(run["id"])), bool(pe.is_stale(run, settings.blast_max_age_days))


def _system_type(session, system_id: str) -> str:
    return session.execute(text("SELECT system_type FROM sap_systems WHERE id = CAST(:s AS uuid)"),
                           {"s": system_id}).scalar() or "ecc"


def _default_system(session, tenant_id: str) -> str | None:
    return session.execute(text(
        "SELECT system_id::text FROM process_evidence_runs WHERE tenant_id = CAST(:t AS uuid) "
        "AND status IN ('done', 'partial') ORDER BY finished_at DESC NULLS LAST LIMIT 1"), {"t": tenant_id}).scalar()


def _totals(session, tenant_id: str, run_id: str, wanted: dict[str, set[str]]) -> dict[tuple[str, str], list[dict]]:
    out: dict[tuple[str, str], list[dict]] = {}
    for obj, ids in wanted.items():
        if not ids:
            continue
        for r in session.execute(text(
                "SELECT object, kind, object_id, org_key, doc_count, by_currency, oldest_date, next_due_date, flags, "
                "sample_docs FROM open_document_totals WHERE tenant_id = CAST(:t AS uuid) "
                "AND evidence_run_id = CAST(:r AS uuid) AND object = :o AND object_id = ANY(:ids)"),
                {"t": tenant_id, "r": run_id, "o": obj, "ids": sorted(ids)}).mappings():
            out.setdefault((r["object"], r["object_id"]), []).append(dict(r))
    return out


def _merge_cur(into: dict, add: dict | None) -> None:
    for c, a in (add or {}).items():
        into[c] = round(into.get(c, 0.0) + float(a), 2)


def _kind_view(rows: list[dict], org: dict[str, str]) -> dict[str, dict]:
    """One record's totals per kind, over the organisational rows that match the record's key."""
    out: dict[str, dict] = {}
    for r in rows:
        if not _org_match(r["org_key"], org):
            continue
        k = out.setdefault(r["kind"], {"documents": 0, "by_currency": None, "oldest_date": None, "next_due_date": None,
                                       "flags": {}})
        k["documents"] += int(r["doc_count"] or 0)
        if r["by_currency"] is not None:
            k["by_currency"] = k["by_currency"] or {}
            _merge_cur(k["by_currency"], r["by_currency"])
        for f, pick in (("oldest_date", min), ("next_due_date", min)):
            if r[f] is not None:
                k[f] = r[f] if k[f] is None else pick(k[f], r[f])
        for f, n in (r["flags"] or {}).items():
            k["flags"][f] = k["flags"].get(f, 0) + int(n)
    return out


def for_record(session, tenant_id: str, system_id: str, module: str, record_key: str) -> dict:
    """Open documents of one record: {evidence, level, kinds, not_checked}. A kind that was not read has no numbers."""
    run, cov, stale = _evidence(session, tenant_id, system_id)
    rec = _record({"module": module, "record_key": record_key})
    obj = rec[0] if rec else _object_of(module)
    evid = _evidence_out(run, stale)
    if run is None or obj is None:
        return {"evidence": evid, "level": "unknown", "kinds": [], "not_checked": []}
    entries = [e for e in catalogue(_system_type(session, system_id)) if e["object"] == obj]
    rows = _totals(session, tenant_id, str(run["id"]), {obj: {rec[1]}}).get((obj, rec[1]), []) if rec else []
    view = _kind_view(rows, rec[2] if rec else {})
    kinds, not_checked = [], []
    for e in entries:
        st = "stale" if stale and _status(e, cov) == "ok" else _status(e, cov)
        if st != "ok":
            not_checked.append(e["id"])
            kinds.append({"kind": e["id"], "label": e["label"], "status": st, "documents": None, "by_currency": None,
                          "oldest_date": None, "next_due_date": None, "flags": {}})
            continue
        v = view.get(e["id"]) or {"documents": 0, "by_currency": None, "oldest_date": None, "next_due_date": None,
                                  "flags": {}}
        kinds.append({"kind": e["id"], "label": e["label"], "status": "ok", **v,
                      "by_currency": v["by_currency"] if _amount_ok(e, cov) else None})
    level = "unknown" if not_checked else ("info" if any(k["documents"] for k in kinds) else "none")
    return {"evidence": evid, "level": level, "kinds": kinds, "not_checked": not_checked}


def _evidence_out(run: dict | None, stale: bool) -> dict | None:
    if run is None:
        return None
    d = run.get("evidence_date")
    return {"run_id": str(run["id"]), "date": d.isoformat() if d is not None and hasattr(d, "isoformat") else d,
            "doc_from": run["doc_from"].isoformat() if hasattr(run.get("doc_from"), "isoformat") else run.get("doc_from"),
            "stale": stale}


def purged(session, tenant_id: str, run: dict) -> bool:
    """The evidence snapshot's files were purged (the sealed manifest says so)."""
    return bool(run.get("version_id")) and session.execute(text(
        "SELECT 1 FROM snapshot_events e JOIN snapshot_manifests m ON m.id = e.manifest_id "
        "WHERE m.tenant_id = CAST(:t AS uuid) AND m.version_id = CAST(:v AS uuid) AND e.event = 'purged' LIMIT 1"),
        {"t": tenant_id, "v": str(run["version_id"])}).first() is not None


def documents(session, tenant_id: str, system_id: str, object: str, object_id: str, kind: str, *,
              org_key: str = "", limit: int = 50, after: str | None = None) -> dict:
    """The documents behind one total: a bounded DuckDB read (256 MB, one thread, at most 200 rows) of the snapshot.
    One row per document and currency; ``after`` is the ``cursor`` of the last row. Raises EvidenceError 404 or 410."""
    from api.services import columnar

    if not 1 <= limit <= 200:
        raise ValueError("limit is 1 to 200")
    run = _pe().current(session, tenant_id, system_id)
    if run is None:
        raise EvidenceError(404, "No process evidence has been read for this system.")
    if purged(session, tenant_id, run):
        raise EvidenceError(410, "The evidence snapshot behind these totals was purged.")
    e = entry(_system_type(session, system_id), object, kind)
    if e is None:
        raise EvidenceError(404, "Unknown document kind.")
    with columnar.connect(memory_mb=256, threads=1) as con:
        views = evidence_views(con, session, run, [*e["tables"], *e["amount_tables"]])
        if any(t not in views for t in e["tables"]):
            raise EvidenceError(410, "The evidence snapshot behind these totals is no longer available.")
        with_amt = bool(e.get("amount")) and _amount_available(e, views)
        q = _Sql(e, views, with_amt)
        obj, org = q.keys()
        cur = q.s(e["currency"]) if with_amt else "''"
        amt = f"SUM({q.sign()} * TRY_CAST({q.col(e['amount'])} AS DECIMAL(28, 4)))" if with_amt else "NULL"
        dt = q.d(e["date"]) if e.get("date") else "CAST(NULL AS DATE)"
        due = q.due() or "CAST(NULL AS DATE)"
        where = " AND ".join([f"{obj} = ?"] + ([f"{org} = ?"] if org_key else []))
        params: list[Any] = [object_id] + ([org_key] if org_key else [])
        sql = (f"SELECT doc, cur, items, date_, due_, amt, doc || chr(31) || cur AS sort_key FROM (SELECT {q.doc()} AS doc, "
               f"{cur} AS cur, COUNT(*) AS items, MIN({dt}) AS date_, MIN({due}) AS due_, {amt} AS amt "
               f"{q.source_and(where)} GROUP BY 1, 2) t {'WHERE doc || chr(31) || cur > ?' if after else ''} "
               f"ORDER BY sort_key LIMIT {limit + 1}")
        rows = con.execute(sql, params + ([after] if after else [])).fetchall()
        page = rows[:limit]
        items = [{"doc_key": r[0], "currency": r[1] or None, "items": int(r[2]), "date": r[3].isoformat() if r[3] else None,
                  "due_date": r[4].isoformat() if r[4] else None, "amount": float(r[5]) if r[5] is not None else None,
                  "follow_on": None, "cursor": r[6]} for r in page]
        return {"evidence": _evidence_out(run, False), "items": items, "next": page[-1][6] if len(rows) > limit else None}


def _amount_available(e: dict, views: dict) -> bool:
    return all(t in views for t in e["amount_tables"])


# ── assessments ───────────────────────────────────────────────────────────────


def _fires(rule: dict, change: dict, role: str | None) -> bool:
    if "role" in rule:
        return role == rule["role"]
    if (change.get("field") or "").upper() not in rule["fields"]:
        return False
    if rule.get("value"):
        return str(change.get("new_value") if change.get("new_value") is not None else "").strip() != ""
    return True


def evaluate(records: dict[tuple, dict], views: dict[tuple, dict[str, dict]], status: dict[str, str], *,
             today: date, window_days: int, evidence: bool) -> tuple[list[dict], dict, str]:
    """Pure rule evaluation. ``records``: key -> {changes, role}; ``views``: key -> kind -> totals (``_kind_view``);
    ``status``: kind -> ok | partial | not_read | stale. Returns (risks, per-kind summary, level)."""
    horizon = today + timedelta(days=window_days)
    risks: dict[str, dict] = {}
    unchecked: set[tuple] = set()
    kinds: dict[str, dict] = {}
    for key, rec in records.items():
        v = views.get(key, {})
        for kind, k in v.items():
            if k["documents"]:
                s = kinds.setdefault(kind, {"records": 0, "documents": 0, "by_currency": None})
                s["records"] += 1
                s["documents"] += k["documents"]
                if k["by_currency"] is not None:
                    s["by_currency"] = s["by_currency"] or {}
                    _merge_cur(s["by_currency"], k["by_currency"])
        for rule in RISKS:
            if not any(_fires(rule, c, rec.get("role")) for c in rec["changes"]):
                continue
            if not evidence or any(status.get(k, "not_read") != "ok" for k in rule["kinds"]):
                unchecked.add(key)  # a kind the rule needs cannot be read: this record is not cleared
            hit = {k: v[k] for k in rule["kinds"] if k in v and v[k]["documents"]}
            if rule["when"] == "payable_due":
                hit = {k: x for k, x in hit.items() if x["next_due_date"] is not None and x["next_due_date"] <= horizon}
            if not hit:
                continue
            r = risks.setdefault(rule["code"], {"code": rule["code"], "level": rule["level"], "records": 0,
                                                "documents": 0, "by_kind": {}, "sample": []})
            r["records"] += 1
            if len(r["sample"]) < 5:
                r["sample"].append(f"{key[0]}:{key[1]}")
            for k, x in hit.items():
                r["documents"] += x["documents"]
                b = r["by_kind"].setdefault(k, {"documents": 0, "by_currency": None})
                b["documents"] += x["documents"]
                if x["by_currency"] is not None:
                    b["by_currency"] = b["by_currency"] or {}
                    _merge_cur(b["by_currency"], x["by_currency"])
    out = list(risks.values())
    for r in out:  # one kind with an amount gives a flat by_currency; several kinds are never added together
        one = [b["by_currency"] for b in r["by_kind"].values()]
        r["by_currency"] = one[0] if len(one) == 1 else None
    level = "none"
    if kinds:
        level = "info"
    if any(r["level"] == "info" for r in out):
        level = "info"
    if unchecked:
        out.append({"code": UNCHECKED, "level": "unknown", "records": len(unchecked), "documents": 0, "by_kind": {},
                    "by_currency": None, "sample": [f"{k[0]}:{k[1]}" for k in sorted(unchecked)[:5]]})
        level = "unknown"
    if any(r["level"] == "second_approver" for r in out):
        level = "second_approver"
    if not evidence and level == "none":
        level = "unknown"
    return out, kinds, level


def assess(session, tenant_id: str, subject_kind: str, subject_id: str, changes: list[dict], *,
           content_sha256: str, actor=None) -> dict:
    """Writes and returns a blast_assessments row. ``changes``: {module, record_key, field, old_value, new_value} for
    fixes, {module, record_key, role: survivor|merged} for a merge; an optional ``system_id`` picks the system, else the
    newest evidence run's system is used."""
    from api.services import automation_settings

    system_id = next((str(c["system_id"]) for c in changes if c.get("system_id")), None) \
        or _default_system(session, tenant_id)
    run, cov, stale = _evidence(session, tenant_id, system_id)
    records: dict[tuple, dict] = {}
    for c in changes:
        r = _record(c)
        if r is None:
            continue
        key = (r[0], r[1], tuple(sorted(r[2].items())))
        rec = records.setdefault(key, {"changes": [], "role": None, "org": r[2]})
        rec["changes"].append(c)
        rec["role"] = c.get("role") or rec["role"]
    system_type = _system_type(session, system_id) if system_id else "ecc"
    ok = run is not None and not stale
    status = {}
    for e in catalogue(system_type):
        st = _status(e, cov) if ok else "not_read"
        status[e["id"]] = st
    views: dict[tuple, dict] = {}
    if ok and run is not None:
        wanted: dict[str, set[str]] = {}
        for (o, i, _org) in records:
            wanted.setdefault(o, set()).add(i)
        rows = _totals(session, tenant_id, str(run["id"]), wanted)
        views = {k: _kind_view(rows.get((k[0], k[1]), []), records[k]["org"]) for k in records}
    window = int(automation_settings.load_sync(session, tenant_id)["blast"]["payment_window_days"])
    risks, kinds, level = evaluate({k: {"changes": v["changes"], "role": v["role"]} for k, v in records.items()}, views,
                                   status, today=date.today(), window_days=window, evidence=ok)
    summary = {k: {"status": status.get(k, "ok"), **v} for k, v in kinds.items()}
    for kind, st in status.items():
        if st != "ok":
            summary.setdefault(kind, {"status": st, "records": 0, "documents": None, "by_currency": None})
    ev_date = (run or {}).get("evidence_date")
    uid = getattr(actor, "id", actor)
    try:  # an actor that is not a user id (a local or service login) is not recorded
        uid = str(uuid.UUID(str(uid))) if uid else None
    except ValueError:
        uid = None
    row = session.execute(text(
        "INSERT INTO blast_assessments (tenant_id, system_id, subject_kind, subject_id, content_sha256, evidence_run_id, "
        "evidence_date, records, kinds, risks, level, gate, computed_by) VALUES (CAST(:t AS uuid), CAST(:s AS uuid), "
        ":sk, :si, :h, CAST(:r AS uuid), :ed, :n, CAST(:k AS jsonb), CAST(:rk AS jsonb), :lv, :g, CAST(:u AS uuid)) "
        "ON CONFLICT (tenant_id, subject_kind, subject_id, content_sha256) DO UPDATE SET system_id = EXCLUDED.system_id, "
        "evidence_run_id = EXCLUDED.evidence_run_id, evidence_date = EXCLUDED.evidence_date, "
        "records = EXCLUDED.records, kinds = EXCLUDED.kinds, risks = EXCLUDED.risks, level = EXCLUDED.level, "
        "gate = EXCLUDED.gate, computed_at = now(), computed_by = EXCLUDED.computed_by RETURNING " + _COLS),
        {"t": tenant_id, "s": system_id, "sk": subject_kind, "si": str(subject_id), "h": content_sha256,
         "r": str(run["id"]) if run else None, "ed": ev_date, "n": len(records), "k": json.dumps(summary, default=str),
         "rk": json.dumps(risks, default=str), "lv": level, "g": gate(), "u": str(uid) if uid else None}).mappings().one()
    a = _out(dict(row), stale)
    _audit_hold(session, tenant_id, a, uid)
    return a


_COLS = ("id::text AS id, tenant_id::text AS tenant_id, system_id::text AS system_id, subject_kind, subject_id, "
         "content_sha256, evidence_run_id::text AS evidence_run_id, evidence_date, records, kinds, risks, level, gate, "
         "computed_at, computed_by::text AS computed_by")


def _out(row: dict, stale: bool = False) -> dict:
    d = row["evidence_date"]
    row["evidence"] = ({"run_id": row["evidence_run_id"], "date": d.isoformat() if hasattr(d, "isoformat") else d,
                        "stale": stale} if row.get("evidence_run_id") else None)
    row["second_approver_required"] = needs_second_approver(row, gate())
    return row


def _audit_hold(session, tenant_id: str, a: dict, uid) -> None:
    """blast.would_hold (warn) or blast.held (enforce): ids, counts and codes only."""
    g = gate()
    if g == "off" or not needs_second_approver(a, "enforce"):
        return
    after = {"subject_kind": a["subject_kind"], "subject_id": a["subject_id"], "level": a["level"],
             "records": a["records"], "codes": [r["code"] for r in a["risks"]],
             "documents": sum(int(r.get("documents") or 0) for r in a["risks"])}
    try:
        with session.begin_nested():
            session.execute(text(
                "INSERT INTO audit_log (tenant_id, actor_user_id, actor_email, action, entity_type, entity_id, method, "
                "path, status_code, after_json) SELECT CAST(:t AS uuid), (SELECT id FROM users WHERE id = "
                "CAST(:u AS uuid) AND tenant_id = CAST(:t AS uuid)), 'system', :a, 'blast_assessment', :e, 'EVENT', "
                "'blast', 200, CAST(:af AS jsonb)"),
                {"t": tenant_id, "u": str(uid) if uid else None, "a": "blast.held" if g == "enforce" else "blast.would_hold",
                 "e": a["id"], "af": json.dumps(after)})
    except Exception as e:  # noqa: BLE001 - the assessment above is the record
        logger.warning("blast audit row not written: %s", type(e).__name__)


def latest(session, tenant_id: str, subject_kind: str, subject_id: str) -> dict | None:
    r = session.execute(text(
        f"SELECT {_COLS} FROM blast_assessments WHERE tenant_id = CAST(:t AS uuid) AND subject_kind = :k "
        "AND subject_id = :i ORDER BY computed_at DESC LIMIT 1"),
        {"t": tenant_id, "k": subject_kind, "i": str(subject_id)}).mappings().first()
    return _out(dict(r)) if r else None


def needs_second_approver(assessment: dict | None, gate: str) -> bool:
    """Only under enforce. ``unknown`` counts when a merge or a listed field was touched (a gate that passes when it is
    blind is not a gate); it is then flagged with the code open_documents_unchecked."""
    if gate != "enforce" or not assessment:
        return False
    if assessment["level"] == "second_approver":
        return True
    return assessment["level"] == "unknown" and any(r["code"] == UNCHECKED for r in assessment.get("risks") or [])


def facts(assessment: dict | None) -> dict:
    """Workflow facts: blast_level, blast_codes, open_documents."""
    if not assessment:
        return {"blast_level": "none", "blast_codes": [], "open_documents": 0}
    return {"blast_level": assessment["level"], "blast_codes": [r["code"] for r in assessment["risks"]],
            "open_documents": sum(int(k.get("documents") or 0) for k in assessment["kinds"].values())}


def sha256_of(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


# ── merges ────────────────────────────────────────────────────────────────────


def merge_payload(match_score_id: str, domain: str, survivor_key: str, merged_key: str, overrides: dict | None) -> dict:
    return {"match_score_id": str(match_score_id), "domain": domain, "survivor_key": survivor_key,
            "merged_key": merged_key, "overrides": overrides or {}}


def merge_changes(domain: str, survivor_key: str, merged_key: str) -> list[dict]:
    return [{"module": domain, "record_key": survivor_key, "role": "survivor"},
            {"module": domain, "record_key": merged_key, "role": "merged"}]


def assess_merge(session, tenant_id: str, payload: dict, actor=None) -> dict:
    return assess(session, tenant_id, "merge", payload["match_score_id"],
                  merge_changes(payload["domain"], payload["survivor_key"], payload["merged_key"]),
                  content_sha256=sha256_of(payload), actor=actor)


def pair_held(session, tenant_id: str, payload: dict) -> bool:
    """Whether a merge must wait for a second person: false when the gate is off or does not enforce. Always computes
    and stores the assessment (and the would_hold audit row under warn) when the gate is on."""
    if gate() == "off":
        return False
    return needs_second_approver(assess_merge(session, tenant_id, payload), gate())


def comparable(a: dict | None) -> tuple:
    """What an approver saw: level, codes and per-kind document counts (a changed one asks for a new request)."""
    if not a:
        return ("none", (), ())
    return (a["level"], tuple(sorted(r["code"] for r in a["risks"])),
            tuple(sorted((k, int(v.get("documents") or 0)) for k, v in a["kinds"].items())))


# ── subjects of POST /blast/assess and of the task ────────────────────────────


def subject_changes(session, tenant_id: str, subject_kind: str, subject_id: str) -> tuple[list[dict], str] | None:
    """(changes, content_sha256) of a stored subject; None when it does not exist or has no assessable shape."""
    t = {"t": tenant_id, "i": str(subject_id)}
    if subject_kind == "fix_batch":
        rows = [dict(r) for r in session.execute(text(
            "SELECT module, record_key, field, current_value, proposed_value FROM remediation_items "
            "WHERE tenant_id = CAST(:t AS uuid) AND batch_id = CAST(:i AS uuid) ORDER BY module, check_id, record_key"),
            t).mappings()]
        if not rows:
            return None
        from api.routes.remediation import items_sha256
        return ([{"module": r["module"], "record_key": r["record_key"], "field": r["field"],
                  "old_value": r["current_value"], "new_value": r["proposed_value"]} for r in rows if r["field"]],
                items_sha256(rows))
    if subject_kind == "writeback_request":
        r = session.execute(text(
            "SELECT w.record_fixes, w.system_id::text, w.fixes_sha256, f.module FROM write_back_log w "
            "LEFT JOIN findings f ON f.id = w.finding_id AND f.tenant_id = w.tenant_id "
            "WHERE w.tenant_id = CAST(:t AS uuid) AND w.id = CAST(:i AS uuid)"), t).first()
        if r is None or not r[2]:
            return None
        return ([{"module": r[3] or "", "record_key": str(f.get("record_key") or ""), "field": str(f.get("field") or ""),
                  "old_value": f.get("invalid_value"), "new_value": f.get("proposed_value"), "system_id": r[1]}
                 for f in (r[0] or []) if isinstance(f, dict)], r[2])
    if subject_kind == "golden_writeback":
        from api.services import golden_writeback as gw
        r = session.execute(text(
            "SELECT q.targets, m.domain, m.sap_object_key FROM golden_writeback_requests q JOIN master_records m "
            "ON m.id = q.master_record_id WHERE q.tenant_id = CAST(:t AS uuid) AND q.id = CAST(:i AS uuid)"), t).first()
        if r is None:
            return None
        ch = gw.blast_changes(r[1], r[2], r[0] or [])
        return ch, sha256_of(ch)
    if subject_kind == "merge":
        r = session.execute(text(
            "SELECT domain, candidate_a_key, candidate_b_key FROM match_scores WHERE tenant_id = CAST(:t AS uuid) "
            "AND id = CAST(:i AS uuid)"), t).first()
        if r is None:
            return None
        payload = merge_payload(subject_id, r[0], r[1], r[2], {})
        return merge_changes(r[0], r[1], r[2]), sha256_of(payload)
    return None


# ── merge requests ────────────────────────────────────────────────────────────

MERGE_REQUEST_DAYS = 7
_MR_COLS = ("id::text AS id, match_score_id::text AS match_score_id, domain, survivor_key, merged_key, overrides, reason, "
            "payload_sha256, assessment_id::text AS assessment_id, status, requested_by::text AS requested_by, "
            "requested_by_label, decided_by::text AS decided_by, decided_by_label, decision_note, created_at, "
            "decided_at, expires_at")


def merge_request(session, tenant_id: str, request_id: str) -> dict | None:
    r = session.execute(text(f"SELECT {_MR_COLS} FROM merge_requests WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id = CAST(:i AS uuid)"), {"t": tenant_id, "i": request_id}).mappings().first()
    return dict(r) if r else None


def pending_merge_request(session, tenant_id: str, match_score_id: str) -> dict | None:
    r = session.execute(text(f"SELECT {_MR_COLS} FROM merge_requests WHERE tenant_id = CAST(:t AS uuid) "
                             "AND match_score_id = CAST(:m AS uuid) AND status = 'pending'"),
                        {"t": tenant_id, "m": match_score_id}).mappings().first()
    return dict(r) if r else None


def create_merge_request(session, tenant_id: str, payload: dict, assessment: dict, requester_id: str | None,
                         requester_label: str | None, reason: str | None) -> dict:
    """A risky merge waits for a second person: the frozen payload, and a workflow instance of kind ``merge``."""
    from api.services import workflow

    row = session.execute(text(
        "INSERT INTO merge_requests (tenant_id, match_score_id, domain, survivor_key, merged_key, overrides, reason, "
        "payload_sha256, assessment_id, requested_by, requested_by_label, expires_at) VALUES (CAST(:t AS uuid), "
        "CAST(:m AS uuid), :d, :s, :mk, CAST(:o AS jsonb), :r, :h, CAST(:a AS uuid), CAST(:u AS uuid), :l, "
        "now() + make_interval(days => :days)) RETURNING id::text"),
        {"t": tenant_id, "m": payload["match_score_id"], "d": payload["domain"], "s": payload["survivor_key"],
         "mk": payload["merged_key"], "o": json.dumps(payload["overrides"]), "r": reason, "h": sha256_of(payload),
         "a": assessment["id"], "u": requester_id, "l": requester_label, "days": MERGE_REQUEST_DAYS}).scalar()
    workflow.start(session, tenant_id, "merge", payload["match_score_id"], requester_id, requester_label,
                   {"title": f"Merge {payload['merged_key']} into {payload['survivor_key']}",
                    "modules": [payload["domain"]], "fields": [], "records": 2, **facts(assessment)})
    return merge_request(session, tenant_id, row)  # type: ignore[return-value]


async def hold_merge(db, tenant_id: str, held: Any, requester_id: str | None, requester_label: str | None,
                     reason: str | None) -> dict:
    """A merge that raised mdm_merge.MergeHeld becomes (or reuses) one pending request for a second person; commits."""
    payload = held.payload
    req = await db.run_sync(lambda s: pending_merge_request(s, tenant_id, payload["match_score_id"])
                            or create_merge_request(s, tenant_id, payload, held.assessment, requester_id,
                                                    requester_label, reason))
    await db.commit()
    return req


def expire_merge_requests(session, tenant_id: str) -> int:
    from api.services import workflow

    rows = session.execute(text(
        "UPDATE merge_requests SET status = 'expired', decided_at = now() WHERE tenant_id = CAST(:t AS uuid) "
        "AND status = 'pending' AND expires_at < now() RETURNING match_score_id::text"), {"t": tenant_id}).fetchall()
    for (m,) in rows:
        workflow.close(session, tenant_id, "merge", m, "cancelled", None, None, "The request expired.")
    return len(rows)
