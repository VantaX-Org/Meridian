"""Write a migration run's cleaned records into the staging tables of an S/4HANA Migration Cockpit object.

The Migration Cockpit's "staging tables" approach generates one database table per source structure of a migration
object (names start /1LT/DS) and records which table belongs to which object and structure in /1LT/DS_MAPPING.
Nothing here names a staging table or a staging field. Everything is read from the target at runtime:

* ``discover``: the columns of /1LT/DS_MAPPING (DDIF_FIELDINFO_GET), then its rows; a staging table is any value in
  a row that starts /1LT/DS and that DDIF_FIELDINFO_GET confirms as a table.
* ``fields_of``: each staging table's fields, keys, types and lengths (DDIF_FIELDINFO_GET).
* ``validate``: the dry run. Columns the staging table lacks, key fields missing or blank, values longer than the
  field, values the transport cannot carry. Pure; nothing is written.
* ``load``: inserts the rows through a function module the customer provides, after the same validation, in
  batches of ``batch_size`` rows (each batch carries the field-name row).

/1LT/DS_MAPPING (from 1809 FPS0, in the schema that holds the staging tables) records the migration object, the
source structure and the staging table of every staging table [R9: https://community.sap.com/topics/s4hana-migration-cockpit/faq,
KBA 2733253]. SAP's synonym procedure reads it by SYS_ID and MT_ID and takes COBJ_IDENT, STRUCT_IDENT and STAGING_TAB
(https://blogs.sap.com/2020/04/15/sap-s-4hana-migration-cockpit-creating-and-using-synonyms-for-renaming-staging-tables/).
``discover`` uses those columns when the target's DDIC has them, and otherwise falls back to any column.

How staging tables are filled, as SAP documents it [R9]: the Cockpit's own XML or CSV template upload (from 2020,
https://blogs.sap.com/2023/02/06/sap-s-4hana-migration-cockpit-transferring-data-from-csv-template-files-to-staging-tables/),
or SQL into the staging schema from an ETL tool (SAP Data Services, HANA Studio:
https://www.sap.com/documents/2019/09/a6b88549-687d-0010-87a3-c30de2ffd8ff.html,
https://blogs.sap.com/2019/12/02/sap-s-4-hana-migration-cockpit-migrating-data-using-staging-tables-and-methods-for-populating-the-staging-tables/).
SE16 and SE16N are not supported for staging data. **Gap:** SAP documents no generic RFC-enabled function module or
API that inserts into a staging table. Meridian therefore writes through ``StagingWriter``; its one implementation,
``FunctionModuleWriter``, calls a function module the customer provides, named by MERIDIAN_STAGING_LOAD_FUNCTION.
Without one, the dry run still works and the rows go to the Cockpit as its template file (slice P1.3). A direct SQL
writer into the staging schema would be the second implementation; it needs a database connection Meridian does not
hold today. The function module's interface, checked with RFC_GET_FUNCTION_INTERFACE before any call:

* importing ``IV_TABNAME`` (the staging table) and, optionally, ``IV_TESTRUN`` ('X' = check only, write nothing);
* tables ``IT_DATA`` of type TAB512: the first row is the staging field names, then one row per record, values
  separated by a horizontal tab, in the order of the first row. Numbers use '.' as the decimal separator;
* tables or exporting ``ET_RETURN`` of type BAPIRET2: the messages. Any E or A message means nothing was written.

The module splits each row at the tab, moves the values into the staging structure by field name and inserts.
Writing is gated by the routes (api/routes/staging_load.py): the server flag, the tenant sandbox, ``target_refusal``
(check_safety's migration-target flag, source differs from target, never a PRD system), auth_preflight and a four-eyes
approval by someone other than the user starting the load. Meridian fills the staging tables only: the Cockpit's
Validate, Map Values, Simulate and Execute stay the customer's steps, and nothing here starts them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional, Protocol

import pandas as pd

MAPPING_TABLE = "/1LT/DS_MAPPING"
STAGING_PREFIX = "/1LT/DS"
ROW_WIDTH = 512  # TAB512-WA
SEP = "\t"
CHAR_TYPES = {"CHAR", "NUMC", "DATS", "TIMS", "CUKY", "UNIT", "LANG", "CLNT", "SSTR", "STRG", "ACCP"}
REQUIRED_PARAMS = {"IV_TABNAME", "IT_DATA"}
# /1LT/DS_MAPPING columns as SAP's synonym procedure names them; used only when the target's DDIC has them
OBJECT_COL, STRUCT_COL, TABLE_COL = "COBJ_IDENT", "STRUCT_IDENT", "STAGING_TAB"
BATCH_SIZE = 5000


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
    names = {f.name for f in mfields}
    df = conn.read_table_full(MAPPING_TABLE, [f.name for f in mfields], [f.name for f in mfields if f.key])
    rows = [{k: str(v).strip() for k, v in r.items()} for r in df.to_dict(orient="records")]
    if migration_object:
        want = migration_object.strip().upper()
        if OBJECT_COL in names:
            rows = [r for r in rows if r[OBJECT_COL].upper() == want]
        else:  # ponytail: an older layout without COBJ_IDENT: the object in any column
            rows = [r for r in rows if any(v.upper() == want for v in r.values())]
    tables: dict[str, list[StagingField]] = {}
    for r in rows:
        cands = [r[TABLE_COL]] if TABLE_COL in names else list(r.values())
        for v in cands:
            if v.startswith(STAGING_PREFIX) and v != MAPPING_TABLE and v not in tables:
                tables[v] = fields_of(conn, v)  # confirmed in DDIC: [] when the table is not generated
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


_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_ISO_TIME = re.compile(r"(\d{2}):(\d{2}):(\d{2})")


def _cell(v: Any, f: Optional[StagingField]) -> str:
    """The value as the staging field holds it: DATS YYYYMMDD and TIMS HHMMSS from the canonical ISO forms."""
    t = _text(v)
    if f is not None and f.type in ("DATS", "TIMS"):
        m = (_ISO_DATE if f.type == "DATS" else _ISO_TIME).fullmatch(t)
        if m:
            return "".join(m.groups())
    return t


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
            n = int(sum(len(_cell(v, f)) > f.length for v in df[c]))
            if n:
                too_long[c] = n
    bad_chars = int(sum(SEP in _text(v) or "\n" in _text(v) for c in cols for v in df[c]))
    wide = int(sum(len(r) > ROW_WIDTH for r in rows_of(df, cols, fields)[1:]))
    blank_keys = {k: n for k, n in blank_keys.items() if n}
    errors = bool(missing_keys or blank_keys or too_long or bad_chars or wide or len(SEP.join(cols)) > ROW_WIDTH)
    return {"rows": len(df), "columns": cols, "unknown_columns": unknown, "missing_keys": missing_keys,
            "blank_keys": blank_keys, "too_long": too_long, "tab_or_newline_values": bad_chars,
            "rows_over_512": wide, "ok": not errors and bool(cols) and len(df) > 0}


def rows_of(df: pd.DataFrame, cols: list[str], fields: Optional[list[StagingField]] = None) -> list[str]:
    """IT_DATA rows: the field names, then one tab-separated row per record (dates and times in DDIC form)."""
    by_name = {f.name: f for f in fields or []}
    fs = [by_name.get(c) for c in cols]
    return [SEP.join(cols)] + [SEP.join(_cell(v, f) for v, f in zip(r, fs)) for r in df[cols].itertuples(index=False)]


def function_params(conn: Any, function: str) -> set[str]:
    """Parameter names of the load function module; empty when it does not exist."""
    from sap.base import SAPConnectorError

    try:
        res = conn.call("RFC_GET_FUNCTION_INTERFACE", FUNCNAME=function)
    except SAPConnectorError:
        return set()
    return {(p.get("PARAMETER") or "").strip() for p in res.get("PARAMS") or []}


def target_refusal(source: dict, target: dict, write: bool) -> Optional[str]:
    """Why staging into ``target`` is refused, or None. Every mode: source and target differ (check_safety) and the
    target is not a production system (sap_systems.environment PRD). A write (test run or load) also needs the
    target flagged as a migration target."""
    from api.services.migration.instance_move import check_safety

    if str(target.get("environment") or "").upper() == "PRD":
        return "The target is a production system; Meridian fills staging tables in non-production systems only."
    return check_safety(source, target, dry_run=not write)


def load(conn: Any, function: str, table: str, df: pd.DataFrame, fields: list[StagingField],
         testrun: bool, batch_size: int = BATCH_SIZE) -> dict:
    """Validate, then send one table to the load function in batches. Refuses (``status`` refused) without calling
    SAP when the validation fails or the function lacks the interface. A test run needs IV_TESTRUN on the function.
    A batch with an E or A message stops the table; ``rows`` counts the rows of the batches written before it."""
    report = validate(df, fields)
    if not report["ok"]:
        return {"table": table, "status": "refused", "reason": "validation", "validation": report}
    params = function_params(conn, function)
    if not REQUIRED_PARAMS <= params:
        return {"table": table, "status": "refused", "reason": "interface", "validation": report}
    if testrun and "IV_TESTRUN" not in params:
        return {"table": table, "status": "skipped", "reason": "no_testrun", "validation": report}
    head, *body = rows_of(df, report["columns"], fields)
    size = max(1, batch_size)
    msgs: list[dict] = []
    written, failed, batches = 0, False, 0
    for i in range(0, len(body), size):
        chunk = body[i:i + size]
        call: dict = {"IV_TABNAME": table, "IT_DATA": [{"WA": r} for r in [head, *chunk]]}
        if "IV_TESTRUN" in params:
            call["IV_TESTRUN"] = "X" if testrun else ""
        res = conn.call(function, **call)
        batches += 1
        got = [{"type": m.get("TYPE"), "message": m.get("MESSAGE")} for m in res.get("ET_RETURN") or []]
        msgs.extend(got)
        if any(m["type"] in ("E", "A") for m in got):
            failed = True
            break
        written += 0 if testrun else len(chunk)
    status = "error" if failed else ("checked" if testrun else "written")
    return {"table": table, "status": status, "rows": written, "batches": batches, "messages": msgs[:50],
            "validation": report}


RULE_SAMPLE = 20
# the data table's own rules that judge a value as sent; its key and required rules are the staging table's to state
_VALUE_FAMILIES = ("max_length", "type", "fixed_value", "check_table")


def target_findings(rules: list[dict], values: Optional[dict], pick: dict[str, str], tables: dict[str, pd.DataFrame],
                    staging: dict[str, list[StagingField]]) -> dict:
    """The destination's target rules (sap/ddic_target_rules.py, stored per system) run on each load table as it will
    be sent, before any write, as a SuccessFactors load's dry run runs them (sap.sf_target_rules.dry_run): a staging
    table's own rules (keys, lengths, types, the Cockpit object's mandatory fields) on its rows, and the value rules
    of the DDIC table the rows came from (lengths, types, fixed values, check tables; its key rules are left to the
    staging table, whose structure the Cockpit fills). A high rule's finding is an error and blocks the load; the
    rest are warnings. Values are judged in the form the writer sends (``_cell``: DATS YYYYMMDD).

    Returns {"tables": {load table: {errors, warnings, records, by_rule {rule: records}}}, "not_run": {rule: why},
    "rules": n}. Nothing is sent."""
    from sap.sf_target_rules import dry_run

    out: dict = {"tables": {}, "not_run": {}, "rules": len(rules)}
    for t, st in pick.items():
        fields = staging.get(st) or []
        by_name = {f.name: f for f in fields}
        df = tables[t]
        cols = [c for c in df.columns if c in by_name]
        keys = [f.name for f in fields if f.key and f.type != "CLNT" and f.name in cols]
        recs = []
        for i, r in enumerate(df[cols].to_dict(orient="records")):
            p = {c: _cell(r[c], by_name[c]) for c in cols}
            recs.append(("|".join(f"{k}={p[k]}" for k in keys) if keys else f"row:{i + 1}", p))
        sel = [r for r in rules if r["set"] == st
               or (r["set"] == t and r["family"] in _VALUE_FAMILIES and r["field"].split(".", 1)[1] in cols)]
        got = dry_run(None, sel, {st: recs, t: recs} if t != st else {st: recs}, values)
        out["not_run"].update(got["not_run"])
        per: dict[str, list[dict]] = {}
        for s in (st, t):
            for k, fs in got["records"].get(s, {}).items():
                per.setdefault(k, []).extend(fs)
        by_rule: dict[str, int] = {}
        for fs in per.values():
            for rule in {f["rule"] for f in fs}:
                by_rule[rule] = by_rule.get(rule, 0) + 1
        sev = {r["id"]: r["severity"] for r in sel}
        text = {r["id"]: str(r.get("message") or "") for r in sel}
        out["tables"][t] = {
            "errors": sum(1 for fs in per.values() if any(f["severity"] == "high" for f in fs)),
            "warnings": sum(1 for fs in per.values() if not any(f["severity"] == "high" for f in fs)),
            "records": len(per),
            "by_rule": [{"rule": k, "records": n, "severity": sev.get(k, ""), "message": text.get(k, "")}
                        for k, n in sorted(by_rule.items(), key=lambda x: -x[1])[:RULE_SAMPLE]]}
    return out


class StagingWriter(Protocol):
    """Writes one staging table. ``testrun`` writes nothing."""

    def write(self, table: str, df: pd.DataFrame, fields: list[StagingField], testrun: bool) -> dict: ...


@dataclass(frozen=True)
class FunctionModuleWriter:
    """The customer function module path (see the module docstring); the only StagingWriter today."""

    conn: Any
    function: str
    batch_size: int = BATCH_SIZE

    def write(self, table: str, df: pd.DataFrame, fields: list[StagingField], testrun: bool) -> dict:
        return load(self.conn, self.function, table, df, fields, testrun, self.batch_size)
