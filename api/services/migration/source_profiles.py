"""Source profiles: how a source that is not SAP is read, as data, so any HR export or database can feed a load.

    file or database --profile--> {pack source table: frame} --mapping pack--> canonical --> destination rows

A **profile** is a dict (kept with the plan or sent by the upload screen), never code:

- ``kind``: ``file`` (CSV, TSV, XLSX and the rest workbook_formats.read_source reads), ``sqlite`` (a table of an
  uploaded SQLite database) or ``connection`` (a table of a registered read-only database connection);
- ``source_table`` and ``schema``: the database table a ``sqlite`` or ``connection`` profile reads;
- ``table``: the pack source table the rows feed (a file's stem, a sheet's name or the database table by default);
- ``sheet``: a workbook's sheet (None: every sheet, each its own table);
- ``header_row``: 1-based row of the headers (rows above it are titles and are skipped);
- ``delimiter``, ``encoding``: a text file's (None: sniffed by workbook_formats);
- ``date_format``: a strftime pattern (``%d.%m.%Y``); ``date_columns`` the columns written in it, turned into ISO
  days at read, so the pack sees one date shape whatever the source wrote;
- ``decimal``: ``","`` for an export that writes ``0,8`` and ``5.000,25``; those become ``0.8`` and ``5000.25``;
- ``keys``: the columns that identify a row (the profile counts blank and repeated keys);
- ``columns``: ``{source header: pack column}``, how the ``generic_hr_csv`` pack (and any other) meets an export
  with its own headers. The pack names neutral columns; the user names which of theirs is which.

``sniff`` proposes a profile from the bytes; the user corrects it; ``read_file``, ``read_sqlite`` and
``read_connection`` apply it. Reports carry counts and column names, never values.

**Databases are read-only by construction.** A database server is a connection registered through the external
database source (api/services/external_db.py, table external_db_connections): tenant-scoped, password encrypted with
the system credential key, address checked, read-only session, statement timeout, row cap. A profile names a table
and the table is read whole (``SELECT * FROM schema.table``, identifiers quoted by psycopg2); no SQL text comes from
a profile. An uploaded SQLite database is opened from a private temporary copy ``mode=ro`` with ``PRAGMA
query_only``, and only a table its own catalogue lists is read.
"""
from __future__ import annotations

import csv
import datetime as dt
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any, Optional

import pandas as pd

from api.services.migration.workbook_formats import leaves, read_source, too_many_rows

# day first before month first: on a tie (every value fits both) the profile says ambiguous and the user picks
DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%Y.%m.%d", "%d.%m.%y",
                "%d/%m/%y")
ISO = "%Y-%m-%d"
SNIFF_ROWS = 20  # header search depth
SAMPLE = 500  # values per column the date sniff reads
MAX_SQL_ROWS = 2_000_000
SQL_DIALECTS = ("sqlite", "postgresql")


_DECIMAL_COMMA = r"-?(\d{1,3}(\.\d{3})+|\d+),\d+"


class ProfileError(ValueError):
    """A source or profile that cannot be read; the message is safe to show."""


# ── files ────────────────────────────────────────────────────────────────────


def _text(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, (dt.datetime, dt.date)):
        return v.strftime(ISO)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, Decimal):
        return format(v, "f")
    return str(v).strip()


def _header_row(rows: list[tuple]) -> int:
    """1-based: the first of the top rows with the most filled cells (titles above a header fill fewer)."""
    top = rows[:SNIFF_ROWS]
    filled: list[int] = [sum(1 for c in r if _text(c)) for r in top]
    most = max(filled, default=0)
    return filled.index(most) + 1 if most else 1


def _fits(values: list[str], fmt: str) -> bool:
    try:
        for v in values:
            dt.datetime.strptime(v, fmt)
    except ValueError:
        return False
    return True


def sniff_dates(df: pd.DataFrame) -> dict:
    """{date_format, date_columns, iso_columns, ambiguous}: the non-ISO format most date columns are written in
    (every sampled value parses), the columns in it, the columns already ISO, and whether another format fits the
    same columns as well (day and month first both parse every value: the user must say which)."""
    fits: dict[str, list[str]] = {}
    iso: list[str] = []
    for col in df.columns:
        vals = [v for v in df[col].head(SAMPLE) if v]
        if not vals:
            continue
        ok = [f for f in DATE_FORMATS if _fits(vals, f)]
        if ISO in ok:
            iso.append(col)
        elif ok:
            fits[col] = ok
    counts: dict[str, int] = {}
    for ok in fits.values():
        for f in ok:
            counts[f] = counts.get(f, 0) + 1
    if not counts:
        return {"date_format": None, "date_columns": [], "iso_columns": iso, "ambiguous": []}
    best = max(counts.values())
    top = [f for f in DATE_FORMATS if counts.get(f) == best]
    fmt = top[0]
    return {"date_format": fmt, "date_columns": [c for c, ok in fits.items() if fmt in ok], "iso_columns": iso,
            "ambiguous": top[1:]}


def _frame(rows: list[tuple], header_row: int) -> pd.DataFrame:
    if len(rows) < header_row:
        return pd.DataFrame(dtype=object)
    header = [_text(h) for h in rows[header_row - 1]]
    while header and not header[-1]:
        header.pop()
    body = [[_text(c) for c in r][:len(header)] for r in rows[header_row:]]
    body = [r + [""] * (len(header) - len(r)) for r in body if any(r)]
    return pd.DataFrame(body, columns=header, dtype=object)


def apply_profile(df: pd.DataFrame, profile: dict) -> tuple[pd.DataFrame, dict]:
    """The frame as the pack sees it: dates in ``date_columns`` turned from ``date_format`` into ISO days, columns
    renamed by ``columns``. Report: rows, columns, date cells that did not parse (left as they are, so the dry run
    names them), keys blank or repeated, and renamed columns the source lacks."""
    df = df.copy()
    fmt, misses = profile.get("date_format"), 0
    for col in profile.get("date_columns") or []:
        if fmt and col in df.columns:
            s = df[col]
            parsed = pd.to_datetime(s, format=fmt, errors="coerce")
            hit = parsed.notna()
            misses += int(((s != "") & ~hit).sum())
            df.loc[hit, col] = parsed[hit].dt.strftime(ISO)
    if profile.get("decimal") == ",":
        for col in df.columns:
            s = df[col]
            hit = s.str.fullmatch(_DECIMAL_COMMA).fillna(False).astype(bool)
            if hit.any():
                df.loc[hit, col] = s[hit].str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    ren = profile.get("columns") or {}
    missing = sorted(c for c in ren if c not in df.columns)
    df = df.rename(columns={a: b for a, b in ren.items() if a in df.columns})
    keys = [k for k in (profile.get("keys") or []) if k in df.columns or ren.get(k) in df.columns]
    keys = [ren.get(k, k) for k in keys]
    report = {"rows": len(df), "columns": list(df.columns), "date_cells_unparsed": misses,
              "columns_missing": missing}
    if keys:
        blank = (df[keys] == "").any(axis=1)
        report["keys"] = {"columns": keys, "blank": int(blank.sum()),
                          "repeated": int(df[~blank].duplicated(keys).sum())}
    return df, report


def _tables(data: bytes, filename: str, delimiter: Optional[str], encoding: Optional[str]) -> list[tuple[str, str, list]]:
    """[(table, sheet, rows)] of a file: a delimited file is one table named by its stem, a workbook one per sheet."""
    src = read_source(data, filename, delimiter=delimiter, encoding=encoding)
    out = []
    for leaf in leaves(src):
        for sheet, rows in leaf.sheets:
            name = PurePosixPath(leaf.name or filename).stem if leaf.format == "delimited" else sheet
            out.append((name, sheet, rows))
    return out


def sniff(data: bytes, filename: str) -> list[dict]:
    """A proposed profile per table of the file, with what was found: [{profile, report}]. A text file's delimiter
    is the one that splits the most of its top lines into the same, largest number of fields, so a title line
    above the header does not decide it."""
    if is_sqlite(data):
        return _sniff_sqlite(data)
    src = read_source(data, filename, delimiter=_sniff_delimiter(data))
    out = []
    for leaf in leaves(src):
        for sheet, rows in leaf.sheets:
            if not rows:
                continue
            table = PurePosixPath(leaf.name or filename).stem if leaf.format == "delimited" else sheet
            hr = _header_row(rows)
            df = _frame(rows, hr)
            dates = sniff_dates(df)
            prof = {"kind": "file", "table": table, "sheet": None if leaf.format == "delimited" else sheet,
                    "header_row": hr, "delimiter": leaf.delimiter if leaf.format == "delimited" else None,
                    "encoding": leaf.encoding if leaf.format == "delimited" else None,
                    "date_format": dates["date_format"], "date_columns": dates["date_columns"], "keys": [],
                    "columns": {}}
            _, rep = apply_profile(df, prof)
            out.append({"profile": prof, "report": {**rep, "format": leaf.format, "iso_columns": dates["iso_columns"],
                                                    "ambiguous_formats": dates["ambiguous"]}})
    return out


def _sniff_sqlite(data: bytes) -> list[dict]:
    db = SqliteFile(data)
    try:
        out = []
        for name in db.tables():
            df, _ = db.read({"source_table": name})
            dates = sniff_dates(df)
            prof = {"kind": "sqlite", "source_table": name, "table": name, "date_format": dates["date_format"],
                    "date_columns": dates["date_columns"], "keys": [], "columns": {}}
            _, rep = apply_profile(df, prof)
            out.append({"profile": prof, "report": {**rep, "format": "sqlite", "iso_columns": dates["iso_columns"],
                                                    "ambiguous_formats": dates["ambiguous"]}})
        return out
    finally:
        db.close()


DELIMITERS = ",;\t|~^#!:"


def _sniff_delimiter(data: bytes) -> Optional[str]:
    """None for a workbook or XML (their own reader decides); else the delimiter whose most common field count
    over the top lines is largest (ties: the earlier in DELIMITERS)."""
    if data[:2] == b"PK" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return None
    try:
        text = data[:65536].decode("utf-8")
    except UnicodeDecodeError:
        text = data[:65536].decode("cp1252", errors="replace")
    text = text.lstrip("\ufeff")
    if text.lstrip().startswith("<"):
        return None
    lines = [ln for ln in text.splitlines()[:SNIFF_ROWS + 1] if ln.strip()][:SNIFF_ROWS]
    best, score = None, 1
    for d in DELIMITERS:
        widths: list[int] = [len(r) for r in csv.reader(lines, delimiter=d)]
        if not widths:
            continue
        n = max(set(widths), key=lambda c: (widths.count(c), c))
        if n > score:
            best, score = d, n
    return best


def read_file(data: bytes, filename: str, profiles: list[dict]) -> tuple[dict[str, pd.DataFrame], dict]:
    """{pack source table: frame} of one file under its profiles and the per-table reports. A profile with a
    ``sheet`` reads that sheet; one without reads the file's single table (a delimited file) or every sheet."""
    first = profiles[0] if profiles else {"kind": "file"}
    out, reports = {}, {}
    for name, sheet, rows in _tables(data, filename, first.get("delimiter"), first.get("encoding")):
        prof = next((p for p in profiles if p.get("sheet") == sheet), None) or next(
            (p for p in profiles if not p.get("sheet")), None)
        if prof is None:
            continue
        df, rep = apply_profile(_frame(rows, int(prof.get("header_row") or 1)), prof)
        table = (prof.get("table") if prof.get("sheet") or len(profiles) == 1 else None) or name
        out[table], reports[table] = df, rep
    return out, reports


# ── read-only databases ──────────────────────────────────────────────────────

SQLITE_MAGIC = b"SQLite format 3\x00"


def is_sqlite(data: bytes) -> bool:
    return data[:16] == SQLITE_MAGIC


class SqliteFile:
    """An uploaded SQLite database, read from a private temporary copy opened ``mode=ro`` with ``query_only`` on:
    the connection cannot write. Only ``SELECT * FROM "<table>"`` is sent, for a table the file's own
    sqlite_master lists (the name is checked against that list and quoted), never SQL text from a user."""

    def __init__(self, data: bytes) -> None:
        import sqlite3
        import tempfile

        if not is_sqlite(data):
            raise ProfileError("This file is not a SQLite database.")
        self._tmp = tempfile.NamedTemporaryFile(suffix=".sqlite")  # noqa: SIM115 - closed in close()
        self._tmp.write(data)
        self._tmp.flush()
        try:
            self.con = sqlite3.connect(f"{Path(self._tmp.name).as_uri()}?mode=ro", uri=True)
            self.con.execute("PRAGMA query_only = ON")
            self.con.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError:
            self._tmp.close()
            raise ProfileError("This SQLite database could not be read. It may be damaged.") from None

    def close(self) -> None:
        self.con.close()
        self._tmp.close()

    def tables(self) -> dict[str, list[str]]:
        """{table or view: columns} as the file's own catalogue names them."""
        names = [r[0] for r in self.con.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: [r[1] for r in self.con.execute(f"PRAGMA table_info({_quoted(n)})")] for n in names}

    def read(self, profile: dict, max_rows: int = MAX_SQL_ROWS) -> tuple[pd.DataFrame, dict]:
        name = profile["source_table"]
        if name not in self.tables():
            raise ProfileError(f"The database has no table or view {name}.")
        cur = self.con.execute(f"SELECT * FROM {_quoted(name)}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(max_rows + 1)
        if len(rows) > max_rows:
            raise ProfileError(too_many_rows(max_rows))
        return apply_profile(pd.DataFrame([[_text(v) for v in r] for r in rows], columns=cols, dtype=object), profile)


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_sqlite(data: bytes, profiles: list[dict]) -> tuple[dict[str, pd.DataFrame], dict]:
    """{pack source table: frame} and reports of an uploaded SQLite database's profiled tables."""
    db = SqliteFile(data)
    try:
        return _read_tables(db.read, profiles)
    finally:
        db.close()


def read_connection(conn: dict, password: str, profiles: list[dict]) -> tuple[dict[str, pd.DataFrame], dict]:
    """{pack source table: frame} and reports of a registered database connection's profiled tables (Postgres,
    api/services/external_db.py: checked address, read-only session, statement timeout, row cap). A table the row
    cap cuts is refused, never loaded in part."""
    from api.services import external_db as xdb

    def _one(p: dict) -> tuple[pd.DataFrame, dict]:
        try:
            df, cut = xdb.fetch(conn, password, table=(p.get("schema") or "public", p["source_table"]), query=None)
        except xdb.ExternalDbError as e:
            raise ProfileError(e.detail) from None
        if cut:
            raise ProfileError(too_many_rows(xdb.MAX_ROWS))
        return apply_profile(df.astype(object).map(_text), p)

    return _read_tables(_one, profiles)


def _read_tables(read, profiles: list[dict]) -> tuple[dict[str, pd.DataFrame], dict]:
    out, reports = {}, {}
    for p in profiles:
        df, rep = read(p)
        table = p.get("table") or p["source_table"]
        out[table], reports[table] = df, rep
    return out, reports


# ── the dry run of a profiled source ─────────────────────────────────────────


def dry_run(pack: dict, sources: dict[str, pd.DataFrame], cat: dict, values: Optional[dict] = None,
            meta_xml: Optional[str] = None) -> dict:
    """Profiled source frames through ``pack`` to destination rows, checked as the move's dry run checks them
    (instance_move.dry_run_findings: the destination's $metadata and the target rules generated from its catalogue
    and, with ``values``, its live values). Nothing is sent anywhere. Counts and rule ids only, no values."""
    from api.services.migration import instance_move as im
    from api.services.migration import mapping_packs as mp
    from sap import sf_target_rules as tr

    v = mp.validate(pack, mp.source_fields_file(sources), cat)
    res = mp.apply(pack, sources, cat)
    steps = [{"entity": ent, "method": im.method_of(ent), "raw": True, "table": None,
              "batches": [[(k, {x: v for x, v in p.items() if im._base_prop(x) not in im._read_only(cat, ent)})
                           for k, p, _ in rows]]} for ent, rows in res["rows"].items()]
    links = im.link_navigations(steps, cat)  # as the move's _steps does: a navigation code becomes a link
    rules = tr.generate(cat)["rules"]
    meta = im.parse_metadata(meta_xml) if meta_xml else None
    ran = im.dry_run_findings(steps, None, meta, None, (), "no $metadata document given",
                              {"cat": cat, "values": values, "rules": rules})
    per: dict[str, dict] = {}
    reasons: dict[str, int] = {}
    for s in steps:
        recs = [k for b in s["batches"] for k, _ in b]
        found = s.get("findings") or {}
        failed = [k for k in recs if any(sev == "error" for sev, _ in found.get(k, ()))]
        warned = [k for k in recs if k not in failed and found.get(k)]
        per[s["entity"]] = {"records": len(recs), "failed": len(failed), "warnings": len(warned)}
        for k in recs:
            for sev, msg in found.get(k, ()):
                if sev == "error":
                    reasons[msg[:160]] = reasons.get(msg[:160], 0) + 1
    rep = res["report"]
    return {"clean": v["valid"] and not any(e["failed"] for e in per.values()),
            "validation": {"valid": v["valid"], "counts": v["counts"], "errors": v["errors"][:50]},
            "entities": per, "errors_by_reason": dict(sorted(reasons.items(), key=lambda x: -x[1])[:50]),
            "checks_run": ran["checks_run"], "not_run": ran["not_run"],
            "links": links, "canonical_rows": {t: n for t, n in rep["rows"].items() if n}, "cells": rep["cells"],
            "missing_sources": rep["missing_sources"], "unmapped_values": {k: len(x) for k, x in
                                                                          rep["unmapped_values"].items()}}
