"""Data-collection templates for the SAP Ariba and SAP Concur load layouts (slice P4): one sheet per documented import
or API layout (sap/ariba_load.LAYOUTS, sap/concur_load.LAYOUTS), read back into the records the dry run, the
approval and the load take. The S/4HANA Cloud analogue is s4_templates.py, whose marker, cell checks and
dropdowns this follows.

- **Columns** in the layout's documented order; row 1 the column names, row 2 what SAP says of each (required,
  maximum length, format); data from row 3.
- **Help sheet,** one row per column with its SAP source.
- **Dropdowns** from a column's documented values.
- **Marker.** A hidden ``_meridian`` sheet (sf_roundtrip.marker_rows) names the run, the destination type and per
  sheet its layout and columns; ``read_back`` refuses a file made for another destination type.
"""
from __future__ import annotations

import io
from typing import Any

HELP = "Help"
KIND = "cloud_collection"
BLANK_ROWS = 500


def _hint(c: dict) -> str:
    bits = []
    if c.get("required") is True:
        bits.append("required")
    elif c.get("required") == "create":
        bits.append("required to create")
    elif c.get("required"):
        bits.append(f"required {c['required']}")
    if c.get("max_length"):
        bits.append(f"max {c['max_length']}")
    if c.get("format"):
        bits.append(c["format"])
    return ", ".join(bits)


def build(layouts: dict[str, dict], objects: list[str], system_type: str, marker: dict) -> tuple[bytes, dict]:
    """(xlsx bytes, summary {sheets, objects: {object: columns}}) of the template for ``objects``."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from api.services.branded_xlsx import _list_formula, _unique_title
    from api.services.sf_roundtrip import MARKER, marker_rows

    wb = Workbook()
    help_ws = wb.active
    help_ws.title = HELP
    help_ws.append(["Sheet", "Layout", "Column", "Required", "Max length", "Values", "Format", "Note", "SAP source"])
    used, maps, summary = {HELP, MARKER, "Lists"}, {}, {}
    bold = Font(bold=True)
    for obj in objects:
        lay = layouts[obj]
        sheet = _unique_title(obj, used)
        ws = wb.create_sheet(sheet)
        cols = lay["columns"]
        ws.append([c["name"] for c in cols])
        ws.append([_hint(c) for c in cols])
        for c in ws[1]:
            c.font = bold
        for i, c in enumerate(cols, start=1):
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = max(12, min(40, len(c["name"]) + 2))
            if c.get("values"):
                dv = DataValidation(type="list", formula1=_list_formula(ws, tuple(c["values"])), allow_blank=True,
                                    showErrorMessage=True, errorTitle="Not a documented value",
                                    error="SAP documents other values for this column. Pick one from the list.")
                dv.add(f"{letter}3:{letter}{2 + BLANK_ROWS}")
                ws.add_data_validation(dv)
            req = c.get("required")
            help_ws.append([sheet, lay["label"], c["name"], "yes" if req is True else (req or ""),
                            c.get("max_length") or "", ", ".join(c.get("values") or []), c.get("format") or "",
                            c.get("note") or "", c.get("source") or lay["source"]])
        ws.freeze_panes = "A3"
        maps[sheet] = {"set": obj, "columns": [c["name"] for c in cols], "header_rows": 2}
        summary[obj] = len(cols)
    for c in help_ws[1]:
        c.font = bold
    ws = wb.create_sheet(MARKER)
    ws.append(["key", "value"])
    for mr in marker_rows(str(marker.get("version_id") or ""), system_type, "template", maps,
                          {"layout": KIND, "system_type": system_type}):
        ws.append([mr["key"], mr["value"]])
    ws.sheet_state = "hidden"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), {"sheets": len(maps), "objects": summary}


def read_back(data: bytes, filename: str, layouts: dict[str, dict], system_type: str) -> dict:
    """A filled template as {"records": {object: [row]}, "marker", "refused": [{sheet, row, field, reason}] (a
    refused cell refuses its row),
    "skipped": {sheet: why}, "ignored": {sheet: [headers]}}. An Excel error is refused with its cell;
    a formula is read as the value Excel stored.
    Raises sf_roundtrip.RoundTripError when the file is no template of this destination type."""
    from api.services import sf_roundtrip as rt

    up = rt.read_upload(data, filename)
    if up["marker"].get("layout") != KIND or up["marker"].get("system_type") != system_type:
        raise rt.RoundTripError(f"This is not a data-collection template Meridian made for a {system_type} "
                                f"destination.")
    maps = up["marker"].get("map") or {}
    out: dict[str, Any] = {"records": {}, "refused": [], "skipped": {}, "ignored": {},
                           "marker": {k: v for k, v in up["marker"].items() if k != "map"}}
    for name, rows in up["sheets"]:
        if name == HELP or not rows:
            continue
        m = maps.get(name)
        if not m or m.get("set") not in layouts:
            out["skipped"][name] = "not a sheet of the exported template"
            continue
        obj = m["set"]
        known = {c["name"] for c in layouts[obj]["columns"]}
        head = [str(h).strip() for h in rows[0]]
        if ignored := [h for h in head if h and h not in known]:
            out["ignored"][name] = ignored
        recs = out["records"].setdefault(obj, [])
        start = int(m.get("header_rows") or 2)
        for n, r in enumerate(rows[start:], start=start + 1):
            row: dict[str, str] = {}
            bad = False
            for i, h in enumerate(head):
                v = r[i] if i < len(r) else ""
                if h not in known or not v:
                    continue
                if problem := rt.cell_problem(v):
                    out["refused"].append({"sheet": name, "row": n, "field": h, "reason": f"The value {problem}."})
                    bad = True
                    continue
                if v := rt._value(v).strip():
                    row[h] = v
            if row and not bad:  # a refused cell refuses its row
                recs.append(row)
    out["records"] = {k: v for k, v in out["records"].items() if v}
    return out
