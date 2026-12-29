"""Rule mining from fixes: when stewards keep entering the same value for the same field, propose the rule.

The values stewards type through POST /work/decide (action ``edit``) land as remediation items with
``proposal_source = 'steward'``, the field, the record's value at the time and the new value (an undo deletes them
again). ``mine`` groups them by object, field and new value; a group of at least ``min_records`` records (the tenant's
automation setting ``rule_mining.min_records``, default 25) whose old values share one pattern becomes a learned-rule
proposal in the existing review flow (api/routes/learned_rules.py):

  every old value blank             -> kind ``null``: a null_check on the field
  every old value the same value X  -> kind ``invalid_value``: a regex_check that rejects exactly X

Either proposal carries the new value as its ``fix_value`` (a steward-authored default, medium confidence in
checks/auto_fix.py) and the evidence: the record count, up to five sample record keys, the first and last fix and who
made them. Mixed old values are no pattern and propose nothing. Proposals are always ``pending``: a person approves
them; nothing is enabled here. Deterministic; no LLM.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

from sqlalchemy import text

SAMPLE_KEYS = 5
MIN_SHARE = 1.0  # every old value must share the pattern

_EDITS_SQL = """
    SELECT i.module, i.field, i.proposed_value, i.current_value, i.record_key, i.updated_at,
           COALESCE(b.created_by_label, 'unknown') AS who
      FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
     WHERE i.tenant_id = :t AND i.proposal_source = 'steward' AND i.field IS NOT NULL AND i.proposed_value IS NOT NULL
       AND i.field LIKE '%.%'
     ORDER BY i.module, i.field, i.proposed_value, i.updated_at"""


def _blank(v: str | None) -> bool:
    return v is None or str(v).strip() == ""


def pattern_of(old_values: list[str | None]) -> tuple[str, str | None] | None:
    """('null', None) when every old value is blank, ('invalid_value', X) when every one is X, else None."""
    if not old_values:
        return None
    if all(_blank(v) for v in old_values):
        return "null", None
    stripped = {str(v).strip() for v in old_values if not _blank(v)}
    if len(stripped) == 1 and not any(_blank(v) for v in old_values):
        return "invalid_value", stripped.pop()
    return None


def fingerprint(kind: str, field: str, bad: str | None) -> str:
    return hashlib.sha1(f"fixes|{kind}|{field}|{bad or ''}".encode()).hexdigest()[:16]


def body_of(kind: str, field: str, bad: str | None, new: str) -> dict:
    """The rule body a reviewer approves (api/routes/learned_rules.approve_sync adds the module and severity)."""
    if kind == "null":
        return {"check_class": "null_check", "field": field, "dimension": "completeness", "fix_value": new,
                "message": f"{field} is blank; stewards fill it with a standard value"}
    return {"check_class": "regex_check", "field": field, "dimension": "validity", "pattern": f"^(?!{re.escape(bad or '')}$)",
            "fix_value": new, "message": f"{field} holds a value stewards always correct"}


def candidates(edits: list[dict], min_records: int) -> list[dict]:
    """The proposals the edits support: one per (object, field, new value) group with a shared pattern and at least
    ``min_records`` distinct records."""
    groups: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for e in edits:
        groups[(e["module"], e["field"], e["proposed_value"])].setdefault(e["record_key"], e)  # first fix per record
    out = []
    for (module, field, new), by_key in sorted(groups.items()):
        if len(by_key) < min_records:
            continue
        found = pattern_of([e["current_value"] for e in by_key.values()])
        if found is None:
            continue
        kind, bad = found
        rows = sorted(by_key.values(), key=lambda e: (e["updated_at"], e["record_key"]))
        out.append({
            "module": module, "field": field, "kind": kind, "table_name": field.split(".", 1)[0],
            "fingerprint": fingerprint(kind, field, bad), "body": body_of(kind, field, bad, new),
            "support_rows": len(by_key), "confidence": MIN_SHARE,
            "sample_keys": [e["record_key"] for e in rows[:SAMPLE_KEYS]],
            "evidence": {"count": len(by_key), "sample_keys": [e["record_key"] for e in rows[:SAMPLE_KEYS]],
                         "first_at": rows[0]["updated_at"].isoformat() if rows[0]["updated_at"] else None,
                         "last_at": rows[-1]["updated_at"].isoformat() if rows[-1]["updated_at"] else None,
                         "who": sorted({e["who"] for e in rows}), "fix_value": new,
                         "pattern": "blank" if kind == "null" else "same invalid value",
                         "invalid_value": bad},
        })
    return out


STORE_CHUNK = 5000  # candidates per INSERT statement


def store(session, tenant_id: str, candidates: list[dict], source: str) -> dict:
    """Write (or refresh, while still pending) one proposal per candidate under ``source``. A proposal someone already
    approved or rejected is left as decided. The single place a Wave 2 pre-approval precision call would go (spec 8.3).
    Returns {created, refreshed, ids, by_fingerprint}. The caller commits."""
    created = refreshed = 0
    ids: list[str] = []
    by_fp: dict[str, str] = {}
    seen: set[tuple[str, str]] = set()  # a repeat of (module, fingerprint) refreshes the row its first one wrote
    for i in range(0, len(candidates), STORE_CHUNK):
        chunk = candidates[i:i + STORE_CHUNK]
        last = {(c["module"], c["fingerprint"]): c for c in chunk}  # one row per conflict key per statement: the last wins
        cs = list(last.values())
        got = {(r[0], r[1]): (r[2], r[3]) for r in session.execute(text("""
            INSERT INTO learned_rule_proposals (tenant_id, module, kind, table_name, field, fingerprint, body, confidence,
                                                support_rows, violations, sample_keys, source, evidence)
            SELECT :t, x.m, x.k, x.tbl, x.f, x.fp, CAST(x.b AS jsonb), x.c, x.n, 0, CAST(x.sk AS jsonb), :src,
                   CAST(x.ev AS jsonb)
              FROM unnest(CAST(:m AS text[]), CAST(:k AS text[]), CAST(:tbl AS text[]), CAST(:f AS text[]),
                          CAST(:fp AS text[]), CAST(:b AS text[]), CAST(:c AS float8[]), CAST(:n AS bigint[]),
                          CAST(:sk AS text[]), CAST(:ev AS text[]))
                   AS x(m, k, tbl, f, fp, b, c, n, sk, ev)
            ON CONFLICT (tenant_id, module, fingerprint) DO UPDATE
               SET body = EXCLUDED.body, support_rows = EXCLUDED.support_rows, sample_keys = EXCLUDED.sample_keys,
                   confidence = EXCLUDED.confidence, evidence = EXCLUDED.evidence, updated_at = now()
             WHERE learned_rule_proposals.status = 'pending'
            RETURNING module, fingerprint, id::text, (xmax = 0) AS inserted"""),
            {"t": tenant_id, "src": source, "m": [c["module"] for c in cs], "k": [c["kind"] for c in cs],
             "tbl": [c["table_name"] for c in cs], "f": [c["field"] for c in cs], "fp": [c["fingerprint"] for c in cs],
             "b": [json.dumps(c["body"]) for c in cs], "c": [c["confidence"] for c in cs],
             "n": [c["support_rows"] for c in cs], "sk": [json.dumps(c["sample_keys"]) for c in cs],
             "ev": [json.dumps(c["evidence"]) for c in cs]}).fetchall()}
        for c in chunk:
            key = (c["module"], c["fingerprint"])
            if key not in got:  # already decided
                continue
            pid, inserted = got[key]
            ids.append(pid)
            by_fp[c["fingerprint"]] = pid
            fresh = bool(inserted) and key not in seen
            created, refreshed = created + fresh, refreshed + (not fresh)
            seen.add(key)
    return {"created": created, "refreshed": refreshed, "ids": ids, "by_fingerprint": by_fp}


def mine(session, tenant_id: str, min_records: int | None = None) -> dict:
    """Propose from the values stewards entered. Returns the counts and the proposals. The caller commits."""
    from api.services import automation_settings

    n = int(min_records or automation_settings.load_sync(session, tenant_id)["rule_mining"]["min_records"])
    edits = [dict(r) for r in session.execute(text(_EDITS_SQL), {"t": tenant_id}).mappings().all()]
    out = store(session, tenant_id, candidates(edits, n), "fixes")
    return {"source": "fixes", "min_records": n, "edits": len(edits), "proposed": out["created"],
            "refreshed": out["refreshed"], "proposal_ids": out["ids"]}


# ---- Phase 2 wave 3 (docs/phase2/W3-process-spec.md section 8): fixes made in SAP shortly after a record was created ----

SOURCE = "source_fixes"
DOMINANT = 0.9  # one new value in at least this share of a field's fills proposes that value as the fix
_NO_ROLE = "(unknown)"


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def build_patterns(con, session, run: dict) -> dict:
    """Stage "fix_after_create": fills fix_after_create_patterns from the change documents of the evidence run.

    A create is the earliest ``CDHDR`` row with ``CHANGE_IND = 'I'`` of an object; a fix is the first ``CDPOS`` change
    (CHNGIND 'U') of the same object, table key and field in another change number within N days after it. A value
    that is masked, of a sensitive field, or shared by fewer than ``min_records`` records is stored as NULL and its
    group is counted under the field's one row with an empty ``value_key``."""
    import pandas as pd

    from api.services import automation_settings, process_evidence
    from api.services.process_discovery.field_actions import (date_of, ref, run_tenant, system_type, text_of,
                                                              view_columns)
    from checks.base import MASKED
    from checks.profiling import is_sensitive
    from sap.change_documents import class_of
    from sap.ddic import dictionary_for_system

    tenant_id, run_id, system_id = run_tenant(session, run), str(run["id"]), str(run["system_id"])
    views = process_evidence.views(con, session, run, ["CDHDR", "CDPOS", "USR02"])
    if "CDHDR" not in views or "CDPOS" not in views:
        return {"status": "skipped", "reason": "change documents not read", "rows": 0}
    if run.get("values_mode") == "off":
        return {"status": "skipped", "reason": "values are switched off", "rows": 0}
    h, p = view_columns(con, views["CDHDR"]), view_columns(con, views["CDPOS"])
    if not ({"VALUE_OLD", "CDPOS.VALUE_OLD"} & p and {"VALUE_NEW", "CDPOS.VALUE_NEW"} & p):
        return {"status": "skipped", "reason": "old and new values not read", "rows": 0}
    settings = automation_settings.load_sync(session, tenant_id)
    days = int(settings["process_evidence"]["fix_after_create_days"])
    min_records = int(settings["rule_mining"]["min_records"])
    min_users = int(settings["blast"]["min_users"])

    H = lambda n, d=None: "h." + ref(h, "CDHDR", n, d)  # noqa: E731
    P = lambda n, d=None: "p." + ref(p, "CDPOS", n, d)  # noqa: E731
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fa_h AS
        SELECT {text_of(H('OBJECTCLAS'))} AS oc, {text_of(H('OBJECTID'))} AS oid, {text_of(H('CHANGENR'))} AS cn,
               {text_of(H('USERNAME'))} AS usr, {date_of(H('UDATE'))} AS dt,
               {text_of(H('TCODE') if ('TCODE' in h or 'CDHDR.TCODE' in h) else "''")} AS tcode,
               {text_of(H('CHANGE_IND'))} AS ci
          FROM {_q(views['CDHDR'])} h""")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fa_p AS
        SELECT {text_of(P('OBJECTCLAS'))} AS oc, {text_of(P('OBJECTID'))} AS oid, {text_of(P('CHANGENR'))} AS cn,
               upper({text_of(P('TABNAME'))}) AS tab, {text_of(P('TABKEY'))} AS tk, upper({text_of(P('FNAME'))}) AS fld,
               {text_of(P('CHNGIND'))} AS ind, {text_of(P('VALUE_OLD'))} AS vo, {text_of(P('VALUE_NEW'))} AS vn
          FROM {_q(views['CDPOS'])} p""")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE fa_create AS
        SELECT oc, oid, cn, usr, dt, tcode FROM fa_h WHERE ci = 'I' AND oid <> ''
        QUALIFY row_number() OVER (PARTITION BY oc, oid ORDER BY dt, cn) = 1""")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fa_fix AS
        SELECT c.oc, c.oid, p.tab, p.tk, p.fld, p.vo, p.vn, date_diff('day', c.dt, h.dt) AS days, h.dt AS fdt,
               (h.usr = c.usr) AS same, h.usr AS fusr, h.tcode AS ftc, c.tcode AS ctc,
               CASE WHEN p.vo = '' THEN 'blank_then_filled' ELSE 'value_corrected' END AS pat
          FROM fa_create c
          JOIN fa_h h ON h.oc = c.oc AND h.oid = c.oid AND h.cn <> c.cn
                     AND (h.dt > c.dt OR (h.dt = c.dt AND h.cn > c.cn)) AND date_diff('day', c.dt, h.dt) <= {days}
          JOIN fa_p p ON p.oc = h.oc AND p.oid = h.oid AND p.cn = h.cn AND p.ind = 'U'
         WHERE p.fld <> 'KEY' AND p.vn <> '' AND p.vn <> p.vo
        QUALIFY row_number() OVER (PARTITION BY c.oc, c.oid, p.tab, p.tk, p.fld ORDER BY h.dt, h.cn) = 1""")

    dic = dictionary_for_system(system_type(session, tenant_id, system_id))
    pairs = con.execute("SELECT DISTINCT tab, fld FROM fa_fix").fetchall()
    fields = {(t, f): dic.field(t, f) for t, f in pairs}
    sens = pd.DataFrame([(t, f, is_sensitive(t, f, fd.data_element if fd else None)) for (t, f), fd in fields.items()],
                        columns=["tab", "fld", "sens"])
    con.register("fa_sens_df", sens)
    con.execute("CREATE OR REPLACE TEMP TABLE fa_sens AS SELECT * FROM fa_sens_df")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fa_keyed AS
        SELECT f.*, CASE WHEN coalesce(s.sens, false) OR f.vo = ? OR f.vn = ?
                           OR count(*) OVER (PARTITION BY f.tab, f.fld, f.pat, f.vo, f.vn) < {min_records} THEN ''
                         ELSE sha256(f.vo || chr(31) || f.vn) END AS vk
          FROM fa_fix f LEFT JOIN fa_sens s ON s.tab = f.tab AND s.fld = f.fld""", [MASKED, MASKED])

    if "USR02" in views:
        u = view_columns(con, views["USR02"])
        con.execute(f"""CREATE OR REPLACE TEMP TABLE fa_usr AS
            SELECT {text_of(ref(u, 'USR02', 'BNAME'))} AS bname, any_value({text_of(ref(u, 'USR02', 'CLASS', "''"))}) AS cls
              FROM {_q(views['USR02'])} GROUP BY 1""")
    else:
        con.execute("CREATE OR REPLACE TEMP TABLE fa_usr AS SELECT '' AS bname, '' AS cls WHERE false")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fa_role AS
        WITH r AS (SELECT k.tab, k.fld, k.pat, k.vk, k.fusr,
                          CASE WHEN u.cls IS NULL OR u.cls = '' THEN '{_NO_ROLE}' ELSE u.cls END AS rc
                     FROM fa_keyed k LEFT JOIN fa_usr u ON u.bname = k.fusr),
             g AS (SELECT rc, count(DISTINCT fusr) AS n FROM r GROUP BY rc)
        SELECT r.tab, r.fld, r.pat, r.vk, CASE WHEN r.rc <> '{_NO_ROLE}' AND g.n < {min_users} THEN '(small group)' ELSE r.rc END AS role,
               count(*) AS n
          FROM r JOIN g ON g.rc = r.rc GROUP BY ALL""")
    roles: dict[tuple, dict[str, int]] = {}
    for tab, fld, pat, vk, role, n in con.execute("SELECT tab, fld, pat, vk, role, n FROM fa_role").fetchall():
        roles.setdefault((tab, fld, pat, vk), {})[role] = int(n)
    created = dict(con.execute("SELECT oc, count(DISTINCT oid) FROM fa_create GROUP BY oc").fetchall())
    groups = con.execute("""
        SELECT min(oc), tab, fld, pat, vk, any_value(CASE WHEN vk <> '' THEN vo END), any_value(CASE WHEN vk <> '' THEN vn END),
               count(DISTINCT oid || chr(31) || tk), median(days), avg(CASE WHEN same THEN 1.0 ELSE 0.0 END),
               mode(NULLIF(ctc, '')), mode(NULLIF(ftc, '')), list_slice(list_sort(list(DISTINCT oid)), 1, 5), min(fdt), max(fdt)
          FROM fa_keyed GROUP BY tab, fld, pat, vk""").fetchall()

    left_cache: dict[tuple, int | None] = {}

    def left_unfixed(tab: str, fld: str, oc: str, old: str | None) -> int | None:
        """Created objects whose field still holds the old value in the newest sealed master snapshot, else None."""
        if old is None:
            return None
        key = (tab, fld, old)
        if key in left_cache:
            return left_cache[key]
        left_cache[key] = None
        cls = class_of(tab)
        if cls is None or cls[0] != oc or [k for k in dic.keys(tab) if k != "MANDT"] != [cls[1]]:
            return None
        found = process_evidence.master_view(con, session, tenant_id, system_id, tab, [cls[1], fld])
        if found is None:
            return None
        mc = view_columns(con, found[0])
        try:
            kcol, fcol = ref(mc, tab, cls[1]), ref(mc, tab, fld)
        except KeyError:
            return None
        left_cache[key] = int(con.execute(
            f"SELECT count(DISTINCT c.oid) FROM fa_create c JOIN {_q(found[0])} m ON {text_of('m.' + kcol)} = c.oid "
            f"WHERE c.oc = ? AND {text_of('m.' + fcol)} = ?", [oc, old]).fetchone()[0])
        return left_cache[key]

    session.execute(text("DELETE FROM fix_after_create_patterns WHERE tenant_id = CAST(:t AS uuid) "
                         "AND evidence_run_id = CAST(:r AS uuid)"), {"t": tenant_id, "r": run_id})
    ins = text("""
        INSERT INTO fix_after_create_patterns (tenant_id, system_id, evidence_run_id, objectclas, table_name, field, pattern,
               value_old, value_new, value_key, records, created_in_window, left_unfixed, median_days, same_user_share,
               by_role, tcode_create, tcode_change, sample_keys, first_at, last_at)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), CAST(:r AS uuid), :oc, :tab, :fld, :pat, :vo, :vn, :vk, :n, :cw, :lu,
                :md, :su, CAST(:br AS jsonb), :tc, :tf, CAST(:sk AS text[]), :fa, :la)""")
    batch = []
    for oc, tab, fld, pat, vk, vo, vn, n, md, su, tc, tf, sk, fa, la in groups:
        old = "" if pat == "blank_then_filled" else vo
        batch.append({"t": tenant_id, "s": system_id, "r": run_id, "oc": oc, "tab": tab, "fld": fld, "pat": pat,
                      "vo": vo, "vn": vn, "vk": vk, "n": int(n), "cw": int(created.get(oc, 0)),
                      "lu": left_unfixed(tab, fld, oc, old), "md": md, "su": su,
                      "br": json.dumps(roles.get((tab, fld, pat, vk), {})), "tc": tc, "tf": tf, "sk": list(sk or []), "fa": fa, "la": la})
    for i in range(0, len(batch), 5000):
        session.execute(ins, batch[i:i + 5000])
    return {"status": "ok", "rows": len(batch), "creates": int(sum(created.values())),
            "snapshot": any(b["lu"] is not None for b in batch)}


def _iso(d) -> str | None:
    return d.isoformat() if hasattr(d, "isoformat") else (str(d) if d else None)


def _wavg(rows: list[dict], key: str) -> float | None:
    pts = [(float(r[key]), r["records"]) for r in rows if r.get(key) is not None]
    tot = sum(w for _, w in pts)
    return round(sum(v * w for v, w in pts) / tot, 4) if tot else None


def _pooled(rows: list[dict], total: int, base: dict, owner_fp_bad: str | None, kind: str, q: str, body: dict) -> dict:
    top = max(rows, key=lambda r: r["records"])
    left = [r["left_unfixed"] for r in rows if r.get("left_unfixed") is not None]
    lu = max(left) if left else None
    roles: dict[str, int] = {}
    for r in rows:
        for k, v in (r.get("by_role") or {}).items():
            roles[k] = roles.get(k, 0) + int(v)
    keys = list(dict.fromkeys(k for r in rows for k in (r.get("sample_keys") or [])))[:SAMPLE_KEYS]
    ev = {"records": total, "created_in_window": top.get("created_in_window"), "left_unfixed": lu,
          "median_days": _wavg(rows, "median_days"), "days_window": base.get("days_window"), "by_role": roles,
          "same_user_share": _wavg(rows, "same_user_share"), "tcode_create": top.get("tcode_create"),
          "tcode_change": top.get("tcode_change"), "sample_keys": keys, "evidence_run_id": top.get("evidence_run_id"),
          "snapshot_version_id": top.get("snapshot_version_id"),
          "first_at": _iso(min((r["first_at"] for r in rows if r.get("first_at")), default=None)),
          "last_at": _iso(max((r["last_at"] for r in rows if r.get("last_at")), default=None))}
    return {"kind": kind, "field": q, "table_name": q.split(".", 1)[0],
            "fingerprint": f"{SOURCE}:{fingerprint(kind, q, owner_fp_bad)}", "body": body, "support_rows": total,
            "confidence": round(total / (total + lu), 4) if lu is not None else None, "sample_keys": keys,
            "evidence": ev, "pattern_keys": [(r["table_name"], r["field"], r["pattern"], r.get("value_key", "")) for r in rows]}


def source_candidates(patterns: list[dict], min_records: int, owners: dict[str, str], dictionary) -> list[dict]:
    """The proposals the patterns support (spec 8.2). A pattern becomes a candidate when its field is in the dictionary,
    its table has an owning object, the field is not sensitive and it holds ``min_records`` records."""
    from checks.profiling import is_sensitive

    by: dict[tuple, list[dict]] = defaultdict(list)
    for r in patterns:
        by[(r["table_name"], r["field"], r["pattern"])].append(r)
    out = []
    for (tab, fld, pat), rows in sorted(by.items()):
        f = dictionary.field(tab, fld)
        if f is None or tab not in owners or is_sensitive(tab, fld, f.data_element):
            continue
        q, total = f"{tab}.{fld}", sum(r["records"] for r in rows)
        base = {"days_window": rows[0].get("days_window")}
        if pat == "blank_then_filled":
            if total < min_records:
                continue
            top = max((r for r in rows if r.get("value_new") is not None), key=lambda r: r["records"], default=None)
            if top is not None and top["records"] >= min_records and top["records"] / total >= DOMINANT:
                body = body_of("null", q, None, top["value_new"])
            else:
                body = body_of("null", q, None, "")
                body.pop("fix_value")
                body["message"] = f"{q} is left blank at creation and filled afterwards"
            c = _pooled(rows, total, base, None, "null", q, body)
            c["module"] = owners[tab]
            out.append(c)
            continue
        for r in rows:
            if r.get("value_old") is None or r.get("value_new") is None or r["records"] < min_records:
                continue
            c = _pooled([r], r["records"], base, f"{r['value_old']}>{r['value_new']}", "invalid_value", q,
                        body_of("invalid_value", q, r["value_old"], r["value_new"]))
            c["module"] = owners[tab]
            out.append(c)
    return out


def mine_source(session, tenant_id: str, system_id: str, min_records: int | None = None) -> dict:
    """Propose from the newest evidence run of the system (pending proposals, source ``source_fixes``). The caller commits."""
    from api.services import automation_settings, field_lineage
    from api.services.process_discovery.field_actions import current_run, system_type
    from sap.ddic import dictionary_for_system

    settings = automation_settings.load_sync(session, tenant_id)
    n = int(min_records or settings["rule_mining"]["min_records"])
    run = current_run(session, tenant_id, system_id)
    empty = {"source": SOURCE, "min_records": n, "patterns": 0, "proposed": 0, "refreshed": 0, "proposal_ids": []}
    if run is None:
        return {**empty, "skipped_reason": "no evidence run"}
    rows = [dict(r) for r in session.execute(text("""
        SELECT f.*, r.version_id::text AS snapshot_version_id FROM fix_after_create_patterns f
          JOIN process_evidence_runs r ON r.id = f.evidence_run_id
         WHERE f.tenant_id = CAST(:t AS uuid) AND f.evidence_run_id = CAST(:r AS uuid)"""),
        {"t": tenant_id, "r": run["id"]}).mappings().all()]
    days = int(settings["process_evidence"]["fix_after_create_days"])
    for r in rows:
        r["days_window"] = days
        r["evidence_run_id"] = run["id"]
    st = system_type(session, tenant_id, system_id)
    found = source_candidates(rows, n, field_lineage.table_owners(st), dictionary_for_system(st))
    out = store(session, tenant_id, found, SOURCE)
    for c in found:
        pid = out["by_fingerprint"].get(c["fingerprint"])
        for tab, fld, pat, vk in c["pattern_keys"]:
            if pid:
                session.execute(text("""
                    UPDATE fix_after_create_patterns SET proposal_id = CAST(:p AS uuid)
                     WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid) AND table_name = :tab
                       AND field = :fld AND pattern = :pat AND value_key = :vk"""),
                    {"p": pid, "t": tenant_id, "r": run["id"], "tab": tab, "fld": fld, "pat": pat, "vk": vk})
    return {"source": SOURCE, "min_records": n, "patterns": len(rows), "proposed": out["created"],
            "refreshed": out["refreshed"], "proposal_ids": out["ids"]}


def patterns_page(session, tenant_id: str, system_id: str, table: str | None, limit: int, after: str | None) -> dict:
    """Patterns of the current evidence run, biggest first; ``after`` is an offset cursor."""
    from api.services.process_discovery.field_actions import current_run, evidence_of

    run = current_run(session, tenant_id, system_id)
    if run is None:
        return {"evidence": None, "items": [], "next": None}
    limit = max(1, min(int(limit), 500))
    off = int(after) if after and after.isdigit() else 0
    rows = session.execute(text("""
        SELECT objectclas, table_name AS "table", field, pattern, value_old, value_new, records, created_in_window,
               left_unfixed, median_days, same_user_share, by_role, tcode_create, tcode_change, sample_keys,
               proposal_id::text AS proposal_id
          FROM fix_after_create_patterns
         WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid) AND (CAST(:tab AS text) IS NULL OR table_name = :tab)
         ORDER BY records DESC, table_name, field, pattern, value_key OFFSET :o LIMIT :n"""),
        {"t": tenant_id, "r": run["id"], "tab": table and table.upper(), "o": off, "n": limit + 1}).mappings().all()
    items = [dict(r) for r in rows[:limit]]
    for r in items:
        for k in ("median_days", "same_user_share"):
            r[k] = float(r[k]) if r[k] is not None else None
    return {"evidence": evidence_of(run), "items": items, "next": str(off + limit) if len(rows) > limit else None}
