"""Data-collection templates for every writable entity set of a SuccessFactors destination (slice L6).

Everything about the destination comes from its own catalogue (sap.successfactors.catalogue of its $metadata) and its
live values (sap.sf_target.target_values), so the same code serves any tenant and any data centre:

- **Sets.** Every set the destination marks ``sap:upsertable`` with at least one writable column: EC, FO, MDF and
  ``cust_`` objects, a country family's members one sheet each (PaymentInformationDetailV3<CTY>), in the load order
  the catalogue's references derive (load_plan.derived_order over sf_tables.references).
- **Columns.** The set's keys, then its upsertable properties, in $metadata order; passwords are left out. An
  upsertable binary property (Attachment.fileContent, Photo.photo) is a "file to attach" column: each cell holds
  the path of a file inside the zip uploaded with the workbook (sf_files.zip_files, slice L12). Row 1 holds the property ids, row 2 their
  labels, as SF's import templates do [R4]; data starts on row 3. An ``operation`` column is written only where
  the set's type declares one: SAP documents no MDF import layout in help.sap.com [R4], so no column is invented.
- **Help sheet,** one row per column: label, required, type and format, maximum length, picklist, reference set
  and one example, taken from the destination's first active value, never invented.
- **Dropdowns.** A list validation of a picklist's active codes (PickListValueV2, status A) or a code list's codes
  in force today (FO, MDF, Position), long lists on the hidden Lists sheet (branded_xlsx._list_formula).
- **Prefill.** Rows the mapping pack gives for the set (mapping_packs.apply), one per record; a column the pack
  does not map stays blank. The ``_meridian_status`` column says ``from source`` or ``to fill`` (a required cell
  is still blank).
- **Rebase.** A tenant's own downloaded template wins: a sheet of it that names a set (by sheet name, else by the
  most headers in common) gives that set's headers and labels, in its order.
- **Marker.** A hidden ``_meridian`` sheet (sf_roundtrip.marker_rows) names the run, the pack, the destination and
  its catalogue hash, and per sheet its set and columns, so the upload back (slice L7) reads it.

[R4] gaps.md: SAP Learning "Importing employee data" and KBA 2529511 (two header rows); no help.sap.com
specification of the MDF import layout was found.
"""
from __future__ import annotations

import datetime as dt
import io
import json
from typing import Any, Iterable, Optional

STATUS = "_meridian_status"
FROM_SOURCE, TO_FILL = "from source", "to fill"
COVER, HELP, LISTS = "Cover", "Help", "Lists"
KIND = "sf_collection"
GENERATED = "generated from the destination's metadata"
MAX_LIST = 5000  # ponytail: a longer value list gets no dropdown (the help names its set); a lookup sheet if asked
BLANK_ROWS = 500  # rows below the prefilled ones that carry the dropdowns
_FORMATS = {"Edm.DateTime": "date, yyyy-mm-dd", "Edm.DateTimeOffset": "date and time, yyyy-mm-ddThh:mm:ssZ",
            "Edm.Boolean": "true or false", "Edm.Int16": "whole number", "Edm.Int32": "whole number",
            "Edm.Int64": "whole number", "Edm.Byte": "whole number", "Edm.Time": "time, PThhHmmM",
            "Edm.Binary": "path of a file in the uploaded zip"}
FILE_NOTE = "file to attach: the path of the file inside the zip uploaded with this workbook, as a.pdf or docs/a.pdf"
HELP_COLUMNS = ["Sheet", "Entity set", "Column", "Label", "Required", "Type", "Format", "Max length", "Picklist",
                "Reference set", "Values", "Example", "Note"]


def _type(cat: dict, s: str) -> dict:
    return cat["types"].get(cat["sets"][s]["type"]) or {"keys": [], "properties": {}, "navigations": {}}


def columns(cat: dict, s: str) -> list[str]:
    """The set's keys, then its upsertable properties, in $metadata order; no password. A binary one is a file
    column (``file_columns``)."""
    t = _type(cat, s)
    props = t["properties"]
    own = [p for p, v in props.items() if v["upsertable"] and p not in t["keys"] and "password" not in p.lower()]
    return [k for k in t["keys"] if k in props] + own


def file_columns(cat: dict, s: str) -> list[str]:
    """The set's upsertable binary properties: each cell names a file in the uploaded zip, not its content."""
    return [p for p in columns(cat, s) if (_type(cat, s)["properties"].get(p) or {}).get("type") == "Edm.Binary"]


def writable_sets(cat: dict, module: Optional[str] = None) -> list[str]:
    """Upsertable sets with at least one column, of ``module`` (sf_tables.module_for) when given, by name."""
    from sap.sf_tables import module_for
    return sorted(s for s, m in cat["sets"].items() if m["upsertable"] and columns(cat, s)
                  and (module is None or module_for(m["tags"]) == module))


def order(cat: dict, sets: Iterable[str]) -> dict:
    """load_plan.derived_order of ``sets`` over the catalogue's references: {order, wave, cycles, ...}."""
    from api.services.migration.load_plan import derived_order
    from sap.sf_tables import references
    sets = list(sets)
    return derived_order(sets, references(cat, sets))


def value_source(cat: dict, s: str, p: str, values: Optional[dict]) -> tuple[str, str]:
    """("picklist", id), ("set", code list) or ("", "") for what names ``s.p``'s allowed values."""
    from sap.sf_tables import AUDIT_PROPS, _target_set
    t = _type(cat, s)
    v = t["properties"].get(p) or {}
    if v.get("picklist"):
        return "picklist", v["picklist"]
    target = _target_set(cat, t.get("navigations", {}).get(p + "Nav")) if p not in AUDIT_PROPS else None
    if target and target in ((values or {}).get("codes") or {}):
        return "set", target
    return "", ""


def allowed(values: Optional[dict], kind: str, ref: str, today: str) -> list[str]:
    """The active codes of a picklist, or a code list's codes in force on ``today``, sorted; [] when not read."""
    from sap.sf_target import ACTIVE, codes_on
    if not values or not kind:
        return []
    if kind == "picklist":
        return sorted(c for c, v in (values.get("picklists", {}).get(ref) or {}).items()
                      if (v.get("status") or ACTIVE) == ACTIVE)
    return sorted(codes_on(values, ref, today))


def _format(v: dict) -> str:
    if v.get("display_format"):
        return str(v["display_format"])
    if v["type"] in ("Edm.Decimal", "Edm.Double", "Edm.Single"):
        return (f"number, up to {v['precision']} digits, {v.get('scale') or 0} after the point"
                if v.get("precision") else "number")
    return _FORMATS.get(v["type"], "text")


def _best_set(cat: dict, sets: list[str], name: str, headers: list[str]) -> Optional[str]:
    if name in sets:
        return name
    scored = [(len(set(headers) & set(_type(cat, s)["properties"])), s) for s in sets]
    best = max(scored, default=(0, ""))
    return best[1] if best[0] else None


def rebase_headers(cat: dict, sets: list[str], sheets: list[tuple[str, list[tuple]]]) -> dict[str, tuple[list, list]]:
    """{set: (headers, labels)} from a tenant's downloaded template (workbook_formats.read_source sheets): row 1
    holds the headers, row 2 the labels. A sheet is matched to a set by its name, else by the most headers in
    common; the first sheet matched to a set wins."""
    out: dict[str, tuple[list, list]] = {}
    for name, rows in sheets:
        if not rows:
            continue
        head = [str(h).strip() for h in rows[0]]
        keep = [i for i, h in enumerate(head) if h and h != STATUS]
        if not keep:
            continue
        s = _best_set(cat, sets, name, [head[i] for i in keep])
        if s and s not in out:
            labels = list(rows[1]) if len(rows) > 1 else []
            out[s] = ([head[i] for i in keep], [str(labels[i]) if i < len(labels) and labels[i] else ""
                                                for i in keep])
    return out


def prefill_rows(pack: dict, sources: dict, cat: dict) -> tuple[dict[str, list[dict]], dict]:
    """({set: [payload]}, the pack's apply report) from source frames through the mapping pack; only what the pack
    maps is there, so an unmapped column stays blank."""
    from api.services.migration import mapping_packs as mp
    res = mp.apply(pack, sources, cat)
    return {ent: [rec for _, rec, _ in recs] for ent, recs in res["rows"].items()}, res["report"]


def build(cat: dict, values: Optional[dict], sets: list[str], *, prefill: Optional[dict[str, list[dict]]] = None,
          rebase: Optional[dict[str, tuple[list, list]]] = None, marker: Optional[dict] = None,
          today: Optional[str] = None) -> tuple[bytes, dict]:
    """(xlsx bytes, summary) of the data-collection template for ``sets`` of the destination ``cat``.

    ``values`` are its live values (sap.sf_target.target_values; None when not read: no dropdowns, no examples).
    ``marker`` is written to the hidden _meridian sheet ({version_id, module, pack, ...}). The summary has per set
    its sheet, wave, columns, prefilled rows and required cells still blank, with no values."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.utils import get_column_letter

    from api.services.branded_xlsx import _list_formula, _unique_title, guard_sap_reimport_cell, strip_illegal_chars
    from api.services.sf_roundtrip import MARKER, marker_rows

    today = today or dt.date.today().isoformat()
    prefill, rebase, marker = prefill or {}, rebase or {}, marker or {}
    plan = order(cat, sets)
    wb = Workbook()
    cover = wb.active
    cover.title = COVER
    help_ws = wb.create_sheet(HELP)
    help_ws.append(HELP_COLUMNS)
    used = {COVER, HELP, LISTS, MARKER}
    bold = Font(bold=True)
    summary: dict[str, dict] = {}
    maps: dict[str, dict] = {}

    def text(v: Any) -> Any:
        return None if v is None or v == "" else guard_sap_reimport_cell(strip_illegal_chars(str(v)))

    for s in plan["order"]:
        t = _type(cat, s)
        props = t["properties"]
        heads, labels = rebase.get(s) or (columns(cat, s), [])
        labels = labels or [(props.get(h) or {}).get("label") or "" for h in heads]
        required = [h for h in heads if h in props and (props[h]["required"] or h in t["keys"])]
        sheet = _unique_title(s, used)
        ws = wb.create_sheet(sheet)
        ws.append([*heads, STATUS])
        ws.append([*labels, "from source or to fill"])
        for c in ws[1]:
            c.font = bold
        rows = prefill.get(s) or []
        blank_required = 0
        for rec in rows:
            missing = sum(1 for h in required if rec.get(h) in (None, ""))
            blank_required += missing
            ws.append([text(rec.get(h)) for h in heads] + [TO_FILL if missing else FROM_SOURCE])
        last = 2 + len(rows) + BLANK_ROWS
        lists = 0
        for i, h in enumerate(heads, start=1):
            v = props.get(h)
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = max(12, min(40, len(h) + 2))
            if v is None:
                help_ws.append([sheet, s, h, labels[i - 1], "", "", "", "", "", "", "", "",
                                "from the tenant's template; not in the destination's $metadata"])
                continue
            for r in range(3, 3 + len(rows)):
                ws.cell(row=r, column=i).number_format = "@"
            kind, ref = value_source(cat, s, h, values)
            vals = allowed(values, kind, ref, today)
            note = ""
            if vals and len(vals) <= MAX_LIST:
                dv = DataValidation(type="list", formula1=_list_formula(ws, tuple(vals)), allow_blank=True,
                                    showErrorMessage=True, errorTitle="Not an allowed value",
                                    error="This value is not active in the destination. Pick one from the list.")
                dv.add(f"{letter}3:{letter}{last}")
                ws.add_data_validation(dv)
                lists += 1
            elif vals:
                note = f"{len(vals)} values: too many for a dropdown; see {ref} in the destination"
            elif kind:
                note = "values not read from the destination yet"
            if v["type"] == "Edm.Binary":
                note = FILE_NOTE
            if h == "operation":
                note = "leave blank to add or change; the destination's own operation codes apply"
            help_ws.append([sheet, s, h, v.get("label") or "", "yes" if h in required else "", v["type"], _format(v),
                            v.get("max_length") or "", ref if kind == "picklist" else "", ref if kind == "set" else "",
                            len(vals) if kind else "", vals[0] if vals else "", note])
        ws.freeze_panes = "A3"
        summary[s] = {"sheet": sheet, "wave": plan["wave"].get(s), "columns": len(heads), "required": len(required),
                      "lists": lists, "prefilled": len(rows), "required_blank": blank_required,
                      "rebased": s in rebase}
        maps[sheet] = {"set": s, "columns": heads, "header_rows": 2, "status_column": STATUS}

    cover.append(["Topic", "Detail"])
    basis = (f"rebased on the tenant's template {marker.get('rebase_file', '')}".strip() if rebase else GENERATED)
    for k, v in [("Template", f"Data collection for a SuccessFactors destination, {basis}."),
                 ("Destination", marker.get("destination_system_id", "")),
                 ("Catalogue", marker.get("metadata_hash", "")),
                 ("Mapping pack", marker.get("pack", "") or "none: no prefill"),
                 ("Headers", "Row 1 holds the property ids, row 2 their labels. Type data from row 3."),
                 ("Status", f"{STATUS}: '{FROM_SOURCE}' when the source gave every required value, "
                            f"'{TO_FILL}' when a required cell is blank.")]:
        cover.append([k, v])
    cover.append([])
    cover.append(["Step", "Wave", "Sheet", "Entity set", "Label", "Columns", "Required columns", "Prefilled rows",
                  "Required cells blank", "Dropdowns"])
    for i, s in enumerate(plan["order"], start=1):
        x = summary[s]
        cover.append([i, x["wave"], x["sheet"], s, cat["sets"][s].get("label") or "", x["columns"], x["required"],
                      x["prefilled"], x["required_blank"], x["lists"]])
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
    return out.getvalue(), {"sets": summary, "order": plan["order"], "cycles": plan["cycles"],
                            "sheets": len(summary), "prefilled_rows": sum(x["prefilled"] for x in summary.values()),
                            "required_blank": sum(x["required_blank"] for x in summary.values())}


def destination(session, tenant_id: str, system_id: str) -> tuple[dict, Optional[dict], str]:
    """(catalogue, live values or None, metadata hash) of an SF destination through the catalogue cache: one GET of
    $metadata (a 304 when unchanged) and GETs of its picklist values and codes when the cache has none for this
    document. Nothing is written to the destination."""
    from api.services import sf_catalogue_cache
    from sap import sf_target
    from sap.successfactors import catalogue
    from workers.tasks.run_instance_move import _close, _connect, _rls

    conn, why = _connect(session, tenant_id, system_id)
    if why:
        raise ValueError(why)
    try:
        if not hasattr(conn, "metadata"):
            raise ValueError("the destination has no OData $metadata")
        doc, h, _ = sf_catalogue_cache.metadata(session, tenant_id, system_id, conn)
        if not doc:
            raise ValueError("the destination returned no $metadata")
        cat = catalogue(doc)
        try:
            values, _ = sf_catalogue_cache.target_values(session, tenant_id, system_id, h,
                                                         lambda: sf_target.target_values(conn, cat))
        except Exception:  # noqa: BLE001 - no dropdowns then; the message can carry a credential
            values = None
        return cat, values, h
    finally:
        _close(conn)
        _rls(session, tenant_id)


def prefill_from_run(session, engine, tenant_id: str, version_id: str, pack: dict, module: str,
                     cat: dict) -> tuple[dict[str, list[dict]], dict]:
    """prefill_rows from a finished run's frames (the source side of the pack)."""
    from api.services.migration import mapping_packs as mp
    from workers.tasks.run_simulation import _load

    ctx = _load(session, engine, tenant_id, version_id, mp.download_modules(pack, [module]))
    return prefill_rows(pack, mp.sources_from_frames(pack, ctx["frames"]), cat)


def marker_of(pack: Optional[dict], **kw: Any) -> dict:
    """The marker's values; the pack as id, version and SHA-256."""
    from api.services.migration import mapping_packs as mp
    if pack:
        kw["pack"] = json.dumps({"id": pack.get("pack"), "version": pack.get("version"),
                                 "sha256": mp.sha256_of(pack)}, separators=(",", ":"))
    return {k: v for k, v in kw.items() if v not in (None, "")}
