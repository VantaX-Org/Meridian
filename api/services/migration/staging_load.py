"""Write a migration run's cleaned records into the staging tables of an S/4HANA Migration Cockpit object.

The Migration Cockpit's "staging tables" approach generates one database table per source structure of a migration
object (names start /1LT/DS) and records which table belongs to which object and structure in /1LT/DS_MAPPING.
Nothing here names a staging table or a staging field. Everything is read from the target at runtime:

* ``discover``: the columns of /1LT/DS_MAPPING (DDIF_FIELDINFO_GET), then its rows; a staging table is any value in
  a row that starts /1LT/DS and that DDIF_FIELDINFO_GET confirms as a table.
* ``fields_of``: each staging table's fields, keys, types and lengths (DDIF_FIELDINFO_GET).
* ``validate``: the dry run. Columns the staging table lacks, key fields missing or blank, values longer than the
  field, values the transport cannot carry. Pure; nothing is written.
* ``load``: inserts the rows through a function module the customer provides, after the same validation.

SAP ships no remote-enabled function module that inserts into a staging table, so the load needs one in the target,
named by MERIDIAN_STAGING_LOAD_FUNCTION. Its interface, checked with RFC_GET_FUNCTION_INTERFACE before any call:

* importing ``IV_TABNAME`` (the staging table) and, optionally, ``IV_TESTRUN`` ('X' = check only, write nothing);
* tables ``IT_DATA`` of type TAB512: the first row is the staging field names, then one row per record, values
  separated by a horizontal tab, in the order of the first row. Numbers use '.' as the decimal separator;
* tables or exporting ``ET_RETURN`` of type BAPIRET2: the messages. Any E or A message means nothing was written.

The module splits each row at the tab, moves the values into the staging structure by field name and inserts.
Writing is gated by the routes (api/routes/staging_load.py): the server flag, the sandbox and a four-eyes approval.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd

from sap.base import require_live_writeback

MAPPING_TABLE = "/1LT/DS_MAPPING"
STAGING_PREFIX = "/1LT/DS"
ROW_WIDTH = 512  # TAB512-WA
SEP = "\t"
CHAR_TYPES = {"CHAR", "NUMC", "DATS", "TIMS", "CUKY", "UNIT", "LANG", "CLNT", "SSTR", "STRG", "ACCP"}
REQUIRED_PARAMS = {"IV_TABNAME", "IT_DATA"}


@dataclass(frozen=True)
class StagingField:
    name: str
    key: bool
    type: str
    length: int
    decimals: int = 0


def fields_of(conn: Any, table: str) -> list[StagingField]:
    """The table's fields from the target's dictionary; [] when the table does not exist there."""
    from sap.base import SAPConnectorError

    try:
        res = conn.call("DDIF_FIELDINFO_GET", TABNAME=table, ALL_TYPES="X")
    except SAPConnectorError as e:
        if "NOT_FOUND" in str(e):
            return []
        raise
    out = []
    for f in res.get("DFIES_TAB") or []:
        name = (f.get("FIELDNAME") or "").strip()
        if not name or name.startswith("."):
            continue
        out.append(StagingField(name, (f.get("KEYFLAG") or "").strip() == "X", (f.get("DATATYPE") or "").strip(),
                                int(f.get("LENG") or 0), int(f.get("DECIMALS") or 0)))
    return out


def discover(conn: Any, migration_object: Optional[str] = None) -> dict:
    """The mapping rows (columns as the target names them) and the fields of every staging table they point at."""
    mfields = fields_of(conn, MAPPING_TABLE)
    if not mfields:
        return {"available": False, "mapping": [], "tables": {}}
    df = conn.read_table_full(MAPPING_TABLE, [f.name for f in mfields], [f.name for f in mfields if f.key])
    rows = [{k: str(v).strip() for k, v in r.items()} for r in df.to_dict(orient="records")]
    if migration_object:
        # ponytail: matches the object in any column, as the mapping's column names are not assumed. Pin the
        # column once a release's /1LT/DS_MAPPING layout is confirmed.
        want = migration_object.strip().upper()
        rows = [r for r in rows if any(v.upper() == want for v in r.values())]
    tables: dict[str, list[StagingField]] = {}
    for r in rows:
        # ponytail: a staging table is recognised by the /1LT/DS prefix of a mapping value, then confirmed in DDIC
        for v in r.values():
            if v.startswith(STAGING_PREFIX) and v != MAPPING_TABLE and v not in tables:
                tables[v] = fields_of(conn, v)
    return {"available": True, "mapping": rows, "tables": {t: f for t, f in tables.items() if f}}


def suggest(columns_by_table: dict[str, list[str]], staging: dict[str, list[StagingField]]) -> dict[str, str]:
    """For each load table, the staging table sharing the most field names (none when no name is shared)."""
    out = {}
    for t, cols in columns_by_table.items():
        best = max(staging.items(), key=lambda kv: len(set(cols) & {f.name for f in kv[1]}), default=None)
        if best and set(cols) & {f.name for f in best[1]}:
            out[t] = best[0]
    return out


def _text(v: Any) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def validate(df: pd.DataFrame, fields: list[StagingField]) -> dict:
    """Dry run of one table: what the staging table would refuse. ``ok`` is False on any error."""
    by_name = {f.name: f for f in fields}
    cols = [c for c in df.columns if c in by_name]
    unknown = [c for c in df.columns if c not in by_name]
    # the client field is filled by the target, never sent
    keys = [f.name for f in fields if f.key and f.type != "CLNT"]
    missing_keys = [k for k in keys if k not in df.columns]
    blank_keys = {k: int(sum(_text(v) == "" for v in df[k])) for k in keys if k in df.columns}
    too_long: dict[str, int] = {}
    for c in cols:
        f = by_name[c]
        if f.type in CHAR_TYPES and f.length:
            n = int(sum(len(_text(v)) > f.length for v in df[c]))
            if n:
                too_long[c] = n
    bad_chars = int(sum(SEP in _text(v) or "\n" in _text(v) for c in cols for v in df[c]))
    wide = int(sum(len(r) > ROW_WIDTH for r in rows_of(df, cols)[1:]))
    blank_keys = {k: n for k, n in blank_keys.items() if n}
    errors = bool(missing_keys or blank_keys or too_long or bad_chars or wide or len(SEP.join(cols)) > ROW_WIDTH)
    return {"rows": len(df), "columns": cols, "unknown_columns": unknown, "missing_keys": missing_keys,
            "blank_keys": blank_keys, "too_long": too_long, "tab_or_newline_values": bad_chars,
            "rows_over_512": wide, "ok": not errors and bool(cols) and len(df) > 0}


def rows_of(df: pd.DataFrame, cols: list[str]) -> list[str]:
    """IT_DATA rows: the field names, then one tab-separated row per record."""
    return [SEP.join(cols)] + [SEP.join(_text(v) for v in r) for r in df[cols].itertuples(index=False)]


def function_params(conn: Any, function: str) -> set[str]:
    """Parameter names of the load function module; empty when it does not exist."""
    from sap.base import SAPConnectorError

    try:
        res = conn.call("RFC_GET_FUNCTION_INTERFACE", FUNCNAME=function)
    except SAPConnectorError:
        return set()
    return {(p.get("PARAMETER") or "").strip() for p in res.get("PARAMS") or []}


def load(conn: Any, function: str, table: str, df: pd.DataFrame, fields: list[StagingField],
         testrun: bool) -> dict:
    """Validate, then send one table to the load function. Refuses (``status`` refused) without calling SAP when the
    validation fails or the function lacks the interface. A test run needs IV_TESTRUN on the function."""
    if not testrun:
        require_live_writeback()
    report = validate(df, fields)
    if not report["ok"]:
        return {"table": table, "status": "refused", "reason": "validation", "validation": report}
    params = function_params(conn, function)
    if not REQUIRED_PARAMS <= params:
        return {"table": table, "status": "refused", "reason": "interface", "validation": report}
    if testrun and "IV_TESTRUN" not in params:
        return {"table": table, "status": "skipped", "reason": "no_testrun", "validation": report}
    call: dict = {"IV_TABNAME": table, "IT_DATA": [{"WA": r} for r in rows_of(df, report["columns"])]}
    if "IV_TESTRUN" in params:
        call["IV_TESTRUN"] = "X" if testrun else ""
    res = conn.call(function, **call)
    msgs = [{"type": m.get("TYPE"), "message": m.get("MESSAGE")} for m in res.get("ET_RETURN") or []]
    failed = any(m["type"] in ("E", "A") for m in msgs)
    return {"table": table, "status": "error" if failed else ("checked" if testrun else "written"),
            "rows": 0 if failed or testrun else report["rows"], "messages": msgs[:50], "validation": report}
