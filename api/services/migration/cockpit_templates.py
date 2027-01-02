"""Data-collection templates for an ECC or S/4HANA on-premise target, in its Migration Cockpit layout (slice P1.3).

The Migration Cockpit documents its own template as the load file: the project downloads a migration object's
template from the Cockpit, fills it and uploads it back, and the Cockpit moves it into the object's staging tables
before Validate, Map Values, Simulate and Execute [R9:
https://blogs.sap.com/2023/02/06/sap-s-4hana-migration-cockpit-transferring-data-from-csv-template-files-to-staging-tables/,
https://blogs.sap.com/2019/12/02/sap-s-4-hana-migration-cockpit-migrating-data-using-staging-tables-and-methods-for-populating-the-staging-tables/].
So the layout comes from the target, never from here:

- **Layout.** The project's downloaded Cockpit template wins (``from_template``): its Field List sheet names every
  data sheet's fields, with structure, label, importance, type and length (workbook._cockpit parses it), and each
  data sheet keeps its own header rows and column places. Without one, the staging structures of the migration object
  read from the target (``from_staging`` over staging_load.discover: /1LT/DS_MAPPING and the DDIC) give one sheet
  per staging table, row 1 the field names and row 2 their DDIC labels.
- **Help sheet,** one row per column: label, the DDIC field it was read from, type, length, required, check table and
  the domain's fixed values, as the destination's target rules state them (slice P1.1, sap.ddic_target_rules). A column is looked up in the DDIC by its structure, else by the structure a
  caller names for it (``ddic``), else by the mapping pack entity paired with the sheet; a column none of them holds
  is listed as "not in the DDIC", never guessed.
- **Dropdowns** from the target rules sap.ddic_target_rules.generate makes for the columns' DDIC tables: a
  ``fixed_value`` rule's allowed values (DD07L single values, the blank value left to the blank cell), else the codes
  of a ``check_table`` rule's reference_set (CHECKTABLE.FIELD), read by ddic_target_rules.values_from_config from
  ``config``: the destination's configuration rows Meridian already synced (ddic_target_rules.config_rows, no call
  to the system). With none read, the help names the check table and the
  cell stays open. Long lists go on the hidden Lists
  sheet (branded_xlsx._list_formula).
- **Prefill.** Rows the mapping pack gives (``prefill_rows``: mapping_packs.apply, the targets/sap_hcm.yaml map and
  any other) go to the sheet sharing the most field names with the entity (staging_load.suggest, as the staging load
  pairs them); a field the pack does not give stays blank. A DATS value goes in its DDIC form YYYYMMDD
  (staging_load._cell). The ``_meridian_status`` column, after the template's last column, says ``from source`` or
  ``to fill``.
- **Marker.** A hidden ``_meridian`` sheet (sf_roundtrip.marker_rows) names the basis, the object, the pack and per
  sheet its structure, header rows and field places, so ``read_rows`` reads a filled workbook back.
- **Back to the Cockpit.** ``to_cockpit`` writes the filled rows into the project's own template file, in its own
  format (Cockpit XML Spreadsheet 2003 stays XML: workbook_formats.write_source), the file the customer uploads in
  the Cockpit. Without a template, ``read_rows`` gives per staging table the frame staging_load.validate and
  FunctionModuleWriter take.

Nothing here connects to a system: the caller passes what was read.

**S/4HANA Cloud Public Edition (slice P2.4, docs/load/gaps.md [R10]).** Its Migration Cockpit (the Migrate Your Data app) offers
the same file route: download the migration object's template as XML or CSV, fill it in Excel, upload it (at most
100 MB a file or zip) [SAP Learning, "Migrating Data to SAP S/4HANA Cloud Public Edition with Local Templates":
https://learning.sap.com/courses/exploring-core-sap-cloud-implementation-tasks/migrating-data-to-sap-s-4hana-cloud-public-edition-with-local-templates_c7293128-e0de-4970-9fab-66628efbcdc7].
SAP's community guidance for the Cockpit describes the XML template as a Microsoft Excel XML Spreadsheet 2003 file
whose Field List gives each field's type and length (https://blogs.sap.com/2020/03/02/migration-cockpit-how-to-
correctly-fill-data-into-xml-template/), the layout ``from_template`` reads. **Verified on a synthetic template of
that shape only:** no real Migrate Your Data template was available to this slice; check one from the customer's
tenant before relying on it. ``from_template``, ``build`` and ``to_cockpit`` take it as they take an on-premise one (POST
/runs/{id}/staging/template with the template, then /staging/template/cockpit-file); with a template they connect to
nothing. The staging-table route is not built for S/4HANA Cloud: its staging tables are generated "in a separate
remote SAP HANA database" that the customer subscribes to, connects and fills ("Loads data into the remote SAP HANA
database to fill the staging tables"), and the data reaches S/4HANA Cloud through that integration [SAP Learning,
"Migrating Data to SAP S/4HANA Cloud Public Edition with a Remote SAP HANA Database":
https://learning.sap.com/courses/exploring-core-sap-cloud-implementation-tasks/migrating-data-to-sap-s-4hana-cloud-public-edition-with-a-remote-sap-hana-database_c3504312-0162-4748-9e01-74db0c22b0af;
the database connection and its IP allow-list: KBA 3244236, https://userapps.support.sap.com/sap/support/knowledge/en/3244236].
SAP documents no API on S/4HANA Cloud that writes the staging tables; the write is SQL into the customer's own HANA
database, and Meridian has no SAP HANA database connector. **Gap:** a staging writer for that database (a HANA SQL
connection the customer grants, the staging table names the Migrate Your Data app shows) is not built; until then the
customer loads through the template file.
"""
from __future__ import annotations

import io
import json
from typing import Any, Optional

import pandas as pd

from api.services.migration.staging_load import CHAR_TYPES, StagingField, _cell, suggest
from api.services.migration.workbook import Column, Sheet, WorkbookError, _cockpit
from sap.ddic import Dictionary, Field
from sap.ddic_target_rules import values_from_config

STATUS = "_meridian_status"
FROM_SOURCE, TO_FILL = "from source", "to fill"
COVER, HELP, LISTS = "Cover", "Help", "Lists"
KIND = "cockpit_collection"
MAX_LIST = 5000  # ponytail: a longer value list gets no dropdown (the help names its check table)
VALUES_SHOWN = 50
BLANK_ROWS = 500
HELP_COLUMNS = ["Sheet", "Structure", "Column", "Label", "DDIC field", "Type", "Length", "Required", "Check table",
                "Fixed values", "Dropdown", "Note"]
_NUMERIC = {"DEC", "CURR", "QUAN", "INT1", "INT2", "INT4", "INT8", "FLTP", "D16D", "D34D"}


def from_template(data: bytes, filename: str) -> list[Sheet]:
    """The data sheets of a downloaded Migration Cockpit template (XML Spreadsheet 2003 or Excel), each with its
    Field List columns, header rows and column places. Raises WorkbookError when it has no Field List."""
    from api.services.migration.workbook_formats import leaves, read_source

    sheets = [s for leaf in leaves(read_source(data, filename)) for s in _cockpit(leaf.sheets)]
    if not sheets:
        raise WorkbookError("This is not a Migration Cockpit template: it has no Field List sheet naming its fields.")
    return sheets


def from_staging(tables: dict[str, list[StagingField]]) -> list[Sheet]:
    """One sheet per staging table (staging_load.discover()["tables"]): its fields but the client, keys required."""
    out = []
    for table, fields in tables.items():
        cols = [Column(header=f.name, id=f.name, mandatory=f.key, pos=i, table=table,
                       type="DATE" if f.type == "DATS" else "NUMBER" if f.type in _NUMERIC else "",
                       max_length=f.length if f.type in CHAR_TYPES else 0)
                for i, f in enumerate(x for x in fields if x.type != "CLNT")]
        out.append(Sheet(table, "grid", cols))
    return out


def prefill_rows(pack: dict, sources: dict[str, pd.DataFrame],
                 config: Optional[dict[str, list[dict]]] = None) -> tuple[dict[str, list[dict]], dict]:
    """({entity: [record]}, the pack's apply report) through the mapping pack; only what it maps is there.
    ``config``: the destination's configuration rows, for the codes the target map reads from them."""
    from api.services.migration import mapping_packs as mp

    res = mp.apply(pack, sources, config=config)
    return {ent: [rec for _, rec, _ in recs] for ent, recs in res["rows"].items()}, res["report"]


def pair(sheets: list[Sheet], prefill: dict[str, list[dict]]) -> dict[str, str]:
    """{sheet: entity}: each entity to the sheet sharing the most field names (staging_load.suggest); the first
    entity paired to a sheet keeps it."""
    cols = {e: sorted({k for r in rows for k in r}) for e, rows in prefill.items()}
    by = suggest(cols, {s.name: [StagingField(c.id, False, "", 0) for c in s.columns] for s in sheets})
    out: dict[str, str] = {}
    for ent, sheet in by.items():
        out.setdefault(sheet, ent)
    return out


def ddic_field(dictionary: Dictionary, col: Column, *tables: Optional[str]) -> Optional[Field]:
    """The column's DDIC field: by its structure, then by each table given; None when none holds it."""
    for t in (col.table, *tables):
        if t and (f := dictionary.field(t, col.id)):
            return f
    return None


def target_rules(dictionary: Dictionary, tables: set[str]) -> dict[str, dict[str, dict]]:
    """{TABLE.FIELD: {family: rule}} of the fixed_value and check_table rules of ``tables`` (slice P1.1)."""
    from sap.ddic_target_rules import generate

    out: dict[str, dict[str, dict]] = {}
    for r in generate(dictionary, {t: "" for t in sorted(tables)}, curated={})["rules"]:
        if r["family"] in ("fixed_value", "check_table"):
            out.setdefault(r["field"], {})[r["family"]] = r
    return out


def build(sheets: list[Sheet], dictionary: Dictionary, *, prefill: Optional[dict[str, list[dict]]] = None,
          config: Optional[dict[str, list[dict]]] = None, ddic: Optional[dict[str, str]] = None,
          marker: Optional[dict] = None, cover_text: Optional[dict[str, str]] = None) -> tuple[bytes, dict]:
    """(xlsx bytes, summary) of the collection workbook for ``sheets`` (from_template or from_staging).

    ``prefill`` is {entity: [record]} keyed by DDIC field names; ``config`` the destination's configuration rows
    {table: [row]} (ddic_target_rules.config_rows; None: no check-table dropdowns); ``ddic`` {structure or sheet: DDIC table}
    names a column's table when its structure is not one; ``marker`` is written to the hidden _meridian sheet
    ({version_id, module, basis, migration_object, pack, template_file}); ``cover_text`` replaces cover rows by their
    topic (Template, Load, ...) for a load file that is not a Cockpit template (slice P3.2, ewm_load). The summary
    counts, with no values."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from api.services.branded_xlsx import _list_formula, _unique_title, guard_sap_reimport_cell, strip_illegal_chars
    from api.services.sf_roundtrip import MARKER, marker_rows

    prefill, ddic, marker = prefill or {}, ddic or {}, marker or {}
    paired = pair(sheets, prefill)
    wb = Workbook()
    cover = wb.active
    cover.title = COVER
    help_ws = wb.create_sheet(HELP)
    help_ws.append(HELP_COLUMNS)
    used = {COVER, HELP, LISTS, MARKER}
    bold = Font(bold=True)
    summary: dict[str, dict] = {}
    maps: dict[str, dict] = {}

    for sh in sheets:
        title = _unique_title(sh.name.replace("/", "_"), used)  # a staging table name holds '/', which Excel refuses
        ws = wb.create_sheet(title)
        cols = [c for c in sh.columns if c.pos >= 0]
        ent = paired.get(sh.name)
        fields = {c.id: ddic_field(dictionary, c, ddic.get(c.table), ddic.get(sh.name), ent) for c in sh.columns}
        rules = target_rules(dictionary, {f.table for f in fields.values() if f})
        codes = values_from_config(config or {}, [r for x in rules.values() for r in x.values()])["codes"]
        top = [list(r) for r in sh.top] or [[c.id for c in cols],
                                            [c.label or getattr(fields[c.id], "description", "") for c in cols]]
        width = max([c.pos + 1 for c in cols] + [len(r) for r in top] + [0])
        for r in top:
            ws.append([strip_illegal_chars(v) for v in r])
        for c in ws[1]:
            c.font = bold
        ws.cell(row=1, column=width + 1, value=STATUS).font = bold
        first = len(top) + 1
        rows = prefill.get(ent or "") or []
        required = [c for c in cols if c.mandatory]
        blank_required = 0
        for n, rec in enumerate(rows, start=first):
            for c in cols:
                v = _cell(rec.get(c.id), _staging(fields[c.id]))
                if v:
                    cell = ws.cell(row=n, column=c.pos + 1, value=guard_sap_reimport_cell(strip_illegal_chars(v)))
                    cell.number_format = "@"
            missing = sum(1 for c in required if _cell(rec.get(c.id), None) == "")
            blank_required += missing
            ws.cell(row=n, column=width + 1, value=TO_FILL if missing else FROM_SOURCE)
        last = first + len(rows) + BLANK_ROWS - 1
        lists = 0
        for c in sh.columns:
            f = fields[c.id]
            fr = rules.get(f.qualified, {}) if f else {}
            ref = (fr.get("check_table") or {}).get("reference_set") or ""
            vals = list((fr.get("fixed_value") or {}).get("allowed_values") or []) or sorted(
                {str(x["code"]) for x in (codes.get(ref) or {}).get("rows") or []})
            texts = {v.low: v.text for v in (f.fixed_values if f else ())}
            fixed = [(v, texts.get(v, "")) for v in (fr.get("fixed_value") or {}).get("allowed_values") or []]
            note = ""
            if c.pos < 0:
                note = "listed in the Field List but not on the sheet"
            elif vals and len(vals) <= MAX_LIST:
                letter = get_column_letter(c.pos + 1)
                dv = DataValidation(type="list", formula1=_list_formula(ws, tuple(vals)), allow_blank=True,
                                    showErrorMessage=True, errorTitle="Not an allowed value",
                                    error="The target's dictionary does not allow this value. Pick one from the list.")
                dv.add(f"{letter}{first}:{letter}{last}")
                ws.add_data_validation(dv)
                lists += 1
            elif vals:
                note = f"{len(vals)} values: too many for a dropdown; see {ref}"
            elif ref:
                note = f"values are check table {ref} of the destination, not read yet (its configuration sync)"
            if f is None:
                note = (note + "; " if note else "") + "not in the DDIC: no label, check table or fixed values"
            shown = ", ".join(f"{v} ({t})" if t else v for v, t in fixed[:VALUES_SHOWN])
            help_ws.append([title, c.table or sh.name, c.id, c.label or (f.description if f else ""),
                            f.qualified if f else "", (f.type if f else "") or c.type,
                            c.max_length or (f.length if f else "") or "", "yes" if c.mandatory else "",
                            ref or ((f.check_table or "") if f else ""), shown,
                            len(vals) if vals and c.pos >= 0 and len(vals) <= MAX_LIST else "", note])
        ws.freeze_panes = ws.cell(row=first, column=1).coordinate
        summary[sh.name] = {"sheet": title, "columns": len(cols), "required": len(required), "lists": lists,
                            "prefilled": len(rows), "required_blank": blank_required, "entity": ent or "",
                            "ddic": sum(1 for c in sh.columns if fields[c.id] is not None)}
        maps[title] = {"set": sh.name, "structure": sorted({c.table for c in cols if c.table}),
                       "columns": [c.id for c in cols], "positions": [c.pos for c in cols],
                       "header_rows": len(top), "status_column": STATUS}

    basis = (f"the project's Migration Cockpit template {marker.get('template_file', '')}".strip()
             if marker.get("basis") == "template" else "the migration object's staging tables in the target")
    cover.append(["Topic", "Detail"])
    for k, v in [("Template", f"Data collection for an SAP target, laid out as {basis}."),
                 ("Migration object", marker.get("migration_object", "")),
                 ("Mapping pack", marker.get("pack", "") or "none: no prefill"),
                 ("Load", "Upload the filled template in the Migration Cockpit (Upload File), then Validate, Map "
                          "Values, Simulate and Execute there (SAP: Migration Cockpit, staging tables)."),
                 ("Status", f"{STATUS}: '{FROM_SOURCE}' when the source gave every required value, "
                            f"'{TO_FILL}' when a required cell is blank.")]:
        cover.append([k, (cover_text or {}).get(k, v)])
    cover.append([])
    cover.append(["Sheet", "Structure", "Columns", "Required columns", "Prefilled rows", "Required cells blank",
                  "Dropdowns", "Columns in the DDIC"])
    for sh in sheets:
        x = summary[sh.name]
        cover.append([x["sheet"], ", ".join(maps[x["sheet"]]["structure"]), x["columns"], x["required"],
                      x["prefilled"], x["required_blank"], x["lists"], x["ddic"]])
    for row in (cover[1], help_ws[1]):
        for c in row:
            c.font = bold
    cover.column_dimensions["B"].width = 60
    help_ws.freeze_panes = "A2"

    ws = wb.create_sheet(MARKER)
    ws.append(["key", "value"])
    extra = {k: str(v) for k, v in marker.items() if k not in ("version_id", "module")}
    for mr in marker_rows(str(marker.get("version_id") or ""), str(marker.get("module") or ""), "template", maps,
                          {"layout": KIND, **extra}):
        ws.append([mr["key"], mr["value"]])
    ws.sheet_state = "hidden"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), {"sheets": summary, "prefilled_rows": sum(x["prefilled"] for x in summary.values()),
                            "required_blank": sum(x["required_blank"] for x in summary.values()),
                            "dropdowns": sum(x["lists"] for x in summary.values())}


def _staging(f: Optional[Field]) -> Optional[StagingField]:
    return StagingField(f.name, f.key, f.type or "", f.length) if f else None


def marker_of(pack: Optional[dict], **kw: Any) -> dict:
    """The marker's values; the pack as id, version and SHA-256 (as sf_templates.marker_of)."""
    from api.services.migration import mapping_packs as mp

    if pack:
        kw["pack"] = json.dumps({"id": pack.get("pack"), "version": pack.get("version"),
                                 "sha256": mp.sha256_of(pack)}, separators=(",", ":"))
    return {k: v for k, v in kw.items() if v not in (None, "")}


# ── a filled workbook back ───────────────────────────────────────────────────


def read_rows(data: bytes, filename: str = "filled.xlsx") -> dict[str, tuple[list[tuple], list[list[str]]]]:
    """{sheet as the template names it: (its header rows, data rows with each value at its column place)} of a
    filled collection workbook, by its marker. Blank rows are dropped; a formula or Excel error refuses its cell
    (sf_roundtrip.InvalidValues, every refused cell listed). Raises RoundTripError without a collection marker."""
    return {k: (top, body) for k, (top, body, _) in _read(data, filename)[0].items()}


def _read(data: bytes, filename: str) -> tuple[dict[str, tuple[list[tuple], list[list[str]], dict]], dict]:
    """({set: (header rows, data rows, its marker map)}, the marker): read_rows with what the marker says."""
    from api.services import sf_roundtrip as rt

    up = rt.read_upload(data, filename)
    if up["marker"].get("layout") != KIND:
        raise rt.RoundTripError("This is not a data-collection template Meridian made for a Migration Cockpit object.")
    got = dict(up["sheets"])
    out: dict[str, tuple[list[tuple], list[list[str]], dict]] = {}
    bad: list[dict] = []
    for title, m in (up["marker"].get("map") or {}).items():
        rows = got.get(title)
        if rows is None:
            continue
        top, pos = int(m["header_rows"]), list(m["positions"])
        width = max(pos, default=-1) + 1
        body = []
        for n, r in enumerate(rows[top:], start=top + 1):
            line = [""] * width
            for p, fid in zip(pos, m["columns"]):
                v = r[p] if p < len(r) else ""
                if v and (why := rt.cell_problem(v)):
                    bad.append({"sheet": title, "row": n, "field": fid, "reason": f"The value {why}."})
                    continue
                line[p] = rt._value(v).strip() if v else ""
            if any(line):
                body.append(line)
        out[m["set"]] = ([tuple(r) for r in rows[:top]], body, m)
    if bad:
        raise rt.InvalidValues(bad)
    return out, up["marker"]


def filled(data: bytes, filename: str = "filled.xlsx") -> tuple[dict[str, pd.DataFrame], dict]:
    """(frames, marker) of a filled collection workbook: per set (a staging table, or a Cockpit template's data
    sheet) a frame whose columns are the field ids the marker names, the input of staging_load.validate and
    FunctionModuleWriter.write. The marker names the run it was made for (``version_id``)."""
    got, marker = _read(data, filename)
    out = {}
    for name, (_, body, m) in got.items():
        cols, pos = list(m["columns"]), [int(p) for p in m["positions"]]
        out[name] = pd.DataFrame([[line[p] for p in pos] for line in body], columns=cols)
    return out, marker


def frames(data: bytes, filename: str = "filled.xlsx") -> dict[str, pd.DataFrame]:
    """filled() without the marker."""
    return filled(data, filename)[0]


def cockpit_mandatory(sheets: list[Sheet], mapping: list[dict]) -> tuple[dict[str, list[str]], list[str]]:
    """({staging table: [field]}, gaps): the fields a Cockpit template's Field List marks mandatory (its Importance
    column, workbook._cockpit Column.mandatory), per staging table through /1LT/DS_MAPPING's structure to staging
    table rows (staging_load.discover). A structure the mapping does not name is a gap, never guessed."""
    from api.services.migration.staging_load import STRUCT_COL, TABLE_COL

    by_struct = {r[STRUCT_COL].upper(): r[TABLE_COL] for r in mapping if r.get(STRUCT_COL) and r.get(TABLE_COL)}
    out: dict[str, list[str]] = {}
    gaps: set[str] = set()
    for sh in sheets:
        for c in sh.columns:
            if not c.mandatory:
                continue
            st = by_struct.get((c.table or "").upper())
            if st:
                out.setdefault(st, [])
                if c.id not in out[st]:
                    out[st].append(c.id)
            else:
                gaps.add(f"structure {c.table or sh.name}: /1LT/DS_MAPPING names no staging table for it")
    return out, sorted(gaps)


def to_cockpit(filled: bytes, template: bytes, template_name: str, filename: str = "filled.xlsx") -> tuple[bytes, str]:
    """The filled rows written into the project's own Cockpit template, in its own format: (bytes, extension). This
    is the file the customer uploads in the Migration Cockpit; its sheets, styles and header rows stay as SAP
    delivered them (workbook_formats.write_source)."""
    from api.services.migration.workbook_formats import leaves, read_source, write_source

    source = read_source(template, template_name)
    rows = read_rows(filled, filename)
    loads: dict[str, dict] = {}
    for leaf in leaves(source):
        for name, raw in leaf.sheets:
            if name in rows:
                top = raw[:len(rows[name][0])]
                loads.setdefault(leaf.name, {})[name] = (top, rows[name][1])
    if not loads:
        raise WorkbookError("None of the filled sheets is a sheet of this template.")
    return write_source(source, loads, None)
