#!/usr/bin/env python3
"""Read-only proof that the Phase 2 DuckDB readers bind and run against one stored version.

Stored tables hold their columns as ``TABLE.FIELD`` (``MAKT.SPRAS``); delta sets and change documents hold plain
field names. A reader written against the wrong form fails with DuckDB's binder error on real data and passes on a
fixture. This script runs each reader's own SQL (the service functions, not a copy) against a sealed version and
prints PASS, FAIL or SKIP per reader. Exit 0 only when nothing failed.

Nothing is written:
  * Postgres: every transaction of the session is READ ONLY and is rolled back; a write raises.
  * Object store: ``storage.upload_file`` and ``delete_file`` are replaced by a function that raises.
  * DuckDB: in memory, in this process. Readers create temporary views and tables there; they vanish on exit.
  * SAP: never contacted.

Usage (inside the worker container, which holds the database and object store settings):
    python verify_phase2_on_snapshot.py --tenant <tenant uuid> --version <analysis version uuid>
    python verify_phase2_on_snapshot.py --tenant <uuid> --version <uuid> --evidence-run <process evidence run uuid>

Without ``--evidence-run`` the newest finished evidence run of the version's system is used, if there is one.
``--max-tables`` (default 25) bounds the per-table probes; the readers named for one object are always run.
"""
from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path

for p in (os.getcwd(), str(Path(__file__).resolve().parents[1])):
    if p not in sys.path:
        sys.path.insert(0, p)

from sqlalchemy import text  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


class Skip(Exception):
    pass


def check(name: str):
    def wrap(fn):
        def run(*a, **k):
            try:
                detail = fn(*a, **k)
                RESULTS.append((name, "PASS", str(detail or "")))
            except Skip as e:
                RESULTS.append((name, "SKIP", str(e)))
            except Exception as e:  # noqa: BLE001 - every failure is a line of the report
                RESULTS.append((name, "FAIL", f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"))
                if os.environ.get("VERIFY_TRACE"):
                    traceback.print_exc()
        return run
    return wrap


def _refuse_write(*_a, **_k):
    raise RuntimeError("verify_phase2_on_snapshot is read-only: an object store write was attempted")


def read_only(session):
    """Every transaction of the session starts READ ONLY, so Postgres itself refuses a write."""
    from sqlalchemy import event

    event.listen(session, "after_begin", lambda _s, _tx, con: con.exec_driver_sql("SET TRANSACTION READ ONLY"))
    return session


def _explain(con, sql: str) -> None:
    """Binds and plans the statement (every column is resolved) without scanning the table."""
    con.execute("EXPLAIN " + sql)


# ── the version's own tables ─────────────────────────────────────────────────────────────────────────────────────

@check("columnar.table_view: stored column naming")
def stored_naming(s, t, v, sealed, limit):
    from api.services import columnar

    odd, seen = [], 0
    with columnar.connect(memory_mb=256, threads=1) as con:
        for table in sealed[:limit]:
            view = columnar.table_view(con, s, t, v, table, view=f"n_{seen}")
            cols = [d[0] for d in con.execute(f'SELECT * FROM "{view}" LIMIT 0').description]
            seen += 1
            if cols and not all("." in c for c in cols):
                odd.append(table)
    return f"{seen} tables opened; {len(odd)} hold a column without a TABLE. prefix{': ' + ', '.join(odd[:10]) if odd else ''}"


@check("attr_extraction: targets, texts and gaps (deterministic stages)")
def attr(s, t, v, sealed, module):
    from api.services import attr_extraction as svc
    from api.services import columnar

    with columnar.connect() as con:
        try:
            tgts = svc.targets(con, s, t, v, module)
        except svc.MissingTables as e:
            raise Skip(f"classification tables not sealed in this version: {e}") from None
        svc._pairs(con, tgts)
        texts = con.execute("SELECT count(*) FROM attr_texts").fetchone()[0]
        langs = con.execute("SELECT language, count(*) FROM attr_texts WHERE source = 'MAKT.MAKTX' GROUP BY 1 ORDER BY 2 DESC").fetchall()
        objs = con.execute("SELECT count(DISTINCT object_key) FROM attr_cls_obj").fetchone()[0]
        gaps = con.execute("SELECT count(*) FROM attr_pairs WHERE existing IS NULL").fetchone()[0]
        _explain(con, "SELECT t.source, t.text FROM attr_texts t WHERE t.object_key IN (SELECT object_key FROM attr_pairs)")
    chars = sum(1 for x in tgts if x["kind"] == "characteristic")
    if not texts:
        raise RuntimeError(f"no text was read (languages asked: {svc._languages(s, t)}); MAKT rows by language: {langs}")
    return f"{chars} expected characteristics, {objs} classified objects, {texts} texts {dict(langs)}, {gaps} gaps"


@check("normalisation: MAKT descriptions by language")
def maktx(s, t, v, sealed):
    from api.services import columnar, normalisation

    if "MAKT" not in sealed:
        raise Skip("MAKT is not sealed in this version")
    n = normalisation._maktx_rows(s, t, v, "E", 1, count_only=True)
    with columnar.connect(memory_mb=256, threads=1) as con:
        view = columnar.table_view(con, s, t, v, "MAKT", view="makt")
        by = con.execute(f'SELECT "MAKT.SPRAS", count(*) FROM "{view}" GROUP BY 1 ORDER BY 2 DESC').fetchall()
    if not n:
        raise RuntimeError(f"no MAKT row has SPRAS = 'E'; stored language keys: {by}")
    return f"{n} rows with SPRAS = 'E'; stored language keys: {dict(by)}"


@check("readiness_forecast: organisational units")
def org_units(s, t, v, sealed):
    from api.services import readiness_forecast as rf
    from api.services.migration.load_plan import OWNED_TABLES

    mods = [m for m, tabs in OWNED_TABLES.items() if tabs and tabs[0] in sealed and rf.anchor_fields(m)]
    if not mods:
        raise Skip("no module's anchor table is sealed in this version")
    rf._run_and_records = lambda *_a: (v, 0)  # in this process only: read this version, not the wave's newest run
    out = []
    for m in mods:
        units = rf.org_units_of(s, t, None, m)
        if not units:
            raise RuntimeError(f"{m}: no organisational unit and no anchor was read")
        out.append(f"{m}: {len(units)} units")
    return "; ".join(out)


@check("record_contracts: full_rows, changed_rows, schema_drift")
def contracts(s, t, v, sealed, keyed, has_delta):
    from api.services import columnar, record_contracts as rc

    if not keyed:
        raise Skip("no sealed table has dictionary keys")
    table, keys = keyed[0]
    with columnar.connect(memory_mb=512) as con:
        first = next(iter(rc.full_rows(con, s, t, v, table, [f"{table}.{k}" for k in keys], keys, batch_rows=100)), None)
        if first is None or "record_key" not in first.columns:
            raise RuntimeError(f"full_rows of {table} gave no frame")
        changed = "no delta set"
        if table in has_delta:
            got = next(iter(rc.changed_rows(con, s, t, v, table, [f"{table}.{k}" for k in keys], batch_rows=100)), None)
            changed = "changed_rows bound" + ("" if got is not None else " (no inserted or updated record)")
    drift = rc.schema_drift(s, t, v, [x for x, _ in keyed])
    return f"{table}: full_rows bound, {changed}; schema drift on {len(drift)} tables"


@check("delta_extraction: columnar comparison side query")
def delta_side(s, t, v, keyed, limit):
    from api.services import columnar, delta_extraction as de

    if not keyed:
        raise Skip("no sealed table has dictionary keys")
    n, no_key = 0, []
    with columnar.connect(memory_mb=256, threads=1) as con:
        for table, keys in keyed[:limit]:
            columnar.table_view(con, s, t, v, table, view="d_base")
            have = {d[0] for d in con.execute('SELECT * FROM "d_base" LIMIT 0').description}
            q = [f"{table}.{k}" for k in keys]
            if not set(q) <= have:  # the reader itself answers "a key column is missing" and does not compare
                no_key.append(table)
                continue
            _explain(con, de._side_sql("d_base", q, sorted(have - set(q)), have))
            n += 1
    if not n:
        raise RuntimeError(f"no table holds its key columns as TABLE.FIELD: {no_key[:10]}")
    return f"{n} tables planned{'; a key field was not extracted for ' + ', '.join(no_key[:10]) if no_key else ''}"


@check("columnar.record_across and delta_page")
def record_reads(s, t, v, keyed, has_delta):
    from api.services import columnar

    if not keyed:
        raise Skip("no sealed table has dictionary keys")
    table, keys = keyed[0]
    got = columnar.record_across(s, t, [v], table, {k: "\x00none" for k in keys}, list(keys))
    if got[0]["found"]:
        raise RuntimeError("a record matched a key that cannot exist")
    page = f"; delta_page of {sorted(has_delta)[0]}: {len(columnar.delta_page(s, t, v, sorted(has_delta)[0], op=None, limit=5, after=None))} rows" if has_delta else "; no delta set"
    return f"{table} bound{page}"


@check("source_guard: delta hits, CDHDR and CDPOS")
def guard(s, t, v, has_delta, has_docs):
    from api.services import columnar, source_guard as sg

    if not has_delta and not has_docs:
        raise Skip("this version has no delta set and no change documents (a full extraction)")
    probe = [{"ledger_id": "probe", "cls": "MATERIAL", "objid": "\x00none", "since": "00000000000000"}]
    out = []
    with columnar.connect(memory_mb=256) as con:
        for table in sorted(has_delta)[:5]:
            view = columnar.table_view(con, s, t, v, table, kind="delta", view="g_delta")
            cols = sg._columns(con, view)
            if not {"record_key", "op"} <= cols:
                raise RuntimeError(f"delta set of {table} lacks record_key or op: {sorted(cols)}")
            out.append(f"delta {table} ok")
        if "CDHDR" in has_docs:
            sg._change_docs(con, columnar, s, t, v, probe)
            if not {"OBJECTCLAS", "OBJECTID", "UDATE"} <= sg._columns(con, "cdhdr"):
                raise RuntimeError(f"CDHDR lacks the plain columns the guard reads: {sorted(sg._columns(con, 'cdhdr'))[:12]}")
            out.append("CDHDR ok")
            if "CDPOS" in has_docs:
                sg._positions(con, columnar, s, t, v, probe)
                if not {"OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "FNAME"} <= sg._columns(con, "cdpos"):
                    raise RuntimeError("CDPOS lacks the plain columns the guard reads")
                out.append("CDPOS ok")
    return ", ".join(out)


@check("key_forecast: key and group columns")
def keys_forecast(s, t, v, sealed):
    from api.services import columnar, key_forecast as kf
    from api.services.golden_keys import KEY_OBJECTS

    mine = [ko for ko in KEY_OBJECTS.values() if ko.table in sealed]
    if not mine:
        raise Skip("no key object's table is sealed in this version")
    out = []
    with columnar.connect(memory_mb=256, threads=1) as con:
        for ko in mine:
            side, _missing = kf._open_side(con, s, t, {"system_id": "probe", "version_id": v}, "p", [ko.table, *ko.segments])
            if not side.has(ko.table, ko.key):
                raise RuntimeError(f"{ko.object}: {ko.table}.{ko.key} is not a stored column")
            _explain(con, f'SELECT "{ko.table}.{ko.key}" FROM "{side.views[ko.table]}"')
            for seg, fields in ko.segments.items():
                if seg in side.views and not side.has(seg, *fields):
                    raise RuntimeError(f"{ko.object}: segment {seg} lacks {fields}")
            out.append(ko.object + ("" if side.has(ko.table, ko.group) else " (no group column)"))
    return ", ".join(out)


# ── Postgres readers of the rule and decision layers ─────────────────────────────────────────────────────────────
# Each runs only the read part of its service (measure, evaluate and carry_forward also write), under a statement
# timeout, and rolls back at the end so the next check starts a fresh READ ONLY transaction.

def _bounded(s) -> None:
    s.execute(text("SET LOCAL statement_timeout = '120s'"))


@check("rule_precision: standing decisions, review queue and open issues (the measure reads)")
def precision_reads(s, t):
    from api.services import ledger, rule_identity, rule_precision as rp

    try:
        _bounded(s)
        pol = rp.policy(s, t)
        p = {"t": t, "ids": None, "cap": int(pol["bulk_cap"]), "active": list(ledger.ACTIVE)}
        standing = s.execute(text(rp._STANDING), p).fetchall()
        queue = s.execute(text(rp._QUEUE_REAL), p).fetchall()
        s.execute(text("EXPLAIN " + rp._OPEN), p)  # ~millions of open issues: bound and plan, do not scan
        cur = rule_identity.current(s, t)
        evs = rp.all_evidence(s, t, pol)
    finally:
        s.rollback()
    return (f"{len(standing)} rule revisions with standing decisions, {len(queue)} with confirmed queue items, "
            f"open-issue query planned; {len(cur)} current revisions, {len(evs)} rules with stored evidence, "
            f"floor {pol['floor']}")


@check("rule_pack: layers, overrides and one rule's layer view")
def layers(s, t):
    from api.services import rule_pack
    from checks.lifecycle import shipped_rules

    try:
        _bounded(s)
        ls = rule_pack.layers_list(s, t)
        ov = rule_pack.overrides(s, t)
        rid = next(iter(sorted(shipped_rules())), None)
        if rid is None:
            raise Skip("no shipped rule to resolve")
        view = rule_pack.rule_layers(s, t, rid)
    finally:
        s.rollback()
    return f"{len(ls)} layers, {len(ov)} overrides; {rid}: can_layer={view['can_layer']}, {len(view['regions'])} regions, {len(view['countries'])} countries"


@check("ledger_carry: what carry-forward would classify for this version (read part)")
def carry(s, t, v):
    from api.services import ledger_carry as lc

    try:
        _bounded(s)
        scope = s.execute(text("SELECT COALESCE(metadata->>'system_id', 'upload') FROM analysis_versions "
                               "WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"v": v, "t": t}).scalar()
        if not scope:
            raise Skip("the version has no analysis_versions row")
        # CREATE TABLE AS is refused in a READ ONLY transaction, even for a temporary table: run its SELECT instead
        select = lc._SQL_CLASSIFY.split("ON COMMIT DROP AS", 1)[1]
        counts = dict(s.execute(text(f"SELECT kind, count(*) FROM ({select}) c GROUP BY kind"),
                                {"tid": t, "vid": v, "scope": scope}).fetchall())
    finally:
        s.rollback()
    return f"scope {scope}: {counts or 'nothing to carry (no standing decision meets a failing record)'}"


# ── the process evidence snapshot ────────────────────────────────────────────────────────────────────────────────

def _evidence_run(s, t, v, run_id):
    from api.services import process_evidence as pe

    if run_id:
        run = pe.get_run(s, t, run_id)
        if run is None:
            raise SystemExit(f"evidence run {run_id} not found for this tenant")
        return run
    system = s.execute(text("SELECT metadata->>'system_id' FROM analysis_versions WHERE id = CAST(:v AS uuid) "
                            "AND tenant_id = CAST(:t AS uuid)"), {"v": v, "t": t}).scalar()
    return pe.current(s, t, system) if system else None


@check("blast and proven_cost: open document totals")
def blast_totals(s, run):
    from datetime import date

    from api.services import blast, columnar

    views_of = getattr(blast, "evidence_views", None) or (lambda con, s_, r, tabs: blast._pe().views(con, s_, r, tabs))
    stype = blast._system_type(s, str(run["system_id"]))
    done, not_read = 0, 0
    with columnar.connect(memory_mb=256, threads=1) as con:
        for e in blast.catalogue(stype):
            views = views_of(con, s, run, [*e["tables"], *e["amount_tables"]])
            if any(tab not in views for tab in e["tables"]):
                not_read += 1
                continue
            amount = bool(e.get("amount")) and all(tab in views for tab in e["amount_tables"])
            for sql in blast.totals_sql(e, views, amount=amount, window_end=date.today()):
                if sql:
                    _explain(con, sql)
            done += 1
    if not done:
        raise Skip(f"no catalogue entry has its tables in the evidence snapshot ({not_read} not read)")
    return f"{done} catalogue entries planned, {not_read} without their tables"


@check("process_evidence.docflow: document flow edges")
def docflow_edges(s, run):
    from api.services import columnar, process_evidence as pe
    from api.services.process_evidence import docflow
    from sap.extraction_plan import evidence_flow

    tables = sorted({x for e in evidence_flow() for x in (e["from"], e["to"])})
    with columnar.connect(memory_mb=256, threads=1) as con:
        views = pe.views(con, s, run, tables)
        sql = docflow.edges_sql(views)
        if sql is None:
            raise Skip("no document flow table pair was read")
        _explain(con, sql)
    return f"{len(views)} of {len(tables)} tables read"


@check("value_behaviour: field profiles")
def value_profiles(s, run):
    from api.services import columnar, process_evidence as pe, value_behaviour as vb

    tables = sorted({f["table"] for f in vb.FIELDS} | {f["header"] for f in vb.FIELDS if f.get("header")})
    done = 0
    with columnar.connect(memory_mb=256, threads=1) as con:
        views = pe.views(con, s, run, tables)
        have = {tab: vb._cols(con, view) for tab, view in views.items()}
        for spec in vb.FIELDS:
            built = vb._base_sql(spec, views, have)
            if built:
                _explain(con, built[0])
                done += 1
    if not done:
        raise Skip("no profiled field's table was read")
    return f"{done} of {len(vb.FIELDS)} field profiles planned"


@check("fix_mining, field_actions, field_usage: change documents and master tables")
def change_docs(s, run, t):
    from api.services import columnar, process_evidence as pe, pruning
    from api.services.process_discovery.field_actions import ref, view_columns

    out = []
    with columnar.connect(memory_mb=256, threads=1) as con:
        views = pe.views(con, s, run, ["CDHDR", "CDPOS", "USR02"])
        if "CDHDR" in views and "CDPOS" in views:
            h, p = view_columns(con, views["CDHDR"]), view_columns(con, views["CDPOS"])
            hs = ", ".join(ref(h, "CDHDR", n) for n in ("OBJECTCLAS", "OBJECTID", "CHANGENR", "USERNAME", "UDATE"))
            ps = ", ".join(ref(p, "CDPOS", n) for n in ("OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND"))
            _explain(con, f'SELECT {hs} FROM "{views["CDHDR"]}"')
            _explain(con, f'SELECT {ps} FROM "{views["CDPOS"]}"')
            out.append("CDHDR and CDPOS bound")
        else:
            out.append("change documents not read")
        masters = 0
        for spec in pruning.OBJECTS.values():
            for part in [spec["record"], *spec["extensions"]]:
                cols = [*part["key"], part["flag"]]
                got = pe.master_view(con, s, t, str(run["system_id"]), part["table"], cols)
                if got:
                    _explain(con, f'SELECT {", ".join(pruning._c(part["table"], c) for c in part["key"])} FROM "{got[0]}"')
                    masters += 1
        out.append(f"{masters} master tables of the dormant-record check bound")
    return "; ".join(out)


# ── main ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--evidence-run")
    ap.add_argument("--module", default="material_master", help="object of the attribute extraction probe")
    ap.add_argument("--max-tables", type=int, default=25)
    a = ap.parse_args()
    t, v = a.tenant, a.version

    from api.services import snapshot_store, storage
    from sap.ddic import get_dictionary
    from workers.db import get_sync_engine, tenant_session

    storage.upload_file = _refuse_write
    if hasattr(storage, "delete_file"):
        storage.delete_file = _refuse_write

    s = read_only(tenant_session(get_sync_engine(), t))
    try:
        man = snapshot_store.manifest(s, t, v)
        if not man:
            print(f"version {v} has no sealed manifest for tenant {t}: nothing to verify", file=sys.stderr)
            return 2
        sealed = sorted(snapshot_store.current_objects(s, t, v, "table"), key=lambda x: (x not in ("MARA", "MAKT", "KNA1", "LFA1"), x))
        has_delta = set(snapshot_store.current_objects(s, t, v, "delta"))
        has_docs = set(snapshot_store.current_objects(s, t, v, "changedocs"))
        dd = get_dictionary("ecc6")
        keyed = []
        for table in sealed:
            try:
                ks = [k for k in dd.keys(table) if k != "MANDT"]
            except Exception:  # noqa: BLE001 - not an SAP table of this dictionary
                ks = []
            if ks:
                keyed.append((table, ks))
        print(f"tenant {t}\nversion {v}: {len(sealed)} tables, {len(has_delta)} delta sets, change documents: {sorted(has_docs) or 'none'}"
              f"{' (purged)' if man.get('purged') else ''}\n")

        stored_naming(s, t, v, sealed, a.max_tables)
        maktx(s, t, v, sealed)
        attr(s, t, v, sealed, a.module)
        org_units(s, t, v, sealed)
        contracts(s, t, v, sealed, keyed, has_delta)
        delta_side(s, t, v, keyed, a.max_tables)
        record_reads(s, t, v, keyed, has_delta)
        guard(s, t, v, has_delta, has_docs)
        keys_forecast(s, t, v, sealed)
        precision_reads(s, t)
        layers(s, t)
        carry(s, t, v)

        run = _evidence_run(s, t, v, a.evidence_run)
        if run is None:
            for name in ("blast and proven_cost", "process_evidence.docflow", "value_behaviour", "fix_mining, field_actions, field_usage"):
                RESULTS.append((name, "SKIP", "no finished process evidence run for this system"))
        else:
            print(f"evidence run {run['id']} (version {run['version_id']}, {run['status']})\n")
            blast_totals(s, run)
            docflow_edges(s, run)
            value_profiles(s, run)
            change_docs(s, run, t)
    finally:
        s.rollback()
        s.close()

    width = max(len(n) for n, _, _ in RESULTS)
    for name, status, detail in RESULTS:
        print(f"{status:4}  {name:<{width}}  {detail}")
    failed = sum(1 for _, st, _ in RESULTS if st == "FAIL")
    print(f"\n{sum(1 for _, st, _ in RESULTS if st == 'PASS')} passed, {failed} failed, "
          f"{sum(1 for _, st, _ in RESULTS if st == 'SKIP')} skipped. Nothing was written.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
