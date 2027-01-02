"""Shadow load orchestration (docs/phase2/W4-programme-spec.md sections 5.5, 5.6, 5.8).

Before a mock: ``record`` stores a prediction per record (Parquet) and the grouped counts (Postgres). After a mock:
``ingest_log`` parses a real load log, ``compare`` counts predicted against actual, ``learn`` turns the difference into
message maps and learned rules. Everything is counted, never estimated. SAP message classes and numbers exist here only
as identifiers read from a real log (nothing is typed in); a log without them still gives a match rate.

The counting is plain functions over DuckDB views and pandas frames (``counts``, ``mine``) so it runs without a
database; the functions that take a ``session`` only read and write the Wave 4 tables around them.
"""
from __future__ import annotations

import io
import json
import logging
import re
from typing import Any

import pandas as pd
from sqlalchemy import text

from api.services.migration import shadow_predictors as sp
from api.services.migration import shadow_store

logger = logging.getLogger("meridian.shadow_load")

FAILURE_TYPES = ("E", "A")


def _block(alias: str = "") -> str:
    """A predicted failure as SQL: a blocking severity or SL-CT (load_simulation.would_fail), provisional included."""
    a = f"{alias}." if alias else ""
    return f"({a}severity IN ('critical', 'high') OR {a}predictor = 'SL-CT')"


_BLOCK_SQL = _block()
_FORMULA = re.compile(r"^(?:[\t\r]|\s*(?:[=@]|[+\-](?!\d[\d.,]*$)))")  # mirrors api/routes/upload.py: a signed number is data
MESSAGE_FIELDS = ("msg_type", "msg_class", "msg_no", "msg_text", "target_table", "time")
BLAST_OBJECTS = ("vendor", "customer", "material")
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _run(session: Any, tenant_id: str, run_id: str) -> Any:
    return session.execute(text(
        "SELECT id, wave_id, dest_system_id, target_release, modules FROM migration_runs "
        "WHERE id = CAST(:r AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"r": str(run_id), "t": str(tenant_id)}).first()


def _dictionary(session: Any, run: Any) -> Any:
    from api.services.source_design import dictionary_for
    from sap.ddic import get_dictionary

    if run.dest_system_id:
        return dictionary_for(session, str(run.dest_system_id))
    return get_dictionary(run.target_release if run.target_release in ("ecc6", "s4hana") else "s4hana")


# ── prediction at the end of a migration analysis ───────────────────────────

def config_rows(session: Any, dest_system_id: str | None, tables: Any) -> tuple[dict[str, list[dict]], str]:
    """The target's configuration as rows per table (NRIV intervals, T001B periods ...), with the same order of
    precedence as ``run_migration.load_target_config``: the latest config load, the live snapshots, the baseline.
    A table that is not a key of the result was not read. ponytail: ``config_pairing.ITEM_CAP`` items per load."""
    from api.services.config_pairing import BASELINE_TYPE, baseline_snapshot, latest_completed_load, load_items

    wanted: set[Any] = set(tables)
    out: dict[str, Any] = {}

    def take(table: str, rec: dict) -> None:
        if table in wanted:
            out.setdefault(table, []).append({k: ("" if v is None else str(v)) for k, v in (rec or {}).items()})

    if dest_system_id:
        load = latest_completed_load(session, str(dest_system_id))
        if load:
            for it in load_items(session, load[0]):
                take(it.object, it.values)
            return out, "baseline" if load[1] == "best_practice" else "live"
        for table, data in session.execute(text(
                "SELECT config_table, config_data FROM config_snapshots WHERE system_id = CAST(:s AS uuid) "
                "AND source = 'live' AND tenant_id = CAST(current_setting('app.tenant_id') AS uuid)"),
                {"s": str(dest_system_id)}).fetchall():
            for rec in data or []:
                take(table, rec)
        if out:
            return out, "live"
    for it in baseline_snapshot(BASELINE_TYPE).items:
        take(it.object, it.values)
    return out, "baseline"


def floor_provisional(session: Any, tenant_id: str, target_system_id: str | None) -> set[str]:
    """Predictors whose measured precision is under the floor over at least 50 predicted records (spec 5.7)."""
    from api.config import settings

    return {r[0] for r in session.execute(text(
        "SELECT predictor FROM load_predictor_stats WHERE tenant_id = CAST(:t AS uuid) "
        "AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid) AND predicted >= 50 "
        "AND confirmed::numeric / predicted < :f"),
        {"t": str(tenant_id), "s": target_system_id, "f": settings.shadow_precision_floor}).fetchall()}


def learned_rules(session: Any, tenant_id: str, target_system_id: str | None) -> list[dict]:
    """Active learned rules of the target; ``confirmed`` once a second match has seen the rule."""
    return [{"target_table": r[0], "target_field": r[1], "value_digest": bytes(r[2]), "msg_class": r[3],
             "msg_no": r[4], "msg_text": r[5], "support": r[6], "status": "active", "confirmed": bool(r[7])}
            for r in session.execute(text(
                "SELECT target_table, target_field, value_digest, msg_class, msg_no, msg_text, support, "
                "first_match_id IS DISTINCT FROM last_match_id FROM load_learned_rules "
                "WHERE tenant_id = CAST(:t AS uuid) AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid) "
                "AND status = 'active'"), {"t": str(tenant_id), "s": target_system_id}).fetchall()]


def module_load_frames(frames: Any, target_values: dict, ready_keys: dict[str, list[str]],
                       want: set[str]) -> dict[str, pd.DataFrame]:
    """{target table: load frame} of one module's ready records, from ``analyze``'s ``target_out``: the target field
    values, ``SOURCE_RECORD`` and ``SOURCE_TABLE``. Only the target tables in ``want`` are built."""
    from checks.base import record_keys

    out: dict[str, list[pd.DataFrame]] = {}
    for (src, tgt), fields in target_values.items():
        df = frames.frames.get(src)
        if tgt not in want or df is None or df.empty:
            continue
        keys = [f"{src}.{k}" for k in frames.dictionary.keys(src) if f"{src}.{k}" in df.columns]
        rk = record_keys(df, keys)
        ok = rk.isin(set(ready_keys.get(src, ())))
        f = pd.DataFrame({k: v[ok] for k, v in fields.items()})
        f["SOURCE_RECORD"], f["SOURCE_TABLE"] = rk[ok].values, src
        out.setdefault(tgt, []).append(f.reset_index(drop=True))
    return {t: pd.concat(p, ignore_index=True) for t, p in out.items()}


def frame_tables(plan: Any, rules: list[dict]) -> set[str]:
    """The target tables the frame predictors read, so ``module_load_frames`` builds nothing else."""
    want = {s["group_field"].split(".")[0] for s in sp._raw()["number_range_objects"].values()}
    want |= {"SKB1", "BSID", "BSIK"} | {r["target_table"] for r in rules}
    for e in getattr(plan, "edges", []):
        want |= {ev.field.split(".")[0] for ev in e.evidence if "." in ev.field}
    return want


def predict_module(sink: sp.ShadowSink, module: str, load: dict[str, pd.DataFrame], config: dict, dictionary: Any,
                   rules: list[dict], posting_date: Any = None, override: dict | None = None) -> None:
    """The frame predictors of one module's load frames into the sink (the ones with no gap type of their own)."""
    sink.module = module
    for preds, nev in (sp.number_ranges(load, config, dictionary, override),
                       sp.field_status_group(load, config, dictionary), sp.posting_period(load, config, posting_date)):
        sink.add_predictions(module, preds)
        sink.not_evaluated.extend(nev)
    sink.add_predictions(module, sp.learned(load, rules, sink.key))


def record(session: Any, tenant_id: str, run_id: str, sink: Any, config: Any, plan: Any, dictionary: Any, *,
           target_system_id: str | None = None, records: int = 0, blocked: dict[str, set[str]] | None = None,
           target_keys: dict[str, set[str]] | None = None, load: dict[str, pd.DataFrame] | None = None,
           table_modules: dict[str, str] | None = None) -> dict:
    """End of a migration analysis: the reference predictor over the whole run, then the Parquet of predictions, the
    run row and the grouped counts. The caller commits. ``load`` holds the frames SL-REF needs (child tables only)."""
    from api.services import columnar

    if blocked and load:
        by_module: dict[str, list] = {}
        for p in sp.reference_sets(plan, blocked, target_keys or {}, load):
            by_module.setdefault((table_modules or {}).get(p.source_table, ""), []).append(p)
        for mod, ps in by_module.items():
            sink.add_predictions(mod, ps)
    reader = sink.finish()
    try:
        object_key, sha, n_rows = shadow_store.write_predicted(tenant_id, run_id, reader)
    finally:
        sink.cleanup()
    with columnar.connect() as con:
        view = shadow_store.predicted_view(con, tenant_id, run_id)
        groups = con.execute(f"""
            SELECT module, predictor, target_table, target_field, org_unit, severity, min(basis) AS basis,
                   bool_and(provisional) AS provisional, count(DISTINCT source_table || '|' || record_key) AS records,
                   (array_agg(DISTINCT record_key ORDER BY record_key))[1:5] AS samples
            FROM {view} GROUP BY module, predictor, target_table, target_field, org_unit, severity""").fetchall()
        firm, prov = con.execute(f"""
            SELECT count(DISTINCT source_table || '|' || record_key) FILTER (WHERE {_BLOCK_SQL} AND NOT provisional),
                   count(DISTINCT source_table || '|' || record_key) FILTER (WHERE {_BLOCK_SQL} AND provisional)
            FROM {view}""").fetchone()
    tid, rid = str(tenant_id), str(run_id)
    msgs = expected_messages(session, tid, target_system_id)
    lrn: dict[Any, Any] = {}
    for r in learned_rules(session, tid, target_system_id):
        k = (r["target_table"], r["target_field"])
        if k not in lrn or r["support"] > lrn[k]["support"]:
            lrn[k] = r
    nev = list({(n.predictor, n.reason): {"predictor": n.predictor, "reason": n.reason, "table": n.table}
                for n in sink.not_evaluated}.values())
    session.execute(text("DELETE FROM load_shadow_groups WHERE run_id = CAST(:r AS uuid)"), {"r": rid})
    session.execute(text("DELETE FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)"), {"r": rid})
    session.execute(text(
        "INSERT INTO load_shadow_runs (run_id, tenant_id, target_system_id, config_basis, catalogue_sha256, "
        "object_key, sha256, records, predicted_fail, predicted_provisional, not_evaluated) "
        "VALUES (CAST(:r AS uuid), CAST(:t AS uuid), CAST(:s AS uuid), :b, :c, :k, :h, :n, :f, :p, "
        "CAST(:ne AS jsonb))"),
        {"r": rid, "t": tid, "s": target_system_id, "b": sink.config_basis, "c": sp.catalogue_sha256(), "k": object_key,
         "h": sha, "n": records, "f": firm or 0, "p": prov or 0, "ne": json.dumps(nev)})
    for g in groups:
        m = lrn.get((g[2], g[3])) if g[1] == "SL-LRN" else None
        e = msgs.get((g[1], g[2], g[3]))
        cls, no, support = (m["msg_class"], m["msg_no"], None) if m else (
            (e["class"], e["number"], e["support"]) if e else (None, None, None))
        session.execute(text(
            "INSERT INTO load_shadow_groups (run_id, tenant_id, module, predictor, target_table, target_field, "
            "org_unit, severity, basis, provisional, records, msg_class, msg_no, msg_support, samples) "
            "VALUES (CAST(:r AS uuid), CAST(:t AS uuid), :m, :p, :tt, :tf, :o, :sv, :b, :pv, :n, :mc, :mn, :ms, :sa)"),
            {"r": rid, "t": tid, "m": g[0], "p": g[1], "tt": g[2], "tf": g[3], "o": g[4], "sv": g[5], "b": g[6],
             "pv": g[7], "n": g[8], "mc": cls or None, "mn": no or None, "ms": support, "sa": list(g[9] or [])})
    return {"rows": n_rows, "groups": len(groups), "predicted_fail": firm or 0, "predicted_provisional": prov or 0,
            "not_evaluated": len(nev), "sha256": sha}


def expected_messages(session: Any, tenant_id: str, target_system_id: str | None) -> dict[tuple, dict]:
    """(predictor, table, field) -> the message carried by at least half of its confirmed failures, learned from past
    loads. Empty before the first comparison: a message is never shipped."""
    best: dict[tuple, dict] = {}
    for r in session.execute(text(
            "SELECT predictor, target_table, target_field, msg_class, msg_no, msg_text, support, of "
            "FROM load_message_map WHERE tenant_id = CAST(:t AS uuid) AND (target_system_id IS NULL "
            "OR target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid)) AND of > 0 AND msg_class <> ''"),
            {"t": str(tenant_id), "s": target_system_id}).fetchall():
        share = r[6] / r[7]
        k = (r[0], r[1], r[2])
        if share >= 0.5 and share > best.get(k, {}).get("support", 0):
            best[k] = {"class": r[3], "number": r[4], "text": r[5], "support": round(share, 4)}
    return best


# ── reading ──────────────────────────────────────────────────────────────────

def groups(session: Any, tenant_id: str, run_id: str, *, module: str | None = None, predictor: str | None = None,
           org_unit: str | None = None, modules: list[str] | None = None) -> list[dict]:
    """Grouped counts of a run's shadow load, each with its words, expected message and measured precision."""
    run = _run(session, tenant_id, run_id)
    if run is None:
        return []
    dictionary = _dictionary(session, run)
    cat = sp.catalogue()
    sys_id = session.execute(text("SELECT target_system_id::text FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)"),
                             {"r": str(run_id)}).scalar()
    stats = {r[0]: (r[1], r[2]) for r in session.execute(text(
        "SELECT predictor, predicted, confirmed FROM load_predictor_stats WHERE tenant_id = CAST(:t AS uuid) "
        "AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid)"), {"t": str(tenant_id), "s": sys_id}).fetchall()}
    msgs = expected_messages(session, tenant_id, sys_id)
    rows = session.execute(text(
        "SELECT module, predictor, target_table, target_field, org_unit, severity, basis, provisional, records, "
        "msg_class, msg_no, msg_support, samples FROM load_shadow_groups "
        "WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) "
        "AND (CAST(:m AS text) IS NULL OR module = :m) AND (CAST(:p AS text) IS NULL OR predictor = :p) "
        "AND (CAST(:o AS text) IS NULL OR org_unit = :o) "
        "AND (CAST(:ms AS text[]) IS NULL OR module = ANY(CAST(:ms AS text[]))) "
        "ORDER BY records DESC, module, predictor, target_field"),
        {"t": str(tenant_id), "r": str(run_id), "m": module, "p": predictor, "o": org_unit,
         "ms": modules}).fetchall()
    out = []
    for r in rows:
        p = cat.get(r[1])
        f = dictionary.field(r[2], r[3]) if r[3] and "+" not in r[3] else None
        pred, conf = stats.get(r[1], (0, 0))
        msg = ({"class": r[9], "number": r[10], "text": (msgs.get((r[1], r[2], r[3])) or {}).get("text"),
                "support": float(r[11]) if r[11] is not None else 1.0} if r[9] else None)
        out.append({"module": r[0], "predictor": r[1], "family": p.family if p else None, "words": p.words if p else r[1],
                    "target_table": r[2], "target_field": r[3], "field_text": f.description if f else None,
                    "org_unit": r[4], "severity": r[5], "basis": r[6], "provisional": bool(r[7]), "records": r[8],
                    "expected_message": msg,
                    "measured_precision": round(conf / pred, 4) if pred else None, "samples": list(r[12] or [])})
    return out


def records(session: Any, tenant_id: str, run_id: str, *, predictor: str, target_field: str | None = None,
            limit: int, after: str | None = None, modules: list[str] | None = None) -> list[dict]:
    """A page of predicted records of one predictor from the Parquet, ordered by ``source_table|record_key``; ``after``
    is the last cursor returned. ``modules`` limits the page to the caller's assigned objects."""
    from api.services import columnar

    where, params = ["predictor = ?"], [predictor]
    if target_field is not None:
        where.append("target_field = ?")
        params.append(target_field)
    if after:
        where.append("(source_table || '|' || record_key) > ?")
        params.append(after)
    if modules is not None:
        where.append("module IN (" + ", ".join("?" * len(modules)) + ")" if modules else "false")
        params += list(modules)
    with columnar.connect(memory_mb=256) as con:
        view = shadow_store.predicted_view(con, tenant_id, run_id)
        got = con.execute(
            f"SELECT record_key, source_table, target_table, target_field, org_unit, severity, basis, module FROM {view} "
            f"WHERE {' AND '.join(where)} ORDER BY source_table || '|' || record_key, target_field LIMIT ?",
            params + [int(limit)]).fetchall()
    return [{"record_key": r[0], "source_table": r[1], "target_table": r[2], "target_field": r[3], "org_unit": r[4],
             "severity": r[5], "basis": r[6], "module": r[7], "cursor": f"{r[1]}|{r[0]}"} for r in got]


def blast_counts(session: Any, tenant_id: str, system_id: str | None, samples: list[dict]) -> dict:
    """Open documents per (object, object id) for sample records, from Wave 3's totals of the system's current evidence
    run. Empty when ``MERIDIAN_PROCESS_EVIDENCE`` is off, no run is done, or the system is unknown. A sample is
    ``{module, record_key}``. This is the one adapter to ``api.services.blast``."""
    from api.config import settings

    if not settings.process_evidence or not system_id:
        return {}
    try:
        from api.services import blast

        run, _cov, _stale = blast._evidence(session, str(tenant_id), str(system_id))
        if run is None:
            return {}
        wanted: dict[str, set[str]] = {}
        for s in samples:
            rec = blast._record(s)
            if rec:
                wanted.setdefault(rec[0], set()).add(rec[1])
        totals = blast._totals(session, str(tenant_id), str(run["id"]), wanted)
        return {k: sum(int(r["doc_count"] or 0) for r in rows if r["kind"] in blast.DOC_KINDS)
                for k, rows in totals.items()}
    except Exception:  # noqa: BLE001 - a ranking aid must never fail the screen
        logger.warning("blast counts unavailable", exc_info=True)
        return {}


def rank(groups: list[dict], blast: dict | None) -> list[dict]:
    """Order the error list: severity, then the open documents behind the group's sample records (when Wave 3 evidence
    exists), then records. Adds ``open_documents`` to each group (None without evidence)."""
    from api.services import blast as blast_mod

    out = []
    for g in groups:
        docs = None
        if blast:
            docs = 0
            for s in g.get("samples") or []:
                try:
                    rec = blast_mod._record({"module": g["module"], "record_key": s})
                except Exception:  # noqa: BLE001
                    rec = None
                docs += blast.get((rec[0], rec[1]), 0) if rec else 0
        out.append({**g, "open_documents": docs})
    return sorted(out, key=lambda g: (SEVERITY_RANK.get(g["severity"], 4), -(g["open_documents"] or 0), -g["records"],
                                      g["predictor"]))


# ── load logs ────────────────────────────────────────────────────────────────

def header_key(headers: list[str]) -> str:
    return "|".join(sorted(str(h).strip().lower() for h in headers))


def parse_table(data: bytes, filename: str | None) -> pd.DataFrame:
    """The log as a frame of strings: CSV (UTF-8), tab separated text or XLSX. Raises ValueError on anything else."""
    ext = (filename or "").rsplit(".", 1)[-1].lower()
    if ext == "xlsx":
        from api.services import zip_guard

        try:
            zip_guard.check(data)
        except zip_guard.ZipRejected as e:
            raise ValueError(str(e)) from e
        df = pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False)
    elif ext in ("csv", "tsv", "txt", "tab"):
        try:
            body = data.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ValueError("The log is not UTF-8.") from e
        first = body.split("\n", 1)[0]
        sep = "\t" if ext != "csv" or first.count("\t") > first.count(",") else ","
        df = pd.read_csv(io.StringIO(body), sep=sep, dtype=str, keep_default_na=False)
    else:
        raise ValueError("Only .csv, .tsv, .txt and .xlsx logs are supported.")
    return df.rename(columns={c: str(c).strip().lstrip("\ufeff") for c in df.columns})


def preview(data: bytes, filename: str | None, rows: int = 5) -> dict:
    """Headers and a few sample rows (values of personal columns masked) of an uploaded log, with a suggested map."""
    from api.utils.pii_fields import is_pii_header
    from checks.base import MASKED

    df = neutralise(parse_table(data, filename).head(rows))
    sample = [{c: (MASKED if is_pii_header(c) else str(v)[:200]) for c, v in r.items()} for r in df.to_dict("records")]
    headers = [str(c) for c in df.columns]
    return {"headers": headers, "sample_rows": sample, "suggested_map": suggest_map(headers)}


def neutralise(df: pd.DataFrame) -> pd.DataFrame:
    """A cell that would run as a formula in a spreadsheet gets a leading apostrophe."""
    out = df.copy()
    for c in out.columns:
        hit = out[c].astype(str).str.match(_FORMULA)
        if hit.any():
            out.loc[hit, c] = "'" + out.loc[hit, c].astype(str)
    return out


def suggest_map(headers: list[str]) -> dict:
    """A starting column map from header names; the caller confirms it."""
    low = {h: h.strip().lower().replace(" ", "").replace("_", "") for h in headers}
    pick = {"msg_type": ("type", "msgtype", "messagetype", "msgty", "severity"), "msg_class": ("class", "msgclass",
            "messageclass", "msgid", "id"), "msg_no": ("number", "msgno", "messagenumber", "msgnr", "no"),
            "msg_text": ("text", "message", "msgtext", "messagetext", "description"), "target_table": ("table",
            "targettable", "tabname"), "time": ("time", "timestamp", "datetime")}
    out: dict = {}
    for field, names in pick.items():
        h = next((h for h, n in low.items() if n in names), None)
        if h:
            out[field] = h
    keys = [h for h, n in low.items() if n in ("key", "recordkey", "objectkey", "tablekey")]
    if keys:
        out["key"] = keys
    return out


def create_log(session: Any, tenant_id: str, run_id: str, *, source: str, export_id: str | None = None,
               filename: str | None = None, column_map: dict | None = None, hkey: str | None = None,
               target_table: str | None = None, created_by: str | None = None, label: str | None = None,
               status: str = "queued") -> str:
    wave = session.execute(text("SELECT wave_id::text FROM migration_runs WHERE id = CAST(:r AS uuid)"),
                           {"r": str(run_id)}).scalar()
    return session.execute(text(
        "INSERT INTO load_logs (tenant_id, run_id, export_id, wave_id, source, filename, column_map, header_key, "
        "target_table, status, created_by, created_by_label) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), "
        "CAST(:e AS uuid), CAST(:w AS uuid), :s, :f, CAST(:m AS jsonb), :h, :tt, :st, CAST(:u AS uuid), :l) "
        "RETURNING id::text"),
        {"t": str(tenant_id), "r": str(run_id), "e": export_id, "w": wave, "s": source, "f": filename,
         "m": json.dumps(column_map or {}), "h": hkey, "tt": target_table, "st": status, "u": created_by,
         "l": label}).scalar()


def remembered_map(session: Any, tenant_id: str, hkey: str) -> dict | None:
    """The column map last used for a file with these headers, or None."""
    row = session.execute(text(
        "SELECT column_map FROM load_logs WHERE tenant_id = CAST(:t AS uuid) AND header_key = :h "
        "AND source = 'upload' AND column_map <> '{}'::jsonb ORDER BY created_at DESC LIMIT 1"),
        {"t": str(tenant_id), "h": hkey}).first()
    return dict(row[0]) if row else None


def snapshot_index(session: Any, tenant_id: str, run_id: str, export_id: str | None, dictionary: Any) -> dict | None:
    """The export snapshot the log is judged against: ``{"load": {table: frame with _key and SOURCE_RECORD},
    "held": set of SOURCE_RECORD, "frames": {table: load frame}}``, or None when the export kept no copy.
    ponytail: the snapshot is read whole (it is bounded by ``migration_snapshot_max_mb``)."""
    from api.services.migration import post_load, snapshot

    row = (session.execute(text(
        "SELECT id::text, snapshot_prefix, snapshot_sha256 FROM migration_export_files WHERE run_id = CAST(:r AS uuid) "
        "AND snapshot_prefix IS NOT NULL AND (CAST(:e AS uuid) IS NULL OR id = CAST(:e AS uuid)) "
        "ORDER BY created_at DESC LIMIT 1"), {"r": str(run_id), "e": export_id}).first())
    if row is None:
        return None
    load, held = snapshot.read(str(tenant_id), row[1], row[2])
    keyed = {}
    for t, df in load.items():
        keys = list(dictionary.keys(t))
        if keys and all(k in df.columns for k in keys):
            keyed[t] = pd.DataFrame({"_key": post_load._match_keys(df, t, keys, dictionary),
                                     "SOURCE_RECORD": df["SOURCE_RECORD"].values})
    held_keys = {r for df in held.values() if "SOURCE_RECORD" in df.columns for r in df["SOURCE_RECORD"]}
    return {"export_id": row[0], "load": keyed, "held": held_keys, "frames": load}


def build_actual(df: pd.DataFrame, cmap: dict, table: str | None, dictionary: Any,
                 index: dict | None, personal: dict | None = None) -> pd.DataFrame:
    """The log rows in the stored shape (``shadow_store.ACTUAL_COLUMNS``). Keys are normalised as the reconciliation
    normalises them and joined to the snapshot's SOURCE_RECORD; unmatched keys keep a null record_key.
    Raises ValueError for an unmapped key, a key of the wrong width, or a log whose table cannot be told."""
    from api.services.migration import post_load
    from checks.base import MASKED

    key_cols = list(cmap.get("key") or [])
    if not key_cols or any(c not in df.columns for c in key_cols):
        raise ValueError("The key column of the log is not mapped.")
    if not cmap.get("msg_type") and not cmap.get("msg_text"):
        raise ValueError("Map a message type or a message text column.")
    n = len(df)

    def col(f: str) -> pd.Series:
        return df[cmap[f]].astype(str).str.strip() if cmap.get(f) in df.columns else pd.Series("", index=df.index)

    ttab = col("target_table").str.upper() if cmap.get("target_table") else pd.Series(table or "", index=df.index)
    if (ttab == "").any():
        cand = [t for t in (index or {}).get("load", {}) if len(dictionary.keys(t)) == len(key_cols)]
        if len(cand) != 1:
            raise ValueError("The log does not say which target table its keys belong to: choose one.")
        ttab = ttab.where(ttab != "", cand[0])
    mtype = col("msg_type").str.upper().str[:1] if cmap.get("msg_type") else pd.Series("E", index=df.index)
    out = pd.DataFrame({"target_table": ttab.values, "target_key": [None] * n, "record_key": [None] * n,
                        "msg_type": mtype.values, "msg_class": col("msg_class").values, "msg_no": col("msg_no").values,
                        "msg_text": col("msg_text").values, "line_no": range(1, n + 1)})
    for t, rows in out.groupby("target_table").groups.items():
        keys = list(dictionary.keys(t))
        if len(keys) != len(key_cols):
            raise ValueError(f"{t} has {len(keys)} key fields; the log maps {len(key_cols)} key columns.")
        sub = pd.DataFrame({k: df.loc[rows, c].astype(str).values for k, c in zip(keys, key_cols)}, index=rows)
        out.loc[rows, "target_key"] = post_load._match_keys(sub, t, keys, dictionary)
        if index and t in index["load"]:
            m = index["load"][t].drop_duplicates("_key").set_index("_key")["SOURCE_RECORD"]
            out.loc[rows, "record_key"] = out.loc[rows, "target_key"].map(m)
    if personal:  # a message text never repeats a personal value of its own record (checks.base.MASKED)
        for i in out.index[out["record_key"].notna()]:
            for v in personal.get(out.at[i, "record_key"], ()):
                if v and v in out.at[i, "msg_text"]:
                    out.at[i, "msg_text"] = out.at[i, "msg_text"].replace(v, MASKED)
    return out


def personal_values(index: dict | None, dictionary: Any) -> dict[str, list[str]]:
    """SOURCE_RECORD -> values of its personal fields in the snapshot (at least 3 characters)."""
    from api.utils.pii_fields import is_pii_field

    out: dict[str, list[str]] = {}
    for t, df in ((index or {}).get("frames") or {}).items():
        cols = [c for c in df.columns if c != "SOURCE_RECORD" and is_pii_field(f"{t}.{c}")]
        for c in cols:
            for rec, v in zip(df["SOURCE_RECORD"], df[c]):
                if isinstance(v, str) and len(v.strip()) >= 3:
                    out.setdefault(rec, []).append(v.strip())
    return out


def _stats(actual: pd.DataFrame, n_lines: int) -> dict:
    rec = actual["record_key"].notna()
    fail = actual["msg_type"].isin(FAILURE_TYPES)
    return {"lines": n_lines, "records": int(actual.loc[rec, "record_key"].nunique()),
            "failed_records": int(actual.loc[rec & fail, "record_key"].nunique()),
            "unresolved_keys": int(actual.loc[~rec & fail, ["target_table", "target_key"]].drop_duplicates().shape[0])}


def ingest_log(session: Any, tenant_id: str, log_id: str, data: bytes) -> dict:
    """Parse the uploaded log of ``load_logs.id``, resolve its keys against the export snapshot, store the actual
    Parquet and the counts. A failure marks the log ``failed`` with a plain reason; nothing is raised for a bad file."""
    log = session.execute(text(
        "SELECT run_id::text, export_id::text, filename, column_map, target_table FROM load_logs "
        "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"i": str(log_id), "t": str(tenant_id)}).first()
    if log is None:
        raise LookupError("no such load log")
    run_id = log[0]
    try:
        run = _run(session, tenant_id, run_id)
        dictionary = _dictionary(session, run)
        df = neutralise(parse_table(data, log[2]))
        index = snapshot_index(session, tenant_id, run_id, log[1], dictionary)
        actual = build_actual(df, dict(log[3] or {}), log[4], dictionary, index,
                              personal_values(index, dictionary) if index else None)
        import pyarrow as pa

        schema = pa.schema([(c, pa.int64() if c == "line_no" else pa.string()) for c in shadow_store.ACTUAL_COLUMNS])
        key, sha, _rows = shadow_store.write_actual(tenant_id, run_id, log_id, pa.Table.from_pandas(
            actual[list(shadow_store.ACTUAL_COLUMNS)], schema=schema, preserve_index=False))
        st = _stats(actual, len(df))
        cmap = dict(log[3] or {})
        first = last = None  # the log's own span, when a time column is mapped: the cutover runbook times loads from it
        if cmap.get("time") in df.columns:
            ts = pd.to_datetime(df[cmap["time"]], errors="coerce", utc=True).dropna()
            if len(ts):
                first, last = ts.min().to_pydatetime(), ts.max().to_pydatetime()
        session.execute(text(
            "UPDATE load_logs SET status = 'parsed', object_key = :k, sha256 = :h, lines = :l, records = :r, "
            "failed_records = :f, unresolved_keys = :u, error_detail = NULL, started_at = :a, finished_at = :b, "
            "export_id = COALESCE(export_id, CAST(:e AS uuid)) WHERE id = CAST(:i AS uuid)"),
            {"k": key, "h": sha, "l": st["lines"], "r": st["records"], "f": st["failed_records"],
             "u": st["unresolved_keys"], "e": index["export_id"] if index else None, "i": str(log_id),
             "a": first, "b": last})
        return {"status": "parsed", **st}
    except Exception as e:  # noqa: BLE001 - the reason is shown to the person who uploaded it
        logger.warning("load log %s not parsed: %s", log_id, e)
        session.execute(text("UPDATE load_logs SET status = 'failed', error_detail = :e WHERE id = CAST(:i AS uuid)"),
                        {"e": str(e)[:500], "i": str(log_id)})
        return {"status": "failed", "error": str(e)[:500]}


def _store_rows(session: Any, tenant_id: str, run_id: str, log_id: str, rows: pd.DataFrame, **cols: Any) -> None:
    import pyarrow as pa

    schema = pa.schema([(c, pa.int64() if c == "line_no" else pa.string()) for c in shadow_store.ACTUAL_COLUMNS])
    key, sha, _ = shadow_store.write_actual(tenant_id, run_id, log_id, pa.Table.from_pandas(
        rows[list(shadow_store.ACTUAL_COLUMNS)], schema=schema, preserve_index=False))
    st = _stats(rows, len(rows))
    session.execute(text(
        "UPDATE load_logs SET status = 'parsed', object_key = :k, sha256 = :h, lines = :l, records = :r, "
        "failed_records = :f, unresolved_keys = :u WHERE id = CAST(:i AS uuid)"),
        {"k": key, "h": sha, "l": st["lines"], "r": st["records"], "f": st["failed_records"],
         "u": st["unresolved_keys"], "i": str(log_id)})


def store_reconciliation_log(session: Any, tenant_id: str, run_id: str, reconciliation_id: str, export_id: str | None,
                             keys: dict) -> str | None:
    """Called by ``run_reconciliation`` with the ``keys_out`` that ``post_load.reconcile`` filled: each missing record
    of a comparable table is an actual failure with no message ('E'), each found record an actual success ('S').
    Returns the log id, or None when the flag is off."""
    from api.config import settings

    if not settings.shadow_load:
        return None
    parts = []
    for table, k in (keys or {}).items():
        miss = k.get("missing") or []
        parts.append(pd.DataFrame({"target_table": table, "target_key": [m[0] for m in miss],
                                   "record_key": [m[1] for m in miss], "msg_type": "E", "msg_class": "", "msg_no": "",
                                   "msg_text": "Record not found in the target extract."}))
        found = k.get("found") or []
        parts.append(pd.DataFrame({"target_table": table, "target_key": None, "record_key": found, "msg_type": "S",
                                   "msg_class": "", "msg_no": "", "msg_text": ""}))
    rows = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=[c for c in shadow_store.ACTUAL_COLUMNS if c != "line_no"])
    rows["line_no"] = range(1, len(rows) + 1)
    log_id = create_log(session, tenant_id, run_id, source="reconciliation", export_id=export_id,
                        column_map={"reconciliation_id": str(reconciliation_id)})
    _store_rows(session, tenant_id, run_id, log_id, rows)
    return log_id


def store_staging_log(session: Any, tenant_id: str, run_id: str, results: list[dict]) -> str | None:
    """The messages ``staging_load.load`` returned, as a log with source ``staging_load``. They carry a type and a
    text and no record key, so they give a count of messages, never a per-record comparison."""
    from api.config import settings

    msgs = [(r.get("table"), m) for r in results or [] for m in r.get("messages") or []]
    if not settings.shadow_load or not msgs:
        return None
    rows = pd.DataFrame({"target_table": [t or "" for t, _ in msgs], "target_key": None, "record_key": None,
                         "msg_type": [str(m.get("type") or "")[:1].upper() for _, m in msgs], "msg_class": "",
                         "msg_no": "", "msg_text": [str(m.get("message") or "")[:500] for _, m in msgs],
                         "line_no": range(1, len(msgs) + 1)})
    log_id = create_log(session, tenant_id, run_id, source="staging_load")
    _store_rows(session, tenant_id, run_id, log_id, rows)
    return log_id


# ── comparison ───────────────────────────────────────────────────────────────

def counts(con: Any, pred: str, act: str, load: pd.DataFrame, held: pd.DataFrame, inferred: bool) -> dict:
    """tp, fp, fn, tn and the per predictor and per message breakdown, over DuckDB views.

    ``pred`` is the predicted view, ``act`` the actual view (with ``log_id``), ``load`` and ``held`` frames with a
    ``record_key`` column (the export snapshot's SOURCE_RECORD). Failure: a type E or A message. Success: a record
    found by the reconciliation (type S), or with no log, and when ``inferred``, a load record with no failure.
    A predicted failure is a blocking prediction or SL-CT (``_BLOCK_SQL``), provisional ones included."""
    con.register("sh_load", load)
    con.register("sh_held", held)
    con.execute("CREATE OR REPLACE TEMP VIEW sh_l AS SELECT DISTINCT record_key FROM sh_load")
    con.execute(f"""CREATE OR REPLACE TEMP VIEW sh_f AS SELECT DISTINCT a.record_key FROM {act} a
                    JOIN sh_l USING (record_key) WHERE a.msg_type IN ('E', 'A')""")
    if inferred:
        con.execute("CREATE OR REPLACE TEMP VIEW sh_s AS SELECT record_key FROM sh_l "
                    "WHERE record_key NOT IN (SELECT record_key FROM sh_f)")
    else:
        con.execute(f"""CREATE OR REPLACE TEMP VIEW sh_s AS SELECT DISTINCT a.record_key FROM {act} a
                        JOIN sh_l USING (record_key) WHERE a.msg_type = 'S'
                        AND a.record_key NOT IN (SELECT record_key FROM sh_f)""")
    con.execute("CREATE OR REPLACE TEMP VIEW sh_sc AS SELECT record_key FROM sh_f UNION SELECT record_key FROM sh_s")
    con.execute(f"""CREATE OR REPLACE TEMP VIEW sh_p AS SELECT DISTINCT record_key FROM {pred}
                    WHERE {_BLOCK_SQL} AND record_key IN (SELECT record_key FROM sh_sc)""")
    q = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    tp = q("SELECT count(*) FROM sh_f WHERE record_key IN (SELECT record_key FROM sh_p)")
    fp = q("SELECT count(*) FROM sh_s WHERE record_key IN (SELECT record_key FROM sh_p)")
    fn = q("SELECT count(*) FROM sh_f WHERE record_key NOT IN (SELECT record_key FROM sh_p)")
    tn = q("SELECT count(*) FROM sh_s WHERE record_key NOT IN (SELECT record_key FROM sh_p)")
    scope = tp + fp + fn + tn
    by_pred = con.execute(f"""
        SELECT predictor, count(DISTINCT record_key) AS predicted,
               count(DISTINCT record_key) FILTER (WHERE record_key IN (SELECT record_key FROM sh_f)) AS confirmed
        FROM {pred} WHERE {_BLOCK_SQL} AND record_key IN (SELECT record_key FROM sh_sc)
        GROUP BY predictor ORDER BY predictor""").fetchall()
    msgs = con.execute(f"""
        SELECT a.msg_class, a.msg_no, CASE WHEN a.msg_class = '' AND a.msg_no = '' THEN a.msg_text ELSE '' END AS grp,
               any_value(a.msg_text) AS msg_text, count(DISTINCT a.record_key) AS records,
               count(DISTINCT a.record_key) FILTER (WHERE a.record_key IN (SELECT record_key FROM sh_p)) AS predicted,
               (array_agg(DISTINCT a.record_key ORDER BY a.record_key))[1:5] AS samples
        FROM {act} a JOIN sh_l USING (record_key) WHERE a.msg_type IN ('E', 'A')
        GROUP BY 1, 2, 3 ORDER BY records DESC, 1, 2""").fetchall()
    top: dict[Any, Any] = {}
    for cls, no, grp, pr, n in con.execute(f"""
            SELECT a.msg_class, a.msg_no, CASE WHEN a.msg_class = '' AND a.msg_no = '' THEN a.msg_text ELSE '' END,
                   p.predictor, count(DISTINCT a.record_key) FROM {act} a JOIN {pred} p USING (record_key)
            WHERE a.msg_type IN ('E', 'A') AND {_block('p')}
            GROUP BY 1, 2, 3, 4""").fetchall():
        if n > top.get((cls, no, grp), (None, 0))[1]:
            top[(cls, no, grp)] = (pr, n)
    by_msg = [{"msg_class": m[0], "msg_no": m[1], "text": m[3], "records": m[4], "predicted": m[5],
               "top_predictor": top.get((m[0], m[1], m[2]), (None, 0))[0], "samples": list(m[6] or [])} for m in msgs]
    held_pred = q(f"""SELECT count(DISTINCT p.record_key) FROM {pred} p WHERE {_block('p')}
                      AND p.record_key IN (SELECT record_key FROM sh_held) AND p.record_key NOT IN (SELECT record_key FROM sh_l)""")
    return {"scope_records": scope, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "match_rate": round((tp + tn) / scope, 6) if scope else None,
            "precision": round(tp / (tp + fp), 6) if tp + fp else None,
            "recall": round(tp / (tp + fn), 6) if tp + fn else None,
            "by_predictor": [{"predictor": p, "predicted": a, "confirmed": c, "precision": round(c / a, 4) if a else None}
                             for p, a, c in by_pred],
            "by_message": [{k: v for k, v in m.items() if k != "samples"} for m in by_msg[:200]],
            "unpredicted": [{k: m[k] for k in ("msg_class", "msg_no", "text", "records", "samples")}
                            for m in by_msg if m["predicted"] == 0][:50],
            "held_back_predicted": held_pred}


def _logs(session: Any, tenant_id: str, run_id: str, export_id: str | None) -> list[Any]:
    return session.execute(text(
        "SELECT id::text, source, column_map FROM load_logs WHERE tenant_id = CAST(:t AS uuid) "
        "AND run_id = CAST(:r AS uuid) AND status IN ('parsed', 'compared') AND object_key IS NOT NULL "
        "AND (CAST(:e AS uuid) IS NULL OR export_id IS NULL OR export_id = CAST(:e AS uuid)) ORDER BY created_at"),
        {"t": str(tenant_id), "r": str(run_id), "e": export_id}).fetchall()


def _prepared(session: Any, tenant_id: str, run_id: str, export_id: str | None) -> tuple:
    run = _run(session, tenant_id, run_id)
    if run is None or session.execute(text("SELECT 1 FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)"),
                                      {"r": str(run_id)}).first() is None:
        raise LookupError("This run has no shadow load.")
    logs = _logs(session, tenant_id, run_id, export_id)
    if not logs:
        raise ValueError("There is no load log and no finished reconciliation to compare with.")
    dictionary = _dictionary(session, run)
    index = snapshot_index(session, tenant_id, run_id, export_id, dictionary)
    if index is None:
        raise ValueError("The export kept no copy of the load file; export it again to compare a log with it.")
    return run, logs, dictionary, index


def _load_records(index: dict) -> pd.DataFrame:
    """Every SOURCE_RECORD the export carried (all of its load tables)."""
    parts = [f["SOURCE_RECORD"] for f in index["frames"].values() if "SOURCE_RECORD" in f.columns]
    return pd.DataFrame({"record_key": pd.Series(pd.unique(pd.concat(parts, ignore_index=True)) if parts else [],
                                                 dtype="string")})  # typed: an empty column would reach DuckDB as DOUBLE


def _actual_view(con: Any, tenant_id: str, run_id: str, logs: list[Any], index: dict) -> str:
    """The logs' rows, with any key that did not resolve at ingest resolved against the snapshot now."""
    import pyarrow as pa

    view = shadow_store.actual_view(con, tenant_id, run_id, [log[0] for log in logs])
    t = con.execute(f"SELECT * FROM {view}").fetch_arrow_table().to_pandas()
    miss = t["record_key"].isna() & t["target_key"].notna()
    for tab, g in t[miss].groupby("target_table"):
        if tab in index["load"]:
            m = index["load"][tab].drop_duplicates("_key").set_index("_key")["SOURCE_RECORD"]
            t.loc[g.index, "record_key"] = g["target_key"].map(m)
    con.register("shadow_actual_resolved", pa.Table.from_pandas(t, preserve_index=False))
    return "shadow_actual_resolved"


def compare(session: Any, tenant_id: str, run_id: str, export_id: str | None = None) -> dict:
    """Predicted against actual for one run (spec 5.6 steps 1 to 4 and 8; ``learn`` does 5 to 7). Raises LookupError
    for a run with no shadow load and ValueError when there is nothing to compare with; both are plain sentences."""
    from api.services import columnar

    run, logs, dictionary, index = _prepared(session, tenant_id, run_id, export_id)
    inferred = not any(log[1] == "reconciliation" for log in logs)
    load = _load_records(index)
    held = pd.DataFrame({"record_key": pd.Series(list(index["held"]), dtype="string")})
    with columnar.connect() as con:
        pred = shadow_store.predicted_view(con, tenant_id, run_id)
        act = _actual_view(con, tenant_id, run_id, logs, index)
        c = counts(con, pred, act, load, held, inferred)
    unresolved = session.execute(text(
        "SELECT COALESCE(sum(unresolved_keys), 0) FROM load_logs WHERE id = ANY(CAST(:ids AS uuid[]))"),
        {"ids": [log[0] for log in logs]}).scalar()
    recon = next((dict(log[2] or {}).get("reconciliation_id") for log in logs if log[1] == "reconciliation"), None)
    stage = session.execute(text("SELECT stage FROM migration_runs WHERE id = CAST(:r AS uuid)"), {"r": str(run_id)}).scalar()
    mid = session.execute(text(
        "INSERT INTO load_shadow_matches (tenant_id, run_id, export_id, stage, log_ids, reconciliation_id, successes, "
        "scope_records, tp, fp, fn, tn, match_rate, precision, recall, by_predictor, by_message, unpredicted, "
        "unresolved_keys, held_back_predicted) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), CAST(:e AS uuid), :st, "
        "CAST(:l AS uuid[]), CAST(:rc AS uuid), :su, :sc, :tp, :fp, :fn, :tn, :mr, :pr, :re, CAST(:bp AS jsonb), "
        "CAST(:bm AS jsonb), CAST(:un AS jsonb), :u, :h) RETURNING id::text"),
        {"t": str(tenant_id), "r": str(run_id), "e": index["export_id"], "st": stage, "l": [log[0] for log in logs],
         "rc": recon, "su": "inferred" if inferred else "measured", "sc": c["scope_records"], "tp": c["tp"],
         "fp": c["fp"], "fn": c["fn"], "tn": c["tn"], "mr": c["match_rate"], "pr": c["precision"], "re": c["recall"],
         "bp": json.dumps(c["by_predictor"]), "bm": json.dumps(c["by_message"]), "un": json.dumps(c["unpredicted"]),
         "u": int(unresolved or 0), "h": c["held_back_predicted"]}).scalar()
    session.execute(text("UPDATE load_logs SET status = 'compared' WHERE id = ANY(CAST(:ids AS uuid[]))"),
                    {"ids": [log[0] for log in logs]})
    try:
        from api.services.purge import write_audit_row

        write_audit_row(session, tenant_id, None, "shadow.compared", "migration_run", str(run_id),
                        {"match_id": mid, "match_rate": c["match_rate"], "scope_records": c["scope_records"],
                         "successes": "inferred" if inferred else "measured"})
    except Exception:  # noqa: BLE001 - the comparison stands without its audit line; the task log shows why
        logger.warning("shadow.compared audit row not written", exc_info=True)
    return {"match_id": mid, **c, "successes": "inferred" if inferred else "measured"}


# ── learning ─────────────────────────────────────────────────────────────────

def mine(frame: pd.DataFrame, failed: set[str], loaded: set[str], min_support: int, max_distinct: int
         ) -> tuple[str | None, list[tuple[str, int]]]:
    """The field of one load table whose values explain the most failed records of a message group: values carried by
    at least ``min_support`` failed records and by no loaded record. Ties go to the field name. A field with more than
    ``max_distinct`` distinct values is not mined. Counted, never estimated."""
    bad = frame[frame["SOURCE_RECORD"].isin(failed)]
    ok = frame[frame["SOURCE_RECORD"].isin(loaded)]
    best: tuple[int, str, list[tuple[str, int]]] | None = None
    for f in sorted(c for c in frame.columns if c not in ("SOURCE_RECORD", "SOURCE_TABLE")):
        if frame[f].nunique(dropna=True) > max_distinct:
            continue
        seen = set(ok[f].dropna().astype(str).str.strip())
        vc = bad[f].dropna().astype(str).str.strip().value_counts()
        vals = [(v, int(n)) for v, n in vc.items() if v and n >= min_support and v not in seen]
        covered = sum(n for _, n in vals)
        if vals and (best is None or covered > best[0]):
            best = (covered, f, vals)
    return (best[1], best[2]) if best else (None, [])


def _failure_sets(con: Any, act: str, index: dict) -> dict:
    """Failed and loaded record keys, and the failed records of each message group with their target table."""
    con.register("sh_loadl", _load_records(index))
    con.execute(f"""CREATE OR REPLACE TEMP VIEW sh_f AS SELECT DISTINCT a.record_key FROM {act} a
                    JOIN sh_loadl USING (record_key) WHERE a.msg_type IN ('E', 'A')""")
    rows = con.execute(f"""SELECT DISTINCT a.msg_class, a.msg_no, CASE WHEN a.msg_class = '' AND a.msg_no = '' THEN
        a.msg_text ELSE '' END, a.target_table, a.record_key, a.msg_text FROM {act} a
        JOIN sh_loadl USING (record_key) WHERE a.msg_type IN ('E', 'A')""").fetchall()
    failed = {r[4] for r in rows}
    groups: dict[tuple, dict] = {}
    for cls, no, grp, tab, rec, txt in rows:
        g = groups.setdefault((cls, no, grp), {"table": tab, "records": set(), "text": txt})
        g["records"].add(rec)
    return {"failed": failed, "groups": groups}


def learn(session: Any, tenant_id: str, match_id: str) -> dict:
    """Spec 5.6 steps 3 and 5 to 7 for one match: the per predictor statistics, the message maps, new learned rules
    from message groups no predictor covered, and the withdrawal of rules a loaded record contradicts. Idempotent per
    match: a match that already has ``learned`` set is not counted twice."""
    from api.config import settings
    from api.services import columnar
    from api.utils.pii_fields import is_pii_field

    m = session.execute(text(
        "SELECT run_id::text, export_id::text, log_ids::text[], successes, by_predictor, learned FROM load_shadow_matches "
        "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"i": str(match_id), "t": str(tenant_id)}).first()
    if m is None:
        raise LookupError("no such comparison")
    if m[5]:
        return dict(m[5])
    run_id = m[0]
    run = _run(session, tenant_id, run_id)
    dictionary = _dictionary(session, run)
    index = snapshot_index(session, tenant_id, run_id, m[1], dictionary)
    sys_id = session.execute(text("SELECT target_system_id::text FROM load_shadow_runs WHERE run_id = CAST(:r AS uuid)"),
                             {"r": run_id}).scalar()
    t = str(tenant_id)
    for p in m[4] or []:
        session.execute(text(
            "INSERT INTO load_predictor_stats (tenant_id, target_system_id, predictor, predicted, confirmed, matches) "
            "VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :p, :a, :c, 1) ON CONFLICT ON CONSTRAINT uq_load_predictor_stats "
            "DO UPDATE SET predicted = load_predictor_stats.predicted + EXCLUDED.predicted, "
            "confirmed = load_predictor_stats.confirmed + EXCLUDED.confirmed, "
            "matches = load_predictor_stats.matches + 1, updated_at = now()"),
            {"t": t, "s": sys_id, "p": p["predictor"], "a": p["predicted"], "c": p["confirmed"]})
    out = {"message_maps": 0, "rules_added": 0, "rules_withdrawn": 0}
    if index is None:
        session.execute(text("UPDATE load_shadow_matches SET learned = CAST(:l AS jsonb) WHERE id = CAST(:i AS uuid)"),
                        {"l": json.dumps(out), "i": str(match_id)})
        return out
    logs: list[Any] = [(i, "", {}) for i in m[2]]
    with columnar.connect() as con:
        pred = shadow_store.predicted_view(con, tenant_id, run_id)
        act = _actual_view(con, tenant_id, run_id, logs, index)
        fs = _failure_sets(con, act, index)
        out["message_maps"] = _message_maps(session, con, tenant_id, pred, act, sys_id, str(match_id))
        predicted = {r[0] for r in con.execute(
            f"SELECT DISTINCT record_key FROM {pred} WHERE {_BLOCK_SQL}").fetchall()}
    loaded = set(_load_records(index)["record_key"]) - fs["failed"]
    key = _tenant_key(session, t)
    for (cls, no, _grp), g in fs["groups"].items():
        if len(g["records"]) < settings.shadow_learn_min_support or g["records"] & predicted:
            continue
        frame = index["frames"].get(g["table"])
        if frame is None:
            continue
        field, vals = mine(frame, g["records"], loaded, settings.shadow_learn_min_support,
                           settings.shadow_learn_max_distinct)
        for v, n in vals:
            r = session.execute(text(
                "INSERT INTO load_learned_rules (tenant_id, target_system_id, target_table, target_field, value_digest, "
                "value_shown, msg_class, msg_no, msg_text, support, status, first_match_id, last_match_id) "
                "VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :tt, :tf, :d, :v, :c, :n, :x, :su, 'active', "
                "CAST(:m AS uuid), CAST(:m AS uuid)) ON CONFLICT ON CONSTRAINT uq_load_learned_rules DO UPDATE SET "
                "support = EXCLUDED.support, last_match_id = EXCLUDED.last_match_id, updated_at = now(), "
                "status = CASE WHEN load_learned_rules.status = 'dismissed' THEN 'dismissed' ELSE 'active' END "
                "RETURNING (xmax = 0)"),
                {"t": t, "s": sys_id, "tt": g["table"], "tf": field, "d": sp.digest_bytes(key, v),
                 "v": None if is_pii_field(f"{g['table']}.{field}") else v, "c": cls, "n": no,
                 "x": (g["text"] or "")[:500], "su": n, "m": str(match_id)}).scalar()
            out["rules_added"] += 1 if r else 0
    out["rules_withdrawn"] = _withdraw(session, t, sys_id, index["frames"], loaded, key, str(match_id))
    session.execute(text("UPDATE load_shadow_matches SET learned = CAST(:l AS jsonb) WHERE id = CAST(:i AS uuid)"),
                    {"l": json.dumps(out), "i": str(match_id)})
    return out


def _tenant_key(session: Any, tenant_id: str) -> bytes:
    from api.services import ledger

    return ledger.tenant_key(session, tenant_id)


def _message_maps(session: Any, con: Any, tenant_id: str, pred: str, act: str, sys_id: str | None, match_id: str) -> int:
    """Step 5: per (predictor, table, field), the messages its confirmed failures carried. Classes and numbers are
    read from the log; a record's failure with no class and number teaches nothing."""
    rows = con.execute(f"""
        WITH conf AS (SELECT DISTINCT p.predictor, p.target_table, p.target_field, p.record_key FROM {pred} p
                      WHERE {_block('p')}
                      AND p.record_key IN (SELECT record_key FROM sh_f))
        SELECT c.predictor, c.target_table, c.target_field, a.msg_class, a.msg_no, any_value(a.msg_text),
               count(DISTINCT c.record_key), (SELECT count(DISTINCT c2.record_key) FROM conf c2
                 WHERE c2.predictor = c.predictor AND c2.target_table = c.target_table
                 AND c2.target_field = c.target_field)
        FROM conf c JOIN {act} a ON a.record_key = c.record_key
        WHERE a.msg_type IN ('E', 'A') AND a.msg_class <> '' AND a.msg_no <> ''
        GROUP BY 1, 2, 3, 4, 5""").fetchall()
    seen: set[tuple] = set()
    for p, tt, tf, cls, no, txt, support, of in rows:
        if (p, tt, tf) not in seen:
            seen.add((p, tt, tf))
            session.execute(text(
                "UPDATE load_message_map SET of = of + :o WHERE tenant_id = CAST(:t AS uuid) "
                "AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid) AND predictor = :p AND target_table = :tt "
                "AND target_field = :tf"), {"o": of, "t": tenant_id, "s": sys_id, "p": p, "tt": tt, "tf": tf})
        session.execute(text(
            "INSERT INTO load_message_map (tenant_id, target_system_id, predictor, target_table, target_field, "
            "msg_class, msg_no, msg_text, support, of, last_match_id) VALUES (CAST(:t AS uuid), CAST(:s AS uuid), :p, "
            ":tt, :tf, :c, :n, :x, :su, GREATEST(:o, COALESCE((SELECT max(of) FROM load_message_map WHERE "
            "tenant_id = CAST(:t AS uuid) AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid) AND predictor = :p "
            "AND target_table = :tt AND target_field = :tf), 0)), CAST(:m AS uuid)) "
            "ON CONFLICT ON CONSTRAINT uq_load_message_map DO UPDATE SET support = load_message_map.support + "
            "EXCLUDED.support, msg_text = EXCLUDED.msg_text, last_match_id = EXCLUDED.last_match_id, updated_at = now()"),
            {"t": tenant_id, "s": sys_id, "p": p, "tt": tt, "tf": tf, "c": cls, "n": no, "x": (txt or "")[:500],
             "su": support, "o": of, "m": match_id})
    return len(rows)


def _withdraw(session: Any, tenant_id: str, sys_id: str | None, frames: dict, loaded: set[str], key: bytes,
              match_id: str) -> int:
    """Step 7: an active rule whose value a loaded record carries is withdrawn (and ``contradicted`` counts them)."""
    n = 0
    for r in session.execute(text(
            "SELECT id::text, target_table, target_field, value_digest FROM load_learned_rules WHERE "
            "tenant_id = CAST(:t AS uuid) AND target_system_id IS NOT DISTINCT FROM CAST(:s AS uuid) "
            "AND status = 'active' AND last_match_id IS DISTINCT FROM CAST(:m AS uuid)"),
            {"t": tenant_id, "s": sys_id, "m": match_id}).fetchall():
        df = frames.get(r[1])
        if df is None or r[2] not in df.columns:
            continue
        col = df.loc[df["SOURCE_RECORD"].isin(loaded), r[2]].dropna().astype(str).str.strip()
        hit = int((col.map(lambda v: sp.digest_bytes(key, v) == bytes(r[3])) if len(col) else col).sum())
        if hit:
            session.execute(text("UPDATE load_learned_rules SET contradicted = contradicted + :h, status = 'withdrawn', "
                                 "last_match_id = CAST(:m AS uuid), updated_at = now() WHERE id = CAST(:i AS uuid)"),
                            {"h": hit, "m": match_id, "i": r[0]})
            n += 1
    return n


def erase_subject(session: Any, tenant_id: str, run_id: str, record_keys: set[str]) -> int:
    """Remove a data subject's record keys from the run's predicted and actual files (spec 5.4) and refresh the stored
    hashes. Returns the rows removed."""
    n = shadow_store.erase_keys(tenant_id, run_id, record_keys)
    if n:
        key = shadow_store.predicted_key(tenant_id, run_id)
        session.execute(text("UPDATE load_shadow_runs SET sha256 = :h WHERE run_id = CAST(:r AS uuid)"),
                        {"h": shadow_store.sha256_of(key) or "", "r": str(run_id)})
        for lid, okey in session.execute(text(
                "SELECT id::text, object_key FROM load_logs WHERE run_id = CAST(:r AS uuid) AND object_key IS NOT NULL"),
                {"r": str(run_id)}).fetchall():
            session.execute(text("UPDATE load_logs SET sha256 = :h WHERE id = CAST(:i AS uuid)"),
                            {"h": shadow_store.sha256_of(okey) or "", "i": lid})
    return n
