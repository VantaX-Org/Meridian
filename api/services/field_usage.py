"""Field usage map and exclusion proposals (docs/phase2/W3-process-spec.md section 9).

For each field the product extracts: which transactions write it (change documents), which activities read it (the
reference model and the rules: field status strings are not decoded, spec decision 3), how full it is (the newest sealed
data quality snapshot of its table) and whether it can be left out. An exclusion is a proposal a person signs off;
an approved one is recorded and shown, it switches nothing off (spec decision 7).
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache

from sqlalchemy import text

from api.services.process_discovery.field_actions import (current_run, date_of, evidence_of, ref, run_tenant,
                                                          system_type, text_of, view_columns)

STATES = ("used", "written_not_read", "filled_never_changed", "unused", "unknown")
CREATION_DATE = {"MARA": "ERSDA", "KNA1": "ERDAT", "LFA1": "ERDAT"}  # the creation dates the bundle holds
FIELD_CHUNK = 150
MAX_LIMIT = 500
MAX_WRITERS = 10
KEY_REASONS = ("never_filled", "never_changed_one_value", "not_in_any_step")


def state_of(write_events: int, read: bool, filled_rows: int | None, cd_evidence: bool) -> str:
    """The five states of spec 9.2. ``read`` is a reading step or a rule; ``cd_evidence`` is whether change documents
    cover the field's table (a table they do not cover cannot show a write)."""
    if write_events > 0:
        return "used" if read else "written_not_read"
    if filled_rows is None:
        return "unknown"
    if filled_rows > 0 and read:
        return "used"
    if not cd_evidence:
        return "unknown"
    return "unused" if filled_rows == 0 else "filled_never_changed"


@lru_cache(maxsize=1)
def _hard_fields() -> frozenset[str]:
    """TABLE.FIELD read by a rule of authority sap_hard_constraint: never proposed for exclusion."""
    from api.services.tenant_seed import raw_rules
    from checks.runner import rule_columns

    out: set[str] = set()
    for _, _, _, rule in raw_rules():
        if rule.get("rule_authority") == "sap_hard_constraint":
            try:
                out |= {c.upper() for c in rule_columns(rule) if "." in c}
            except (KeyError, TypeError, ValueError):
                continue
    return frozenset(out)


def _coverage(session, tenant_id: str, run: dict) -> dict:
    if run.get("coverage") is not None:
        return run["coverage"] or {}
    return session.execute(text("SELECT coverage FROM process_evidence_runs WHERE id = CAST(:r AS uuid)"),
                           {"r": str(run["id"])}).scalar() or {}


def _model_fields(session, tenant_id: str) -> dict[tuple[str, str], list[str]]:
    """{(table, field): [L5 ids naming it]} from the base process document."""
    from workers.tasks.run_process_discovery import base_document

    named: dict[tuple[str, str], list[str]] = {}
    for l4 in base_document(session, tenant_id).all_l4():
        for a in l4.activities:
            for f in a.fields:
                if "." in f.field:
                    t, n = f.field.upper().split(".", 1)
                    named.setdefault((t, n), []).append(a.id)
    return named


def build(con, session, run: dict) -> dict:
    """Stage "field_usage"."""
    from api.services import field_lineage, process_evidence
    from sap.change_documents import CLASS_TABLES
    from sap.ddic import dictionary_for_system
    from sap.extraction_registry import SYSTEM_EXTRACTIONS
    from workers.tasks.run_process_discovery import base_document

    tenant_id, run_id, system_id = run_tenant(session, run), str(run["id"]), str(run["system_id"])
    st = system_type(session, tenant_id, system_id)
    dic = dictionary_for_system(st)
    fields: dict[tuple[str, str], dict] = {}
    for module in (SYSTEM_EXTRACTIONS.get(st) or {}):
        for t in field_lineage.field_lineage(module, st, dic)["tables"]:
            for f in t["fields"]:
                fields.setdefault((t["table"], f["field"]), {"module": module, "rule_count": f["rule_count"]})
    cov = _coverage(session, tenant_id, run)
    cd_ok = (cov.get("CDPOS") or {}).get("status") in ("ok", "partial")
    writes: dict[tuple[str, str], dict] = {}
    tcode_writes: set[tuple[str, str, str]] = set()
    seen_tables: set[str] = set()
    for tab, fld, tc, l5, ev, ob, fa, la, action in session.execute(text("""
            SELECT table_name, field, tcode, max(l5_id), sum(event_count)::bigint, max(object_count)::bigint, min(first_at),
                   max(last_at), action FROM field_actions
             WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid)
             GROUP BY table_name, field, tcode, action"""), {"t": tenant_id, "r": run_id}).fetchall():
        seen_tables.add(tab)
        if action != "change":
            continue
        w = writes.setdefault((tab, fld), {"events": 0, "objects": 0, "first": None, "last": None, "by_tcode": []})
        w["events"] += ev
        w["objects"] = max(w["objects"], ob)
        w["first"] = fa if w["first"] is None or (fa and fa < w["first"]) else w["first"]
        w["last"] = la if w["last"] is None or (la and la > w["last"]) else w["last"]
        w["by_tcode"].append({"tcode": tc, "l5_id": l5, "events": ev, "last_at": la.isoformat() if la else None})
        tcode_writes.add((tc, tab, fld))
    readers: dict[tuple[str, str], list[str]] = {}
    for l4 in base_document(session, tenant_id).all_l4():
        for a in l4.activities:
            for f in a.fields:
                if "." not in f.field:
                    continue
                t, n = f.field.upper().split(".", 1)
                if (a.tcode or "", t, n) not in tcode_writes:
                    readers.setdefault((t, n), [])
                    if a.id not in readers[(t, n)]:
                        readers[(t, n)].append(a.id)
    fill = _fill(con, session, run, tenant_id, system_id, fields)
    cd_tables = {t for _, ts in CLASS_TABLES.values() for t in ts} if cd_ok else set()
    cd_tables |= seen_tables
    session.execute(text("DELETE FROM field_usage WHERE tenant_id = CAST(:t AS uuid) AND evidence_run_id = CAST(:r AS uuid)"),
                    {"t": tenant_id, "r": run_id})
    counts = dict.fromkeys(STATES, 0)
    batch = []
    for (tab, fld), meta in sorted(fields.items()):
        w = writes.get((tab, fld))
        rd = readers.get((tab, fld), [])
        fl = fill.get(tab, {}).get(fld) or {}
        filled = fl.get("filled")
        state = state_of(w["events"] if w else 0, bool(rd) or meta["rule_count"] > 0, filled, tab in cd_tables)
        counts[state] += 1
        tops = sorted(w["by_tcode"], key=lambda x: (-x["events"], x["tcode"]))[:MAX_WRITERS] if w else []
        batch.append({"t": tenant_id, "s": system_id, "r": run_id, "m": meta["module"], "tab": tab, "fld": fld,
                      "we": w["events"] if w else 0, "wo": w["objects"] if w else 0,
                      "ws": len({x["tcode"] for x in w["by_tcode"] if x["tcode"]}) if w else 0, "rs": len(rd),
                      "wr": json.dumps(tops), "rd": rd, "fw": w["first"] if w else None, "lw": w["last"] if w else None,
                      "tr": fl.get("total"), "fr": filled, "dv": fl.get("distinct"), "fc": fl.get("filled_recent"),
                      "rr": fl.get("recent_rows"), "mv": fill.get(tab, {}).get("_version"), "rc": meta["rule_count"],
                      "st": state})
    ins = text("""
        INSERT INTO field_usage (tenant_id, system_id, evidence_run_id, module, table_name, field, write_events,
               write_objects, write_steps, read_steps, writers, readers, first_write_at, last_write_at, total_rows,
               filled_rows, distinct_values, filled_recent, recent_rows, master_version_id, rule_count, state)
        VALUES (CAST(:t AS uuid), CAST(:s AS uuid), CAST(:r AS uuid), :m, :tab, :fld, :we, :wo, :ws, :rs,
                CAST(:wr AS jsonb), CAST(:rd AS text[]), :fw, :lw, :tr, :fr, :dv, :fc, :rr, CAST(:mv AS uuid), :rc, :st)""")
    for i in range(0, len(batch), 5000):
        session.execute(ins, batch[i:i + 5000])
    return {"status": "ok", "rows": len(batch), "states": counts}


def _fill(con, session, run: dict, tenant_id: str, system_id: str, fields: dict) -> dict[str, dict]:
    """{table: {field: {total, filled, distinct, filled_recent, recent_rows}, '_version': id}} from the newest sealed
    snapshot of each table. 'Filled' is a non-blank value (a numeric zero counts as filled: ponytail, the dictionary
    type decides it if that ever matters)."""
    from api.services import process_evidence

    by_table: dict[str, list[str]] = {}
    for tab, fld in fields:
        by_table.setdefault(tab, []).append(fld)
    since = run.get("changedoc_from")
    out: dict[str, dict] = {}
    for tab, names in by_table.items():
        found = process_evidence.master_view(con, session, tenant_id, system_id, tab, names)
        if found is None:
            continue
        view, version = found
        cols = view_columns(con, view)
        have = []
        for n in names:
            try:
                have.append((n, ref(cols, tab, n)))
            except KeyError:
                pass
        total = con.execute(f'SELECT count(*) FROM "{view}"').fetchone()[0]
        res: dict = {"_version": version}
        dcol = None
        if since and tab in CREATION_DATE:
            try:
                dcol = date_of(ref(cols, tab, CREATION_DATE[tab]))
            except KeyError:
                dcol = None
        recent = f"({dcol} >= DATE '{since.isoformat()}')" if dcol else None
        for i in range(0, len(have), FIELD_CHUNK):
            part = have[i:i + FIELD_CHUNK]
            sel = []
            for j, (_, c) in enumerate(part):
                v = text_of(c)
                sel.append(f"count(*) FILTER (WHERE {v} <> '')")
                sel.append(f"count(DISTINCT NULLIF({v}, ''))")
                if recent:
                    sel.append(f"count(*) FILTER (WHERE {v} <> '' AND {recent})")
            if recent:
                sel.append(f"count(*) FILTER (WHERE {recent})")
            row = con.execute(f'SELECT {", ".join(sel)} FROM "{view}"').fetchone()
            step = 3 if recent else 2
            for j, (n, _) in enumerate(part):
                res[n] = {"total": total, "filled": int(row[j * step]), "distinct": int(row[j * step + 1]),
                          "filled_recent": int(row[j * step + 2]) if recent else None,
                          "recent_rows": int(row[-1]) if recent else None}
        out[tab] = res
    return out


# ---- reads --------------------------------------------------------------------------------------------------------

_COLS = """u.module, u.table_name AS "table", u.field, u.write_events, u.write_objects, u.write_steps, u.read_steps,
           u.writers, u.readers, u.first_write_at, u.last_write_at, u.total_rows, u.filled_rows, u.distinct_values,
           u.filled_recent, u.recent_rows, u.master_version_id::text AS master_version_id, u.rule_count, u.state,
           CASE WHEN u.total_rows > 0 THEN round(u.filled_rows::numeric / u.total_rows, 4) END AS fill_rate,
           EXISTS (SELECT 1 FROM field_exclusion_proposals e WHERE e.tenant_id = u.tenant_id AND e.system_id = u.system_id
                      AND e.table_name = u.table_name AND e.field = u.field AND e.status = 'approved') AS excluded"""


def _clean(r: dict) -> dict:
    r = dict(r)
    if r.get("fill_rate") is not None:
        r["fill_rate"] = float(r["fill_rate"])
    return r


def usage(session, tenant_id: str, system_id: str, module: str, *, state: str | None = None,
          limit: int = 200, after: str | None = None) -> dict:
    run = current_run(session, tenant_id, system_id)
    if run is None:
        return {"evidence": None, "items": [], "next": None, "counts": {}}
    limit = max(1, min(int(limit), MAX_LIMIT))
    p = {"t": tenant_id, "s": system_id, "r": run["id"], "m": module, "st": state, "lim": limit + 1,
         "a": None, "b": None}
    if after and "." in after:
        p["a"], p["b"] = after.split(".", 1)
    rows = session.execute(text(f"""
        SELECT {_COLS} FROM field_usage u
         WHERE u.tenant_id = CAST(:t AS uuid) AND u.system_id = CAST(:s AS uuid) AND u.evidence_run_id = CAST(:r AS uuid)
           AND u.module = :m AND (CAST(:st AS text) IS NULL OR u.state = :st)
           AND (CAST(:a AS text) IS NULL OR (u.table_name, u.field) > (:a, :b))
         ORDER BY u.table_name, u.field LIMIT :lim"""), p).mappings().all()
    counts = dict(session.execute(text("""
        SELECT state, count(*) FROM field_usage WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid)
           AND evidence_run_id = CAST(:r AS uuid) AND module = :m GROUP BY state"""), p).fetchall())
    items = [_clean(r) for r in rows[:limit]]
    nxt = f"{items[-1]['table']}.{items[-1]['field']}" if len(rows) > limit else None
    return {"evidence": evidence_of(run), "items": items, "next": nxt, "counts": counts}


def field(session, tenant_id: str, system_id: str, table: str, name: str) -> dict | None:
    from api.services.process_discovery import field_actions

    run = current_run(session, tenant_id, system_id)
    if run is None:
        return None
    r = session.execute(text(f"""
        SELECT {_COLS} FROM field_usage u
         WHERE u.tenant_id = CAST(:t AS uuid) AND u.system_id = CAST(:s AS uuid) AND u.evidence_run_id = CAST(:r AS uuid)
           AND u.table_name = :tab AND u.field = :f"""),
        {"t": tenant_id, "s": system_id, "r": run["id"], "tab": table.upper(), "f": name.upper()}).mappings().first()
    if r is None:
        return None
    out = _clean(r)
    out["evidence"] = evidence_of(run)
    out["actions"] = field_actions.for_field(session, tenant_id, system_id, table, name)
    ex = session.execute(text("""
        SELECT id::text AS id, reason, status, evidence, decision_note, decided_by_label, decided_at
          FROM field_exclusion_proposals WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid)
           AND table_name = :tab AND field = :f AND status IN ('pending', 'approved')
         ORDER BY (status = 'approved') DESC, updated_at DESC LIMIT 1"""),
        {"t": tenant_id, "s": system_id, "tab": table.upper(), "f": name.upper()}).mappings().first()
    out["exclusion"] = dict(ex) if ex else None
    return out


def usage_map(session, tenant_id: str, system_id: str) -> dict[str, dict] | None:
    """``TABLE.FIELD`` -> the usage keys the field lineage rows carry, or None when the system has no evidence run."""
    run = current_run(session, tenant_id, system_id)
    if run is None:
        return None
    rows = session.execute(text(f"""
        SELECT {_COLS} FROM field_usage u WHERE u.tenant_id = CAST(:t AS uuid) AND u.system_id = CAST(:s AS uuid)
           AND u.evidence_run_id = CAST(:r AS uuid)"""), {"t": tenant_id, "s": system_id, "r": run["id"]}).mappings().all()
    return {f"{r['table']}.{r['field']}": {k: (float(r[k]) if k == "fill_rate" and r[k] is not None else r[k])
                                          for k in ("state", "write_events", "write_steps", "read_steps",
                                                    "last_write_at", "fill_rate", "excluded")} for r in rows}


# ---- exclusions ---------------------------------------------------------------------------------------------------

def _months(run: dict) -> float:
    a, b = run.get("changedoc_from"), run.get("evidence_date")
    return (b - a).days / 30.4375 if a and b else 0.0


def propose_exclusions(session, tenant_id: str, system_id: str) -> dict:
    """Propose fields for leaving out (spec 9.3). The caller commits."""
    from api.services import automation_settings, workflow
    from sap.ddic import dictionary_for_system

    run = current_run(session, tenant_id, system_id)
    out = {"proposed": 0, "refreshed": 0, "skipped_reason": None}
    if run is None:
        return {**out, "skipped_reason": "no evidence run"}
    need = int(automation_settings.load_sync(session, tenant_id)["process_evidence"]["usage_min_months"])
    if _months(run) < need:
        return {**out, "skipped_reason": f"the change document window is shorter than {need} months"}
    cov = _coverage(session, tenant_id, run)
    if not all((cov.get(t) or {}).get("status") == "ok" for t in ("CDHDR", "CDPOS")):
        return {**out, "skipped_reason": "change documents were read in part"}
    dic = dictionary_for_system(system_type(session, tenant_id, system_id))
    named = _model_fields(session, tenant_id)
    hard = _hard_fields()
    owners: dict[str, str | None] = {}
    fps: list[str] = []
    rows = session.execute(text("""
        SELECT module, table_name, field, state, write_events, read_steps, rule_count, total_rows, filled_rows,
               distinct_values, last_write_at FROM field_usage
         WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) AND evidence_run_id = CAST(:r AS uuid)"""),
        {"t": tenant_id, "s": system_id, "r": run["id"]}).mappings().all()
    for r in rows:
        tab, fld, q = r["table_name"], r["field"], f"{r['table_name']}.{r['field']}"
        f = dic.field(tab, fld)
        if (f is not None and f.key) or q in hard or fld == "KEY":
            continue
        if r["state"] == "unused":
            reason = "never_filled"
        elif r["state"] == "filled_never_changed" and r["distinct_values"] == 1 and (tab, fld) not in named:
            reason = "never_changed_one_value"
        elif (r["write_events"] == 0 and r["read_steps"] == 0 and r["rule_count"] == 0 and r["total_rows"]
              and r["filled_rows"] is not None and r["filled_rows"] * 100 < r["total_rows"]):
            reason = "not_in_any_step"
        else:
            continue
        if r["module"] not in owners:
            who = workflow.resolve(session, tenant_id, workflow.Assignee(rule="data_owner"),
                                   {"modules": [r["module"]]}, None)
            owners[r["module"]] = who[0] if who else None
        fp = hashlib.sha1(f"{system_id}|{q}|{reason}".encode()).hexdigest()[:20]
        fps.append(fp)
        ev = {"state": r["state"], "total_rows": r["total_rows"], "filled_rows": r["filled_rows"],
              "distinct_values": r["distinct_values"], "write_events": r["write_events"], "read_steps": r["read_steps"],
              "rule_count": r["rule_count"], "window_months": round(_months(run), 1),
              "last_write_at": r["last_write_at"].isoformat() if r["last_write_at"] else None}
        ins = session.execute(text("""
            INSERT INTO field_exclusion_proposals (tenant_id, system_id, module, table_name, field, reason, evidence,
                                                   evidence_run_id, fingerprint, status, owner_user_id)
            VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :m, :tab, :f, :reason, CAST(:ev AS jsonb), CAST(:r AS uuid),
                    :fp, 'pending', CAST(:o AS uuid))
            ON CONFLICT (tenant_id, system_id, fingerprint) DO UPDATE
               SET evidence = EXCLUDED.evidence, evidence_run_id = EXCLUDED.evidence_run_id,
                   owner_user_id = EXCLUDED.owner_user_id, updated_at = now()
             WHERE field_exclusion_proposals.status = 'pending'
            RETURNING (xmax = 0)"""),
            {"t": tenant_id, "s": system_id, "m": r["module"], "tab": tab, "f": fld, "reason": reason,
             "ev": json.dumps(ev), "r": run["id"], "fp": fp, "o": owners[r["module"]]}).fetchone()
        if ins is not None:
            out["proposed" if ins[0] else "refreshed"] += 1
    session.execute(text("""
        UPDATE field_exclusion_proposals SET status = 'withdrawn', updated_at = now()
         WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid) AND status = 'pending'
           AND NOT (fingerprint = ANY(CAST(:fps AS text[])))"""), {"t": tenant_id, "s": system_id, "fps": fps})
    return out


def decide_exclusion(session, tenant_id: str, ids: list[str], decision: str, note: str, actor) -> dict:
    """Approve or reject pending proposals. ``actor`` has ``id`` and ``label``. The route has checked the ``approve``
    permission. A proposal with an owner is decided by that owner only (PermissionError); one without, by any holder.
    Approving needs a note (ValueError). The caller commits."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    note = (note or "").strip()
    if decision == "approve" and not note:
        raise ValueError("A note is required to approve an exclusion.")
    rows = {r["id"]: r for r in session.execute(text("""
        SELECT id::text AS id, status, owner_user_id::text AS owner FROM field_exclusion_proposals
         WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:ids AS uuid[])) FOR UPDATE"""),
        {"t": tenant_id, "ids": [str(i) for i in ids]}).mappings().all()}
    if any(r["status"] == "pending" and r["owner"] and r["owner"] != str(actor.id) for r in rows.values()):
        raise PermissionError("Only the data owner can decide this exclusion.")
    updated, skipped = 0, []
    for i in map(str, ids):
        r = rows.get(i)
        if r is None or r["status"] != "pending":
            skipped.append({"id": i, "reason": "not found or already decided"})
            continue
        session.execute(text("""
            UPDATE field_exclusion_proposals SET status = :st, decided_by = CAST(:u AS uuid), decided_by_label = :lbl,
                   decided_at = now(), decision_note = :n, updated_at = now()
             WHERE tenant_id = CAST(:t AS uuid) AND id = CAST(:i AS uuid)"""),
            {"st": "approved" if decision == "approve" else "rejected", "u": str(actor.id), "lbl": actor.label,
             "n": note or None, "t": tenant_id, "i": i})
        updated += 1
    return {"updated": updated, "skipped": skipped}


def excluded(session, tenant_id: str, system_id: str) -> set[str]:
    """Approved TABLE.FIELD."""
    return {f"{t}.{f}" for t, f in session.execute(text("""
        SELECT table_name, field FROM field_exclusion_proposals WHERE tenant_id = CAST(:t AS uuid)
           AND system_id = CAST(:s AS uuid) AND status = 'approved'"""), {"t": tenant_id, "s": system_id}).fetchall()}


def exclusions(session, tenant_id: str, system_id: str, status: str = "pending", module: str | None = None) -> list[dict]:
    rows = session.execute(text("""
        SELECT id::text AS id, module, table_name AS "table", field, reason, evidence, status, decision_note,
               decided_by_label, decided_at, created_at, owner_user_id::text AS owner_user_id
          FROM field_exclusion_proposals WHERE tenant_id = CAST(:t AS uuid) AND system_id = CAST(:s AS uuid)
           AND status = :st AND (CAST(:m AS text) IS NULL OR module = :m) ORDER BY module, table_name, field LIMIT 500"""),
        {"t": tenant_id, "s": system_id, "st": status, "m": module}).mappings().all()
    return [dict(r) for r in rows]
