"""Data-collection templates for an S/4HANA Cloud Public Edition destination (slice P2.5), one sheet per entity set
of its released OData services, read from its own stored service documents (sap.s4_catalogue.merge). The
SuccessFactors analogue is sf_templates.py (slice L6), the Migration Cockpit one cockpit_templates.py (slice P1.3).
Nothing here names a service, set, property or value: every one comes from the destination's documents.

- **Sets.** Every set the documents let a load insert into or update (Capabilities Insert/UpdateRestrictions, V2
  sap:creatable and sap:updatable), or the sets asked for.
- **Columns.** The set's keys (an update is found by them; a blank key on a create lets the destination number it),
  then every property ``sap.s4_catalogue.loadability`` lets a load send on create or update, in $metadata order.
  Edm.Binary and Edm.Stream are left out: the loader sends JSON values only. Row 1 holds the property names, row 2
  their labels; data starts on row 3.
- **Help sheet,** one row per column: label, required on create (loadability: a key the destination does not
  compute, InsertRestrictions RequiredProperties, a static Common.FieldControl Mandatory), whether a create and an
  update take it, type and format, maximum length, the value list (Common.ValueList ``CollectionPath.Property``)
  and its first value, and what else the document says (Core.Immutable: create only; a dynamic field control).
- **Dropdowns.** A V4 EnumType's members, or the values of the property's value list as read from the destination
  (POST /systems/{id}/service-documents/value-lists, sap.s4_load.read_value_lists); long lists on the hidden Lists
  sheet (branded_xlsx._list_formula). A list not read yet is named in the help, the cell stays open.
- **Prefill.** Rows a mapping pack gives for the set (mapping_packs.apply with the merged catalogue; a pack names
  S/4 entity sets through ``target: s4hana_cloud`` and its own ``targets``, see targets/s4hana_cloud.yaml). The
  ``_meridian_status`` column says ``from source`` or ``to fill`` (a cell required on create is blank).
- **Marker.** A hidden ``_meridian`` sheet (sf_roundtrip.marker_rows) names the run, the pack, the destination's
  catalogue hash and per sheet its set and columns.
- **Read back.** ``read_back`` turns a filled template into the loader's input, {set: [payload]} (api/routes/
  s4_load.py), every cell checked: an Excel error or formula is refused with its cell (sf_roundtrip.cell_problem),
  a refused key cell refuses its row, two rows with one key and different values are refused. The destination's
  target rules then judge the records in the load's dry run; nothing here calls the destination.
"""
from __future__ import annotations

import io
from typing import Any, Optional

from sap.s4_catalogue import loadability

STATUS = "_meridian_status"
FROM_SOURCE, TO_FILL = "from source", "to fill"
COVER, HELP, LISTS = "Cover", "Help", "Lists"
KIND = "s4_collection"
MAX_LIST = 5000  # ponytail: a longer value list gets no dropdown (the help names it), as sf_templates
BLANK_ROWS = 500
NOT_SENT = ("Edm.Binary", "Edm.Stream")
HELP_COLUMNS = ["Sheet", "Service", "Entity set", "Column", "Label", "Required on create", "Create", "Update",
                "Type", "Format", "Max length", "Value list", "Values", "Example", "Note"]
_FORMATS = {"Edm.Date": "date, yyyy-mm-dd", "Edm.DateTime": "date, yyyy-mm-dd",
            "Edm.DateTimeOffset": "date and time, yyyy-mm-ddThh:mm:ssZ", "Edm.TimeOfDay": "time, hh:mm:ss",
            "Edm.Time": "time, PThhHmmMssS", "Edm.Duration": "duration, PnDTnHnMnS", "Edm.Boolean": "true or false",
            "Edm.Guid": "GUID, 8-4-4-4-12 hexadecimal", "Edm.Byte": "whole number", "Edm.SByte": "whole number",
            "Edm.Int16": "whole number", "Edm.Int32": "whole number", "Edm.Int64": "whole number"}


def _props(cat: dict, s: str) -> dict:
    return ((cat["types"].get(cat["sets"][s]["type"]) or {}).get("properties")) or {}


def loadable_sets(cat: dict) -> list[str]:
    """The sets a load may insert into or update, by service then name."""
    return sorted((s for s, m in cat["sets"].items() if m["creatable"] or m["updatable"]),
                  key=lambda s: (cat["sets"][s].get("service") or "", s))


def columns(cat: dict, s: str) -> list[str]:
    """The set's keys, then what a create or an update may send, in $metadata order; no binary."""
    props, load = _props(cat, s), loadability(cat, s)
    keys = [k for k in cat["sets"][s]["keys"] if k in props]
    rest = [p for p, v in props.items() if p not in keys and v["type"] not in NOT_SENT
            and (load[p]["creatable"] or load[p]["updatable"])]
    return keys + rest


def _format(v: dict) -> str:
    if v["type"] == "Edm.Decimal":
        return (f"number, up to {v['precision']} digits, {v.get('scale') or 0} after the point"
                if v.get("precision") and isinstance(v.get("scale"), (int, type(None))) else "number")
    if v["type"] in ("Edm.Double", "Edm.Single"):
        return "number"
    return _FORMATS.get(v["type"], "text")


def value_ref(v: dict) -> str:
    """``Collection.Property`` of the property's value list, or ""."""
    vl = v.get("value_list") or {}
    return f"{vl['collection']}.{vl['property']}" if vl.get("collection") and vl.get("property") else ""


def allowed(v: dict, values: Optional[dict]) -> list[str]:
    """The enum members, else the value list's values as read from the destination; [] when neither."""
    if v.get("enum"):
        return list(v["enum"])
    got = ((values or {}).get("codes") or {}).get(value_ref(v)) or {}
    return [str(r["code"]) for r in got.get("rows") or []]


def _note(v: dict, load: dict, key: bool, values: Optional[dict]) -> str:
    notes = []
    if key and not load["creatable"]:
        notes.append("the destination numbers it on create; give it to update a record it holds")
    elif key:
        notes.append("key: a record the destination holds under it is updated, else created")
    if v.get("immutable"):
        notes.append("create only: the destination keeps it on update (Core.Immutable)")
    elif load["creatable"] and not load["updatable"] and not key:
        notes.append("create only")
    elif load["updatable"] and not load["creatable"]:
        notes.append("update only")
    if v.get("field_control") == "dynamic":
        notes.append("the destination decides per record whether it is required or read-only (dynamic field control)")
    ref = value_ref(v)
    if ref and ref not in ((values or {}).get("codes") or {}):
        why = ((values or {}).get("errors") or {}).get(ref)
        notes.append(f"values of {ref} not read: {why}" if why else f"values of {ref} not read from the destination "
                                                                   f"yet")
    elif (v.get("value_list") or {}) and not ref:
        notes.append("the document names a value help without its collection and property")
    return "; ".join(notes)


def prefill_rows(pack: dict, sources: dict, cat: dict) -> tuple[dict[str, list[dict]], dict]:
    """({set: [payload]}, the pack's apply report) through the mapping pack (sf_templates.prefill_rows)."""
    from api.services.migration.sf_templates import prefill_rows as rows
    return rows(pack, sources, cat)


def build(cat: dict, values: Optional[dict], sets: list[str], *, prefill: Optional[dict[str, list[dict]]] = None,
          marker: Optional[dict] = None) -> tuple[bytes, dict]:
    """(xlsx bytes, summary) of the collection template for ``sets`` of the merged catalogue ``cat``. ``values``:
    the value lists read from the destination (sap.s4_load.merged_values; None: enum dropdowns only). The summary
    counts per set, with no values."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from api.services.branded_xlsx import _list_formula, _unique_title, guard_sap_reimport_cell, strip_illegal_chars
    from api.services.sf_roundtrip import MARKER, marker_rows

    prefill, marker = prefill or {}, marker or {}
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

    for s in sets:
        meta, props, load = cat["sets"][s], _props(cat, s), loadability(cat, s)
        heads = columns(cat, s)
        keys = set(meta["keys"])
        required = [h for h in heads if load[h]["required"]]
        sheet = _unique_title(s, used)
        ws = wb.create_sheet(sheet)
        ws.append([*heads, STATUS])
        ws.append([props[h].get("label") or "" for h in heads] + ["from source or to fill"])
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
            v, lo = props[h], load[h]
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = max(12, min(40, len(h) + 2))
            for r in range(3, 3 + len(rows)):
                ws.cell(row=r, column=i).number_format = "@"
            vals = allowed(v, values)
            note = _note(v, lo, h in keys, values)
            if vals and len(vals) <= MAX_LIST:
                dv = DataValidation(type="list", formula1=_list_formula(ws, tuple(vals)), allow_blank=True,
                                    showErrorMessage=True, errorTitle="Not an allowed value",
                                    error="The destination does not offer this value. Pick one from the list.")
                dv.add(f"{letter}3:{letter}{last}")
                ws.add_data_validation(dv)
                lists += 1
            elif vals:
                note = "; ".join(x for x in (note, f"{len(vals)} values: too many for a dropdown") if x)
            help_ws.append([sheet, meta.get("service") or "", s, h, v.get("label") or "",
                            "yes" if lo["required"] else "", "yes" if lo["creatable"] else "",
                            "yes" if lo["updatable"] else "", v["type"], _format(v), v.get("max_length") or "",
                            value_ref(v) or ("enum" if v.get("enum") else ""), len(vals) if vals else "",
                            vals[0] if vals else "", note])
        ws.freeze_panes = "A3"
        summary[s] = {"sheet": sheet, "service": meta.get("service") or "", "columns": len(heads),
                      "required": len(required), "lists": lists, "prefilled": len(rows),
                      "required_blank": blank_required, "creatable": meta["creatable"], "updatable": meta["updatable"]}
        maps[sheet] = {"set": s, "columns": heads, "header_rows": 2, "status_column": STATUS}

    cover.append(["Topic", "Detail"])
    for k, v in [("Template", "Data collection for an S/4HANA Cloud destination, generated from the $metadata of its "
                              "released OData services."),
                 ("Destination", marker.get("destination_system_id", "")),
                 ("Catalogue", marker.get("catalogue_hash", "")),
                 ("Mapping pack", marker.get("pack", "") or "none: no prefill"),
                 ("Headers", "Row 1 holds the property names, row 2 their labels. Type data from row 3."),
                 ("Load", "Upload the filled file on the run's S/4HANA Cloud load. Meridian's dry run judges it with "
                          "the destination's target rules; a second user approves those exact records; the load sends "
                          "them through the released OData APIs. SAP documents no test-run mode for these APIs."),
                 ("Status", f"{STATUS}: '{FROM_SOURCE}' when the source gave every value required on create, "
                            f"'{TO_FILL}' when one is blank.")]:
        cover.append([k, v])
    cover.append([])
    cover.append(["Sheet", "Service", "Entity set", "Create", "Update", "Columns", "Required on create",
                  "Prefilled rows", "Required cells blank", "Dropdowns"])
    for s in sets:
        x = summary[s]
        cover.append([x["sheet"], x["service"], s, "yes" if x["creatable"] else "", "yes" if x["updatable"] else "",
                      x["columns"], x["required"], x["prefilled"], x["required_blank"], x["lists"]])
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
    return out.getvalue(), {"sets": summary, "sheets": len(summary),
                            "prefilled_rows": sum(x["prefilled"] for x in summary.values()),
                            "required_blank": sum(x["required_blank"] for x in summary.values()),
                            "dropdowns": sum(x["lists"] for x in summary.values())}


def marker_of(pack: Optional[dict], **kw: Any) -> dict:
    """The marker's values; the pack as id, version and SHA-256 (sf_templates.marker_of)."""
    from api.services.migration.sf_templates import marker_of as of
    return of(pack, **kw)


def _cell(v: str, prop: dict) -> str:
    """A cell as the loader sends it: a date typed as a day in ISO form (V2 Edm.DateTime at midnight), a boolean
    in lower case; the rest as typed."""
    from api.services.migration.mapping_packs import _date
    if prop["type"] == "Edm.Date":
        return _date(v)
    if prop["type"] == "Edm.DateTime":
        d = _date(v)
        return d + "T00:00:00" if len(d) == 10 else d
    if prop["type"] == "Edm.Boolean":
        return v.lower()
    return v


def read_back(data: bytes, filename: str, cat: dict) -> dict:
    """A filled collection template as the loader's input. Returns {"records": {set: [payload]}, "marker",
    "sets": {set: {sheet, rows, cells}}, "refused": [{sheet, row, field, reason}], "skipped": {sheet: why},
    "ignored": {sheet: [headers]}}; a row is as Excel numbers it. Raises sf_roundtrip.RoundTripError when the file
    is no collection template of an S/4HANA Cloud destination."""
    from api.services import sf_roundtrip as rt

    up = rt.read_upload(data, filename)
    if up["marker"].get("layout") != KIND:
        raise rt.RoundTripError("This is not a data-collection template Meridian made for an S/4HANA Cloud "
                                "destination.")
    maps = up["marker"].get("map") or {}
    out: dict = {"records": {}, "sets": {}, "refused": [], "skipped": {}, "ignored": {}, "marker": {
        k: v for k, v in up["marker"].items() if k != "map"}}
    seen: dict[tuple[str, str], tuple[str, int, dict]] = {}
    for name, rows in up["sheets"]:
        if name in (COVER, HELP, LISTS) or not rows:
            continue
        m = maps.get(name)
        if not m or m.get("set") not in cat["sets"]:
            out["skipped"][name] = (f"the destination's documents have no entity set {m.get('set')}" if m
                                    else "not a sheet of the exported template")
            continue
        s = m["set"]
        props, writable = _props(cat, s), set(columns(cat, s))
        head = [str(h).strip() for h in rows[0]]
        hi = {h: i for i, h in enumerate(head) if h in writable}
        if ignored := [h for h in head if h and h != STATUS and h not in writable]:
            out["ignored"][name] = ignored
        keys = [k for k in cat["sets"][s]["keys"] if k in props]
        stat = out["sets"].setdefault(s, {"sheet": name, "rows": 0, "cells": 0})
        recs = out["records"].setdefault(s, [])
        for n, r in enumerate(rows[int(m.get("header_rows") or 2):], start=int(m.get("header_rows") or 2) + 1):
            raw = {h: (r[i] if i < len(r) else "") for h, i in hi.items()}
            if not any(raw.values()):
                continue
            payload, ok = {}, True
            for h, v in raw.items():
                if not v:
                    continue
                if problem := rt.cell_problem(v):
                    out["refused"].append({"sheet": name, "row": n, "field": h, "reason": f"The value {problem}."})
                    ok = ok and h not in keys
                    continue
                if v := rt._value(v).strip():
                    payload[h] = _cell(v, props[h])
            if not ok:
                continue
            if keys and all(k in payload for k in keys):
                key = "|".join(f"{k}={payload[k]}" for k in keys)
                if (s, key) in seen:
                    was = seen[(s, key)]
                    if was[2] != payload:
                        out["refused"].append({"sheet": name, "row": n, "field": keys[0],
                                               "reason": f"Record {key} is given different values on rows {was[1]} "
                                                         f"and {n} ({was[0]}); keep one."})
                    continue
                seen[(s, key)] = (name, n, payload)
            recs.append(payload)
            stat["rows"] += 1
            stat["cells"] += len(payload)
    out["records"] = {s: v for s, v in out["records"].items() if v}
    return out

