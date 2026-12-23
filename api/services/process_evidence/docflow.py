"""Document flow edges derived from predecessor fields (docs/phase2/W3-process-spec.md section 5.4).

VBFA is not in the dictionary bundle, so the flow is read from the fields documents carry about their predecessors:
LIPS.VGBEL/VGPOS, VBRP.VGBEL/VGPOS and AUBEL/AUPOS, VBRK.BUKRS/BELNR/GJAHR, EKBE and BSIK.EBELN/EBELP. The edge list
is sap/dictionaries/evidence_joins.yaml ``flow``, the only definition; the edges are SQL over the snapshot's views and
are never materialised. An edge whose table was not read is left out and the others stay.
"""
from __future__ import annotations

# Display key of a document item per table: the fields that name it for a person. Joins use the yaml's fields.
KEYS: dict[str, tuple[str, ...]] = {
    "EBAN": ("BANFN", "BNFPO"), "EKPO": ("EBELN", "EBELP"), "EKBE": ("BELNR", "GJAHR", "BUZEI"),
    "BSIK": ("BUKRS", "BELNR", "GJAHR", "BUZEI"), "BSID": ("BUKRS", "BELNR", "GJAHR", "BUZEI"),
    "VBAP": ("VBELN", "POSNR"), "LIPS": ("VBELN", "POSNR"), "VBRP": ("VBELN", "POSNR"), "VBRK": ("VBELN",),
}
DATES: dict[str, str] = {"EKBE": "BUDAT", "BSIK": "BUDAT", "BSID": "BUDAT"}
# Names a person or the frontend may use for the document type of a flow lookup.
ALIASES: dict[str, str] = {
    "requisition": "EBAN", "purchase_order": "EKPO", "order": "EKPO", "goods_receipt": "EKBE", "invoice_receipt": "EKBE",
    "open_payable": "BSIK", "sales_order": "VBAP", "delivery": "LIPS", "billing": "VBRP", "billing_header": "VBRK",
    "open_receivable": "BSID",
}
MAX_DEPTH = 8


def _q(table: str, field: str) -> str:
    return '"' + f"{table}.{field}".replace('"', '""') + '"'


def _key(alias: str, table: str, fields: tuple[str, ...]) -> str:
    return "concat_ws('-', " + ", ".join(f"trim({alias}.{_q(table, f)})" for f in fields) + ")"


def _flow() -> list[dict]:
    from sap.extraction_plan import evidence_flow

    return evidence_flow()


def edges_sql(views: dict[str, str]) -> str | None:
    """UNION ALL of the edges whose tables were read; None when no edge can be built. Columns: type, from_table,
    from_key, to_table, to_key, date (an ISO date or NULL)."""
    parts = []
    for e in _flow():
        a, b = e["from"], e["to"]
        if a not in views or b not in views:
            continue
        on = " AND ".join(f"trim(t.{_q(b, tf)}) = trim(f.{_q(a, ff)})" for ff, tf in e["join"].items())
        for fld, val in (e.get("to_filter") or {}).items():
            on += f" AND trim(t.{_q(b, fld)}) = '{val}'"
        d = DATES.get(b)
        date = f"strftime(try_strptime(trim(t.{_q(b, d)}), '%Y%m%d'), '%Y-%m-%d')" if d else "CAST(NULL AS VARCHAR)"
        parts.append(
            f"SELECT '{e['type']}' AS type, '{a}' AS from_table, {_key('f', a, KEYS[a])} AS from_key, "
            f"'{b}' AS to_table, {_key('t', b, KEYS[b])} AS to_key, {date} AS date "
            f"FROM {views[a]} f JOIN {views[b]} t ON {on}")
    return " UNION ALL ".join(parts) if parts else None


def chain(con, views: dict[str, str], doc_type: str, doc_key: str, limit: int = 50) -> list[dict]:
    """Every document reachable forwards and backwards from one document (or all items of a document number), as
    ``{from: {table, key}, to: {table, key}, type, date}``, nearest first, at most ``limit`` (never above 50)."""
    sql = edges_sql(views)
    table = ALIASES.get(doc_type, doc_type.upper())
    if sql is None or table not in KEYS:
        return []
    key = doc_key.strip()
    limit = max(1, min(int(limit), 50))
    walk = f"""
WITH RECURSIVE flow AS ({sql}),
down(type, from_table, from_key, to_table, to_key, date, depth) AS (
  SELECT type, from_table, from_key, to_table, to_key, date, 1 FROM flow
   WHERE from_table = ? AND (from_key = ? OR starts_with(from_key, ? || '-'))
  UNION ALL
  SELECT f.type, f.from_table, f.from_key, f.to_table, f.to_key, f.date, d.depth + 1
    FROM flow f JOIN down d ON f.from_table = d.to_table AND f.from_key = d.to_key WHERE d.depth < {MAX_DEPTH}),
up(type, from_table, from_key, to_table, to_key, date, depth) AS (
  SELECT type, from_table, from_key, to_table, to_key, date, 1 FROM flow
   WHERE to_table = ? AND (to_key = ? OR starts_with(to_key, ? || '-'))
  UNION ALL
  SELECT f.type, f.from_table, f.from_key, f.to_table, f.to_key, f.date, u.depth + 1
    FROM flow f JOIN up u ON f.to_table = u.from_table AND f.from_key IS NOT NULL AND f.to_key = u.from_key
   WHERE u.depth < {MAX_DEPTH}),
both_ AS (SELECT * FROM down UNION ALL SELECT * FROM up)
SELECT type, from_table, from_key, to_table, to_key, date, min(depth) AS depth FROM both_
 GROUP BY type, from_table, from_key, to_table, to_key, date ORDER BY depth, from_table, from_key, to_table, to_key
 LIMIT {limit}"""
    rows = con.execute(walk, [table, key, key, table, key, key]).fetchall()
    return [{"from": {"table": r[1], "key": r[2]}, "to": {"table": r[3], "key": r[4]}, "type": r[0], "date": r[5]}
            for r in rows]
