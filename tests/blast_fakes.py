"""Fakes for the open-document tests: a DuckDB connection holding evidence tables as views, and a session that records
what blast.build writes (lane A's process_evidence is faked the same way: views, current, coverage, is_stale)."""
from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace

import duckdb

from api.services import blast

TID = str(uuid.uuid4())
SID = str(uuid.uuid4())
RID = str(uuid.uuid4())


def run(system_type: str = "ecc") -> dict:
    return {"id": RID, "tenant_id": TID, "system_id": SID, "system_type": system_type, "version_id": str(uuid.uuid4()),
            "evidence_date": date.today(), "doc_from": date(2024, 1, 1), "status": "done"}


class _Res:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def scalar(self):
        return self.rows[0][0] if self.rows else None

    first = fetchone

    def mappings(self):
        return self


class FakeSession:
    """execute() answers empty; INSERTs into open_document_totals are kept in ``inserted``."""

    def __init__(self) -> None:
        self.inserted: list[dict] = []
        self.deleted = 0

    def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.startswith("INSERT INTO open_document_totals"):
            self.inserted += list(params)
        elif sql.startswith("DELETE FROM open_document_totals"):
            self.deleted += 1
        return _Res()


def columns_of(system_type: str) -> dict[str, set[str]]:
    """table -> every column the catalogue reads from it."""
    from api.services.lineage import blast_refs

    out: dict[str, set[str]] = {}
    for e in blast.catalogue(system_type):
        for tab, f, sysid in blast_refs(e):
            if sysid in (None, "ecc" if system_type == "ecc" else "s4hana"):
                out.setdefault(tab, set()).add(f)
    return out


LAST_VIEWS: dict[str, str] = {}


def evidence_con(system_type: str, rows: dict[str, list[dict]]) -> tuple[duckdb.DuckDBPyConnection, dict[str, str]]:
    """A DuckDB connection with one table per SAP table (all VARCHAR, columns named ``TABLE.FIELD`` as stored, missing
    fields blank) and its view map."""
    con = duckdb.connect()
    views: dict[str, str] = {}
    for table, cols in columns_of(system_type).items():
        data = rows.get(table, [])
        allc = sorted(cols | {k for r in data for k in r})
        # stored as production holds an evidence table: columns named TABLE.FIELD
        con.execute(f'CREATE TABLE "v_{table}" ({", ".join(f""""{table}.{c}" VARCHAR""" for c in allc)})')
        for r in data:
            con.execute(f'INSERT INTO "v_{table}" VALUES ({", ".join("?" for _ in allc)})', [r.get(c, "") for c in allc])
        views[table] = f"v_{table}"
    LAST_VIEWS.clear()
    LAST_VIEWS.update(views)
    return con, views


def install_views(monkeypatch, skip: tuple[str, ...] = ()) -> None:
    """process_evidence.views answers with the tables of the last evidence_con (lane A is not built here)."""
    from api.services import process_evidence as pe

    monkeypatch.setattr(pe, "views", lambda con, session, run_, tables: {t: LAST_VIEWS[t] for t in tables
                                                                         if t in LAST_VIEWS and t not in skip})


def patch_evidence(monkeypatch, views: dict[str, str], *, run_row: dict | None = None, coverage: dict | None = None,
                   stale: bool = False) -> None:
    from api.services import process_evidence as pe

    r = run_row or run()
    monkeypatch.setattr(pe, "views", lambda con, session, run_, tables: {t: views[t] for t in tables if t in views})
    monkeypatch.setattr(pe, "current", lambda session, tenant_id, system_id: r)
    monkeypatch.setattr(pe, "coverage", lambda session, tenant_id, run_id: coverage if coverage is not None else
                        {t: {"status": "ok"} for t in views})
    monkeypatch.setattr(pe, "is_stale", lambda run_, max_age: stale)


NS = SimpleNamespace
