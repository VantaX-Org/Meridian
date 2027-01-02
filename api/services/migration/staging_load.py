"""Write a migration run's cleaned records into the staging tables of an S/4HANA Migration Cockpit object.

The Migration Cockpit's "staging tables" approach generates one database table per source structure of a migration
object (names start /1LT/DS) and records which table belongs to which object and structure in /1LT/DS_MAPPING.
Nothing here names a staging table or a staging field. Everything is read from the target at runtime:

* ``discover``: the columns of /1LT/DS_MAPPING (DDIF_FIELDINFO_GET), then its rows; a staging table is any value in
  a row that starts /1LT/DS and that DDIF_FIELDINFO_GET confirms as a table.
* ``fields_of``: each staging table's fields, keys, types and lengths (DDIF_FIELDINFO_GET).
* ``validate``: the dry run. Columns the staging table lacks, key fields missing or blank, values longer than the
  field, values the transport cannot carry. Pure; nothing is written.
* ``load``: the legacy writer's send (see below), after the same validation.

/1LT/DS_MAPPING (from 1809 FPS0, in the schema that holds the staging tables) records the migration object, the
source structure and the staging table of every staging table [R9: https://community.sap.com/topics/s4hana-migration-cockpit/faq,
KBA 2733253]. SAP's synonym procedure reads it by SYS_ID and MT_ID and takes COBJ_IDENT, STRUCT_IDENT and STAGING_TAB
(https://blogs.sap.com/2020/04/15/sap-s-4hana-migration-cockpit-creating-and-using-synonyms-for-renaming-staging-tables/).
``discover`` uses those columns when the target's DDIC has them, and otherwise falls back to any column.

How staging tables are filled, as SAP documents it [R9, KBA 3588725 "FAQ staging tables",
https://userapps.support.sap.com/sap/support/knowledge/en/3588725]: the Cockpit's own XML or CSV template upload (from 2020,
https://blogs.sap.com/2023/02/06/sap-s-4hana-migration-cockpit-transferring-data-from-csv-template-files-to-staging-tables/),
or, for staging tables in a remote SAP HANA schema, SQL into that schema from an ETL tool or "directly on the SAP HANA
database" (SAP Data Services, HANA Studio:
https://www.sap.com/documents/2019/09/a6b88549-687d-0010-87a3-c30de2ffd8ff.html,
https://blogs.sap.com/2019/12/02/sap-s-4-hana-migration-cockpit-migrating-data-using-staging-tables-and-methods-for-populating-the-staging-tables/).
With a local schema only the XML template files fill them. SE16 and SE16N are not supported for staging data. SAP
documents no generic RFC-enabled function module or API that inserts into a staging table. Meridian therefore fills
staging tables three ways, chosen per load (api/routes/staging_load.py, ``PATHS``):

* ``cockpit_file`` (the default): the approved filled collection workbook written into the project's own Cockpit
  template file (cockpit_templates.to_cockpit), which the customer uploads in the Migration Cockpit. Meridian writes
  nothing to SAP.
* ``hana_sql``: parameterised INSERTs into the staging tables of the remote SAP HANA staging schema, through SAP's
  HANA client (api/services/migration/staging_hana.py, ``HanaSqlWriter``), only into tables /1LT/DS_MAPPING names,
  with the defaults KBA 3588725 asks of a direct write (``sql_rows``). For S/4HANA Cloud Public Edition this is the
  SAP HANA Cloud schema the Cockpit reaches through communication scenario SAP_COM_0678.
* ``function_module`` (legacy, off unless MERIDIAN_STAGING_LOAD_FUNCTION names one, not certifiable): a function
  module the customer writes (``FunctionModuleWriter``); sap/interfaces.yaml registers it with state ``customer``, so
  the clean-core policies ``released`` and ``classic`` refuse it before it is called.

The legacy function module's interface, checked with RFC_GET_FUNCTION_INTERFACE before any call:

* importing ``IV_TABNAME`` (the staging table) and, optionally, ``IV_TESTRUN`` ('X' = check only, write nothing);
* tables ``IT_DATA`` of type TAB512: the first row is the staging field names, then one row per record, values
  separated by a horizontal tab, in the order of the first row. Numbers use '.' as the decimal separator;
* tables or exporting ``ET_RETURN`` of type BAPIRET2: the messages. Any E or A message means nothing was written.

The module splits each row at the tab, moves the values into the staging structure by field name and inserts.
Writing is gated by the routes (api/routes/staging_load.py): the server flag, the tenant sandbox, ``target_refusal``
(check_safety's migration-target flag, source differs from target, never a PRD system), auth_preflight and a four-eyes
approval by someone other than the user starting the load, of exactly the rows sent (``rows_sha256``) or the workbook's
bytes. Meridian fills the staging tables only: the Cockpit's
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
    type: str        # the DDIC data type (DDIF_FIELDINFO_GET), or the SAP HANA column type (staging_hana)
    length: int
    decimals: int = 0
    nullable: bool = False           # SAP HANA: the column accepts NULL
    default: Optional[str] = None    # SAP HANA: the column's DEFAULT value


# KBA 3588725: a direct database write sets what the Cockpit's own upload would: a NOT NULL field its default, NUMC
# with leading zeros, DATS 00000000, TIMS 000000. The DDIC initial value of each type, for fields read from the DDIC.
_INITIAL = {"NUMC": None, "DATS": "00000000", "TIMS": "000000", "DEC": "0", "QUAN": "0", "CURR": "0", "INT1": "0",
            "INT2": "0", "INT4": "0", "INT8": "0", "FLTP": "0"} | {t: "" for t in CHAR_TYPES - {"NUMC", "DATS", "TIMS"}}
# SAP HANA character column types: a value longer than the column is refused
SQL_CHAR_TYPES = {"NVARCHAR", "VARCHAR", "NCHAR", "CHAR", "ALPHANUM", "SHORTTEXT"}


def blank_value(f: StagingField) -> Optional[str]:
    """What a blank value is written as (KBA 3588725): the column's DEFAULT, else the DDIC type's initial value (NUMC
    zeros over its length); None when neither is known."""
    if f.default is not None:
        return f.default
    if f.type == "NUMC":
        return "0" * max(f.length, 1)
    return _INITIAL.get(f.type)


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
    """The value as the staging field holds it: DATS YYYYMMDD and TIMS HHMMSS from the canonical ISO forms. A SAP
    HANA character column of 8 (6) characters takes an ISO date (time) in the same form: it is how ABAP stores DATS
    (TIMS) in the database, and no other reading lets the ISO value fit the column."""
    t = _text(v)
    if f is None:
        return t
    kind = f.type if f.type in ("DATS", "TIMS") else (
        {8: "DATS", 6: "TIMS"}.get(f.length, "") if f.type in SQL_CHAR_TYPES else "")
    if kind:
        m = (_ISO_DATE if kind == "DATS" else _ISO_TIME).fullmatch(t)
        if m:
            return "".join(m.groups())
    return t


def validate(df: pd.DataFrame, fields: list[StagingField], transport: str = "tab512") -> dict:
    """Dry run of one table: what the staging table would refuse. ``ok`` is False on any error.

    ``transport``: ``tab512`` (the legacy function module's IT_DATA rows: no tab or line break, 512 characters a row),
    ``file`` (the Cockpit's own template file: keys and lengths only) or ``sql`` (parameterised INSERTs into the remote SAP HANA schema, ``sql_rows``). For ``sql`` it also says what
    KBA 3588725 asks of a direct write: ``defaults`` counts the blank values written as the field's default or DDIC
    initial value (NUMC zeros, DATS 00000000, TIMS 000000), ``numc_padded`` the NUMC values given leading zeros,
    ``numc_not_digits`` the NUMC values that are not digits (an error) and ``not_null_blank`` the blanks in a NOT NULL
    column whose default Meridian cannot read (an error: fill the value)."""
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
        if (f.type in CHAR_TYPES or f.type in SQL_CHAR_TYPES) and f.length:
            n = int(sum(len(_cell(v, f)) > f.length for v in df[c]))
            if n:
                too_long[c] = n
    blank_keys = {k: n for k, n in blank_keys.items() if n}
    out: dict[str, Any] = {"rows": len(df), "columns": cols, "unknown_columns": unknown, "missing_keys": missing_keys,
                           "blank_keys": blank_keys, "too_long": too_long}
    if transport == "sql":
        kba = _kba(df, [by_name[c] for c in cols])
        out.update(kba, transport="sql")
        errors = bool(missing_keys or blank_keys or too_long or kba["numc_not_digits"] or kba["not_null_blank"])
    elif transport == "file":  # the Cockpit's own template upload: the Cockpit reads the file, no transport limits
        out["transport"] = "file"
        errors = bool(missing_keys or blank_keys or too_long)
    else:
        bad_chars = int(sum(SEP in _text(v) or "\n" in _text(v) for c in cols for v in df[c]))
        wide = int(sum(len(r) > ROW_WIDTH for r in rows_of(df, cols, fields)[1:]))
        out.update(tab_or_newline_values=bad_chars, rows_over_512=wide)
        errors = bool(missing_keys or blank_keys or too_long or bad_chars or wide or len(SEP.join(cols)) > ROW_WIDTH)
    out["ok"] = not errors and bool(cols) and len(df) > 0
    return out


def _kba(df: pd.DataFrame, fields: list[StagingField]) -> dict[str, dict[str, int]]:
    """Per field, the counts ``validate`` reports for a direct SQL write (KBA 3588725)."""
    out: dict[str, dict[str, int]] = {"defaults": {}, "numc_padded": {}, "numc_not_digits": {}, "not_null_blank": {}}
    for f in fields:
        vals = [_cell(v, f) for v in df[f.name]]
        blank = sum(v == "" for v in vals)
        if blank and blank_value(f) is not None:
            out["defaults"][f.name] = blank
        elif blank and not f.nullable:
            out["not_null_blank"][f.name] = blank
        if f.type == "NUMC":
            if bad := sum(v != "" and not v.isdigit() for v in vals):
                out["numc_not_digits"][f.name] = bad
            if short := sum(v.isdigit() and len(v) < f.length for v in vals):
                out["numc_padded"][f.name] = short
    return out


def sql_rows(df: pd.DataFrame, cols: list[str], fields: list[StagingField]) -> list[tuple[Optional[str], ...]]:
    """The rows as the SQL writer binds them: DDIC form (``_cell``), NUMC with leading zeros, a blank as the field's
    default or initial value (KBA 3588725), else NULL. ``validate(transport="sql")`` refuses what this cannot bind."""
    by_name = {f.name: f for f in fields}
    fs = [by_name[c] for c in cols]

    def one(v: Any, f: StagingField) -> Optional[str]:
        t = _cell(v, f)
        if t == "":
            return blank_value(f)
        if f.type == "NUMC" and t.isdigit():
            return t.zfill(f.length)
        return t
    return [tuple(one(v, f) for v, f in zip(r, fs)) for r in df[cols].itertuples(index=False)]


def rows_doc(tables: list[tuple[str, pd.DataFrame, list[StagingField]]]) -> bytes:
    """What a load sends, as one JSON document: per staging table (sorted), its name, the columns and every row in the
    form the writer takes (``_cell``). Its sha256 is ``rows_sha256``; a dry run keeps it as the load's payload
    (load_payloads), and the worker sends the rows read back from it (``rows_frames``)."""
    import json

    doc = []
    for table, df, fields in sorted(tables, key=lambda x: x[0]):
        by_name = {f.name: f for f in fields}
        cols = [c for c in df.columns if c in by_name]
        doc.append([table, cols, [[_cell(v, by_name[c]) for v, c in zip(r, cols)]
                                  for r in df[cols].itertuples(index=False)]])
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()


def rows_sha256(tables: list[tuple[str, pd.DataFrame, list[StagingField]]]) -> str:
    """sha256 of what a load sends (``rows_doc``). A second user approves this; the gate refuses a load whose rows
    hash differently. The path (SQL or function module) does not change it: both send these rows, each in its own
    transport."""
    import hashlib

    return hashlib.sha256(rows_doc(tables)).hexdigest()


def rows_frames(doc: bytes) -> dict[str, pd.DataFrame]:
    """The staging tables of a ``rows_doc``, each a frame of its cells as sent. ``_cell`` of a cell is the cell, so
    the rows hash again to the same ``rows_sha256``."""
    import json

    return {t: pd.DataFrame(rows, columns=cols, dtype=object) for t, cols, rows in json.loads(doc)}


def rows_of(df: pd.DataFrame, cols: list[str], fields: Optional[list[StagingField]] = None) -> list[str]:
    """IT_DATA rows: the field names, then one tab-separated row per record (dates and times in DDIC form)."""
    by_name = {f.name: f for f in fields or []}
    fs = [by_name.get(c) for c in cols]
    return [SEP.join(cols)] + [SEP.join(_cell(v, f) for v, f in zip(r, fs)) for r in df[cols].itertuples(index=False)]


from api.services.live_write_gate import target_refusal  # noqa: E402,F401  (the gate owns it)


def function_params(conn: Any, function: str) -> set[str]:
    """Parameter names of the load function module; empty when it does not exist."""
    from sap.base import SAPConnectorError

    try:
        res = conn.call("RFC_GET_FUNCTION_INTERFACE", FUNCNAME=function)
    except SAPConnectorError:
        return set()
    return {(p.get("PARAMETER") or "").strip() for p in res.get("PARAMS") or []}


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
        msg_keys = {r["id"]: {k: r[k] for k in ("message_key", "message_params", "message_texts") if r.get(k)} for r in sel}
        out["tables"][t] = {
            "errors": sum(1 for fs in per.values() if any(f["severity"] == "high" for f in fs)),
            "warnings": sum(1 for fs in per.values() if not any(f["severity"] == "high" for f in fs)),
            "records": len(per),
            "by_rule": [{"rule": k, "records": n, "severity": sev.get(k, ""), "message": text.get(k, ""),
                         **msg_keys.get(k, {})}
                        for k, n in sorted(by_rule.items(), key=lambda x: -x[1])[:RULE_SAMPLE]]}
    return out


class StagingWriter(Protocol):
    """Writes one staging table; ``testrun`` writes nothing. ``finish`` ends the load: it commits what was written
    when ``ok`` and the writer holds a transaction, else takes it back (a no-op where nothing can be taken back)."""

    def write(self, table: str, df: pd.DataFrame, fields: list[StagingField], testrun: bool) -> dict: ...

    def finish(self, ok: bool) -> dict: ...


@dataclass(frozen=True)
class FunctionModuleWriter:
    """The legacy path (see the module docstring): a function module the customer writes. Not certifiable: it is a
    customer object, not an SAP-documented way to fill staging tables; off unless MERIDIAN_STAGING_LOAD_FUNCTION
    names one and the load asks for path ``function_module``."""

    conn: Any
    function: str
    batch_size: int = BATCH_SIZE
    transport: str = "tab512"

    def write(self, table: str, df: pd.DataFrame, fields: list[StagingField], testrun: bool) -> dict:
        return load(self.conn, self.function, table, df, fields, testrun, self.batch_size)

    def finish(self, ok: bool) -> dict:
        # ponytail: each call of the function commits its own batch; nothing to take back (the Cockpit re-loads)
        return {"committed": ok, "rolled_back": False}
