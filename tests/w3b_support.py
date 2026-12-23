"""Fakes for the Phase 2 wave 3 lane B tests: a DuckDB evidence frame set standing in for lane A's snapshot views, and a
recording session standing in for Postgres (the real SQL runs in the *_pg tests)."""
from __future__ import annotations

from datetime import date
from typing import Any

import duckdb
import pandas as pd

from api.models.process_model import FieldRef, L1, L2, L3, L4, L5, ProcessModelDocument

CDHDR = ["OBJECTCLAS", "OBJECTID", "CHANGENR", "USERNAME", "UDATE", "UTIME", "TCODE", "CHANGE_IND"]
CDPOS = ["OBJECTCLAS", "OBJECTID", "CHANGENR", "TABNAME", "TABKEY", "FNAME", "CHNGIND", "VALUE_OLD", "VALUE_NEW"]
RUN = {"id": "00000000-0000-0000-0000-0000000000r1", "tenant_id": "t-1", "system_id": "s-1", "values_mode": "masked",
       "version_id": "00000000-0000-0000-0000-0000000000v1", "changedoc_from": date(2025, 1, 1),
       "evidence_date": date(2026, 1, 1), "coverage": {"CDHDR": {"status": "ok"}, "CDPOS": {"status": "ok"}}}


def hdr(oc: str, oid: str, cn: str, user: str, udate: str, tcode: str, ind: str) -> dict:
    return {"OBJECTCLAS": oc, "OBJECTID": oid, "CHANGENR": cn, "USERNAME": user, "UDATE": udate, "UTIME": "120000",
            "TCODE": tcode, "CHANGE_IND": ind}


def pos(oc: str, oid: str, cn: str, tab: str, fname: str, ind: str, old: str = "", new: str = "", key: str | None = None) -> dict:
    return {"OBJECTCLAS": oc, "OBJECTID": oid, "CHANGENR": cn, "TABNAME": tab, "TABKEY": key or f"100{oid}", "FNAME": fname,
            "CHNGIND": ind, "VALUE_OLD": old, "VALUE_NEW": new}


class Evidence:
    """A DuckDB connection with CDHDR, CDPOS and optional USR02 (and master tables) registered as views, and
    ``process_evidence.views`` / ``master_view`` pointed at them."""

    def __init__(self, monkeypatch, cdhdr: list[dict], cdpos: list[dict], usr02: list[dict] | None = None,
                 master: dict[str, pd.DataFrame] | None = None, prefixed: bool = False):
        from api.services import process_evidence

        self.con = duckdb.connect()
        self.views: dict[str, str] = {}
        for name, rows, cols in (("CDHDR", cdhdr, CDHDR), ("CDPOS", cdpos, CDPOS)):
            self._add(name, pd.DataFrame(rows, columns=cols), prefixed)
        if usr02 is not None:
            self._add("USR02", pd.DataFrame(usr02, columns=["BNAME", "USTYP", "CLASS"]), prefixed)
        self.master = {}
        for t, df in (master or {}).items():
            self.con.register(f"m_{t}", df)
            self.master[t] = f"m_{t}"
        monkeypatch.setattr(process_evidence, "views", lambda con, session, run, tables: {t: self.views[t] for t in tables if t in self.views})
        monkeypatch.setattr(process_evidence, "master_view",
                            lambda con, session, tenant, system, table, columns: (self.master[table], "00000000-0000-0000-0000-00000000aaaa") if table in self.master else None)

    def _add(self, name: str, df: pd.DataFrame, prefixed: bool) -> None:
        if prefixed:
            df = df.rename(columns=lambda c: f"{name}.{c}")
        self.con.register(f"v_{name}", df)
        self.views[name] = f"v_{name}"


class _Result:
    def __init__(self, rows: list | None = None, scalar: Any = None):
        self.rows, self._scalar = rows or [], scalar

    def scalar(self):
        return self._scalar

    scalar_one = scalar

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeSession:
    """Records inserts by table; answers the system type query."""

    def __init__(self, system_type: str = "ecc"):
        self.system_type = system_type
        self.rows: dict[str, list[dict]] = {}
        self.deleted: list[str] = []

    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if sql.startswith("INSERT INTO "):
            table = sql.split()[2]
            self.rows.setdefault(table, []).extend(params if isinstance(params, list) else [params])
            return _Result()
        if sql.startswith("DELETE FROM "):
            self.deleted.append(sql.split()[2])
            return _Result()
        if "system_type" in sql and "sap_systems" in sql:
            return _Result(scalar=self.system_type)
        return _Result()


def settings(monkeypatch, **over: dict) -> None:
    """automation_settings.load_sync returns the defaults with ``section={key: value}`` overrides."""
    from api.services import automation_settings

    base = automation_settings.merged(None)
    for sec, vals in over.items():
        base[sec] = {**base[sec], **vals}
    monkeypatch.setattr(automation_settings, "load_sync", lambda session, tenant_id: base)


def model(*l4: L4) -> ProcessModelDocument:
    return ProcessModelDocument(l1=[L1(id="P2P", name="p", l2=[L2(id="P2P-1", name="p", l3=[L3(id="P2P-1-1", name="p", l4=list(l4))])])])


def l4(id_: str, tcode: str | None, *acts: L5) -> L4:
    return L4(id=id_, name=id_, tcode=tcode, activities=list(acts))


def l5(id_: str, tcode: str | None, fields: list[str], tables: list[str] | None = None, order: int = 0) -> L5:
    return L5(id=id_, name=id_, tcode=tcode, order=order, fields=[FieldRef(field=f) for f in fields],
              sap_tables=tables or [])


def no_model(monkeypatch, doc: ProcessModelDocument | None = None) -> None:
    import workers.tasks.run_process_discovery as rpd

    monkeypatch.setattr(rpd, "base_document", lambda session, tenant_id: doc or model())


# ---- Postgres helpers (the *_pg tests; skipped without MERIDIAN_TEST_DB_URL) ---------------------------------------

import os  # noqa: E402
import uuid  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

PG = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture(scope="module")
def owner():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    yield eng
    eng.dispose()


def tenant_system(eng) -> tuple[str, str]:
    t, s = str(uuid.uuid4()), str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:t, :t)"), {"t": t})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type) VALUES (:s, :t, 'ECC', 'ecc')"),
                  {"s": s, "t": t})
    return t, s


def session_for(eng, tid: str) -> Session:
    ses = Session(eng)
    ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    return ses


def evidence_run(ses: Session, t: str, s: str, *, status: str = "done", frm: str = "2025-01-01", day: str = "2026-02-01",
                 coverage: dict | None = None) -> str:
    import json

    return ses.execute(text("""
        INSERT INTO process_evidence_runs (tenant_id, system_id, status, changedoc_from, evidence_date, finished_at, coverage)
        VALUES (:t, :s, :st, :f, :d, now(), CAST(:c AS jsonb)) RETURNING id::text"""),
        {"t": t, "s": s, "st": status, "f": frm, "d": day,
         "c": json.dumps(coverage if coverage is not None else {"CDHDR": {"status": "ok"}, "CDPOS": {"status": "ok"}})}).scalar()


def action_row(ses: Session, t: str, s: str, run: str, tab: str, fld: str, action: str = "change", tcode: str = "MM02",
               role: str = "BUYERS", ut: str = "A", events: int = 3, objs: int = 2, users: int = 2, l5: str | None = None,
               l4: str | None = None, oc: str = "MATERIAL") -> None:
    ses.execute(text("""
        INSERT INTO field_actions (tenant_id, system_id, evidence_run_id, objectclas, tcode, table_name, field, action,
               role_class, user_type, event_count, object_count, user_count, first_at, last_at, l5_id, l4_id, in_dictionary)
        VALUES (:t, :s, :r, :oc, :tc, :tab, :f, :a, :rc, :ut, :ev, :ob, :us, '2025-02-01', '2025-03-01', :l5, :l4, true)"""),
        {"t": t, "s": s, "r": run, "oc": oc, "tc": tcode, "tab": tab, "f": fld, "a": action, "rc": role, "ut": ut,
         "ev": events, "ob": objs, "us": users, "l5": l5, "l4": l4})


class AsyncOver:
    """The async db the routes expect, running ``run_sync`` on a real session of one tenant."""

    def __init__(self, ses: Session):
        self.ses = ses
        self.calls: list[str] = []

    async def execute(self, stmt, params=None):
        self.calls.append(str(stmt))
        return self.ses.execute(stmt, params or {})

    async def run_sync(self, fn):
        return fn(self.ses)

    async def commit(self):
        self.ses.commit()
