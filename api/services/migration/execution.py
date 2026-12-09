"""Migration execution, dry-run only: wave plan, load files, mock load, reconciliation with sign-off, run book.

Everything here is pure: it takes frames and the DDIC and returns text, bytes or dicts. It never opens a SAP
connection and imports nothing from ``sap`` except the dictionary, so it cannot write to a source or target system.
A real load stays behind ``staging_load.load`` and ``MERIDIAN_LIVE_WRITEBACK_ENABLED``; the run book says so.
Frames are the ``export.build_load_tables`` shape: one frame per target table, columns named as the target fields
(plus an optional SOURCE_RECORD). No field is named here: field lists, keys, lengths, check tables and fixed values
come from the dictionary, and mandatory fields from sap/dictionaries/migration/s4hana_mandatory.yaml.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping, Optional

import pandas as pd

from api.services.migration.load_plan import LoadPlan, mandatory_fields
from api.services.migration.post_load import NUMERIC_TYPES, _number, normalise_key
from sap.ddic import Dictionary

DEFAULT_GATE = 85.0  # the ruler's top gate (CLAUDE.md: one score ruler with the 70 and 85 gates)
SOURCE_COL = "SOURCE_RECORD"


# 1. Wave / cutover planner ------------------------------------------------------------------------------------------

@dataclass
class Wave:
    number: int
    modules: list[str]
    tables: list[str]
    ready: bool = False
    blockers: list[str] = field(default_factory=list)


def plan_waves(plan: LoadPlan, dqs: Mapping[str, Optional[float]], gate: float = DEFAULT_GATE,
               thresholds: Optional[Mapping[str, float]] = None) -> list[Wave]:
    """One wave per load step of the plan (objects in a step do not depend on each other). A wave is ready when every
    module's DQS meets its threshold and every earlier wave is ready: a later wave is never released over an
    unreleased predecessor. A module with no score blocks its wave (never assumed to pass)."""
    waves: list[Wave] = []
    prev_ok = True
    for step in sorted({o.step for o in plan.objects}):
        objs = [o for o in plan.objects if o.step == step]
        w = Wave(len(waves) + 1, [o.module for o in objs], [t for o in objs for t in o.tables])
        for o in objs:
            score, need = dqs.get(o.module), (thresholds or {}).get(o.module, gate)
            if score is None:
                w.blockers.append(f"{o.module}: no DQS score")
            elif score < need:
                w.blockers.append(f"{o.module}: DQS {score:g} below gate {need:g}")
        if not prev_ok:
            w.blockers.append(f"wave {len(waves)} is not ready")
        w.ready = not w.blockers
        prev_ok = w.ready
        waves.append(w)
    return waves


# 2. Load-file generators --------------------------------------------------------------------------------------------

def _layout(table: str, df: pd.DataFrame, d: Dictionary) -> tuple[list[str], list[str]]:
    """(fields in DDIC order that the frame carries, frame columns the DDIC does not know). Client field excluded."""
    t = d.table(table)
    known = [f.name for f in t.fields.values() if f.type != "CLNT" and f.name in df.columns] if t else []
    return known, [c for c in df.columns if c not in known and c != SOURCE_COL]


def _fmt(v: object, f) -> str:
    s = "" if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA else str(v).strip()
    if f is not None and f.type in NUMERIC_TYPES - {"NUMC"} and s:
        n = _number(s)
        if n is not None:
            return f"{n:.{f.decimals}f}"  # '.' decimal, no thousands separator
    return s


def template_spec(table: str, d: Dictionary) -> pd.DataFrame:
    """The field list of a table's load file straight from the DDIC: what the staging/LSMW mapping step needs."""
    t = d.table(table)
    mand = mandatory_fields()
    rows = [{"field": f.name, "type": f.type, "length": f.length, "decimals": f.decimals, "key": f.key,
             "mandatory_by_sap": f"{table}.{f.name}" in mand, "check_table": f.check_table or "",
             "description": f.description} for f in (t.fields.values() if t else []) if f.type != "CLNT"]
    return pd.DataFrame(rows, columns=["field", "type", "length", "decimals", "key", "mandatory_by_sap",
                                       "check_table", "description"])


def cockpit_staging_csv(table: str, df: pd.DataFrame, d: Dictionary) -> dict:
    """Migration Cockpit staging-table template as CSV (header = target field names, then one row per record).
    The /1LT/DS names are read from the target at load time (staging_load.discover); this file is keyed by DDIC field
    names, so the staging step maps by name. Columns the DDIC does not know are left out and reported."""
    fields, unknown = _layout(table, df, d)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(fields)
    for row in df[fields].itertuples(index=False):
        w.writerow([_fmt(v, d.field(table, f)) for v, f in zip(row, fields)])
    return {"table": table, "format": "cockpit_staging_csv", "fields": fields, "rows": len(df),
            "unknown_columns": unknown, "content": buf.getvalue()}


def lsmw_flat_file(table: str, df: pd.DataFrame, d: Dictionary) -> dict:
    """LSMW / BAPI-style flat file: tab separated, no header, DDIC field order, plus the field list that names each
    position. A value longer than its DDIC length is an error and is not truncated; such a row is left out of the file."""
    fields, unknown = _layout(table, df, d)
    lines, errors = [], []
    for i, row in enumerate(df[fields].itertuples(index=False)):
        vals = [_fmt(v, d.field(table, f)) for v, f in zip(row, fields)]
        bad = [f"{f} length {len(v)} > {n}" if len(v) > n else f"{f} holds a tab or line break"
               for v, f in zip(vals, fields) for n in [getattr(d.field(table, f), "length", 0) or 0]
               if (n and len(v) > n) or "\t" in v or "\n" in v]
        if bad:
            errors.append({"row": i, "errors": bad})
        else:
            lines.append("\t".join(vals))
    return {"table": table, "format": "lsmw_flat", "fields": fields, "rows": len(lines), "rejected": errors,
            "unknown_columns": unknown, "content": "\n".join(lines) + ("\n" if lines else "")}


# 3. Mock load ------------------------------------------------------------------------------------------------------

def mock_load(tables: Mapping[str, pd.DataFrame], d: Dictionary, order: Iterable[str],
              reference_values: Optional[Mapping[str, set[str]]] = None) -> dict:
    """Validate a payload before any load. Per record: DDIC key present and unique, SAP-mandatory fields filled,
    length, fixed values (domain), and check-table integrity. A check table that is itself in the payload must hold
    the value (and load earlier, else a load_order issue); one in ``reference_values`` (``{table: values}`` already in
    the target) is checked there; otherwise the reference is counted as unchecked, never as passed.
    Returns issues, per-table counts and ``passed`` (no issues)."""
    order = [t for t in order if t in tables]
    pos = {t: i for i, t in enumerate(order)}
    mand = mandatory_fields()
    issues: list[dict] = []

    def add(table, row, field_, rule, msg):
        issues.append({"table": table, "row": row, "field": field_, "rule": rule, "message": msg})

    def known_values(ct: str, cf: Optional[str]) -> Optional[set[str]]:
        if ct in tables:
            col = cf if cf in tables[ct].columns else (d.keys(ct) or [None])[-1]
            if col in tables[ct].columns:
                return {_n(ct, col, v) for v in tables[ct][col].astype("string").fillna("")}
        if reference_values and ct in reference_values:
            return {_n(ct, cf or "", v) for v in reference_values[ct]}
        return None

    def _n(t, c, v):
        return normalise_key(str(v), d.field(t, c))

    unchecked: dict[str, int] = {}
    counts = {}
    for table in order:
        df = tables[table].astype("string").fillna("").apply(lambda c: c.str.strip())
        t = d.table(table)
        counts[table] = len(df)
        if t is None:
            add(table, None, None, "unknown_table", f"{table} is not in the dictionary")
            continue
        keys = [k for k in d.keys(table) if k in df.columns]
        miss = [k for k in d.keys(table) if k not in df.columns]
        for k in miss:
            add(table, None, k, "key_missing", f"key field {k} is not in the payload")
        if keys and not miss:
            for i in df.index[(df[keys] == "").any(axis=1)]:
                add(table, int(i), None, "key_blank", "a key field is blank")
            nk = df[keys].apply(lambda c: c.map(lambda v, c=c: _n(table, c.name, v))).agg("|".join, axis=1)
            for i in df.index[nk.duplicated(keep="first") & ~(df[keys] == "").any(axis=1)]:
                add(table, int(i), None, "duplicate_key", f"duplicate key {nk[i]}")
        for f in t.fields.values():
            if f.type == "CLNT" or f.name not in df.columns:
                if f"{table}.{f.name}" in mand and f.name not in df.columns:
                    add(table, None, f.name, "mandatory_missing", f"mandatory field {f.name} not in payload: {mand[f'{table}.{f.name}']}")
                continue
            col = df[f.name]
            if f"{table}.{f.name}" in mand:
                for i in df.index[col == ""]:
                    add(table, int(i), f.name, "mandatory_blank", mand[f"{table}.{f.name}"])
            if f.length and f.type not in NUMERIC_TYPES - {"NUMC"}:
                for i in df.index[col.str.len() > f.length]:
                    add(table, int(i), f.name, "length", f"{len(col[i])} characters, DDIC length {f.length}")
            allowed = f.allowed_values()
            if allowed:
                for i in df.index[(col != "") & ~col.isin(allowed)]:
                    add(table, int(i), f.name, "domain_value", f"'{col[i]}' is not a fixed value of {f.domain or f.name}")
            if f.check_table and f.check_table.upper() != table:
                ct = f.check_table.upper()
                vals = known_values(ct, f.check_field)
                if vals is None:
                    unchecked[f"{table}.{f.name}->{ct}"] = int((col != "").sum())
                    continue
                if ct in pos and pos[ct] > pos[table]:
                    add(table, None, f.name, "load_order", f"{ct} loads after {table} but {table}.{f.name} points at it")
                for i in df.index[(col != "") & ~col.map(lambda v: _n(table, f.name, v)).isin(vals)]:
                    add(table, int(i), f.name, "check_table", f"'{col[i]}' not found in {ct}")
    return {"passed": not issues, "issue_count": len(issues), "issues": issues, "records": counts,
            "unchecked_references": unchecked}


# 4. Reconciliation and sign-off ------------------------------------------------------------------------------------

def reconcile(source: Mapping[str, pd.DataFrame], loaded: Mapping[str, pd.DataFrame], d: Dictionary,
              abs_tol: float = 0.0, pct_tol: float = 0.0, count_tol_pct: float = 0.0) -> dict:
    """Source (what the load files carried) against loaded (target extract) per table: counts, missing, unexpected
    and value-level differences on the fields both sides hold, matched on the normalised DDIC key. A numeric field
    differs only beyond ``abs_tol`` and ``pct_tol`` (percent of the source value). The table passes when nothing
    differs and the count shortfall is within ``count_tol_pct`` percent of the source count."""
    out = {}
    for table, src in source.items():
        tgt = loaded.get(table)
        keys = [k for k in d.keys(table) if k in src.columns]
        if tgt is None or not keys or any(k not in tgt.columns for k in keys):
            out[table] = {"comparable": False, "reason": "table or key columns not in the loaded extract", "passed": False}
            continue

        def keyed(df):
            df = df.astype("string").fillna("").apply(lambda c: c.str.strip())
            df.index = ["|".join(_nk(table, k, r[k], d) for k in keys) for _, r in df.iterrows()]
            return df
        s, t = keyed(src), keyed(tgt)
        missing, unexpected = sorted(set(s.index) - set(t.index)), sorted(set(t.index) - set(s.index))
        cols = [c for c in s.columns if c in t.columns and c not in keys and c != SOURCE_COL]
        diffs = []
        for key in s.index.intersection(t.index):
            for c in cols:
                a, b = s.at[key, c], t.at[key, c]
                if a == "" or a == b:
                    continue  # a blank source value is not compared: the target may default it
                f = d.field(table, c)
                na, nb = _number(a), _number(b)
                if f is not None and f.type in NUMERIC_TYPES and na is not None and nb is not None:
                    if abs(na - nb) <= max(abs_tol, abs(na) * pct_tol / 100):
                        continue
                diffs.append({"key": key, "field": c, "source": a, "loaded": b})
        n = len(s)
        short_pct = 100 * len(missing) / n if n else 0.0
        out[table] = {"comparable": True, "source_count": n, "loaded_count": len(t), "missing": missing,
                      "unexpected": unexpected, "differences": diffs, "count_shortfall_pct": round(short_pct, 4),
                      "passed": not diffs and short_pct <= count_tol_pct}
    return {"tolerance": {"abs": abs_tol, "pct": pct_tol, "count_pct": count_tol_pct}, "tables": out,
            "passed": bool(out) and all(v["passed"] for v in out.values())}


def _nk(table: str, k: str, v: str, d: Dictionary) -> str:
    return normalise_key(v, d.field(table, k))


def sign_off(report: dict, user: str, role: str, decision: str, note: str = "", accept_exceptions: bool = False,
             now: Optional[datetime] = None) -> dict:
    """The sign-off record over a reconciliation report: who, role, decision, when, and a hash of the exact report.
    An approval of a failed report needs ``accept_exceptions`` and a note; otherwise it is refused."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if not user.strip() or not role.strip():
        raise ValueError("a sign-off names a user and a role")
    if decision == "approve" and not report["passed"] and not (accept_exceptions and note.strip()):
        raise ValueError("report is outside tolerance: approval needs accept_exceptions and a note")
    digest = hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()
    return {"user": user, "role": role, "decision": decision, "note": note, "exceptions_accepted":
            bool(decision == "approve" and not report["passed"]), "report_sha256": digest,
            "signed_at": (now or datetime.now(timezone.utc)).isoformat()}


# 5. Run book and rollback ------------------------------------------------------------------------------------------

def rollback_key_files(tables: Mapping[str, pd.DataFrame], d: Dictionary, order: Iterable[str]) -> list[dict]:
    """The keys each table's load carried, in reverse load order: dependants are removed before what they point at."""
    out = []
    for table in reversed([t for t in order if t in tables]):
        keys = [k for k in d.keys(table) if k in tables[table].columns]
        if keys:
            out.append({"table": table, "keys": keys, "rows": len(tables[table]),
                        "content": tables[table][keys].drop_duplicates().to_csv(index=False)})
    return out


def build_runbook(waves: list[Wave], d: Dictionary, title: str = "Migration run book") -> str:
    """Markdown run book: per wave the gate, the load files in order, the mock load, the load itself (always behind the
    write-back flag and a four-eyes approval), reconciliation and sign-off, and the rollback in reverse order."""
    L = [f"# {title}", "",
         "Nothing in this document is executed by Meridian. Files are produced as dry-run output; a live load needs "
         "`MERIDIAN_LIVE_WRITEBACK_ENABLED` on and an approval.", ""]
    for w in waves:
        L += [f"## Wave {w.number}: {', '.join(w.modules)}", "",
              f"Gate: {'READY' if w.ready else 'BLOCKED'}"] + [f"- blocker: {b}" for b in w.blockers] + ["",
              "1. Freeze source changes for the objects in this wave; record the extract version.",
              "2. Run the mock load on the payload; it must report zero issues.",
              "3. Generate load files in this order:"]
        L += [f"   - {t}: {getattr(d.table(t), 'description', '')}".rstrip(": ") for t in w.tables]
        L += ["4. Load (testrun first), only with the write-back flag on and the four-eyes approval recorded.",
              "5. Extract the target, run the reconciliation, record the sign-off. Do not start the next wave "
              "until this one is signed off.", ""]
    L += ["## Rollback", "",
          "Meridian cannot undo a posted master record in SAP; the rollback is by key lists. For each wave, newest first, "
          "take the key files Meridian generated (reverse load order: dependants before what they reference) and have "
          "the target owner remove or block those keys with the method their governance allows (deletion flag, "
          "archiving or a system restore point taken before the wave). Then re-extract the target and reconcile "
          "to show the keys are gone.", "", "Order: " + " > ".join(reversed([t for w in waves for t in w.tables])) , ""]
    return "\n".join(L)


__all__ = ["Wave", "plan_waves", "template_spec", "cockpit_staging_csv", "lsmw_flat_file", "mock_load", "reconcile",
           "sign_off", "rollback_key_files", "build_runbook", "asdict"]
