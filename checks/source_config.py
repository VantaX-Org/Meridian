"""What the source system's own configuration says about its customer fields.

For every customer field (Z/Y appends and CI_ includes in SAP, cust_*/custom* properties in SuccessFactors) the
source dictionary knows: its label, data element, domain, type and length, check table, value list or picklist and
where the definition came from (the connected system's DDIC/$metadata, or the SAP bundle); from the extracted data:
how often it is filled, how many distinct values it holds, and which account groups, countries, material types,
company codes, sales organisations or plants fill it; from field selection: where configuration makes it required or
suppresses it. Customer tables, extracted columns the dictionary does not know and hard-mandatory target fields the
source cannot feed are reported, never guessed at.
"""

from __future__ import annotations

import pandas as pd

from checks.field_fitness import is_custom, unfed_mandatory
from sap.custom_namespace import is_custom_table

# Columns that say which slice of the business a record belongs to, in the order they are reported.
GROUP_COLUMNS = ("KTOKD", "KTOKK", "MTART", "MBRSH", "LAND1", "BUKRS", "VKORG", "WERKS", "country", "countryOfCompany",
                 "company")
_TOP = 10


def _filled(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().fillna("").ne("")


def _usage(frame: pd.DataFrame, col: str) -> dict:
    filled = _filled(frame[col])
    out: dict[str, object] = {"rows": len(frame), "filled": int(filled.sum()),
           "fill_rate": round(float(filled.mean()), 4) if len(frame) else 0.0,
           "distinct": int(frame.loc[filled, col].astype("string").str.strip().nunique())}
    used_by = {}
    for g in (g for g in GROUP_COLUMNS if g in frame.columns and g != col):
        counts = frame.loc[filled, g].astype("string").str.strip().fillna("").value_counts()
        if len(counts):
            used_by[g] = {k or "(blank)": int(v) for k, v in counts.head(_TOP).items()}
    out["used_by"] = used_by
    return out


def _status(table: str, name: str, resolutions, material_status) -> dict:
    """{group field: {group: required|suppressed}} from account-group and material-type field selection."""
    out: dict[str, dict[str, str]] = {}
    for res in resolutions or ():
        if res.segment.record_table != table:
            continue
        by = {g: (st.get(f"{table}.{name}") or st.get(name)) for g, st in res.groups.items()}
        by = {g: s for g, s in by.items() if s}
        if by:
            out[res.segment.group_source] = by
    if (material_status or {}).get(f"{table}.{name}"):
        out["MARA.MTART|MBRSH"] = dict(material_status[f"{table}.{name}"])
    return out


_NO_INCLUDE_ROWS = "absent: the bundled dictionary has no DD03L .INCLUDE/.APPEND rows; read the live DDIC"


def _include(f) -> dict:
    """The .INCLUDE/.APPEND structure a field came from, as the live DDIC says; never guessed from the name."""
    if f.provenance == "live":
        return {"include": f.include,
                "include_basis": "DDIF_FIELDINFO_GET DFIES-PRECFIELD" if f.include else "live DDIC: field of the table itself"}
    return {"include": None, "include_basis": _NO_INCLUDE_ROWS}


def structures(tables, dictionary) -> dict:
    """{table: [{"name", "row", "tabclass"}]} from the live DDIC, or the absent basis for a bundle table."""
    out: dict = {}
    for t in tables:
        tdef = dictionary.table(t)
        if tdef is None:
            continue
        out[t] = list(tdef.includes) if tdef.provenance == "live" else _NO_INCLUDE_ROWS
    return out


def field_meanings(tables, dictionary, frames: dict[str, pd.DataFrame] | None = None, resolutions=None,
                   material_status: dict | None = None) -> dict:
    """{"fields": [...], "custom_tables": [...], "undeclared_columns": {table: [...]}, "absent_tables": [...],
    "unfed_mandatory": {...}} for the given tables. ``frames`` are the extracted tables (bare column names)."""
    frames = frames or {}
    fields, absent, undeclared = [], [], {}
    for t in tables:
        tdef = dictionary.table(t)
        if tdef is None:
            absent.append(t)
            continue
        frame = frames.get(t)
        for f in tdef.fields.values():
            if not is_custom(f):
                continue
            entry = {"table": t, "field": f.name, "label": f.description, "data_element": f.data_element,
                     "domain": f.domain, "type": f.type, "length": f.length, "check_table": f.check_table,
                     "values": {v.low: v.text for v in f.fixed_values}, "picklist": f.picklist,
                     "provenance": f.provenance, "source": f.source,
                     "field_status": _status(t, f.name, resolutions, material_status), **_include(f)}
            if frame is not None and f.name in frame.columns:
                entry.update(_usage(frame, f.name))
            else:
                entry["extracted"] = False  # defined in the dictionary, not in the extracted data
            fields.append(entry)
        if frame is not None:
            extra = sorted(c for c in frame.columns if tdef.fields.get(c) is None)
            if extra:
                undeclared[t] = extra
    return {"fields": fields, "custom_tables": sorted(t for t in dictionary.tables if is_custom_table(t)),
            "undeclared_columns": undeclared, "absent_tables": absent, "unfed_mandatory": unfed_mandatory(dictionary),
            "structures": structures(tables, dictionary)}
