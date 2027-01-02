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
- **Upload back (L7).** ``read_back`` reads a filled template into destination rows per set, with every cell
  checked: Excel errors and formulas refused (sf_roundtrip.cell_problem), then the destination's target rules
  (sap.sf_target_rules.dry_run) on the rows. A cell that fails a hard (high) rule is refused, never merged; a key
  cell refused refuses its row. mapping_packs.merge_uploads merges what is kept into the move at the target level.

[R4] docs/load/gaps.md: SAP Learning "Importing employee data" and KBA 2529511 (two header rows); no help.sap.com
specification of the MDF import layout was found.
"""
from __future__ import annotations

import datetime as dt
import io
import json
from typing import Any, Callable, Iterable, Optional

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
# a <prop>Nav to this type marks a legacy picklist property, which holds the option id, not the code (SAP SF OData
# API reference, PicklistOption; T2 $metadata: EmpJob.employeeClassNav -> PicklistOption, Position's -> PickListValueV2)
LEGACY_PICKLIST = "PicklistOption"
_DATE_TYPES = ("Edm.DateTime",)
# Module specifics (slice L10): a column SAP's module API limits or explains, by set (a country family by its base)
# and property. SAP SuccessFactors API Reference Guide (OData V2), 2H 2026 ([G]).
NOTES = {
    ("TimeAccountDetail", "bookingType"): "opening balance: MANUAL_ADJUSTMENT only; the destination calculates accruals "
                                          "and entitlements itself ([G] 6.7.4.16.1.21 p.1441)",
    ("TimeAccountDetail", "bookingAmount"): "the balance at cut-over, in the unit of the account type",
    ("PaymentInformationDetailV3", "externalCode"): "a whole number per worker and date (Edm.Int64; [G] p.1198)",
    ("PaymentInformationDetailV3", "PaymentInformationDetailV3_externalCode"):
        "the externalCode of this worker's row on the PaymentInformationDetailV3 sheet ([G] p.1194)",
    ("PaymentInformationDetailV3", "iban"): "checked on upload: ISO 13616 check digits",
    ("Bank", "businessIdentifierCode"): "checked on upload: ISO 9362, 8 or 11 characters",
    ("PaymentInformationDetailV3", "businessIdentifierCode"): "checked on upload: ISO 9362, 8 or 11 characters",
    ("ExternalTimeData", "hours"): "duration recording; for clock times give startTime and endTime instead "
                                   "([G] 6.7.4.16.2.1 p.1575)",
}


def module_note(cat: dict, s: str, p: str) -> str:
    """NOTES for ``s.p``; a country family member (PaymentInformationDetailV3ZAF) takes its base's notes."""
    base = (cat["sets"].get(s, {}).get("family") or [s])[0]
    return NOTES.get((s, p)) or NOTES.get((base, p), "")


HELP_COLUMNS = ["Sheet", "Entity set", "Column", "Label", "Required", "Type", "Format", "Max length", "Picklist",
                "Reference set", "Values", "Example", "Note"]


# A set whose sheet is not its $metadata shape (slice L10f): {set: (row key, columns)}. A permission group is its
# name, type and members; groupID is a system key the target makes ([G] p.357, p.365), so a row is keyed by name.
SHAPED = {"DynamicGroup": (("groupName",), ("groupName", "groupType", "std_username"))}


def _type(cat: dict, s: str) -> dict:
    t = cat["types"].get(cat["sets"][s]["type"]) or {"keys": [], "properties": {}, "navigations": {}}
    return {**t, "keys": list(SHAPED[s][0])} if s in SHAPED else t


def extra_columns(cat: dict, s: str) -> dict[str, str]:
    """{column: help note} of the columns a set takes beyond its properties (slice L10): a function import's
    parameter the set has no property for (sf_module_api: ONB2Process's atsApplicationId), and a file linked through
    a navigation to Attachment that goes in inline with the record (sf_files.inline_navs: a candidate's resume)."""
    from api.services.migration import sf_module_api
    from api.services.migration.move_order import FUNCTION_OF
    from api.services.migration.sf_files import inline_navs
    out = {}
    if FUNCTION_OF.get(s) == "initiateOnboardingForUser" and sf_module_api.ATS_PARAM not in _type(cat, s)["properties"]:
        out[sf_module_api.ATS_PARAM] = ("initiateOnboardingForUser parameter: the application id of the applicant "
                                        "tracking system, mandatory (API guide p.2528)")
    if FUNCTION_OF.get(s) == "upsertNomination":  # the V4 action's parameters (slice L10e)
        out.update(sf_module_api.NOMINATION_PARAMS)
    for n in inline_navs(cat, s):
        out[n] = FILE_NOTE + "; sent inline with the record as its attachment (API guide p.2955, p.2962)"
    if s in SHAPED:
        out[sf_module_api.MEMBERS] = ("the group's members: SuccessFactors user names, separated by commas; each "
                                      "becomes one 'username equals' filter of the group (API guide p.365-367). "
                                      "A group with no member is never sent")
    return out


def columns(cat: dict, s: str) -> list[str]:
    """The set's keys, then its upsertable properties, in $metadata order; no password. A binary one is a file
    column (``file_columns``). Then its ``extra_columns``."""
    if s in SHAPED:
        return list(SHAPED[s][1])
    from api.services.migration.move_order import FUNCTION_OF, V4_ACTIONS
    if FUNCTION_OF.get(s) in V4_ACTIONS:  # a V4 action's sheet is its parameters, not the V2 set's properties
        return list(extra_columns(cat, s))
    from api.services.migration.move_order import sent_props
    t = _type(cat, s)
    props = t["properties"]
    sent = sent_props(cat, s)  # an import file's or a goal insert's columns, where the upsert flags do not say
    own = [p for p, v in props.items() if (v["upsertable"] if sent is None else p in sent) and p not in t["keys"]
           and "password" not in p.lower()]
    return [k for k in t["keys"] if k in props] + own + [c for c in extra_columns(cat, s) if c not in props]


def file_columns(cat: dict, s: str) -> list[str]:
    """The set's upsertable binary properties and its inline attachment navigations: each cell names a file in the
    uploaded zip, not its content."""
    from api.services.migration.sf_files import inline_navs
    return [p for p in columns(cat, s) if (_type(cat, s)["properties"].get(p) or {}).get("type") == "Edm.Binary"
            or p in inline_navs(cat, s)]


def writable_sets(cat: dict, module: Optional[str] = None) -> list[str]:
    """Upsertable sets with at least one column, of ``module`` (sf_tables.module_for) when given, by name, and the
    sets that load from an Admin Center import file (move_order.import_only: their rows feed the L13 writer). A set
    the SAP guide routes to the archive file (move_order.DOC_ROUTES with no function import) gets no sheet: nothing
    collected for it would load."""
    from api.services.migration.move_order import FUNCTION_OF, V4_ACTIONS, function_of, import_only, route_of
    from sap.sf_tables import module_for
    return sorted(s for s, m in cat["sets"].items()
                  if (m["upsertable"] or function_of(s, cat) in V4_ACTIONS or import_only(s, cat)) and columns(cat, s)
                  and (module is None or module_for(m["tags"]) == module)
                  and (s in FUNCTION_OF or function_of(s, cat) or import_only(s, cat) or route_of(s, cat) is None))


def set_note(s: str, cat: dict) -> str:
    """What the cover says about how a set loads, when it is not a plain upsert (slice L10)."""
    from api.services.migration.instance_move import _RECRUITING, _match
    from api.services.migration.move_order import FUNCTION_OF, goal_insert, route_of
    if goal_insert(s, cat):
        return (f"Loads through {route_of(s, cat)}. " + (
            "A goal needs a name, the one field SAP requires (API guide p.2736), and its owner in userId and type. "
            "The id column is the goal's id in the source: SF numbers the new goal itself, and a goal of the same "
            "owner and name the target already holds is not inserted again." if _match(s, ("Goal_*", "DevGoal_*"))
            else "objId is the source id of the goal the milestone belongs to: it is sent as the id that goal's "
                 "insert answers, so load the goals first (API guide p.2743-2744)."))
    if route := route_of(s, cat):
        note = f"Loads through {route}."
        if s in SHAPED:
            note += (" Security data: it loads only when the project's policy move_security is on. groupType is "
                     "permission or ectworkflow. A group name the target already holds is left as it is.")
        if FUNCTION_OF.get(s) == "initiateOnboardingForUser":
            note += (" Only an onboarding still to run (processType ONBOARDING, processStatus OPEN or NOT_STARTED) "
                     "is started: userId is user, startDate is targetDate. Offboarding and finished processes go to "
                     "the archive file.")
        if FUNCTION_OF.get(s) == "upsertNomination":
            note += (" One row per nominee and target: the MDF position code, or the talent pool code with "
                     "isPoolNomination true. Legacy position and role nominations are not taken (API guide p.3137).")
        return note
    if _match(s, ("Goal_*", "DevGoal_*")):
        return ("A goal needs a name, the one field SAP requires (API guide p.2736). SF numbers a new goal itself "
                "(p.2740, p.3046): the id column names a goal the target already holds.")
    if _match(s, ("GoalMilestone_*",)):
        return "objId is the id of the goal the milestone belongs to (API guide p.2743-2744)."
    if _match(s, _RECRUITING):
        return ("Recruiting takes no blank value (API guide p.2955): a blank cell is never sent, so it cannot clear "
                "a value in SuccessFactors. Candidate takes no delete either.")
    return ""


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
    from api.services.migration.workbook import learned_property
    # an import template spells ids with hyphens (user-id, start-date): its camel-case form names the property
    named = set(headers) | {learned_property(h) for h in headers}
    scored = [(len(named & set(_type(cat, s)["properties"])), s) for s in sets]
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
    from sap.sf_target_rules import ROUTE_VALUES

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
        extra = extra_columns(cat, s)
        for i, h in enumerate(heads, start=1):
            v = props.get(h)
            letter = get_column_letter(i)
            ws.column_dimensions[letter].width = max(12, min(40, len(h) + 2))
            if v is None and h in extra:
                for r in range(3, 3 + len(rows)):
                    ws.cell(row=r, column=i).number_format = "@"
                help_ws.append([sheet, s, h, "", "", "", "text", "", "", "", "", "", extra[h]])
                continue
            if v is None:
                help_ws.append([sheet, s, h, labels[i - 1], "", "", "", "", "", "", "", "",
                                "from the tenant's template; not in the destination's $metadata"])
                continue
            for r in range(3, 3 + len(rows)):
                ws.cell(row=r, column=i).number_format = "@"
            kind, ref = value_source(cat, s, h, values)
            vals = allowed(values, kind, ref, today)
            if only := ROUTE_VALUES.get((s, h)):  # a write the module API limits (sf_target_rules [F])
                vals = [x for x in vals if x in only] or list(only)
            note = module_note(cat, s, h)
            if vals and len(vals) <= MAX_LIST:
                dv = DataValidation(type="list", formula1=_list_formula(ws, tuple(vals)), allow_blank=True,
                                    showErrorMessage=True, errorTitle="Not an allowed value",
                                    error="This value is not active in the destination. Pick one from the list.")
                dv.add(f"{letter}3:{letter}{last}")
                ws.add_data_validation(dv)
                lists += 1
            elif vals:
                note = f"{len(vals)} values: too many for a dropdown; see {ref} in the destination"
            elif kind and not note:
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
    for s in plan["order"]:
        if note := set_note(s, cat):
            cover.append([summary[s]["sheet"], note])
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


# ── upload back (slice L7) ───────────────────────────────────────────────────


def legacy_picklist(cat: dict, s: str, p: str) -> bool:
    """Whether ``s.p`` is a legacy picklist property: its value is the option id (LEGACY_PICKLIST)."""
    t = _type(cat, s)
    return bool((t["properties"].get(p) or {}).get("picklist")) and \
        (t.get("navigations") or {}).get(p + "Nav") == LEGACY_PICKLIST


def _cell_value(v: str, prop: dict, option_ids: dict[str, str]) -> str:
    """A template cell as the load sends it: an Edm.DateTime as an ISO day, a boolean in lower case, a legacy
    picklist's code as its option id (the dropdown lists codes)."""
    from api.services.migration.mapping_packs import _date
    if prop["type"] in _DATE_TYPES:
        return _date(v)
    if prop["type"] == "Edm.Boolean":
        return v.lower()
    return option_ids.get(v, v)


def read_back(sheets: list, maps: dict, cat: dict, values: Optional[dict], rules: list[dict],
              files: Optional[tuple[Optional[bytes], Callable[[str, bytes], None], str]] = None) -> dict:
    """A filled data-collection template as destination rows, every cell checked. ``sheets`` and ``maps`` come from
    sf_roundtrip.read_upload (the marker's per-sheet {set, columns, header_rows}); ``rules`` are the destination's
    target rules (sap.sf_target_rules.generate), run with its live ``values``.

    Returns {"records": {set: {keys, dates, rows: [[key, payload]]}}, "refused": [cell], "warnings": [cell],
    "sets": {set: {sheet, rows, cells, refused, warnings}}, "skipped": {sheet: why}, "ignored": {sheet: [headers]},
    "converted": n, "rules": {checked, not_run}}; a cell is {sheet, row, field, reason}, row as Excel numbers it.
    Refused cells and the rows of refused key cells are not in ``records``.

    ``files`` is (the zip uploaded with the workbook or None, put(name, bytes), storage prefix): a set's file column
    (file_columns) names a path in that zip, and sf_files.zip_files turns each such cell into ``<prop>@ref`` and
    ``<prop>@bytes``. A path the zip lacks (or any path with no zip) and a file over the size limit are refused with
    their cell. Without ``files`` a file column is read as text, as before."""
    from api.services import sf_roundtrip as rt
    from sap.sf_target_rules import dry_run

    out: dict = {"records": {}, "refused": [], "warnings": [], "sets": {}, "skipped": {}, "ignored": {},
                 "converted": 0}
    by_cols = {tuple(m.get("columns") or ()): n for n, m in maps.items()}
    present = {n for n, _ in sheets}
    locs: dict[tuple[str, str], tuple[str, int]] = {}
    payloads: dict[str, dict[str, dict]] = {}
    sheet_set: dict[str, str] = {}

    def bad(sheet: str, row: int, field: str, reason: str) -> None:
        out["refused"].append({"sheet": sheet, "row": row, "field": field, "reason": reason})

    for name, rows in sheets:
        if name in (COVER, HELP, LISTS) or not rows:
            continue
        head = [str(h).strip() for h in rows[0]]
        m = maps.get(name)
        if m is None:  # a sheet renamed in Excel: its header row names the exported sheet
            hit = by_cols.get(tuple(h for h in head if h and h != STATUS))
            m = maps.get(hit) if hit and hit not in present else None
        if not m or m.get("set") not in cat["sets"]:
            out["skipped"][name] = ("the destination has no entity set " + str(m.get("set")) if m
                                    else "not a sheet of the exported template")
            continue
        s, t = m["set"], _type(cat, m["set"])
        props, writable = t["properties"], set(columns(cat, m["set"]))
        hi = {h: i for i, h in enumerate(head) if h in writable}
        if ignored := [h for h in head if h and h != STATUS and h not in writable]:
            out["ignored"][name] = ignored
        keys = [k for k in t["keys"] if k in props]
        if missing := [k for k in keys if k not in hi]:
            out["skipped"][name] = f"its key columns {', '.join(missing)} are not in the sheet"
            continue
        pl = {h: props[h]["picklist"] for h in hi if legacy_picklist(cat, s, h)}
        opts = {h: {c: str(v["optionId"]) for c, v in ((values or {}).get("picklists", {}).get(p) or {}).items()
                    if v.get("optionId")} for h, p in pl.items()}
        mine = payloads.setdefault(s, {})
        sheet_set[name] = s
        stat = out["sets"].setdefault(s, {"sheet": name, "rows": 0, "cells": 0, "refused": 0, "warnings": 0})
        first = int(m.get("header_rows") or 2)
        for n, r in enumerate(rows[first:], start=first + 1):
            raw = {h: (r[i] if i < len(r) else "") for h, i in hi.items()}
            if not any(raw.values()):
                continue
            payload, ok = {}, True
            for h, v in raw.items():
                if not v:
                    continue
                if problem := rt.cell_problem(v):
                    bad(name, n, h, f"The value {problem}.")
                    ok = ok and h not in keys
                    continue
                v = rt._value(v).strip()
                if v:
                    conv = _cell_value(v, props[h], opts.get(h, {})) if h in props else v  # an extra column
                    out["converted"] += conv != v and h in opts
                    payload[h] = conv
            for k in keys:
                if k not in payload:
                    ok = False
                    bad(name, n, k, f"The key {k} is blank, so the row can be neither matched nor added.")
            if not ok:
                continue
            key = "|".join(f"{k}={payload[k]}" for k in keys)
            if key in mine:
                if mine[key] != payload:
                    was = locs[(s, key)]
                    bad(name, n, keys[0], f"Record {key} is given different values on rows {was[1]} and {n} "
                        f"({was[0]}); keep one.")
                continue
            mine[key] = payload
            locs[(s, key)] = (name, n)
            stat["rows"] += 1
            stat["cells"] += len(payload)
    by_id = {r["id"]: r for r in rules}
    res = dry_run(cat, rules, {s: list(p.items()) for s, p in payloads.items()}, values)
    out["rules"] = {"checked": len(res["rules"]), "not_run": len(res["not_run"])}
    drop: set[tuple[str, str]] = set()
    for s, found in res["records"].items():
        keys = [k for k in _type(cat, s)["keys"] if k in _type(cat, s)["properties"]]
        for key, fs in found.items():
            sheet, row = locs[(s, key)]
            for f in fs:
                prop = by_id[f["rule"]]["field"].split(".", 1)[1] if f["rule"] in by_id else ""
                given = prop in payloads[s][key]
                cell = {"sheet": sheet, "row": row, "field": prop, "reason": f"{f['rule']}: {f['message']}"}
                if given and f["severity"] == "high":
                    out["refused"].append(cell)
                    if prop in keys:
                        drop.add((s, key))
                    else:
                        payloads[s][key].pop(prop, None)
                else:  # a warning, or a blank cell the move's own value may fill: the dry run judges the merged row
                    out["warnings"].append({**cell, "reason": cell["reason"] if given else f"to fill: {cell['reason']}"})
                    out["sets"][s]["warnings"] += 1
    for s, p in payloads.items():
        rows_ = [[k, v] for k, v in p.items() if (s, k) not in drop]
        if rows_:
            t = _type(cat, s)
            keys = [k for k in t["keys"] if k in t["properties"]]
            out["records"][s] = {"keys": keys, "dates": [k for k in keys if t["properties"][k]["type"] in _DATE_TYPES],
                                 "rows": rows_}
    if files is not None:
        _attach_files(out, cat, locs, files)
    for c in out["refused"]:
        if c["sheet"] in sheet_set:
            out["sets"][sheet_set[c["sheet"]]]["refused"] += 1
    return out


def _attach_files(out: dict, cat: dict, locs: dict, files: tuple[Optional[bytes], Callable[[str, bytes], None], str]
                  ) -> None:
    """File-column cells of the read-back records to stored files (sf_files.zip_files), refusing cells it cannot."""
    import zipfile

    from api.services.migration.instance_move import BLOB_REF
    from api.services.migration.sf_files import zip_files

    data, put, prefix = files
    if data is None:
        buf = io.BytesIO()
        zipfile.ZipFile(buf, "w").close()
        data = buf.getvalue()
    out["files"] = 0
    for s, rec in out["records"].items():
        cols = file_columns(cat, s)
        rows = [p for _, p in rec["rows"]]
        if not cols or not any(c in p for p in rows for c in cols):
            continue
        try:
            issues = zip_files(rows, data, cols, put, f"{prefix}{s}/")
        except zipfile.BadZipFile:
            raise ValueError("The file sent with the template is not a zip archive.") from None
        for i in issues:
            key, payload = rec["rows"][i["row"]]
            payload.pop(i["field"], None)  # a refused cell is never merged; the rest of the row is kept
            sheet, row = locs[(s, key)]
            out["refused"].append({"sheet": sheet, "row": row, "field": i["field"], "reason": f"The file {i['reason']}."})
        out["files"] += sum(1 for p in rows for c in cols if c + BLOB_REF in p)
