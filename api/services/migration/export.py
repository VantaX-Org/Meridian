"""Build target load files from transfer-ready source records.

One sheet / CSV per target table, columns named exactly as the target fields,
values after steward value mapping, plus SOURCE_RECORD (the source key) for
traceability. Only records with no blocking (critical/high) gap are included.
"""

from __future__ import annotations

import io
import zipfile
from typing import Optional

import pandas as pd

from checks.base import record_keys
from checks.frames import TableFrames
from sap.ddic import Dictionary

from api.services.branded_xlsx import guard_frame, strip_illegal_chars_frame

from .engine import Mapping, follow_map


def build_load_tables(frames: TableFrames, module_tables: dict[str, list[str]], mappings: dict[str, list[Mapping]],
                      value_maps: dict[str, dict[str, dict[str, str]]], blocked: dict[str, set[str]],
                      target_dict: Optional[Dictionary] = None,
                      held_back: Optional[dict[str, pd.DataFrame]] = None) -> dict[str, pd.DataFrame]:
    """{target table: frame} for every module's ready records.

    ``held_back``, when given, is filled the same way with the records the blocking gaps kept out of the load,
    so post-load reconciliation can tell a held-back record that landed anyway."""
    out: dict[str, list[pd.DataFrame]] = {}
    held: dict[str, list[pd.DataFrame]] = {}
    for module, tables in module_tables.items():
        maps = [m for m in mappings.get(module, []) if m.target]
        vms = value_maps.get(module, {})
        for table in tables:
            df = frames.frames.get(table)
            if df is None or df.empty:
                continue
            keys = [f"{table}.{k}" for k in frames.dictionary.keys(table) if f"{table}.{k}" in df.columns]
            rk = record_keys(df, keys)
            ready = ~rk.isin(blocked.get(module, set()))
            for mask, sink in ((ready, out), (~ready, held)):
                if sink is held and held_back is None:
                    continue
                by_target: dict[str, pd.DataFrame] = {}
                for m in maps:
                    if m.source not in df.columns:
                        continue
                    t_table, t_field = m.target.split(".", 1)
                    frame = by_target.setdefault(t_table, pd.DataFrame({"SOURCE_RECORD": rk[mask]}))
                    vals = df.loc[mask, m.source].astype("string").str.strip()
                    if m.value_map:
                        vm = vms.get(m.target, {})
                        vals = vals.map(lambda v, vm=vm: vm.get(v) if isinstance(v, str) else v)
                    elif target_dict is not None:
                        tf = target_dict.field(t_table, t_field)
                        ref = None if tf is None else m.target if tf.key and m.target in vms else tf.check_ref
                        if ref in vms:
                            vals = follow_map(vals, vms[ref])
                    frame[t_field] = vals.values
                for t_table, frame in by_target.items():
                    sink.setdefault(t_table, []).append(frame)
    if held_back is not None:
        held_back.update({t: pd.concat(parts, ignore_index=True) for t, parts in held.items() if parts})
    return {t: pd.concat(parts, ignore_index=True) for t, parts in out.items() if parts}


def _plan_positions(modules: list[str], dictionary: Dictionary) -> tuple[dict[str, tuple[int, int, int, str]], int]:
    """{table: (object rank, table index, step, object)} from the load plan, and the number of planned objects."""
    from checks.runner import get_required_columns

    from .load_plan import build_plan

    def cols(m: str) -> set[str]:
        try:
            return get_required_columns(m)
        except Exception:  # a module without a rule pack reads nothing
            return set()

    objects = build_plan(modules, dictionary, cols).objects
    return ({t: (i, j, o.step, o.module) for i, o in enumerate(objects) for j, t in enumerate(o.tables)},
            len(objects))


def load_order(tables: dict, modules: list[str], dictionary: Dictionary) -> dict:
    """``tables`` in load order: by the step of the object that owns each target table in the load plan
    (load_plan.build_plan), then the object's table load order (EC_LOAD_ORDER for Employee Central). Tables no planned object owns come last, by name."""
    pos, n = _plan_positions(modules, dictionary)
    return dict(sorted(tables.items(), key=lambda kv: (*pos.get(kv[0], (n, 0))[:2], kv[0])))


LOAD_ORDER_TAB = "Load order"


def load_sequence(tables: list[str], modules: list[str], dictionary: Dictionary) -> pd.DataFrame:
    """The index sheet of a load file: one row per table in the order given (load_order), with its load step, the
    object that owns it, the SuccessFactors entities it holds, and the tables in the file it needs loaded first
    (its fields' check tables, and the cross-object edges of load_plan.SF_EDGES)."""
    from .load_plan import SF_EDGES

    pos, _ = _plan_positions(modules, dictionary)
    present = set(tables)
    needs: dict[str, set[str]] = {}
    for edge in SF_EDGES.values():
        for fld, table, _req, _why in edge:
            needs.setdefault(fld.split(".", 1)[0], set()).add(table)
    rows = []
    for i, name in enumerate(tables, start=1):
        t = dictionary.tables.get(name)
        fields = list(t.fields.values()) if t else []
        after = {(f.check_table or "").upper() for f in fields} | needs.get(name, set())
        rows.append({
            "Order": i, "Step": pos[name][2] if name in pos else "", "Object": pos[name][3] if name in pos else "",
            "Table": name, "Description": t.description if t else "",
            "Entities": ", ".join(sorted({(f.source or "").split(".", 1)[0] for f in fields if "." in (f.source or "")})),
            "Load after": ", ".join(sorted((after & present) - {name}))})
    df = pd.DataFrame(rows, columns=["Order", "Step", "Object", "Table", "Description", "Entities", "Load after"])
    return df if df["Entities"].astype(bool).any() else df.drop(columns="Entities")


def target_dictionary(session, run) -> Dictionary:
    """The dictionary of the run's destination system, or of its target release when no system is set."""
    from api.services.source_design import dictionary_for
    from sap.ddic import get_dictionary

    if run.dest_system_id:
        return dictionary_for(session, run.dest_system_id)
    # No destination system to look up. Every release dictionary carries the canonical SuccessFactors tables, so a
    # SuccessFactors run resolves its target tables here too.
    return get_dictionary(run.target_release or "s4hana")


def approved_fixes(s, modules: list[str], system_id: Optional[str]) -> list[dict]:
    """Every approved remediation proposal of these modules for the run's own source system, oldest approval first,
    so a later one wins. The workbook fill (cleansed) and the S/4 load files of ``load_run_tables`` both apply them. An item's scope is the source system its issue was found in ('upload' for an uploaded
    run), so a fix for customer 1000 in one system never lands in another system's workbook."""
    from sqlalchemy import text

    if not modules or not s.execute(text("SELECT to_regclass('remediation_items')")).scalar():
        return []
    rows = s.execute(text(
        "SELECT i.field, i.record_key, i.proposed_value, i.current_value FROM remediation_items i "
        "JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id "
        "WHERE b.status IN ('approved', 'awaiting_load', 'exported') AND i.field IS NOT NULL "
        "AND i.record_key IS NOT NULL AND i.proposed_value IS NOT NULL AND i.module = ANY(:mods) "
        "AND i.scope = :scope ORDER BY b.approved_at NULLS FIRST, i.id"),
        {"mods": list(modules), "scope": str(system_id) if system_id else "upload"}).fetchall()
    return [{"field": f, "record_key": k, "new_value": v, "expected": c or ""} for f, k, v, c in rows]


def load_run_tables(session, run, held_back: Optional[dict[str, pd.DataFrame]] = None,
                    ) -> tuple[dict[str, pd.DataFrame], Dictionary]:
    """The load files of one analysed migration run, and the target dictionary they are shaped by.

    Shared by the ``/export`` route and post-load reconciliation, so what was exported and what is compared
    against the target are the same records. ``session`` is a sync session with ``app.tenant_id`` set."""
    from sqlalchemy import text

    from api.services.source_design import dictionary_for
    from checks.field_status_rules import conversions_for
    from workers.dataset import load_dataset
    from workers.tasks.run_migration import load_mappings, load_value_maps, module_source_tables

    blocked: dict[str, set[str]] = {}
    for m, k in session.execute(text(
        "SELECT DISTINCT module, record_key FROM migration_gap_findings WHERE run_id = :rid "
        "AND severity IN ('critical', 'high') AND record_key IS NOT NULL"), {"rid": run.id}).fetchall():
        blocked.setdefault(m, set()).add(k)
    meta_row = session.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"),
                               {"v": run.source_version_id}).fetchone()
    meta = (meta_row[0] if meta_row else None) or {}
    target_type = run.target_release or session.execute(
        text("SELECT system_type FROM sap_systems WHERE id = :s"), {"s": run.dest_system_id}).scalar()
    frames, _, _, _ = load_dataset(meta["dataset_path"], dictionary_for(session, run.source_system_id), run.modules,
                                   conversions=conversions_for(session, run.source_system_id))
    # Approved remediation values go into the load file; without this the export carried the raw source value.
    fixes = approved_fixes(session, list(run.modules), run.source_system_id)
    if fixes:
        from api.services.fix_simulation import apply_fixes
        frames, _ = apply_fixes(frames, None, fixes)
    mtables = {m: module_source_tables(m, frames) for m in run.modules}
    maps = {m: load_mappings(session, m, target_type) for m in run.modules}
    vms = {m: load_value_maps(session, m, run.source_system_id, run.dest_system_id) for m in run.modules}
    target_dict = target_dictionary(session, run)
    tables = build_load_tables(frames, mtables, maps, vms, blocked, target_dict=target_dict, held_back=held_back)
    return load_order(tables, list(run.modules), target_dict), target_dict


LAYOUT_NOTE = ("Meridian layout, not SAP standard. Fill it to check your values against the rules; for a load "
               "file, upload the SAP Migration Cockpit template for this object and export from the run.")


def with_layout_note(tabs: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """A blank S/4 template (the Meridian Field List layout) with a Read me sheet first saying it is not the SAP
    Migration Cockpit template. The SuccessFactors layout (no Field List) is returned as it is."""
    if "Field List" not in tabs:
        return tabs
    return {"Read me": pd.DataFrame({"Note": [LAYOUT_NOTE]}), **tabs}


def to_xlsx(tables: dict[str, pd.DataFrame], *, sanitize_formulas: bool = False, keep_order: bool = False) -> bytes:
    """xlsx of one sheet per table.

    ``sanitize_formulas`` runs every cell through the shared export guard
    (:func:`api.services.branded_xlsx.guard_frame`). Off by
    default: the ``/export`` SAP load file route feeds this real target-field values — negative
    balances, ``+``-prefixed phone numbers, ``@``-containing emails — that must reach SAP
    byte-for-byte unescaped. Callers presenting findings/report data for human consumption (e.g.
    the s4_dry_run report) should pass ``sanitize_formulas=True``. ``keep_order`` writes the sheets in the
    order given (load_order) instead of by name.
    """
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in (tables.items() if keep_order else sorted(tables.items())):
            if sanitize_formulas:
                df = guard_frame(df)
            else:
                df = strip_illegal_chars_frame(df)  # control characters only; SAP values stay byte-for-byte
            df.to_excel(xw, sheet_name=name[:31].replace("/", "_"), index=False)
    return buf.getvalue()


def to_csv_zip(tables: dict[str, pd.DataFrame], *, keep_order: bool = False) -> bytes:
    """One CSV per table. ``keep_order`` prefixes each name with its load step (01_, 02_ ...) in the order given."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, (name, df) in enumerate(tables.items() if keep_order else sorted(tables.items()), start=1):
            z.writestr(f"{f'{i:02d}_' if keep_order else ''}{name.replace('/', '_')}.csv", df.to_csv(index=False))
    return buf.getvalue()


# ── SF import files, the Admin Center route (slice L13) ─────────────────────

EMPLOYEE_IMPORT = "Import Employee Data"
DATA_IMPORT = "Import and Export Data"
_PERSON_KEYS = ("userId", "personIdExternal")
IMPORT_COVER = "00_cover.csv"
VALIDATE_FIRST = ("In Admin Center, run Validate Import File Data on each file before you import it. It is "
                  "SuccessFactors' only check of EC data that changes nothing; OData V2 has none.")
IMPORT_NOTES = [
    ("Source", "The rows the OData route sends for this move (the move plan's steps), template uploads merged in."),
    ("Headers", "Row 1 holds the column ids, row 2 their labels, as SuccessFactors' import templates do; data starts "
                "on row 3. A file generated from the destination's metadata uses its OData property names: "
                "replace it with the tenant's downloaded template if that template's headers differ."),
    ("Purge type", "Pick the purge type each file's row names. Full Purge replaces the tenant's records of that set "
                   "for every person or object in the file with the file's rows; Incremental Load changes only the "
                   "records in the file and leaves the rest as they are."),
    ("Order", "Import the files in their number order: each file's references are loaded by the files before it. "
              "A _pass2 file adds the references its pass-1 file held back; import it after the whole wave."),
    ("Person", "Every row of one person is in one file, so a Full Purge file never deletes another file's rows."),
    ("Files", "File content (Attachment, Photo and other binary columns) is not carried in an import file; "
              "those columns are left out and load through OData."),
]


def import_kind(cat: dict, entity: str) -> str:
    """The Admin Center import that takes ``entity``: Import Employee Data for a person-keyed EC set, Import and
    Export Data for an MDF object (it carries the MDF system properties) or a foundation set (KBA 2163074)."""
    from api.services.migration.move_order import MDF_MARKER

    s = cat["sets"][entity]
    t = cat["types"].get(s["type"]) or {}
    mdf = any(p.startswith(MDF_MARKER) for p in t.get("properties") or {})
    return EMPLOYEE_IMPORT if set(t.get("keys") or ()) & set(_PERSON_KEYS) and not mdf else DATA_IMPORT


def _import_value(v, prop: dict, date_format: str) -> str:
    """A payload value as an import cell: an Edm.DateTime as a date in ``date_format``, a date and time as ISO
    UTC, a boolean in lower case; anything else byte for byte."""
    from api.services.migration.mapping_packs import _date

    s = "" if v is None else str(v)
    if s and prop.get("type") == "Edm.DateTime":
        iso = _date(s)
        try:
            return pd.Timestamp(iso).strftime(date_format)
        except (ValueError, TypeError):
            return s
    if s and prop.get("type") == "Edm.DateTimeOffset":
        import re

        m = re.fullmatch(r"/Date\((-?\d+)[^)]*\)/", s)
        return pd.Timestamp(int(m[1]), unit="ms", tz="UTC").strftime("%Y-%m-%dT%H:%M:%SZ") if m else s
    if prop.get("type") == "Edm.Boolean":
        return s.lower()
    return s


def sf_import_files(cat: dict, steps: list[dict], *, rebase: Optional[dict[str, tuple[list, list]]] = None,
                    rebase_file: str = "", date_format: str = "%Y-%m-%d", rules: Optional[list[dict]] = None,
                    values: Optional[dict] = None) -> tuple[bytes, dict]:
    """(zip, summary) of SuccessFactors import CSVs, one per move step, for a customer who loads through Admin
    Center instead of OData (docs/load/gaps.md R3, R4).

    ``steps`` are the move's steps in load order, each {entity, pass, purge_type, route, records: [(key, payload)]}
    with the payloads the OData route sends. Headers: a set of the tenant's own downloaded template
    (``rebase``, sf_templates.rebase_headers) wins, its ids and labels in its order, each id filled from the
    property it names (the id itself, else its camel-case spelling, workbook.learned_property); else the set's
    writable columns from the destination's catalogue (sf_templates.columns). Never an invented header; an
    ``operation`` column only where the template or the catalogue has one, left blank. Binary columns are left
    out (the file content loads through OData, slice L12). The purge type of each file is the step's: Full Purge
    when the plan chose purgeType full for it, else Incremental Load (workbook.LOAD_MODES). The cover states
    it per file and that Validate Import File Data runs first. The summary holds counts and names, no values.

    ``rules`` are the destination's target rules (sap.sf_target_rules.generate, with ``values`` its live values): each
    file's rows are checked with them before it is written (sf_target_rules.step_findings, nothing sent), and the
    file and the cover count the rows with an error or a warning. A row is never dropped: Validate Import File Data
    and the customer decide; the counts say what to fix first."""
    import csv

    from api.services.migration.instance_move import person_of
    from api.services.migration.sf_templates import GENERATED, _type, columns, file_columns
    from api.services.migration.workbook import IMPORT_CONTROL, LOAD_MODES, learned_property
    from sap.sf_target_rules import step_findings

    rebase = rebase or {}
    files: list[dict] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for s in steps:
            ent = s["entity"]
            if ent not in cat["sets"]:
                continue
            props = _type(cat, ent)["properties"]
            binary = set(file_columns(cat, ent)) | {p for p, v in props.items() if v["type"] == "Edm.Binary"}
            heads, labels = rebase.get(ent) or (columns(cat, ent), [])
            labels = labels or [(props.get(h) or {}).get("label") or "" for h in heads]
            keep = [i for i, h in enumerate(heads) if h not in binary]
            prop_of = {h: h if h in props else learned_property(h) for h in heads}
            prop_of = {h: p for h, p in prop_of.items() if p in props and h.lower() not in IMPORT_CONTROL}
            records = s.get("records") or []
            sent = {p for _, r in records for p in r if "@" not in p}  # @ref, @bytes: L12 file pointers
            name = f"{len(files) + 1:02d}_{ent}{'_pass2' if s.get('pass', 1) == 2 else ''}.csv"
            out = io.StringIO()
            w = csv.writer(out, lineterminator="\r\n")
            w.writerow([heads[i] for i in keep])
            w.writerow([labels[i] for i in keep])
            for _, rec in records:
                w.writerow([_import_value(rec.get(prop_of[heads[i]]), props[prop_of[heads[i]]], date_format)
                            if heads[i] in prop_of else "" for i in keep])
            z.writestr(name, out.getvalue().encode("utf-8"))
            checked = step_findings(cat, rules, ent, records, values) if rules and records else {}
            purge = LOAD_MODES["full" if s.get("purge_type") == "full" else "incremental"]
            files.append({
                "file": name, "entity": ent, "pass": s.get("pass", 1), "import": import_kind(cat, ent),
                "purge_type": purge, "route": s.get("route") or "OData /upsert, or this file",
                "basis": f"the tenant's template {rebase_file}".strip() if ent in rebase else GENERATED,
                "rows": len(records), "people": len({person_of(k) for k, _ in records}), "columns": len(keep),
                "binary_left_out": sorted(binary & set(heads)),
                "headers_unfilled": [heads[i] for i in keep if heads[i] not in prop_of],
                "not_in_headers": sorted(sent - set(prop_of.values()) - binary),
                "rows_with_errors": sum(any(sev == "error" for sev, _ in fs) for fs in checked.values()),
                "rows_with_warnings": sum(not any(sev == "error" for sev, _ in fs) for fs in checked.values()),
                "rules_checked": bool(rules)})
        cover = io.StringIO()
        w = csv.writer(cover, lineterminator="\r\n")
        w.writerow(["Topic", "Detail"])
        w.writerow(["Validate first", VALIDATE_FIRST])
        for row in IMPORT_NOTES:
            w.writerow(row)
        w.writerow(["Dates", f"Written as {date_format.replace('%Y', 'yyyy').replace('%m', 'mm').replace('%d', 'dd')}"
                             "; if Validate Import File Data refuses them, generate the files again with the date "
                             "format the tenant's import expects."])
        w.writerow([])
        w.writerow(["File", "Entity set", "Admin Center import", "Purge type", "Headers", "Rows", "People",
                    "Columns", "Binary columns left out", "Headers left blank", "Sent properties with no column",
                    "Rows failing a target rule", "Rows with a target rule warning"])
        for f in files:
            w.writerow([f["file"], f["entity"], f["import"], f["purge_type"], f["basis"], f["rows"], f["people"],
                        f["columns"], ", ".join(f["binary_left_out"]), ", ".join(f["headers_unfilled"]),
                        ", ".join(f["not_in_headers"]),
                        f["rows_with_errors"] if f["rules_checked"] else "not checked",
                        f["rows_with_warnings"] if f["rules_checked"] else "not checked"])
        z.writestr(IMPORT_COVER, cover.getvalue().encode("utf-8"))
    return buf.getvalue(), {"files": files, "count": len(files), "rows": sum(f["rows"] for f in files)}
