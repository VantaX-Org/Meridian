"""Branded XLSX writer — one cover sheet plus styled data sheets for every
Excel export in Meridian. See ui-brand-exports-addendum.md section 3.2.

Usage: build a list of ``SheetSpec`` (one per data sheet) and call
``build_workbook(...)``. Every workbook gets a "Cover" sheet with the
Meridian mark, tenant, run and generation metadata, and every data sheet
gets the same header styling, number formats and formula-injection guard.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Literal, Mapping, Optional
from zoneinfo import ZoneInfo

from fastapi import Response
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from api.services.report_render import normalise_xlsx, record_inputs, render_clock, whole
from api.services.report_theme import PRINT_TOKENS

if TYPE_CHECKING:
    import pandas as pd

SAST = ZoneInfo("Africa/Johannesburg")

def _hex(key: str) -> str:
    return PRINT_TOKENS[key].lstrip("#").upper()


# The Canvas palette shared with the PDF reports (api/services/report_theme.py, frontend/DESIGN.md).
ACCENT = _hex("accent")
_ACCENT = ACCENT
_ACCENT_FILL = _hex("accent_fill")  # vivid: data bars
_LINE = _hex("line")
_WASH = _hex("wash")
_INK = _hex("ink")
_INK3 = _hex("ink_3")
_NAVY = _hex("navy")
_WHITE = "FFFFFF"
_EDIT_HEADER = _hex("ok")  # header of a column the reader fills in
BODY_FONT, BODY_SIZE = "Calibri", 11  # Manrope is not available in Excel
MONO_FONT, MONO_SIZE = "Consolas", 10

# Soft status tints (fill) with ink text: red / amber / green from the Canvas, orange between amber and red.
STATUS_TINTS = {"bad": ("FDECEC", _INK), "high": ("FFEFE2", _INK),
                "warn": ("FFF8E6", _INK), "ok": ("E7F7EE", _INK)}
_TINT_INK = {fill: ink for key, (fill, ink) in STATUS_TINTS.items()}

# Spreadsheet formula-injection guard — same prefixes as api.routes.audit._csv_cell.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

MAX_SHEET_TITLE = 31
ROW_CAP = 100_000

_MARK_PATH = Path(__file__).resolve().parents[2] / "templates" / "assets" / "brand" / "mark-light.png"  # anchored at B2, a white cell
_COVER_BAND_ROWS = 40

_BODY_FONT = Font(name=BODY_FONT, size=BODY_SIZE, color=_INK)

ColumnKind = Literal["text", "int", "pct", "money", "date", "datetime", "mono", "raw"]
RuleKind = Literal["status", "databar", "colorscale", "changed"]

# Cell word -> STATUS_TINTS key, for the "status" conditional rule. A word not listed stays unfilled.
STATUS_WORDS = {"pass": "ok", "go": "ok", "warn": "warn", "warning": "warn", "conditional": "warn",
                "at_risk": "warn", "medium": "warn", "fail": "bad", "no-go": "bad", "no_go": "bad",
                "blocking": "bad", "critical": "bad", "high": "high"}


def strip_illegal_chars(value: object) -> object:
    """Drop the control characters openpyxl refuses to write (it raises IllegalCharacterError)."""
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


def strip_illegal_chars_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of ``df`` with illegal control characters removed from every object/string column."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or str(out[col].dtype) in ("string", "str"):
            out[col] = out[col].map(strip_illegal_chars)
    return out


def guard_formula_cell(value: object) -> object:
    """Prefix a leading apostrophe onto text that looks like a spreadsheet formula.

    Shared with api.routes.audit, which imports this instead of keeping its
    own ``_csv_cell`` guard.
    """
    if not isinstance(value, str):
        return value
    # Excel/Sheets strip leading spaces and newlines, so " =1+1" still evaluates.
    if value.lstrip(" \n").startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


# Prefixes that actually trigger formula evaluation when a cell is opened in
# Excel/Sheets. "-" and "+" are excluded here on top of FORMULA_PREFIXES:
# unlike "=", "@", tab and CR, a leading "-"/"+" alone does not evaluate as a
# formula in modern Excel/Sheets without a following operator, and SAP load
# files routinely carry literal negative quantities and "-"-prefixed codes
# that a reimport must receive byte-for-byte.
_SAP_REIMPORT_FORMULA_PREFIXES = ("=", "@", "\t", "\r")


def guard_sap_reimport_cell(value: object) -> object:
    """Same guard as :func:`guard_formula_cell`, narrowed for files that are
    reimported into SAP rather than opened by a human in a spreadsheet.

    Still blocks the prefixes that evaluate as a formula ("=", "@", tab, CR)
    but leaves a leading "-"/"+" untouched, so a negative quantity or a
    "-"-prefixed SAP code round-trips unchanged. See N3 in the UI batch 2
    re-review: the plain guard was corrupting reimport data.
    """
    if not isinstance(value, str):
        return value
    if value.lstrip(" \n").startswith(_SAP_REIMPORT_FORMULA_PREFIXES):
        return "'" + value
    return value


def guard_frame(df: pd.DataFrame, sap_columns: Iterable[str] = ()) -> pd.DataFrame:
    """The shared formula-injection guard for every DataFrame export writer (xlsx or csv).

    Columns in ``sap_columns`` carry SAP-mapped values that are reimported, so they get the
    narrowed :func:`guard_sap_reimport_cell` (a negative quantity or "-" code stays as is).
    Every other column gets the full :func:`guard_formula_cell`. Returns a copy.
    """
    sap = set(sap_columns)
    out = strip_illegal_chars_frame(df)
    for col in out.columns:
        out[col] = out[col].map(guard_sap_reimport_cell if col in sap else guard_formula_cell)
    return out


@dataclass(frozen=True)
class ColumnSpec:
    key: str
    header: str
    kind: ColumnKind = "text"
    scale: float = 1.0  # pct columns: raw value is already 0-100 (scale=1.0) or 0-1 (scale=100)
    fill_by_value: Optional[Mapping[str, str]] = None  # cell value -> hex fill (no '#')
    width: Optional[int] = None
    choices: Optional[tuple[str, ...]] = None  # a drop-down of these values on every data cell
    muted: bool = False  # bookkeeping columns (ids for re-import): grey header and text
    editable: bool = False  # a column the reader fills in: green header and tinted cells
    help: str = ""  # a note shown on the header cell
    row_choices_key: Optional[str] = None  # row key holding this row's own drop-down values (a list)
    hidden: bool = False  # written (the import reads it) but not shown


@dataclass(frozen=True)
class ConditionalRule:
    """A conditional format over one column's data cells. ``status`` tints known status words,
    ``databar`` draws an accent bar, ``colorscale`` is a diverging red-to-green scale around zero, ``changed``
    highlights a filled cell that differs from the same row's ``against`` column."""
    column_key: str
    kind: RuleKind
    against: Optional[str] = None


@dataclass(frozen=True)
class SheetSpec:
    title: str  # <=31 chars, sentence case; truncated/deduplicated by the writer
    columns: list[ColumnSpec]
    rows: Iterable[Mapping[str, object]]
    note: Optional[str] = None  # one sentence under the title row on the cover
    hidden: bool = False  # a hidden sheet is written but not listed on the cover
    totals: Optional[list[str]] = None  # column keys that get a SUBTOTAL row (counts only, never scores)
    rules: list[ConditionalRule] = field(default_factory=list)
    protect: bool = False  # lock every cell except the editable columns (no password; filter and sort stay on)
    strict_below: int = 0  # per-row drop-downs shorter than this refuse a value outside the list (a longer one may be cut short, so it warns)


def _to_sast(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SAST)


def _fmt_generated(dt: datetime) -> str:
    sast = _to_sast(dt)
    return f"{sast.day} {sast.strftime('%b %Y, %H:%M')} SAST"


def _unique_title(title: str, used: set[str]) -> str:
    base = (title or "Sheet")[:MAX_SHEET_TITLE]
    if base not in used:
        used.add(base)
        return base
    counter = 2
    while True:
        suffix = f" {counter}"
        candidate = base[: MAX_SHEET_TITLE - len(suffix)] + suffix
        if candidate not in used:
            used.add(candidate)
            return candidate
        counter += 1


def _cell_value_and_format(raw: object, kind: ColumnKind, scale: float) -> tuple[object, Optional[str]]:
    raw = strip_illegal_chars(raw)
    if raw is None or raw == "":
        return (None, None)
    if kind == "int":
        try:
            return (int(raw), "#,##0")
        except (TypeError, ValueError):
            return (raw, None)
    if kind == "pct":
        try:
            value = float(raw) * scale
        except (TypeError, ValueError):
            return (raw, None)
        return (value / 100.0, "0.0%")
    if kind == "money":
        try:
            return (float(raw), "#,##0.00")
        except (TypeError, ValueError):
            return (raw, None)
    if kind == "date":
        d = raw
        if isinstance(d, datetime):
            d = _to_sast(d).replace(tzinfo=None)
        return (d, "yyyy-mm-dd")
    if kind == "datetime":
        if isinstance(raw, datetime):
            return (_to_sast(raw).replace(tzinfo=None), "yyyy-mm-dd hh:mm")
        return (raw, "yyyy-mm-dd hh:mm")
    if kind == "mono":
        return (guard_formula_cell(raw), None)
    if kind == "raw":
        # Narrowed guard for SAP-reimport files (see guard_sap_reimport_cell):
        # still blocks "=" / "@" / tab / CR, but leaves a leading "-"/"+" on a
        # negative quantity or SAP code untouched.
        return (guard_sap_reimport_cell(raw), None)
    return (guard_formula_cell(raw), None)


def _list_formula(ws, vals: tuple[str, ...]) -> str:
    """A list validation's source: inline when it fits Excel's 255-character, comma-free limit, else a column of a
    hidden Lists sheet (one column per distinct list, shared across the workbook's sheets)."""
    if len(",".join(vals)) <= 250 and not any("," in v or '"' in v for v in vals):
        return '"' + ",".join(vals) + '"'
    wb = ws.parent
    cache = wb.__dict__.setdefault("_mx_lists", {})
    if vals not in cache:
        lists = wb["Lists"] if "Lists" in wb.sheetnames else wb.create_sheet("Lists")
        lists.sheet_state = "hidden"
        col = get_column_letter(len(cache) + 1)
        for i, v in enumerate(vals, start=1):
            lists[f"{col}{i}"].value = v
            lists[f"{col}{i}"].number_format = "@"
        cache[vals] = f"Lists!${col}$1:${col}${len(vals)}"
    return cache[vals]


def _display_text(value: object, number_format: Optional[str]) -> str:
    """The text Excel will show, so a thousands-separated number gets the width it needs."""
    try:
        if number_format == "#,##0":
            return f"{value:,.0f}"
        if number_format == "#,##0.00":
            return f"{value:,.2f}"
        if number_format == "0.0%":
            return f"{value * 100:.1f}%"
    except (TypeError, ValueError):
        pass
    return str(value)


def _column_width(header: str, sample_values: list[str]) -> int:
    """Fit the 95th percentile of the content (a long outlier is allowed to clip) or the bold header
    plus room for the filter button, whichever is wider; 10 to 60 characters."""
    lengths = sorted(len(v) for v in sample_values[:500])
    if lengths:
        idx = min(int(len(lengths) * 0.95), len(lengths) - 1)
        p95 = lengths[idx]
    else:
        p95 = 0
    return max(10, min(60, max(len(header) + 3, p95 + 2)))


def _apply_rules(ws: Worksheet, spec: SheetSpec, last_row: int) -> None:
    """Conditional formats instead of static fills, so sorting and editing keep the tint right."""
    if last_row < 2:
        return
    index = {c.key: i for i, c in enumerate(spec.columns, start=1)}
    for rule in spec.rules:
        col = spec.columns[index[rule.column_key] - 1]
        letter = get_column_letter(index[rule.column_key])
        rng = f"{letter}2:{letter}{last_row}"
        if rule.kind == "status":
            for word, key in STATUS_WORDS.items():
                fill, ink = STATUS_TINTS[key]
                ws.conditional_formatting.add(rng, CellIsRule(
                    operator="equal", formula=[f'"{word}"'], font=Font(color=ink),
                    fill=PatternFill(fill_type="solid", start_color=fill, end_color=fill)))
        elif rule.kind == "changed" and rule.against:
            ref = get_column_letter(index[rule.against])
            ws.conditional_formatting.add(rng, FormulaRule(
                formula=[f'AND({letter}2<>"",{letter}2<>${ref}2)'], font=Font(bold=True, color=_INK),
                fill=PatternFill(fill_type="solid", start_color=STATUS_TINTS["warn"][0], end_color=STATUS_TINTS["warn"][0])))
        elif rule.kind == "databar":
            top = (1, "num") if col.kind == "pct" else (None, "max")
            ws.conditional_formatting.add(rng, DataBarRule(
                start_type="num", start_value=0, end_type=top[1], end_value=top[0],
                color=_ACCENT_FILL, showValue=True))
        else:
            bad, ok = STATUS_TINTS["bad"][0], STATUS_TINTS["ok"][0]
            ws.conditional_formatting.add(rng, ColorScaleRule(
                start_type="min", start_color=bad, mid_type="num", mid_value=0, mid_color=_WHITE,
                end_type="max", end_color=ok))


def _write_totals(ws: Worksheet, spec: SheetSpec, last_row: int) -> None:
    """SUBTOTAL row under the data (it follows the active filter). Outside the filter range."""
    row = last_row + 1
    ws.cell(row=row, column=1, value="Total").font = Font(name=BODY_FONT, size=BODY_SIZE, bold=True, color=_INK)
    for i, col in enumerate(spec.columns, start=1):
        if col.key in (spec.totals or []):
            letter = get_column_letter(i)
            cell = ws.cell(row=row, column=i, value=f"=SUBTOTAL(109,{letter}2:{letter}{last_row})")
            cell.font = Font(name=BODY_FONT, size=BODY_SIZE, bold=True, color=_INK)
            cell.number_format = "#,##0"
        ws.cell(row=row, column=i).border = Border(top=Side(style="thin", color=_INK3))


def _write_data_sheet(ws: Worksheet, spec: SheetSpec) -> tuple[int, bool]:
    """Write one data sheet. Returns (row_count, truncated)."""
    header_font = Font(name=BODY_FONT, color=_WHITE, bold=True, size=BODY_SIZE)
    header_align = Alignment(vertical="center")
    header_fill = PatternFill(fill_type="solid", fgColor=_ACCENT)
    header_border = Border(bottom=Side(style="thin", color=_LINE))

    for col_idx, col in enumerate(spec.columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col.header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = header_border
        cell.alignment = header_align
        if col.kind in ("mono", "raw"):
            cell.font = Font(color=_WHITE, bold=True, size=BODY_SIZE, name=MONO_FONT)
        if col.muted:
            cell.fill = PatternFill(fill_type="solid", fgColor=_INK3)
        if col.editable:
            cell.fill = PatternFill(fill_type="solid", fgColor=_EDIT_HEADER)
        if col.help:
            cell.comment = Comment(("You fill this in. " if col.editable else "Read only. ") + col.help, "Meridian",
                                   width=320, height=110)
    ws.row_dimensions[1].height = 20
    ws.sheet_properties.tabColor = _ACCENT
    wash = PatternFill(fill_type="solid", fgColor=_WASH)
    _EDIT_FILL = PatternFill(fill_type="solid", fgColor=STATUS_TINTS["ok"][0])

    sample_values: dict[int, list[str]] = {i: [] for i in range(1, len(spec.columns) + 1)}
    row_lists: dict[tuple[int, tuple[str, ...]], list[str]] = {}  # (column, values) -> cells
    unlocked = Protection(locked=False)
    row_count = 0
    truncated = False
    row_idx = 2
    for row in spec.rows:
        if row_count >= ROW_CAP:
            truncated = True
            row_count += 1  # keep counting so the cover can report the true total
            continue
        for col_idx, col in enumerate(spec.columns, start=1):
            raw = row.get(col.key)
            value, number_format = _cell_value_and_format(raw, col.kind, col.scale)
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            if number_format:
                cell.number_format = number_format
            elif col.kind in ("mono", "raw") or (col.editable and col.kind == "text"):
                # Text, so Excel keeps a code's leading zeros, a long number's digits and a typed date as typed
                cell.number_format = "@"
            cell.font = _BODY_FONT
            if col.kind in ("mono", "raw"):
                cell.font = Font(name=MONO_FONT, size=MONO_SIZE, color=_INK3 if col.muted else _INK)
            elif col.muted:
                cell.font = Font(name=BODY_FONT, size=BODY_SIZE, color=_INK3)
            if row_idx % 2 == 1:  # alternate rows (3, 5, ...) take the wash
                cell.fill = wash
            if col.editable:
                cell.fill = _EDIT_FILL
                if spec.protect:
                    cell.protection = unlocked
            if col.row_choices_key:
                choices = row.get(col.row_choices_key)
                vals = tuple(str(v) for v in choices) if isinstance(choices, (list, tuple)) else ()
                if vals:
                    row_lists.setdefault((col_idx, vals), []).append(f"{get_column_letter(col_idx)}{row_idx}")
            if col.fill_by_value and raw in col.fill_by_value:
                tint = col.fill_by_value[raw]
                cell.fill = PatternFill(fill_type="solid", fgColor=tint)
                if tint in _TINT_INK:
                    cell.font = Font(name=cell.font.name, size=cell.font.size, color=_TINT_INK[tint])
            if len(sample_values[col_idx]) < 500 and value is not None:
                sample_values[col_idx].append(_display_text(value, number_format))
        row_idx += 1
        row_count += 1

    last_row = row_idx - 1
    for col_idx, col in enumerate(spec.columns, start=1):
        if col.choices and last_row >= 2:
            dv = DataValidation(type="list", formula1='"' + ",".join(col.choices) + '"', allow_blank=True)
            letter = get_column_letter(col_idx)
            dv.add(f"{letter}2:{letter}{last_row}")
            ws.add_data_validation(dv)
    for (_, vals), cells in row_lists.items():
        strict = len(vals) < spec.strict_below
        dv = DataValidation(type="list", formula1=_list_formula(ws, vals), allow_blank=True,
                            errorStyle="stop" if strict else "warning", showErrorMessage=True,
                            errorTitle="Not an allowed value",
                            error="This value is not in the field's allowed values. Pick one from the list."
                            if strict else
                            "This value is not in the field's allowed values. Keep it only if you are sure.")
        for c in cells:
            dv.add(c)
        ws.add_data_validation(dv)
    ws.freeze_panes = "A2"
    if last_row >= 1:
        ws.auto_filter.ref = ws.dimensions
    _apply_rules(ws, spec, last_row)
    if spec.totals and last_row >= 2:
        _write_totals(ws, spec, last_row)
    if spec.hidden:
        ws.sheet_state = "hidden"
    if spec.protect:
        ws.protection.sheet = True
        ws.protection.autoFilter = False
        ws.protection.sort = False
    for col_idx, col in enumerate(spec.columns, start=1):
        width = col.width or _column_width(col.header, sample_values[col_idx])
        ws.column_dimensions[get_column_letter(col_idx)].width = width
        if col.hidden:
            ws.column_dimensions[get_column_letter(col_idx)].hidden = True

    return row_count, truncated


def _write_cover_sheet(
    ws: Worksheet,
    *,
    tenant_name: str,
    run_label: Optional[str],
    run_id: Optional[str],
    title: str,
    generated_at: datetime,
    sheet_meta: list[tuple[str, int, Optional[str]]],
) -> None:
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = _NAVY
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 70

    wash = PatternFill(fill_type="solid", fgColor=_WASH)  # a slim wash gutter, no dark band
    for r in range(1, _COVER_BAND_ROWS + 1):
        ws.cell(row=r, column=1).fill = wash

    if _MARK_PATH.exists():
        try:
            img = XLImage(str(_MARK_PATH))
            img.width = 64
            img.height = 64
            ws.add_image(img, "B2")
        except Exception:
            pass  # cover still renders without the mark if Pillow/the file is unavailable

    ws["B5"] = guard_formula_cell(title)
    ws["B5"].font = Font(name=BODY_FONT, bold=True, size=20, color=_INK)
    for col in ("B", "C"):
        ws[f"{col}5"].border = Border(bottom=Side(style="medium", color=_ACCENT))
    ws["B6"] = guard_formula_cell(tenant_name)
    ws["B6"].font = Font(name=BODY_FONT, size=12, color=_INK3)

    rows: list[tuple[str, object]] = [
        ("Organisation", guard_formula_cell(tenant_name)),
        ("Run", guard_formula_cell(run_label) or "—"),
        ("Run ID", guard_formula_cell(run_id) or "—"),
        ("Generated", _fmt_generated(generated_at)),
    ]
    row_idx = 8
    for label, value in rows:
        ws.cell(row=row_idx, column=2, value=label).font = Font(name=BODY_FONT, size=BODY_SIZE, bold=True, color=_INK)
        cell = ws.cell(row=row_idx, column=3, value=value)
        cell.font = Font(name=MONO_FONT, size=MONO_SIZE, color=_INK) if label == "Run ID" else _BODY_FONT
        row_idx += 1

    row_idx += 1
    ws.cell(row=row_idx, column=2, value="Sheets").font = Font(name=BODY_FONT, size=BODY_SIZE, bold=True, color=_INK)
    row_idx += 1
    link_font = Font(name=BODY_FONT, size=BODY_SIZE, color=ACCENT, underline="single")
    for sheet_title, count, note in sheet_meta:
        text = f"{sheet_title} — {count:,} row{'s' if count != 1 else ''}"
        if note:
            # Guarded once on the whole cell below; the note is mid-string here.
            text += f". {note}"
        link = ws.cell(row=row_idx, column=2, value=guard_formula_cell(sheet_title))
        link.hyperlink = "#'" + sheet_title.replace("'", "''") + "'!A1"
        link.font = link_font
        ws.cell(row=row_idx, column=3, value=guard_formula_cell(text)).font = _BODY_FONT
        row_idx += 1

    footer = ws.cell(row=max(row_idx + 1, _COVER_BAND_ROWS + 2), column=2,
                     value="Generated by Meridian – stays inside your network")
    footer.font = Font(name=BODY_FONT, size=9, color=_INK3)


# A workbook that already carries its own guide sheet keeps it and gets no generated one.
GUIDE_TITLES = frozenset({"Instructions", "How to use", "Start here"})
INSTRUCTIONS_TITLE = "Instructions"


def instructions_sheet(sheets: list[SheetSpec], extra_steps: Optional[list[str]] = None) -> SheetSpec:
    """An "Instructions" sheet built only from the sheet specs: how to use the file, then one row per
    column with what it holds, whether the reader fills it in, and its allowed values."""
    visible = [s for s in sheets if not s.hidden]
    cols = [c for s in visible for c in s.columns]
    editable = any(c.editable for c in cols)
    headers = {c.header.strip().lower() for c in cols}
    steps = ["The Cover lists every sheet; click a sheet name to open it."]
    if editable:
        steps += [
            "Fill in only the green columns. Every other column is locked or for reference.",
            "Keep the grey columns (record keys and IDs) unchanged: they match each row on re-upload.",
            "Where a cell has a drop-down, pick one of its values; the allowed values are listed below.",
            "Keep the sheet names, column headers and column order. Save as .xlsx and upload the file "
            "back to Meridian on the screen you exported it from.",
        ]
    else:
        steps.append("This is a read-only export of the values Meridian held when it was generated.")
    if "current value" in headers:
        steps.append("Current value is what the source system holds now.")
    if "suggested value" in headers:
        steps.append("Suggested value is Meridian's proposed correction; use it, or type your own value.")
    steps += list(extra_steps or [])
    rows: list[dict[str, object]] = [
        {"sheet": f"Step {n}", "column": "", "what": text, "fill": "", "allowed": ""}
        for n, text in enumerate(steps, start=1)
    ]
    for s in visible:
        for c in s.columns:
            rows.append({
                "sheet": s.title, "column": c.header,
                "what": c.help or ("Record key or ID; keep unchanged." if c.muted else ""),
                "fill": "Yes" if c.editable else "No",
                "allowed": ", ".join(c.choices) if c.choices
                else ("A drop-down per row" if c.row_choices_key else ""),
            })
    return SheetSpec(INSTRUCTIONS_TITLE, [
        ColumnSpec("sheet", "Sheet or step", width=28),
        ColumnSpec("column", "Column", width=30),
        ColumnSpec("what", "What it holds", width=90),
        ColumnSpec("fill", "You fill in?", width=12),
        ColumnSpec("allowed", "Allowed values", width=50),
    ], rows, note="How to read and fill in this workbook, column by column.")


def build_workbook(
    *,
    tenant_name: str,
    run_label: Optional[str],
    run_id: Optional[str],
    title: str,
    sheets: list[SheetSpec],
    generated_at: Optional[datetime] = None,
    instructions: Optional[list[str]] = None,
) -> bytes:
    """Build a branded workbook: a "Cover" sheet first (active on open), an "Instructions" sheet
    (unless a spec already is a guide sheet), plus one styled data sheet per entry in ``sheets``.
    ``instructions`` adds workbook-specific steps to the generated guide. See module docstring."""
    generated_at = generated_at or render_clock()
    if not any(s.title in GUIDE_TITLES for s in sheets):
        sheets = [instructions_sheet(sheets, instructions), *sheets]

    record_inputs("workbook", {"tenant_name": tenant_name, "run_label": run_label, "run_id": run_id, "title": title,
                               "sheets": sheets, "generated_at": generated_at})
    wb = Workbook()
    wb.properties.created = wb.properties.modified = whole(generated_at).replace(tzinfo=None)
    cover_ws = wb.active
    cover_ws.title = "Cover"

    used_titles = {"Cover"}
    sheet_meta: list[tuple[str, int, Optional[str]]] = []
    for spec in sheets:
        # Never drop rows: past ROW_CAP the rows go on to continuation sheets ("Title 2", "Title 3", ...).
        rows = list(spec.rows)
        chunks = [rows[i:i + ROW_CAP] for i in range(0, len(rows), ROW_CAP)] or [[]]
        for part, chunk in enumerate(chunks, start=1):
            title_final = _unique_title(spec.title, used_titles)
            ws = wb.create_sheet(title_final)
            row_count, _ = _write_data_sheet(ws, replace(spec, rows=chunk))
            note = spec.note
            if len(chunks) > 1:
                part_note = (f"Part {part} of {len(chunks)}; {len(rows)} rows in all, "
                             f"split across sheets of {ROW_CAP} rows.")
                note = f"{note} {part_note}" if note else part_note
            if not spec.hidden:
                sheet_meta.append((title_final, row_count, note))

    _write_cover_sheet(
        cover_ws,
        tenant_name=tenant_name,
        run_label=run_label,
        run_id=run_id,
        title=title,
        generated_at=generated_at,
        sheet_meta=sheet_meta,
    )
    wb.active = 0  # Cover is active on open

    buf = io.BytesIO()
    wb.save(buf)
    return normalise_xlsx(buf.getvalue(), generated_at)


def xlsx_response(data: bytes, filename: str) -> Response:
    """Wrap workbook bytes in a download response with the spreadsheet media type (zip for a split download)."""
    return Response(
        content=data,
        media_type="application/zip" if filename.endswith(".zip")
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _export_filename(kind: str, run_label: Optional[str], ext: str, generated_at: Optional[datetime] = None) -> str:
    """``meridian-{kind}-{run_label_slug}-{YYYYMMDD-HHMM-SAST}.{ext}``."""
    generated_at = generated_at or render_clock()
    sast = _to_sast(generated_at)
    slug = "-".join((run_label or "export").lower().split())
    slug = "".join(c if c.isalnum() or c == "-" else "-" for c in slug).strip("-") or "export"
    return f"meridian-{kind}-{slug}-{sast.strftime('%Y%m%d-%H%M')}-SAST.{ext}"


def xlsx_filename(kind: str, run_label: Optional[str], generated_at: Optional[datetime] = None) -> str:
    """``meridian-{kind}-{run_label_slug}-{YYYYMMDD-HHMM-SAST}.xlsx``."""
    return _export_filename(kind, run_label, "xlsx", generated_at)


def csv_filename(kind: str, run_label: Optional[str], generated_at: Optional[datetime] = None) -> str:
    """``meridian-{kind}-{run_label_slug}-{YYYYMMDD-HHMM-SAST}.csv``."""
    return _export_filename(kind, run_label, "csv", generated_at)


def csv_response(
    rows: Iterable[Mapping[str, object]],
    columns: list[ColumnSpec],
    kind: str,
    run_label: Optional[str] = None,
) -> Response:
    """Build a guarded, ``meridian-``-prefixed CSV download for one flat row set.

    Every ``text``/``mono`` cell is passed through ``guard_formula_cell`` — the
    same guard the xlsx writer applies to data-sheet cells, so pasting SAP values
    (or any user-controlled text) into Excel can never execute as a formula.
    """
    import csv as csv_mod

    buf = io.StringIO()
    fieldnames = [c.key for c in columns]
    writer = csv_mod.DictWriter(buf, fieldnames=fieldnames)
    writer.writerow({c.key: c.header for c in columns})
    for row in rows:
        out: dict[str, object] = {}
        for c in columns:
            value = row.get(c.key)
            if c.kind in ("mono", "text"):
                value = guard_formula_cell(value)
            elif c.kind == "raw":
                value = guard_sap_reimport_cell(value)
            out[c.key] = value
        writer.writerow(out)
    filename = csv_filename(kind, run_label)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def content_disposition(file_name: str) -> str:
    """An attachment header that cannot be broken out of: an ASCII-only ``filename`` (anything else,
    quotes, CR/LF and separators included, becomes ``_``) and the exact name as RFC 5987 ``filename*``."""
    from urllib.parse import quote

    ascii_name = "".join(c if (c.isascii() and c.isalnum()) or c in "._-" else "_" for c in file_name)[:200] or "report"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name, safe='')}"
