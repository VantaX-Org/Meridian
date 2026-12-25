"""Record-level contracts judged on the changed records of a delta extraction
(docs/phase2/W5-scale-aletheia-spec.md sections 7.2 to 7.4).

A contract's ``record_contract`` term holds clauses (a shipped or tenant rule, a field condition, or a no-delete clause),
an optional scope, a tolerance, limits on the stream itself and a schema freeze. After a delta extraction every changed
record (the Wave 1 delta set, joined in DuckDB) is judged by the existing check classes; nothing that did not change is
judged, and a table the extraction did not compare is listed, never reported as compliant. Deterministic; no model.
Never reads or writes SAP.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

if TYPE_CHECKING:
    import pandas as pd

logger = logging.getLogger("meridian.record_contracts")

CROSS_RECORD = ("This rule compares records with each other or across tables, so it is judged in a full run, "
                "not per changed record.")
FIELD_KINDS = {"mandatory": "null_check", "allowed_values": "domain_value_check", "format": "regex_check"}
# check classes that need records which did not change (groups, uniqueness, another table)
_NOT_PER_RECORD = {"uniqueness_check", "similarity_check", "exists_check", "group_range_check", "dependency_check"}
_META = ("record_key", "op", "hash_before", "hash_after")
_ON_BREACH = {"notify", "exception"}
_CHUNK = 5_000
_NO_CHANGE_DOC = "00000000000000"


# ── the term ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def _shipped(rule_id: str) -> dict | None:
    from checks.lifecycle import shipped_rule

    hit = shipped_rule(rule_id)
    return hit[0] if hit else None


def rule_tables(rule: dict) -> list[str]:
    """The tables a rule reads, its own columns and the tables it looks things up in."""
    from checks.frames import tables_of
    from checks.runner import rule_columns, target_columns

    return sorted(set(tables_of(rule_columns(rule) + target_columns(rule))))


def per_record_problem(rule: dict) -> str | None:
    """Why a rule cannot be judged on a changed record alone, or None."""
    from checks.runner import _WHOLE_GROUP, REGISTRY

    if rule.get("check_class") not in REGISTRY:
        return f"The rule's check class {rule.get('check_class')!r} is unknown."
    if rule["check_class"] in _WHOLE_GROUP or rule["check_class"] in _NOT_PER_RECORD or len(rule_tables(rule)) != 1:
        return CROSS_RECORD
    return None


def validate(record_contract: dict, dictionary) -> list[str]:
    return _validate(record_contract, dictionary, {})


def _validate(rc, dictionary, known: dict[str, dict]) -> list[str]:
    """Why the term cannot be saved, as sentences. ``known``: tenant rules by id (authored rules are not shipped)."""
    if not isinstance(rc, dict):
        return ["The record contract must be an object."]
    errors: list[str] = []
    allowed = {"module", "clauses", "applies_when", "tolerance", "stream", "schema", "on_breach"}
    errors += [f"Unknown key {k!r}." for k in sorted(set(rc) - allowed)]
    if not isinstance(rc.get("module"), str) or not rc["module"].strip():
        errors.append("The record contract needs a module.")
    clauses = rc.get("clauses")
    if not isinstance(clauses, list) or not clauses:
        errors.append("The record contract needs at least one clause.")
        clauses = []
    seen: set[str] = set()
    for i, c in enumerate(clauses):
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", c["id"]):
            errors.append(f"Clause {i + 1} needs an id of letters, digits, dash or underscore.")
            continue
        cid = c["id"]
        if cid in seen:
            errors.append(f"Clause id {cid} is used twice.")
        seen.add(cid)
        errors += [f"Clause {cid}: {e}" for e in _clause_errors(c, dictionary, known)]
    aw = rc.get("applies_when")
    if aw is not None:
        if not isinstance(aw, dict) or not aw:
            errors.append("applies_when must be a mapping of TABLE.FIELD to allowed values.")
        else:
            tables = {f.partition(".")[0] for f in aw}
            if len(tables) > 1:
                errors.append("applies_when may name fields of one table only.")
            for f in aw:
                if dictionary is not None and dictionary.resolve(f) is None:
                    errors.append(f"applies_when names {f}, which is not a field of the data dictionary.")
    tol = rc.get("tolerance")
    if tol is not None and (not isinstance(tol, dict) or not isinstance(tol.get("max_violations", 0), int)
                            or isinstance(tol.get("max_violations"), bool) or tol.get("max_violations", 0) < 0):
        errors.append("tolerance.max_violations must be a whole number, zero or more.")
    stream = rc.get("stream")
    if stream is not None:
        if not isinstance(stream, dict) or set(stream) - {"max_changed", "max_changed_pct", "max_deleted"}:
            errors.append("stream may hold max_changed, max_changed_pct and max_deleted only.")
        else:
            for k, hi in (("max_changed", None), ("max_deleted", None), ("max_changed_pct", 100)):
                v = stream.get(k)
                if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0
                                      or (hi is not None and v > hi)):
                    errors.append(f"stream.{k} must be a number" + (f" from 0 to {hi}." if hi else ", zero or more."))
    sch = rc.get("schema")
    if sch is not None and (not isinstance(sch, dict) or set(sch) - {"frozen"} or not isinstance(sch.get("frozen", False), bool)):
        errors.append("schema may hold frozen (true or false) only.")
    ob = rc.get("on_breach")
    if ob is not None and (not isinstance(ob, list) or set(ob) - _ON_BREACH):
        errors.append("on_breach may hold notify and exception only.")
    return errors


def _clause_errors(c: dict, dictionary, known: dict[str, dict]) -> list[str]:
    kinds = [k for k in ("rule", "field", "no_delete") if k in c]
    if len(kinds) != 1:
        return ["needs exactly one of rule, field or no_delete."]
    if "rule" in c:
        rule = _shipped(c["rule"]) if isinstance(c["rule"], str) else None
        rule = rule or known.get(str(c.get("rule")))
        if rule is None:
            return [f"rule {c.get('rule')!r} is not a shipped or tenant rule."]
        return [p] if (p := per_record_problem(rule)) else []
    if "no_delete" in c:
        t = c.get("table")
        if c["no_delete"] is not True or not isinstance(t, str) or (dictionary is not None and dictionary.table(t) is None):
            return ["no_delete needs table (a table of the data dictionary) and no_delete: true."]
        return []
    f = c["field"]
    if not isinstance(f, str) or dictionary is None or dictionary.resolve(f) is None:
        return [f"{f!r} is not a field of the data dictionary."]
    conds = [k for k in FIELD_KINDS if k in c]
    if len(conds) != 1:
        return ["a field clause needs exactly one of mandatory, allowed_values or format."]
    k = conds[0]
    if k == "mandatory" and c["mandatory"] is not True:
        return ["mandatory must be true."]
    if k == "allowed_values" and (not isinstance(c[k], list) or not c[k] or not all(isinstance(v, str) for v in c[k])):
        return ["allowed_values must be a list of values."]
    if k == "format":
        if not isinstance(c[k], str) or len(c[k]) > 300:
            return ["format must be a pattern of up to 300 characters."]
        try:
            re.compile(c[k])
        except re.error as e:
            return [f"format is not a valid pattern ({e})."]
    return []


def tenant_rules(session) -> dict[str, dict]:
    """The tenant's active authored rules by id (shipped rules are looked up separately)."""
    from checks.lifecycle import authored_rules, load_active_versions

    return {r["id"]: r for r in authored_rules(load_active_versions(session))}


def validate_for(session, record_contract: dict, dictionary) -> list[str]:
    """``validate`` that also knows the tenant's own rules."""
    return _validate(record_contract, dictionary, tenant_rules(session))


def clause_table(c: dict) -> str | None:
    if "field" in c:
        return c["field"].partition(".")[0]
    return c.get("table")


def compile_clauses(contract: dict, dictionary, overrides: dict) -> list[dict]:
    """The clauses as rules of the existing check classes, each with ``_clause`` (id, kind, table). ``contract`` is a
    contracts row (``id`` and ``record_contract``) or the bare term. A rule clause is the shipped or tenant rule with the
    tenant's overrides; a rule the tenant switched off stays in the list, marked ``_clause.disabled``, and judges
    nothing. No-delete clauses are carried as ``{"_clause": ...}`` only."""
    from checks import overrides as ov

    rc: dict = (contract.get("record_contract") if "record_contract" in contract else contract) or {}
    cid8 = str(contract.get("id") or "00000000").replace("-", "")[:8]
    aw = rc.get("applies_when") or {}
    aw_table = next(iter(aw), "").partition(".")[0]
    out: list[dict] = []
    for c in rc.get("clauses") or []:
        table = clause_table(c) or ""
        meta = {"id": c["id"], "table": table}
        if "no_delete" in c:
            out.append({"_clause": {**meta, "kind": "no_delete"}})
            continue
        if "rule" in c:
            rid = c["rule"]
            base = _shipped(rid) or {**((overrides.get(rid) or {}).get("body") or {}), "id": rid}
            kept = ov.apply([base], overrides)
            rule = dict(kept[0]) if kept else None
            if rule is None:
                out.append({"id": rid, "_clause": {**meta, "kind": "rule", "rule": rid, "disabled": True}})
                continue
            rule.pop("_layers", None)
            meta = {**meta, "kind": "rule", "rule": rid, "table": (rule_tables(rule) or [table])[0]}
        else:
            kind = next(k for k in FIELD_KINDS if k in c)
            f = c["field"]
            rid = f"CT-{cid8}-{c['id']}"
            rule = {"id": rid, "field": f, "check_class": FIELD_KINDS[kind], "severity": "medium",
                    "dimension": "completeness" if kind == "mandatory" else "validity",
                    "message": {"mandatory": f"{f} must be filled", "allowed_values": f"{f} must be one of the agreed values",
                                "format": f"{f} must match the agreed format"}[kind]}
            if kind == "allowed_values":
                rule["allowed_values"] = list(c[kind])
            elif kind == "format":
                rule["pattern"] = c[kind]
            meta = {**meta, "kind": "field", "rule_id": rid}
        if aw and meta["table"] == aw_table:
            rule["applies_when"] = {**(rule.get("applies_when") or {}), **aw}
        out.append({**rule, "_clause": meta})
    return out


def reading(c: dict, rule: dict | None = None, dictionary=None) -> str:
    """The clause in words: the rule authoring paraphrase when it exists, else a deterministic sentence."""
    if rule is not None:
        try:
            from api.services import rule_authoring

            return str(rule_authoring.paraphrase({k: v for k, v in rule.items() if k != "_clause"}, dictionary)["text"])
        except Exception:  # noqa: BLE001 - the sentence below says the same in fewer words
            pass
    if "no_delete" in c:
        return f"A record of {c.get('table')} must not be deleted."
    if "field" in c:
        f = c["field"]
        if "mandatory" in c:
            return f"{f} must not be empty."
        if "allowed_values" in c:
            return f"{f} must be one of: {', '.join(c['allowed_values'][:8])}" + (" and more." if len(c["allowed_values"]) > 8 else ".")
        return f"{f} must match {c.get('format')}."
    return (rule or {}).get("message") or f"Rule {c.get('rule')} must hold."


# ── reading the changed records ──────────────────────────────────────────────────────────────────────────────────

def _connect():
    from api.services import columnar

    return columnar.connect(slot=True)


def _tag(table: str) -> str:
    return re.sub(r"\W", "_", table)


def _cols(con, view: str) -> list[str]:
    return [d[0] for d in con.execute(f"SELECT * FROM {_q(view)} LIMIT 0").description]


def _frames(con, sql: str, batch_rows: int, params: list | None = None):
    from api.services import columnar

    for batch in columnar.stream(con, sql, params, batch_rows=batch_rows):
        yield batch.to_pandas().astype("string")


def changed_rows(con, session, tenant_id: str, version_id: str, table: str, columns: list[str],
                 batch_rows: int = 200_000) -> Iterator["pd.DataFrame"]:  # noqa: F821
    """The inserted and updated records of the version's delta set for ``table``, as frames of at most ``batch_rows``
    rows: the requested ``TABLE.FIELD`` columns that exist, the key columns, then ``op`` and ``record_key``. The delta
    set is semi-joined to the table in DuckDB, so the table is read by projection and never held. Nothing is yielded
    when the version has no delta set for the table."""
    from api.services import columnar

    tag = _tag(table)
    try:
        dv = columnar.table_view(con, session, tenant_id, version_id, table, kind="delta", view=f"cr_d_{tag}")
    except LookupError:
        return
    keys = [c for c in _cols(con, dv) if c not in _META]
    qkeys = [f"{table}.{k}" for k in keys]
    tv = columnar.table_view(con, session, tenant_id, version_id, table, columns=list(dict.fromkeys(columns + qkeys)),
                             view=f"cr_t_{tag}")
    have = set(_cols(con, tv))
    if not keys or not set(qkeys) <= have:
        return
    want = [c for c in dict.fromkeys(columns + qkeys) if c in have]
    rk = " || '|' || ".join(f"'{k}=' || trim(coalesce(CAST(t.{_q(q)} AS VARCHAR), ''))" for k, q in zip(keys, qkeys))
    sql = (f"SELECT {', '.join('t.' + _q(c) for c in want)}, d.op AS op, d.record_key AS record_key FROM {_q(tv)} t "
           f"JOIN (SELECT record_key, op FROM {_q(dv)} WHERE op IN ('I', 'U')) d ON d.record_key = ({rk})")
    yield from _frames(con, sql, batch_rows)


def full_rows(con, session, tenant_id: str, version_id: str, table: str, columns: list[str],
              keys: list[str], batch_rows: int = 200_000) -> Iterator["pd.DataFrame"]:  # noqa: F821
    """Every record of a sealed table (a back-fill), shaped as ``changed_rows``: op ``U``, with record_key."""
    from api.services import columnar

    tv = columnar.table_view(con, session, tenant_id, version_id, table, view=f"fr_t_{_tag(table)}")
    have = set(_cols(con, tv))
    qkeys = [f"{table}.{k}" for k in keys]
    if not keys or not set(qkeys) <= have:  # as changed_rows: no record key, no rows
        return
    want = [c for c in dict.fromkeys(columns + qkeys) if c in have]
    rk = " || '|' || ".join(f"'{k}=' || trim(coalesce(CAST({_q(q)} AS VARCHAR), ''))" for k, q in zip(keys, qkeys))
    sql = f"SELECT {', '.join(_q(c) for c in want)}, 'U' AS op, ({rk}) AS record_key FROM {_q(tv)}"
    yield from _frames(con, sql, batch_rows)


def _deleted_keys(con, session, tenant_id: str, version_id: str, table: str, batch: int = 50_000) -> Iterator[list[str]]:
    from api.services import columnar

    try:
        dv = columnar.table_view(con, session, tenant_id, version_id, table, kind="delta",
                                 view=f"cr_x_{_tag(table)}")
    except LookupError:
        return
    sql = f"SELECT record_key FROM {_q(dv)} WHERE op = 'D'"
    for df in _frames(con, sql, batch):
        yield df["record_key"].tolist()


# ── the manifest side: schema and stream ─────────────────────────────────────────────────────────────────────────

def schema_drift(session, tenant_id: str, version_id: str, tables: list[str]) -> list[dict]:
    """Tables whose schema hash differs from the baseline's: ``[{table, added, removed}]`` (column names, when both
    sealed objects can be read)."""
    from api.services import columnar, snapshot_store

    man = snapshot_store.manifest(session, tenant_id, version_id) or {}
    base = man.get("baseline_version_id")
    if not base:
        return []
    now = snapshot_store.current_objects(session, tenant_id, version_id, "table")
    before = snapshot_store.current_objects(session, tenant_id, str(base), "table")
    out = []
    for t in sorted(set(tables)):
        a, b = now.get(t), before.get(t)
        if not a or not b or a.get("schema_hash") == b.get("schema_hash"):
            continue
        item = {"table": t, "added": [], "removed": []}
        try:
            with columnar.connect(memory_mb=64, threads=1) as con:
                new = set(_cols(con, columnar.table_view(con, session, tenant_id, version_id, t, view="sd_n")))
                old = set(_cols(con, columnar.table_view(con, session, tenant_id, str(base), t, view="sd_o")))
            item["added"], item["removed"] = sorted(new - old), sorted(old - new)
        except Exception as e:  # noqa: BLE001 - the changed hash alone proves the change
            logger.info("schema detail of %s not read: %s", t, type(e).__name__)
        out.append(item)
    return out


def contract_tables(clauses: list[dict]) -> list[str]:
    return sorted({c["_clause"]["table"] for c in clauses if c["_clause"].get("table")})


def stream_terms(session, tenant_id: str, version_id: str, contract: dict) -> list[dict]:
    """The contract's limits on the delta itself, from the change log of its tables: ``[{term, limit, actual}]`` for
    each limit exceeded. Only tables that were compared count."""
    rc = contract.get("record_contract") or {}
    s = rc.get("stream") or {}
    if not s:
        return []
    tables = sorted({t for c in rc.get("clauses") or [] if (t := clause_table(c))})
    rows = session.execute(text(
        "SELECT table_name, inserted, updated, deleted, rows_total FROM extraction_changes WHERE tenant_id = CAST(:t AS uuid) "
        "AND version_id = CAST(:v AS uuid) AND table_name = ANY(CAST(:ts AS text[])) AND inserted IS NOT NULL"),
        {"t": tenant_id, "v": version_id, "ts": tables}).fetchall()
    changed = sum(int(r[1] or 0) + int(r[2] or 0) + int(r[3] or 0) for r in rows)
    deleted = sum(int(r[3] or 0) for r in rows)
    total = sum(int(r[4] or 0) for r in rows)
    pct = round(100.0 * changed / total, 4) if total else 0.0
    out = []
    if s.get("max_changed") is not None and changed > s["max_changed"]:
        out.append({"term": "max_changed", "limit": s["max_changed"], "actual": changed})
    if s.get("max_changed_pct") is not None and pct > s["max_changed_pct"]:
        out.append({"term": "max_changed_pct", "limit": s["max_changed_pct"], "actual": pct})
    if s.get("max_deleted") is not None and deleted > s["max_deleted"]:
        out.append({"term": "max_deleted", "limit": s["max_deleted"], "actual": deleted})
    return out


def _compared_tables(session, tenant_id: str, version_id: str, deltas: dict) -> set[str]:
    """Tables the extraction compared with its baseline: a delta set exists, or the change log counted the changes."""
    logged = {r[0] for r in session.execute(text(
        "SELECT table_name FROM extraction_changes WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "AND inserted IS NOT NULL"), {"t": tenant_id, "v": version_id})}
    return logged | set(deltas)


# ── judging ──────────────────────────────────────────────────────────────────────────────────────────────────────

class _Run:
    """What one contract's judging collects, per run."""

    def __init__(self, cap: int):
        self.cap = cap
        self.rows: list[dict] = []
        self.counts: dict[str, int] = {}
        self.judged = 0
        self.changed = 0
        self.stored = 0
        self.errors: dict[str, str] = {}
        self.populations: dict[str, int] = {}

    def add(self, clause: str, key: str, op: str, field: str | None, values: dict | None, table: str) -> None:
        self.counts[clause] = self.counts.get(clause, 0) + 1
        if self.stored < self.cap:
            self.stored += 1
            self.rows.append({"clause": clause, "k": key, "op": op, "field": field, "vals": values, "table": table})


def _required_columns(rules: list[dict], dictionary, table: str) -> list[str]:
    from checks.runner import rule_columns

    cols = [c for r in rules for c in rule_columns(r)]
    cols += [f"{table}.{k}" for k in dictionary.keys(table)] if dictionary is not None else []
    return list(dict.fromkeys(cols))


def _judge_frame(df, table: str, rules: list[dict], dictionary, run: _Run, ref_values: dict, module: str | None,
                 resolved_out: list[tuple[str, list[str], bool, set]], as_of=None, offset=None) -> None:
    """Run each rule on one batch of one table. ``resolved_out`` collects (clause id, keys that pass) for resolution."""
    from checks.frames import TableFrames
    from checks.runner import run_rule

    ops = dict(zip(df["record_key"], df["op"]))
    keys = list(ops)
    frame = df.drop(columns=["op", "record_key"])
    run.changed += len(df)
    frames = TableFrames({table: frame}, dictionary, module=module)
    for rule in rules:
        cl = rule["_clause"]
        bare = {k: v for k, v in rule.items() if k != "_clause"}
        # a contract clause is an agreement: judged as "high", so a presence check is never filed away as an
        # unmaintained column over a batch of changed records (checks.runner._unmaintained skips low and medium only)
        judged = {**bare, "severity": "high"} if bare.get("severity") in ("low", "medium", "info") else bare
        out_rule, result = run_rule(judged, frames, ref_values, None, as_of=as_of, sap_utc_offset_seconds=offset)
        if result is None:
            skip = out_rule.get("_skip")
            if skip == "not_applicable":
                resolved_out.append((cl["id"], keys, True, set()))  # no changed record is in the clause's population
            else:  # the engine could not judge it (a column or table missing from the extract): never "passed"
                run.errors[cl["id"]] = f"not judged: {skip or 'a field of the clause is not in the extract'}"
            continue
        if result.error:
            run.errors[cl["id"]] = str(result.error)[:300]
            continue
        run.judged += int(result.total_count)
        run.populations[cl["id"]] = run.populations.get(cl["id"], 0) + int(result.total_count)
        fkeys = result.failing_record_keys or []
        vals: list[Any] = list(result.failing_record_values) if result.failing_record_values else [None] * len(fkeys)
        for k, v in zip(fkeys, vals):
            if k.startswith("row:"):
                continue  # a keyless row names no record
            run.add(cl["id"], k, ops.get(k, "U"), bare.get("field"), v, table)
        extra = int(result.affected_count) - len(fkeys)
        if extra > 0:  # the engine kept the first 100,000 keys only: the count stays exact, the list is shorter
            run.counts[cl["id"]] = run.counts.get(cl["id"], 0) + extra
        resolved_out.append((cl["id"], keys, extra <= 0, set(fkeys)))


def _resolve(session, tenant_id: str, contract_id: str, version_id: str, table: str, clause: str, keys: list[str],
             failing: set[str]) -> None:
    for i in range(0, len(keys), 50_000):
        part = [k for k in keys[i:i + 50_000] if k not in failing]
        if part:
            session.execute(text("""
                UPDATE contract_record_violations SET status = 'resolved', resolved_version = CAST(:v AS uuid),
                       resolution = 'fixed', updated_at = now()
                 WHERE tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid) AND clause_id = :cl
                   AND table_name = :tb AND status = 'open' AND record_key = ANY(CAST(:ks AS text[]))"""),
                {"t": tenant_id, "c": contract_id, "v": version_id, "cl": clause, "tb": table, "ks": part})


def _change_docs(con, session, tenant_id: str, version_id: str, table: str, keys: list[str], offset) -> dict[str, dict]:
    """record key -> who, transaction and when, from the version's change documents (as the source edit guard reads them)."""
    from api.services import columnar, snapshot_store, source_guard
    from sap.change_documents import class_of

    c = class_of(table)
    if not c or not keys or not snapshot_store.current_objects(session, tenant_id, version_id, "changedocs"):
        return {}
    wanted: list[dict] = []
    by_obj: dict[str, list[str]] = {}
    for k in dict.fromkeys(keys):
        kv = dict(source_guard.parse_key(k))
        if c[1] in kv:
            by_obj.setdefault(kv[c[1]].strip(), []).append(k)
    for objid in by_obj:
        wanted.append({"ledger_id": objid, "cls": c[0], "objid": objid, "since": _NO_CHANGE_DOC})
    try:
        docs = source_guard._change_docs(con, columnar, session, tenant_id, version_id, wanted)
    except Exception as e:  # noqa: BLE001 - who changed it is a convenience; the violation stands without it
        logger.info("change documents of %s not read: %s", table, type(e).__name__)
        return {}
    out = {}
    for objid, d in docs.items():
        who = (d.get("who") or "").strip()
        at = source_guard.sap_local_to_utc(d.get("udate"), d.get("utime"), offset)
        for k in by_obj.get(objid, []):
            out[k] = {"by": who or None, "tcode": (d.get("tcode") or "").strip() or None,
                      "at": at.isoformat() if at else None}
    return out


def _flush(session, tenant_id: str, contract_id: str, version_id: str, module: str, rows: list[dict],
           docs: dict[str, dict]) -> None:
    by_clause: dict[tuple[str, str], dict[str, dict]] = {}
    for r in rows:
        d = docs.get(r["k"]) or {}
        by_clause.setdefault((r["clause"], r["table"]), {})[r["k"]] = {  # one row per record: a duplicate key keeps the last
            "k": r["k"], "op": r["op"], "fld": r["field"], "vals": r["vals"], "who": d.get("by"), "tc": d.get("tcode"),
            "ts": d.get("at")}
    for (clause, table), keyed in by_clause.items():
        items = list(keyed.values())
        for i in range(0, len(items), _CHUNK):
            session.execute(text("""
                INSERT INTO contract_record_violations
                    (tenant_id, contract_id, clause_id, module, table_name, record_key, key_hash, op, field, field_values,
                     changed_by, changed_tcode, changed_at, status, first_version, last_version)
                SELECT CAST(:t AS uuid), CAST(:c AS uuid), :cl, :m, :tb, r.k, ledger_key_hash(CAST(:t AS uuid), :tb, r.k),
                       r.op, r.fld, r.vals, r.who, r.tc, r.ts, 'open', CAST(:v AS uuid), CAST(:v AS uuid)
                  FROM jsonb_to_recordset(CAST(:rows AS jsonb))
                       AS r(k text, op text, fld text, vals jsonb, who text, tc text, ts timestamptz)
                ON CONFLICT (tenant_id, contract_id, clause_id, key_hash) DO UPDATE SET
                    last_version = EXCLUDED.last_version, op = EXCLUDED.op, field = EXCLUDED.field,
                    field_values = EXCLUDED.field_values, record_key = EXCLUDED.record_key,
                    changed_by = COALESCE(EXCLUDED.changed_by, contract_record_violations.changed_by),
                    changed_tcode = COALESCE(EXCLUDED.changed_tcode, contract_record_violations.changed_tcode),
                    changed_at = COALESCE(EXCLUDED.changed_at, contract_record_violations.changed_at),
                    status = CASE WHEN contract_record_violations.status = 'resolved' THEN 'open'
                                  ELSE contract_record_violations.status END,
                    resolved_version = CASE WHEN contract_record_violations.status = 'resolved' THEN NULL
                                            ELSE contract_record_violations.resolved_version END,
                    resolution = CASE WHEN contract_record_violations.status = 'resolved' THEN NULL
                                      ELSE contract_record_violations.resolution END,
                    updated_at = now()"""),
                {"t": tenant_id, "c": contract_id, "v": version_id, "cl": clause, "m": module, "tb": table,
                 "rows": json.dumps(items[i:i + _CHUNK], default=str)})


def _judge_table(con, session, tenant_id: str, version_id: str, contract: dict, table: str, rules: list[dict],
                 no_delete: list[str], dictionary, ref_values: dict, run: _Run, offset, *, backfill: bool = False,
                 as_of=None) -> None:
    cid = str(contract["id"])
    module = contract["record_contract"].get("module")
    cols = _required_columns(rules, dictionary, table)
    keys = list(dictionary.keys(table)) if dictionary is not None else []
    start = len(run.rows)
    gen = (full_rows(con, session, tenant_id, version_id, table, cols, keys) if backfill
           else changed_rows(con, session, tenant_id, version_id, table, cols))
    for df in (gen if rules else ()):
        done: list = []
        _judge_frame(df, table, rules, dictionary, run, ref_values, module, done, as_of, offset)
        for clause, ks, complete, failing in done:
            if complete:
                _resolve(session, tenant_id, cid, version_id, table, clause, ks, failing)
    if not backfill:
        for ks in _deleted_keys(con, session, tenant_id, version_id, table):
            for cl in no_delete:
                for k in ks:
                    run.add(cl, k, "D", None, None, table)
            session.execute(text("""
                UPDATE contract_record_violations SET status = 'resolved', resolved_version = CAST(:v AS uuid),
                       resolution = 'deleted', updated_at = now()
                 WHERE tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid) AND table_name = :tb
                   AND status = 'open' AND record_key = ANY(CAST(:ks AS text[])) AND NOT (clause_id = ANY(CAST(:nd AS text[])))"""),
                {"t": tenant_id, "c": cid, "v": version_id, "tb": table, "ks": ks, "nd": no_delete})
    new_rows = run.rows[start:]
    docs = _change_docs(con, session, tenant_id, version_id, table, [r["k"] for r in new_rows], offset) if new_rows else {}
    _flush(session, tenant_id, cid, version_id, module, new_rows, docs)
    del run.rows[start:]


def _contracts(session, tenant_id: str, contract_id: str | None = None) -> list[dict]:
    rows = session.execute(text(
        "SELECT * FROM contracts WHERE tenant_id = CAST(:t AS uuid) AND record_contract IS NOT NULL "
        "AND (CAST(:c AS uuid) IS NULL OR id = CAST(:c AS uuid)) "
        + ("" if contract_id else "AND status = 'active' AND (expires_at IS NULL OR expires_at > now()) ") + "ORDER BY name, id"),
        {"t": tenant_id, "c": contract_id}).mappings().all()
    return [dict(r) for r in rows]


def _store_run(session, tenant_id: str, contract: dict, version_id: str, baseline: str | None, status: str, vals: dict) -> bool:
    """Upsert the contract's run row; True when it is the first evaluation of this version (what alerts key on)."""
    existed = session.execute(text(
        "SELECT 1 FROM contract_record_runs WHERE tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid) "
        "AND version_id = CAST(:v AS uuid)"), {"t": tenant_id, "c": str(contract["id"]), "v": version_id}).fetchone()
    session.execute(text("""
        INSERT INTO contract_record_runs (tenant_id, contract_id, contract_version, version_id, baseline_version_id, status,
            changed_records, judged, violations, stored, new_violations, resolved, by_clause, stream, schema_changes,
            tables_not_compared, breached, duration_s, reason)
        VALUES (CAST(:t AS uuid), CAST(:c AS uuid), :cv, CAST(:v AS uuid), CAST(:b AS uuid), :st, :ch, :j, :vi, :s, :nv, :r,
                CAST(:bc AS jsonb), CAST(:sm AS jsonb), CAST(:sc AS jsonb), CAST(:nc AS text[]), :br, :d, :why)
        ON CONFLICT (tenant_id, contract_id, version_id) DO UPDATE SET contract_version = EXCLUDED.contract_version,
            baseline_version_id = EXCLUDED.baseline_version_id, status = EXCLUDED.status,
            changed_records = EXCLUDED.changed_records, judged = EXCLUDED.judged, violations = EXCLUDED.violations,
            stored = EXCLUDED.stored, new_violations = EXCLUDED.new_violations, resolved = EXCLUDED.resolved,
            by_clause = EXCLUDED.by_clause, stream = EXCLUDED.stream, schema_changes = EXCLUDED.schema_changes,
            tables_not_compared = EXCLUDED.tables_not_compared, breached = EXCLUDED.breached,
            duration_s = EXCLUDED.duration_s, reason = EXCLUDED.reason"""),
        {"t": tenant_id, "c": str(contract["id"]), "cv": int(contract.get("version") or 1), "v": version_id, "b": baseline,
         "st": status, "ch": vals.get("changed_records", 0), "j": vals.get("judged", 0), "vi": vals.get("violations", 0),
         "s": vals.get("stored", 0), "nv": vals.get("new_violations", 0), "r": vals.get("resolved", 0),
         "bc": json.dumps(vals.get("by_clause", {})), "sm": json.dumps(vals.get("stream", {})),
         "sc": json.dumps(vals.get("schema_changes", [])), "nc": vals.get("tables_not_compared", []),
         "br": bool(vals.get("breached")), "d": vals.get("duration_s"), "why": vals.get("reason")})
    return existed is None


def _counted(session, tenant_id: str, contract_id: str, version_id: str) -> tuple[int, int]:
    r = session.execute(text(
        "SELECT count(*) FILTER (WHERE first_version = CAST(:v AS uuid)), "
        "count(*) FILTER (WHERE resolved_version = CAST(:v AS uuid)) FROM contract_record_violations "
        "WHERE tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid)"),
        {"t": tenant_id, "c": contract_id, "v": version_id}).fetchone()
    return int(r[0] or 0), int(r[1] or 0)


def _judge_contract(session, con, tenant_id: str, version_id: str, contract: dict, dictionary, overrides: dict,
                    deltas: dict, tables_in: dict, compared: set[str], offset, baseline: str | None,
                    *, backfill: bool = False, as_of=None) -> dict | None:
    from api.config import settings

    started = time.monotonic()
    cid = str(contract["id"])
    rc = contract["record_contract"]
    compiled = compile_clauses(contract, dictionary, overrides)
    tables = contract_tables(compiled)
    if not any(t in tables_in for t in tables):
        return None  # this extraction read none of the contract's tables
    run = _Run(settings.contract_max_violations)
    not_compared = [] if backfill else sorted(t for t in tables if t not in compared or t not in tables_in)
    ref_values: dict = {}
    for t in tables:
        if t not in tables_in or t in not_compared:
            continue
        mine = [c for c in compiled if c["_clause"].get("table") == t]
        rules = [c for c in mine if c["_clause"]["kind"] in ("rule", "field") and not c["_clause"].get("disabled")]
        nd = [c["_clause"]["id"] for c in mine if c["_clause"]["kind"] == "no_delete"]
        _judge_table(con, session, tenant_id, version_id, contract, t, rules, nd, dictionary, ref_values, run, offset,
                     backfill=backfill, as_of=as_of)
    by_clause = {}
    for c in compiled:
        cl = c["_clause"]
        by_clause[cl["id"]] = {"violations": run.counts.get(cl["id"], 0), "judged": run.populations.get(cl["id"], 0),
                               **({"disabled": True} if cl.get("disabled") else {}),
                               **({"error": run.errors[cl["id"]]} if cl["id"] in run.errors else {})}
    total = sum(run.counts.values())
    tol = int((rc.get("tolerance") or {}).get("max_violations") or 0)
    stream = [] if backfill else stream_terms(session, tenant_id, version_id, contract)
    schema = [] if backfill or not (rc.get("schema") or {}).get("frozen") else schema_drift(session, tenant_id, version_id, tables)
    breached = (total > tol) or bool(stream) or bool(schema)
    new, resolved = _counted(session, tenant_id, cid, version_id)
    return {"contract_id": cid, "name": contract["name"], "version_id": version_id, "status": "done",
            "changed_records": run.changed,
            "judged": run.judged, "violations": total, "stored": run.stored, "new_violations": new, "resolved": resolved,
            "by_clause": by_clause, "stream": {"terms": stream} if stream else {}, "schema_changes": schema,
            "tables_not_compared": not_compared, "breached": breached, "tolerance": tol,
            "counts": {**run.counts, **({"stream": len(stream)} if stream else {}), **({"schema": len(schema)} if schema else {})},
            "duration_s": round(time.monotonic() - started, 3)}


def _version_meta(session, tenant_id: str, version_id: str) -> dict | None:
    return session.execute(text(
        "SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"v": version_id, "t": tenant_id}).scalar()


def evaluate(session, tenant_id: str, version_id: str) -> dict:
    """Judge the changed records of a delta extraction against every active record contract, store the violations, the
    run rows and the breach rows. Idempotent. Skipped, with a reason, for a sandbox scope, an extraction with no manifest
    or one that is not a delta. History rows, exceptions and alerts follow in ``contract_compliance.evaluate_records``."""
    from api.config import settings
    from api.services import snapshot_store
    from api.services.source_design import dictionary_for
    from checks.overrides import load_overrides

    tenant_id, version_id = str(tenant_id), str(version_id)
    if not settings.record_contracts:
        return {"status": "disabled"}
    meta = _version_meta(session, tenant_id, version_id)
    if meta is None:
        return {"status": "skipped", "reason": "unknown version"}
    if meta.get("sandbox") is True:
        return {"status": "skipped", "reason": "sandbox scope"}
    man = snapshot_store.manifest(session, tenant_id, version_id)
    if man is None:
        return {"status": "skipped", "reason": "no manifest"}
    if man.get("extraction_mode") != "delta":
        return {"status": "skipped", "reason": "not a delta extraction"}
    contracts = _contracts(session, tenant_id)
    if not contracts:
        return {"status": "done", "contracts": []}
    baseline = man.get("baseline_version_id")
    deltas = snapshot_store.current_objects(session, tenant_id, version_id, "delta")
    tables_in = snapshot_store.current_objects(session, tenant_id, version_id, "table")
    compared = _compared_tables(session, tenant_id, version_id, deltas)
    dictionary = dictionary_for(session, meta.get("system_id"))
    overrides = load_overrides(session)
    out = []
    with _connect() as con:
        for c in contracts:
            res = _judge_contract(session, con, tenant_id, version_id, c, dictionary, overrides, deltas, tables_in, compared,
                                  meta.get("sap_utc_offset_seconds"), baseline)
            if res is None:
                continue
            from api.services import contract_enforcement

            contract_enforcement.record_breaches(session, tenant_id, version_id, c, res["counts"], res["tolerance"])
            res["first"] = _store_run(session, tenant_id, c, version_id, baseline, "done", res)
            session.commit()
            out.append(res)
    return {"status": "done", "contracts": out}


def backfill(session, tenant_id: str, contract_id: str, version_id: str) -> dict:
    """Judge every record of the contract's tables in one sealed version, once: a starting position. It records the
    violations and the run, and raises no breach and no alert."""
    from api.services import snapshot_store
    from api.services.source_design import dictionary_for
    from checks.overrides import load_overrides

    tenant_id, version_id = str(tenant_id), str(version_id)
    meta = _version_meta(session, tenant_id, version_id)
    if meta is None:
        return {"status": "skipped", "reason": "unknown version"}
    contracts = _contracts(session, tenant_id, contract_id)
    if not contracts:
        return {"status": "skipped", "reason": "the contract has no record contract"}
    tables_in = snapshot_store.current_objects(session, tenant_id, version_id, "table")
    if not tables_in:
        return {"status": "skipped", "reason": "the version has no sealed tables"}
    dictionary = dictionary_for(session, meta.get("system_id"))
    with _connect() as con:
        res = _judge_contract(session, con, tenant_id, version_id, contracts[0], dictionary, load_overrides(session), {},
                              tables_in, set(tables_in), meta.get("sap_utc_offset_seconds"), None, backfill=True)
        if res is None:
            return {"status": "skipped", "reason": "this version holds none of the contract's tables"}
        res["breached"] = False
        _store_run(session, tenant_id, contracts[0], version_id, None, "done", {**res, "reason": "back-fill"})
        session.commit()
    return {"status": "done", **{k: v for k, v in res.items() if k != "counts"}}


# ── reading and resolving ────────────────────────────────────────────────────────────────────────────────────────

_COLS = ("id::text AS id, clause_id, table_name, record_key, op, field, field_values, changed_by, changed_tcode, "
         "changed_at, status, first_version::text AS first_version, last_version::text AS last_version, resolution, "
         "waive_note, waived_by_label")


def _readings(session, tenant_id: str, contract_id: str) -> dict[str, str]:
    row = session.execute(text("SELECT record_contract FROM contracts WHERE id = CAST(:c AS uuid) "
                               "AND tenant_id = CAST(:t AS uuid)"), {"c": contract_id, "t": tenant_id}).scalar()
    return {c["id"]: reading(c) for c in (row or {}).get("clauses") or [] if isinstance(c, dict) and "id" in c}


def list_violations(session, tenant_id: str, contract_id: str, *, status="open", clause=None, limit=50,
                    after=None) -> dict:
    """``{items, next, total}``, in id order; ``after`` is the last id of the page before. ``total`` counts the filter."""
    limit = max(1, min(int(limit), 500))
    p = {"t": str(tenant_id), "c": str(contract_id), "s": status, "cl": clause}
    where = ("tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid) AND (CAST(:s AS text) IS NULL OR status = :s) "
             "AND (CAST(:cl AS text) IS NULL OR clause_id = :cl)")
    total = int(session.execute(text(f"SELECT count(*) FROM contract_record_violations WHERE {where}"), p).scalar() or 0)
    rows = session.execute(text(
        f"SELECT {_COLS} FROM contract_record_violations WHERE {where} AND (CAST(:a AS uuid) IS NULL OR id > CAST(:a AS uuid)) "
        "ORDER BY id LIMIT :n"), {**p, "a": after, "n": limit + 1}).mappings().all()
    read = _readings(session, str(tenant_id), str(contract_id))
    items = [{**dict(r), "clause_reading": read.get(r["clause_id"]),
              "changed_at": r["changed_at"].isoformat() if r["changed_at"] else None} for r in rows[:limit]]
    return {"items": items, "next": items[-1]["id"] if len(rows) > limit else None, "total": total}


def summary(session, tenant_id: str, contract_id: str) -> dict:
    """``{open, by_clause, last_run, not_compared}``."""
    p = {"t": str(tenant_id), "c": str(contract_id)}
    by = {r[0]: int(r[1]) for r in session.execute(text(
        "SELECT clause_id, count(*) FROM contract_record_violations WHERE tenant_id = CAST(:t AS uuid) "
        "AND contract_id = CAST(:c AS uuid) AND status = 'open' GROUP BY 1 ORDER BY 1"), p)}
    last = session.execute(text(
        "SELECT r.* FROM contract_record_runs r JOIN analysis_versions v ON v.id = r.version_id AND v.tenant_id = r.tenant_id "
        "WHERE r.tenant_id = CAST(:t AS uuid) AND r.contract_id = CAST(:c AS uuid) ORDER BY v.run_at DESC, r.created_at DESC "
        "LIMIT 1"), p).mappings().first()
    run = run_dict(last) if last else None
    return {"open": sum(by.values()), "by_clause": by, "last_run": run, "not_compared": (run or {}).get("tables_not_compared", [])}


def run_dict(r) -> dict:
    d = dict(r)
    for k in ("id", "tenant_id", "contract_id", "version_id", "baseline_version_id"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    d.pop("tenant_id", None)
    d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else None
    d["tables_not_compared"] = list(d.get("tables_not_compared") or [])
    return d


def runs(session, tenant_id: str, contract_id: str, limit: int = 20) -> list[dict]:
    rows = session.execute(text(
        "SELECT * FROM contract_record_runs WHERE tenant_id = CAST(:t AS uuid) AND contract_id = CAST(:c AS uuid) "
        "ORDER BY created_at DESC LIMIT :n"), {"t": str(tenant_id), "c": str(contract_id), "n": max(1, min(int(limit), 200))}
    ).mappings().all()
    return [run_dict(r) for r in rows]


def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict:
    """Waive (a note is required) or reopen violations. Resolved violations stay resolved. Audited."""
    from api.services.purge import write_audit_row

    if action not in ("waive", "reopen"):
        raise ValueError("action must be waive or reopen")
    if action == "waive" and not (note or "").strip():
        raise ValueError("A waiver needs a note saying why.")
    label = getattr(actor, "email", None) or getattr(actor, "name", None) or "system"
    if action == "waive":
        n = session.execute(text(
            "UPDATE contract_record_violations SET status = 'waived', waive_note = :n, waived_by_label = :l, updated_at = now() "
            "WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:i AS uuid[])) AND status = 'open'"),
            {"t": str(tenant_id), "i": ids, "n": note.strip(), "l": label}).rowcount
    else:
        n = session.execute(text(
            "UPDATE contract_record_violations SET status = 'open', waive_note = NULL, waived_by_label = NULL, updated_at = now() "
            "WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:i AS uuid[])) AND status = 'waived'"),
            {"t": str(tenant_id), "i": ids}).rowcount
    write_audit_row(session, str(tenant_id), actor, f"contract_record.{action}", "contract_record_violation", "batch",
                    {"count": n, "requested": len(ids)})
    return {"updated": int(n)}


def erase_subject(session, tenant_id: str, record_keys: list[str], user_names: list[str] | None = None) -> int:
    """Delete the violations of erased records; clear the user name of change documents of erased users."""
    n = 0
    if record_keys:
        n += session.execute(text(
            "DELETE FROM contract_record_violations WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(CAST(:k AS text[]))"),
            {"t": str(tenant_id), "k": list(record_keys)}).rowcount
    if user_names:
        n += session.execute(text(
            "UPDATE contract_record_violations SET changed_by = NULL WHERE tenant_id = CAST(:t AS uuid) "
            "AND changed_by = ANY(CAST(:u AS text[]))"), {"t": str(tenant_id), "u": list(user_names)}).rowcount
    return int(n)
