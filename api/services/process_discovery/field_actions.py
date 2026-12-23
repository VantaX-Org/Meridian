"""L6 field actions: which transaction wrote which table field (docs/phase2/W3-process-spec.md section 6).

One DuckDB aggregation over the evidence views of CDHDR, CDPOS and USR02, written to ``field_actions``. A create
change document logs only the key (``CDPOS.FNAME = 'KEY'``), so a create is table grain; field rows are changes.
No user name is stored: the user group (``USR02.CLASS``) and type (``USR02.USTYP``) are, and the user count.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from sqlalchemy import text

BATCH = 5000
SMALL_GROUP = "(small group)"
UNKNOWN = "(unknown)"
MAX_LIMIT = 500

# CDPOS.CHNGIND -> L6 action (spec 6.1): I with FNAME KEY is a create, D a delete, U, J and E are field changes.
_ACTION_SQL = "CASE WHEN {ind} = 'D' THEN 'delete' WHEN {ind} = 'I' THEN 'create' ELSE 'change' END"


# ---- view column helpers (shared with field_usage and fix_mining) -------------------------------------------------

def view_columns(con, view: str) -> set[str]:
    return {r[0] for r in con.execute(f'DESCRIBE "{view}"').fetchall()}


def ref(cols: set[str], table: str, name: str, default: str | None = None) -> str:
    """The quoted column ``TABLE.NAME`` or ``NAME`` of a view (stored columns are table prefixed), else ``default``."""
    for c in (f"{table}.{name}", name):
        if c in cols:
            return '"' + c.replace('"', '""') + '"'
    if default is None:
        raise KeyError(f"{table}.{name}")
    return default


def text_of(expr: str) -> str:
    return f"trim(coalesce(CAST({expr} AS VARCHAR), ''))"


def date_of(expr: str) -> str:
    """DATE from an SAP YYYYMMDD string or a date."""
    return f"coalesce(try_cast({expr} AS DATE), CAST(try_strptime(CAST({expr} AS VARCHAR), '%Y%m%d') AS DATE))"


def run_tenant(session, run: dict) -> str:
    if run.get("tenant_id"):
        return str(run["tenant_id"])
    return session.execute(text("SELECT tenant_id::text FROM process_evidence_runs WHERE id = CAST(:r AS uuid)"),
                           {"r": str(run["id"])}).scalar_one()


def system_type(session, tenant_id: str, system_id: str) -> str:
    return session.execute(text("SELECT system_type FROM sap_systems WHERE id = CAST(:s AS uuid) "
                                "AND tenant_id = CAST(:t AS uuid)"), {"s": system_id, "t": tenant_id}).scalar() or "ecc"


def current_run(session, tenant_id: str, system_id: str) -> dict | None:
    """The newest run of the system with status done or partial (the definition of ``process_evidence.current``)."""
    r = session.execute(text("""
        SELECT id::text AS id, system_id::text AS system_id, version_id::text AS version_id, status, changedoc_from,
               doc_from, evidence_date, values_mode, coverage
          FROM process_evidence_runs
         WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) AND status IN ('done', 'partial')
         ORDER BY finished_at DESC NULLS LAST, created_at DESC LIMIT 1"""), {"t": tenant_id, "s": system_id}).mappings().first()
    return dict(r) if r else None


def evidence_of(run: dict | None) -> dict | None:
    if run is None:
        return None
    return {"run_id": run["id"], "date": run.get("evidence_date"), "from": run.get("changedoc_from")}


def min_users(session, tenant_id: str) -> int:
    from api.services import automation_settings

    try:
        return int(automation_settings.load_sync(session, tenant_id).get("blast", {}).get("min_users", 3))
    except Exception:  # noqa: BLE001 - a missing setting never stops the build
        return 3


# ---- build --------------------------------------------------------------------------------------------------------

def build(con, session, run: dict) -> dict:
    """Stage "field_actions". Returns counts."""
    from api.services import process_evidence
    from sap.ddic import dictionary_for_system
    from workers.tasks.run_process_discovery import base_document

    tenant_id, run_id = run_tenant(session, run), str(run["id"])
    system_id = str(run["system_id"])
    views = process_evidence.views(con, session, run, ["CDHDR", "CDPOS", "USR02"])
    if "CDHDR" not in views or "CDPOS" not in views:
        return {"status": "skipped", "reason": "change documents not read", "rows": 0}
    h, p = view_columns(con, views["CDHDR"]), view_columns(con, views["CDPOS"])
    users = "USR02" in views
    if users:
        u = view_columns(con, views["USR02"])
        usr = (f"SELECT {text_of(ref(u, 'USR02', 'BNAME'))} AS bname, {text_of(ref(u, 'USR02', 'CLASS', chr(39) * 2))} AS cls, "
               f"{text_of(ref(u, 'USR02', 'USTYP', chr(39) * 2))} AS ustyp FROM \"{views['USR02']}\"")
    else:
        usr = "SELECT '' AS bname, '' AS cls, '' AS ustyp WHERE false"
    key = lambda t, n: ("h." if t == "CDHDR" else "p.") + ref(h if t == "CDHDR" else p, t, n)  # noqa: E731
    tcode = text_of(key("CDHDR", "TCODE") if "TCODE" in h or "CDHDR.TCODE" in h else "''")
    ind = text_of(key("CDPOS", "CHNGIND"))
    base = f"""
        SELECT {text_of(key('CDHDR', 'OBJECTCLAS'))} AS oc, {text_of(key('CDHDR', 'OBJECTID'))} AS oid,
               {tcode} AS tcode, {text_of(key('CDHDR', 'USERNAME'))} AS usr,
               {date_of(key('CDHDR', 'UDATE'))} AS dt, {text_of(key('CDPOS', 'TABNAME'))} AS tab,
               {text_of(key('CDPOS', 'FNAME'))} AS fld, {_ACTION_SQL.format(ind=ind)} AS action
          FROM "{views['CDHDR']}" h JOIN "{views['CDPOS']}" p
            ON {key('CDHDR', 'OBJECTCLAS')} = {key('CDPOS', 'OBJECTCLAS')}
           AND {key('CDHDR', 'OBJECTID')} = {key('CDPOS', 'OBJECTID')}
           AND {key('CDHDR', 'CHANGENR')} = {key('CDPOS', 'CHANGENR')}"""
    # role per row; a user missing from USR02 has no known group when USR02 was read, and nothing is known when it was not
    miss = f"'{UNKNOWN}'"
    sql = f"""
        WITH b AS (SELECT * FROM ({base}) x), u0 AS ({usr}),
        j AS (SELECT b.*, CASE WHEN {str(users).lower()} THEN coalesce(usr.cls, {miss}) ELSE {miss} END AS rc,
                     coalesce(usr.ustyp, '') AS ut
                FROM b LEFT JOIN (SELECT bname, any_value(cls) AS cls, any_value(ustyp) AS ustyp FROM u0 GROUP BY bname) usr
                  ON usr.bname = b.usr),
        g AS (SELECT rc, count(DISTINCT usr) AS n FROM j GROUP BY rc),
        f AS (SELECT j.*, CASE WHEN j.rc NOT IN ('', {miss}) AND g.n < ? THEN '{SMALL_GROUP}' ELSE j.rc END AS role
                FROM j JOIN g ON g.rc = j.rc)
        SELECT oc, tcode, tab, fld, action, role, ut, count(*) AS events, count(DISTINCT oid) AS objs,
               count(DISTINCT usr) AS users, min(dt) AS first_at, max(dt) AS last_at
          FROM f GROUP BY oc, tcode, tab, fld, action, role, ut"""
    session.execute(text("DELETE FROM field_actions WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid)"),
                    {"t": tenant_id, "r": run_id})
    doc = base_document(session, tenant_id)
    dic = dictionary_for_system(system_type(session, tenant_id, system_id))
    placed: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    cur = con.execute(sql, [min_users(session, tenant_id)])
    total = unplaced = 0
    ins = text("""
        INSERT INTO field_actions (tenant_id, system_id, evidence_run_id, objectclas, tcode, table_name, field, action,
                                   role_class, user_type, event_count, object_count, user_count, first_at, last_at,
                                   l5_id, l4_id, in_dictionary)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), CAST(:r AS uuid), :oc, :tc, :tab, :fld, :act, :role, :ut, :ev, :ob,
                :us, :fa, :la, :l5, :l4, :ind)""")
    while rows := cur.fetchmany(BATCH):
        batch = []
        for oc, tc, tab, fld, act, role, ut, ev, ob, us, fa, la in rows:
            if (tc, tab) not in placed:
                placed[(tc, tab)] = resolve_l5(doc, tc, tab)
            l5, l4 = placed[(tc, tab)]
            unplaced += l5 is None and l4 is None
            batch.append({"t": tenant_id, "s": system_id, "r": run_id, "oc": oc, "tc": tc, "tab": tab, "fld": fld,
                          "act": act, "role": role, "ut": ut, "ev": ev, "ob": ob, "us": us, "fa": fa, "la": la,
                          "l5": l5, "l4": l4, "ind": fld == "KEY" or dic.field(tab, fld) is not None})
        session.execute(ins, batch)
        total += len(batch)
    return {"status": "ok", "rows": total, "outside_model": unplaced}


def resolve_l5(doc: "ProcessModelDocument", tcode: str, table: str) -> tuple[str | None, str | None]:  # noqa: F821
    """(l5_id, l4_id) by transaction code and table (spec section 6.3)."""
    if not tcode:
        return None, None
    table = table.upper()
    l4_hit = None
    best: tuple[int, str, str] | None = None
    for l4 in doc.all_l4():
        if l4_hit is None and (l4.tcode or "").upper() == tcode.upper():
            l4_hit = l4.id
        for a in l4.activities:
            if (a.tcode or "").upper() != tcode.upper():
                continue
            tables = {t.upper() for t in a.sap_tables} | {f.field.split(".")[0].upper() for f in a.fields}
            if table in tables and (best is None or a.order < best[0]):
                best = (a.order, a.id, l4.id)
    if best:
        return best[1], best[2]
    return None, l4_hit


# ---- reads --------------------------------------------------------------------------------------------------------

def _cursor(after: str | None) -> list[str] | None:
    if not after:
        return None
    try:
        v = json.loads(base64.urlsafe_b64decode(after.encode()).decode())
        return v if isinstance(v, list) and len(v) == 4 else None
    except (ValueError, TypeError):
        return None


def _page(session, tenant_id: str, system_id: str, where: str, params: dict, limit: int, after: str | None) -> dict:
    run = current_run(session, tenant_id, system_id)
    if run is None:
        return {"evidence": None, "items": [], "next": None}
    limit = max(1, min(int(limit), MAX_LIMIT))
    cur = _cursor(after)
    having = "HAVING (tcode, table_name, field, action) > (:c0, :c1, :c2, :c3)" if cur else ""
    if cur:
        params = {**params, **{f"c{i}": v for i, v in enumerate(cur)}}
    rows = session.execute(text(f"""
        SELECT tcode, table_name AS "table", field, action, max(l5_id) AS l5_id, max(l4_id) AS l4_id,
               sum(event_count)::bigint AS events, max(object_count)::bigint AS records, sum(user_count)::int AS users,
               min(first_at) AS first_at, max(last_at) AS last_at, bool_or(in_dictionary) AS in_dictionary,
               jsonb_agg(jsonb_build_object('role_class', role_class, 'user_type', user_type, 'events', event_count)
                         ORDER BY event_count DESC, role_class) AS roles
          FROM field_actions
         WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) AND evidence_run_id = CAST(:r AS uuid) {where}
         GROUP BY tcode, table_name, field, action {having}
         ORDER BY tcode, table_name, field, action LIMIT :lim"""),
        {**params, "t": tenant_id, "s": system_id, "r": run["id"], "lim": limit + 1}).mappings().all()
    items = [dict(r) for r in rows[:limit]]
    nxt = None
    if len(rows) > limit:
        last = items[-1]
        nxt = base64.urlsafe_b64encode(json.dumps([last["tcode"], last["table"], last["field"], last["action"]]).encode()).decode()
    return {"evidence": evidence_of(run), "items": items, "next": nxt}


def query(session, tenant_id: str, system_id: str, *, l5_id: str | None = None, tcode: str | None = None,
          table: str | None = None, field: str | None = None, outside: bool = False, limit: int = 200,
          after: str | None = None) -> dict:
    """One page of FieldAction rows. ``records`` is the largest per-group object count (a lower bound across groups);
    ``users`` adds the groups, which is exact because a user has one group."""
    where, params = [], {}
    for col, k, v in (("l5_id", "l5", l5_id), ("tcode", "tc", tcode), ("table_name", "tab", table and table.upper()),
                      ("field", "fld", field and field.upper())):
        if v:
            where.append(f"AND {col} = :{k}")
            params[k] = v
    if outside:
        where.append("AND l5_id IS NULL AND l4_id IS NULL")
    return _page(session, tenant_id, system_id, " ".join(where), params, limit, after)


def for_l5(session, tenant_id: str, system_id: str, l5_id: str, limit: int = 200) -> list[dict]:
    return query(session, tenant_id, system_id, l5_id=l5_id, limit=limit)["items"]


def for_field(session, tenant_id: str, system_id: str, table: str, field: str) -> list[dict]:
    return query(session, tenant_id, system_id, table=table, field=field, limit=MAX_LIMIT)["items"]


def outside_model(session, tenant_id: str, system_id: str, limit: int, after: str | None) -> dict:
    """Rows with no L5: {items, next}."""
    out = query(session, tenant_id, system_id, outside=True, limit=limit, after=after)
    return {"items": out["items"], "next": out["next"]}


def by_l5(session, tenant_id: str, system_id: str) -> tuple[dict[str, list[dict]], dict | None]:
    """Every field action of the system's current evidence run with an L5, grouped by L5 id, and the run's evidence."""
    out: dict[str, list[dict]] = {}
    after, evidence = None, None
    while True:
        page = _page(session, tenant_id, system_id, "AND l5_id IS NOT NULL", {}, MAX_LIMIT, after)
        evidence = page["evidence"]
        for r in page["items"]:
            out.setdefault(r["l5_id"], []).append(r)
        after = page["next"]
        if not after:
            return out, evidence
