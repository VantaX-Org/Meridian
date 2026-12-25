"""Source edit guard: which standing decisions sit on a record changed in SAP since (docs/phase2 section 8).

After a delta extraction, join the standing decisions of the scope to the delta set (record match) and to the
extracted change documents (who, when, which transaction; object match for a table too large to compare), and
open one ``source_edit`` review per hit through ``decision_reviews.open_review``. Nothing here reads or writes
reviews any other way. A change-document user name is a personal identifier: it goes to the review row only, never
into a notification or an audit row.
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("meridian.source_guard")

_IDENT = re.compile(r"^[A-Za-z0-9_/]+$")
_EPOCH_LOCAL = "00000000000000"  # no snapshot time known: every change document in the extract counts


def parse_key(record_key: str | None) -> list[tuple[str, str]]:
    """``BUKRS=1000|LIFNR=0000100001`` -> [("BUKRS", "1000"), ("LIFNR", "0000100001")]; [] for a keyless row."""
    if not record_key or "=" not in record_key:
        return []
    out = []
    for part in record_key.split("|"):
        f, sep, v = part.partition("=")
        if not sep or not _IDENT.match(f):
            return []
        out.append((f, v))
    return out


def sap_local_to_utc(udate: str | None, utime: str | None, offset_seconds: int | None) -> datetime | None:
    """CDHDR UDATE (YYYYMMDD) and UTIME (HHMMSS) are SAP system-local; SAP local = UTC + offset."""
    try:
        local = datetime.strptime(f"{(udate or '').strip()}{(utime or '000000').strip() or '000000'}", "%Y%m%d%H%M%S")
    except ValueError:
        return None
    return (local - timedelta(seconds=offset_seconds or 0)).replace(tzinfo=timezone.utc)


def utc_to_sap_local(at: datetime | None, offset_seconds: int | None) -> str:
    """The YYYYMMDDHHMMSS string a change document made at ``at`` would carry, for string comparison in SQL."""
    if at is None:
        return _EPOCH_LOCAL
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return (at.astimezone(timezone.utc) + timedelta(seconds=offset_seconds or 0)).strftime("%Y%m%d%H%M%S")


def timing_of(changed_at: datetime | None, decided_at: datetime) -> str:
    """after_decision, before_decision (a change after the snapshot but before the decision) or unknown."""
    if changed_at is None:
        return "unknown"
    d = decided_at if decided_at.tzinfo else decided_at.replace(tzinfo=timezone.utc)
    return "after_decision" if changed_at > d else "before_decision"


def _utc(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _q(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"not an SAP field name: {name!r}")
    return f'"{name}"'


def _columns(con, view: str) -> set[str]:
    return {d[0] for d in con.execute(f'SELECT * FROM "{view}" LIMIT 0').description}


def _rows(columnar, con, sql: str, params: list | None = None):
    for batch in columnar.stream(con, sql, params):
        yield from batch.to_pylist()


def _decisions(session, tenant_id: str, scope: str, version_id: str) -> list[dict]:
    """Standing decisions of the scope, with the snapshot time they were made on and who to tell."""
    from api.services import ledger
    rows = session.execute(text("""
        SELECT dc.ledger_id::text AS ledger_id, dc.check_id, dc.grain, dc.record_key, dc.decided_at,
               dc.snapshot_version_id::text AS snap,
               COALESCE(ri.assigned_to, dc.actor_user_id)::text AS assignee,
               COALESCE(NULLIF(sv.metadata->>'downloaded_at', ''), sv.run_at::text) AS snapshot_at,
               COALESCE(dl.field_set, '{}') AS field_set
          FROM decision_current dc
          LEFT JOIN decision_ledger dl ON dl.id = dc.ledger_id AND dl.tenant_id = dc.tenant_id
          LEFT JOIN record_issues ri ON ri.id = dc.issue_id AND ri.tenant_id = dc.tenant_id
          LEFT JOIN analysis_versions sv ON sv.id = dc.snapshot_version_id AND sv.tenant_id = dc.tenant_id
         WHERE dc.tenant_id = CAST(:t AS uuid) AND dc.scope = :s AND dc.decision = ANY(:d)
           AND dc.record_key IS NOT NULL AND dc.grain IS NOT NULL
           AND dc.snapshot_version_id IS DISTINCT FROM CAST(:v AS uuid)"""),
        {"t": tenant_id, "s": scope, "d": list(ledger.ACTIVE), "v": version_id}).mappings().all()
    return [dict(r) for r in rows]


def _compared_tables(session, tenant_id: str, version_id: str) -> set[str]:
    """Tables the extraction compared by row hash: logged, and not over the hash limit."""
    from api.services.delta_extraction import HASH_ROW_LIMIT
    # ponytail: "logged and under the limit"; a delta whose baseline left no hashes also logs zero changes
    return {r[0] for r in session.execute(text(
        "SELECT table_name FROM extraction_changes WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "AND COALESCE(rows_total, 0) <= :lim"), {"t": tenant_id, "v": version_id, "lim": HASH_ROW_LIMIT})}


def _record_hits(con, columnar, session, tenant_id: str, version_id: str, table: str,
                 decisions: list[dict]) -> dict[str, str]:
    """ledger_id -> delta op, for the decisions whose record the delta set holds as updated or deleted. The
    decision's key may name fewer fields than the table's key: the join runs on the decision's own fields."""
    import pyarrow as pa
    view = "delta_" + re.sub(r"\W", "_", table)
    columnar.table_view(con, session, tenant_id, version_id, table, kind="delta", view=view)
    have = _columns(con, view)
    by_fields: dict[tuple[str, ...], list[tuple[dict, list[str]]]] = defaultdict(list)
    for d in decisions:
        kv = parse_key(d["record_key"])
        if kv:
            by_fields[tuple(f for f, _ in kv)].append((d, [v.strip() for _, v in kv]))
    hits: dict[str, str] = {}
    for n, (fields, items) in enumerate(by_fields.items()):
        if "op" not in have or not set(fields) <= have:
            continue  # the delta set cannot answer for this key layout
        side = f"dec_{n}"
        cols = {"ledger_id": [d["ledger_id"] for d, _ in items]}
        cols.update({f"k{i}": [vals[i] for _, vals in items] for i in range(len(fields))})
        columnar.register_rows(con, side, pa.table(cols))
        on = " AND ".join(f'TRIM(CAST(x.{_q(f)} AS VARCHAR)) = d.k{i}' for i, f in enumerate(fields))
        sql = (f'SELECT d.ledger_id AS ledger_id, max(x.op) AS op FROM "{side}" d JOIN "{view}" x ON {on} '
               "WHERE x.op IN ('U', 'D') GROUP BY d.ledger_id")
        for r in _rows(columnar, con, sql):
            hits[r["ledger_id"]] = r["op"]
    return hits


def _change_docs(con, columnar, session, tenant_id: str, version_id: str, wanted: list[dict]) -> dict[str, dict]:
    """ledger_id -> the latest change document after the decision's snapshot (user, transaction, time, count).
    ``wanted``: ledger_id, cls, objid, since (SAP-local YYYYMMDDHHMMSS)."""
    import pyarrow as pa
    if not wanted:
        return {}
    columnar.table_view(con, session, tenant_id, version_id, "CDHDR", kind="changedocs", view="cdhdr")
    have = _columns(con, "cdhdr")
    if not {"OBJECTCLAS", "OBJECTID", "UDATE"} <= have:
        return {}

    def col(name: str, default: str) -> str:
        return f"COALESCE(CAST(c.{_q(name)} AS VARCHAR), '{default}')" if name in have else f"'{default}'"

    stamp = f"({col('UDATE', '')} || {col('UTIME', '000000')})"
    columnar.register_rows(con, "objdec", pa.table({k: [w[k] for w in wanted] for k in ("ledger_id", "cls", "objid", "since")}))
    sql = (f"SELECT o.ledger_id AS ledger_id, count(*) AS n, max({stamp}) AS latest, "
           f"arg_max({col('USERNAME', '')}, {stamp}) AS who, arg_max({col('TCODE', '')}, {stamp}) AS tcode, "
           f"arg_max({col('CHANGENR', '')}, {stamp}) AS nr, "
           f"arg_max({col('UDATE', '')}, {stamp}) AS udate, arg_max({col('UTIME', '000000')}, {stamp}) AS utime "
           f'FROM objdec o JOIN cdhdr c ON TRIM(CAST(c."OBJECTCLAS" AS VARCHAR)) = o.cls '
           f'AND TRIM(CAST(c."OBJECTID" AS VARCHAR)) = o.objid AND {stamp} > o.since GROUP BY o.ledger_id')
    return {r["ledger_id"]: r for r in _rows(columnar, con, sql)}


MAX_CHANGED_FIELDS = 50


def field_name(grain: str, fname: str, chngind: str | None) -> str:
    """``TABNAME.FNAME``; SAP's ``KEY`` marker is a created or deleted row."""
    if (fname or "").strip() == "KEY":
        ind = (chngind or "").strip()
        fname = "(row created)" if ind == "I" else "(row deleted)" if ind in ("D", "E") else "KEY"
    return f"{grain}.{fname.strip()}"


def narrow_positions(positions: list[dict], grain: str, record_key: str | None,
                     class_tables: frozenset[str]) -> tuple[list[str], list[str]]:
    """(reported fields, judging fields) of one decision's change positions. A position of the grain table counts
    when its TABKEY holds every key value of the decision; one of another table of the object class is reported but
    never judged. Reported is sorted, distinct and cut at ``MAX_CHANGED_FIELDS``."""
    values = [v.strip() for _, v in parse_key(record_key) if v.strip()]
    reported: set[str] = set()
    own: set[str] = set()
    for p in positions:
        tab = (p.get("TABNAME") or "").strip()
        name = field_name(tab, p.get("FNAME") or "", p.get("CHNGIND"))
        if tab == grain:
            if all(v in (p.get("TABKEY") or "") for v in values):
                reported.add(name)
                own.add(name)
        elif tab in class_tables:
            reported.add(name)
    return sorted(reported)[:MAX_CHANGED_FIELDS], sorted(own)


def judged_changed(own: list[str], reported: list[str], field_set: list[str] | None, grain: str) -> bool | None:
    """True when a changed field of the grain table is one the rule reads (``field_set`` is the rule's field list as
    the input hash uses it, ``TABLE.FIELD``); False when positions exist and none is; None without field detail."""
    judged = {f if "." in f else f"{grain}.{f}" for f in (field_set or []) if f}
    if not reported or not judged:
        return None
    return bool(judged & set(own))


def _positions(con, columnar, session, tenant_id: str, version_id: str, wanted: list[dict]) -> dict[str, list[dict]]:
    """ledger_id -> distinct CDPOS positions of its object's change documents after the decision's snapshot."""
    import pyarrow as pa
    columnar.table_view(con, session, tenant_id, version_id, "CDPOS", kind="changedocs", view="cdpos")
    need = {"OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "FNAME"}
    have_p, have_h = _columns(con, "cdpos"), _columns(con, "cdhdr")
    if not need <= have_p or not {"OBJECTCLAS", "OBJECTID", "CHANGENR", "UDATE"} <= have_h:
        return {}

    def pc(n: str) -> str:
        return f"COALESCE(CAST(p.{_q(n)} AS VARCHAR), '')" if n in have_p else "''"

    utime = "COALESCE(CAST(c.\"UTIME\" AS VARCHAR), '000000')" if "UTIME" in have_h else "'000000'"
    stamp = f"(COALESCE(CAST(c.\"UDATE\" AS VARCHAR), '') || {utime})"
    columnar.register_rows(con, "objpos", pa.table({k: [w[k] for w in wanted] for k in ("ledger_id", "cls", "objid", "since")}))
    sql = (f"SELECT DISTINCT o.ledger_id AS ledger_id, {pc('TABNAME')} AS \"TABNAME\", {pc('TABKEY')} AS \"TABKEY\", "
           f"{pc('FNAME')} AS \"FNAME\", {pc('CHNGIND')} AS \"CHNGIND\" FROM objpos o "
           f'JOIN cdhdr c ON TRIM(CAST(c."OBJECTCLAS" AS VARCHAR)) = o.cls AND TRIM(CAST(c."OBJECTID" AS VARCHAR)) = o.objid '
           f'AND {stamp} > o.since '
           f'JOIN cdpos p ON TRIM(CAST(p."OBJECTCLAS" AS VARCHAR)) = o.cls AND TRIM(CAST(p."OBJECTID" AS VARCHAR)) = o.objid '
           f'AND TRIM(CAST(p."CHANGENR" AS VARCHAR)) = TRIM(CAST(c."CHANGENR" AS VARCHAR))')
    out: dict[str, list[dict]] = defaultdict(list)
    for r in _rows(columnar, con, sql):
        out[r["ledger_id"]].append(r)
    return out


def _notify(session, tenant_id: str, opened_by_assignee: dict[str | None, int]) -> None:
    """One inbox row per assignee: a count and a link. Never a record value or an SAP user name."""
    from api.services.notifications import create_notification_sync
    for user, n in opened_by_assignee.items():
        create_notification_sync(
            tenant_id, user, "decision_review", "Decisions on records changed in SAP",
            f"{n} standing decision{'s' if n != 1 else ''} sit on records edited in the source system.",
            "/work/queues?review=source_edit", session)


def _skip(session, tenant_id, version_id, baseline, scope, why, started) -> dict:
    return _store(session, tenant_id, version_id, baseline, scope, "skipped", {"detail": {"reason": why}}, started)


def _store(session, tenant_id: str, version_id: str, baseline: str | None, scope: str, status: str,
           vals: dict, started: float) -> dict:
    row = {"decisions_checked": 0, "flagged": 0, "flagged_named": 0, "tables_compared": 0, "tables_not_compared": [],
           "changedocs": False, "field_detail": "none", "flagged_judged": 0, "detail": {}, **vals}
    import json
    session.execute(text("""
        INSERT INTO source_guard_runs (tenant_id, version_id, baseline_version_id, scope, status, decisions_checked,
                                       flagged, flagged_named, tables_compared, tables_not_compared, changedocs,
                                       field_detail, flagged_judged, detail, duration_s)
        VALUES (CAST(:t AS uuid), CAST(:v AS uuid), CAST(:b AS uuid), :s, :st, :dc, :f, :fn, :tc, :tn, :cd,
                :fd, :fj, CAST(:dt AS jsonb), :dur)
        ON CONFLICT (tenant_id, version_id) DO UPDATE SET baseline_version_id = EXCLUDED.baseline_version_id,
            scope = EXCLUDED.scope, status = EXCLUDED.status, decisions_checked = EXCLUDED.decisions_checked,
            flagged = EXCLUDED.flagged, flagged_named = EXCLUDED.flagged_named,
            tables_compared = EXCLUDED.tables_compared, tables_not_compared = EXCLUDED.tables_not_compared,
            changedocs = EXCLUDED.changedocs, field_detail = EXCLUDED.field_detail,
            flagged_judged = EXCLUDED.flagged_judged, detail = EXCLUDED.detail, duration_s = EXCLUDED.duration_s,
            created_at = now()"""),
        {"t": tenant_id, "v": version_id, "b": baseline, "s": scope, "st": status, "dc": row["decisions_checked"],
         "f": row["flagged"], "fn": row["flagged_named"], "tc": row["tables_compared"],
         "tn": row["tables_not_compared"], "cd": row["changedocs"], "fd": row["field_detail"],
         "fj": row["flagged_judged"], "dt": json.dumps(row["detail"]),
         "dur": round(time.monotonic() - started, 3)})
    return {"status": status, **{k: row[k] for k in ("decisions_checked", "flagged", "flagged_named", "tables_compared",
                                                      "tables_not_compared", "changedocs", "field_detail",
                                                      "flagged_judged")}, **row["detail"]}


def run(session, tenant_id: str, version_id: str) -> dict:
    from api.config import settings
    from api.services import columnar, decision_reviews, snapshot_store
    from api.services.purge import write_audit_row
    from sap.change_documents import CLASS_TABLES, class_of

    started = time.monotonic()
    tenant_id, version_id = str(tenant_id), str(version_id)
    meta = session.execute(text(
        "SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"v": version_id, "t": tenant_id}).scalar()
    if meta is None:
        return {"status": "skipped", "reason": "unknown version"}
    base = f"sandbox:{meta.get('system_id') or 'upload'}" if meta.get("sandbox") is True else (meta.get("system_id") or "upload")
    man = snapshot_store.manifest(session, tenant_id, version_id)
    baseline = (man or {}).get("baseline_version_id")
    if base.startswith("sandbox:"):
        return _skip(session, tenant_id, version_id, baseline, base, "sandbox scope", started)
    if man is None:
        return _skip(session, tenant_id, version_id, baseline, base, "no manifest", started)
    if man.get("extraction_mode") != "delta":
        return _skip(session, tenant_id, version_id, baseline, base, "not a delta extraction", started)

    deltas = snapshot_store.current_objects(session, tenant_id, version_id, "delta")
    cdocs = snapshot_store.current_objects(session, tenant_id, version_id, "changedocs")
    has_cdhdr = "CDHDR" in cdocs
    has_cdpos = settings.source_guard_fields and "CDPOS" in cdocs and "CDHDR" in cdocs
    cdpos_partial = bool((meta.get("delta") or {}).get("cdpos_partial"))
    compared = _compared_tables(session, tenant_id, version_id)
    offset = meta.get("sap_utc_offset_seconds")
    decisions = _decisions(session, tenant_id, base, version_id)
    by_grain: dict[str, list[dict]] = defaultdict(list)
    for d in decisions:
        by_grain[d["grain"]].append(d)

    not_compared: list[str] = []
    n_compared = 0
    record_hits: dict[str, str] = {}   # ledger_id -> op
    object_only: set[str] = set()      # ledger ids whose grain was not compared: object match
    with columnar.connect(memory_mb=256, threads=1) as con:
        for grain, ds in sorted(by_grain.items()):
            if grain in deltas:
                record_hits.update(_record_hits(con, columnar, session, tenant_id, version_id, grain, ds))
                n_compared += 1
            elif grain in compared:
                n_compared += 1                     # compared, nothing changed: no delta object was written
            elif class_of(grain) and has_cdhdr:
                object_only.update(d["ledger_id"] for d in ds)
                n_compared += 1
            else:
                not_compared.append(grain)

        index = {d["ledger_id"]: d for d in decisions}
        wanted = []
        for lid in list(record_hits) + sorted(object_only):
            d = index[lid]
            c = class_of(d["grain"])
            if not c or not has_cdhdr:
                continue
            kv = dict(parse_key(d["record_key"]))
            if c[1] not in kv:
                continue
            wanted.append({"ledger_id": lid, "cls": c[0], "objid": kv[c[1]].strip(),
                           "since": utc_to_sap_local(_utc(d["snapshot_at"]), offset)})
        docs = _change_docs(con, columnar, session, tenant_id, version_id, wanted)
        positions: dict[str, list[dict]] = {}
        if has_cdpos and wanted and docs:
            try:
                positions = _positions(con, columnar, session, tenant_id, version_id, wanted)
            except Exception:  # field detail is an extra: the guard goes on as in Wave 1
                logger.exception("source guard: CDPOS positions not read for %s", version_id)
                has_cdpos = False

    hits = [(lid, "record") for lid in record_hits] + [(lid, "object") for lid in sorted(object_only) if lid in docs]
    flagged_named = flagged_judged = 0
    opened: dict[str | None, int] = defaultdict(int)
    for lid, match in hits:
        d, doc = index[lid], docs.get(lid)
        at = sap_local_to_utc(doc["udate"], doc["utime"], offset) if doc else None
        named = bool(doc and (doc["who"] or "").strip())
        flagged_named += named
        fields: list[str] = []
        judged: bool | None = None
        if has_cdpos and doc:
            cls = class_of(d["grain"])
            fields, own = narrow_positions(positions.get(lid, []), d["grain"], d["record_key"],
                                           CLASS_TABLES[cls[0]][1] if cls else frozenset())
            judged = judged_changed(own, fields, d.get("field_set"), d["grain"])
        rid = decision_reviews.open_review(
            session, tenant_id, lid, "source_edit", version_id, timing=timing_of(at, d["decided_at"]), match=match,
            changed_by=(doc["who"].strip() or None) if doc and named else None,
            changed_tcode=((doc["tcode"] or "").strip() or None) if doc else None, changed_at=at,
            change_number=((doc["nr"] or "").strip() or None) if doc else None,
            change_count=int(doc["n"]) if doc else None, changed_fields=fields, judged_field_changed=judged)
        if rid:
            opened[d["assignee"]] += 1
            flagged_judged += judged is True
    if opened and settings.source_guard_notify:
        _notify(session, tenant_id, opened)
    out = _store(session, tenant_id, version_id, baseline, base, "done", {
        "decisions_checked": len(decisions), "flagged": len(hits), "flagged_named": flagged_named,
        "tables_compared": n_compared, "tables_not_compared": sorted(not_compared), "changedocs": has_cdhdr,
        "field_detail": "none" if not has_cdpos else "partial" if cdpos_partial else "full",
        "flagged_judged": flagged_judged,
        "detail": {"opened": sum(opened.values()), "record_matches": len(record_hits), "object_matches": len(hits) - len(record_hits)},
    }, started)
    write_audit_row(session, tenant_id, None, "source_guard.run", "analysis_version", version_id,
                    {"decisions_checked": len(decisions), "flagged": len(hits), "opened": sum(opened.values()),
                     "tables_not_compared": len(not_compared)})
    return out


def last_runs(session, tenant_id: str, system_id: str | None, limit: int = 20) -> list[dict]:
    rows = session.execute(text("""
        SELECT version_id::text AS version_id, baseline_version_id::text AS baseline_version_id, status,
               decisions_checked, flagged, flagged_named, tables_compared, tables_not_compared, changedocs, field_detail,
               flagged_judged, created_at
          FROM source_guard_runs
         WHERE tenant_id = CAST(:t AS uuid) AND (CAST(:s AS text) IS NULL OR scope = :s)
         ORDER BY created_at DESC LIMIT :n"""),
        {"t": str(tenant_id), "s": system_id, "n": max(1, min(int(limit), 500))}).mappings().all()
    return [{**dict(r), "tables_not_compared": list(r["tables_not_compared"] or [])} for r in rows]


def record_failure(session, tenant_id: str, version_id: str, message: str) -> None:
    """A run that raised: a ``failed`` row the screen can show, in place of a silent gap."""
    meta = session.execute(text(
        "SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"v": str(version_id), "t": str(tenant_id)}).scalar() or {}
    scope = meta.get("system_id") or "upload"
    _store(session, str(tenant_id), str(version_id), None, f"sandbox:{scope}" if meta.get("sandbox") is True else scope,
           "failed", {"detail": {"reason": message}}, time.monotonic())
