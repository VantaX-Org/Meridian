"""Shared by the lane A Postgres tests (compare, learn, precision, erasure, route): a run with an export snapshot, a
prediction written through the real sink and store, and a load log ingested through the real parser. The Parquet goes
to a local directory (MERIDIAN_SNAPSHOT_FS); the export snapshot to an in-memory object store."""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from api.services.migration import shadow_predictors as sp
from api.services.migration import snapshot
from sap.ddic import get_dictionary
from tests.test_migration_222_225_pg import _alembic, _as, _run, _tenant

PG = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
STORE: dict[str, bytes] = {}
HEADER = "LIFNR,BUKRS,Type,Class,No,Text\n"
CMAP = {"key": ["LIFNR", "BUKRS"], "msg_type": "Type", "msg_class": "Class", "msg_no": "No", "msg_text": "Text"}


def engine():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "upgrade", "head")
    return create_engine(url)


def install(monkeypatch, tmp_path) -> None:
    from api.services import storage

    STORE.clear()
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    monkeypatch.setattr(storage, "upload_file", lambda b, k, d, *a, **kw: STORE.__setitem__(k, d))
    monkeypatch.setattr(storage, "download_file", lambda b, k: STORE[k])
    monkeypatch.setattr(storage, "list_prefix", lambda b, p: [(k, len(v)) for k, v in sorted(STORE.items()) if k.startswith(p)])
    monkeypatch.setattr(storage, "delete_prefix", lambda b, p: (sum(STORE.pop(k) is not None for k in
                                                                    [k for k in STORE if k.startswith(p)]), 0))


def rk(i: int) -> str:
    return f"LIFNR=S{i:03d}"          # the source record key: the prediction and the export snapshot agree on it


def lifnr(i: int) -> str:
    return f"{i:010d}"


def load_frame(zterm: list[str]) -> pd.DataFrame:
    n = len(zterm)
    return pd.DataFrame({"LIFNR": [lifnr(i) for i in range(n)], "BUKRS": ["1000"] * n, "ZTERM": zterm,
                         "SOURCE_RECORD": [rk(i) for i in range(n)], "SOURCE_TABLE": ["LFB1"] * n})


def log_csv(rows: list[tuple[int, str, str, str, str]]) -> bytes:
    """rows: (record index, type, class, number, text)."""
    return (HEADER + "".join(f"{lifnr(i)},1000,{t},{c},{n},{x}\n" for i, t, c, n, x in rows)).encode()


def world(eng, zterm: list[str], predicted: dict[int, str] | None = None, tenant: str | None = None,
          provisional=(), load: dict | None = None) -> SimpleNamespace:
    """A run whose export kept a copy of a LFB1 load of ``len(zterm)`` records, and the prediction ``{record index:
    gap type's ZTERM value}`` (SL-CT, high) written for it. Returns tenant, run, export ids."""
    t = tenant or _tenant(eng)
    export = str(uuid.uuid4())
    frame = load_frame(zterm)
    with eng.begin() as c:
        _as(c, t)
        r = _run(c, t, None)
        pre, sha = snapshot.write(t, r, export, load or {"LFB1": frame}, {})  # ``load``: other tables
        c.execute(text("INSERT INTO migration_export_files (id, tenant_id, run_id, export_format, filename, "
                       "snapshot_prefix, snapshot_sha256) VALUES (:i, :t, :r, 'x', 'f.csv', :p, :h)"),
                  {"i": export, "t": t, "r": r, "p": pre, "h": sha})
        sink = sp.ShadowSink(b"k" * 32, "live", provisional=provisional)
        sink.module = "accounts_payable"
        keys = pd.Series([rk(i) for i in range(len(zterm))])
        sink.begin_table("LFB1", frame, keys)
        hit = sorted(predicted or {})
        if hit:
            sink.add("LFB1", pd.Series([rk(i) for i in hit]), "check_table_value", "LFB1.ZTERM", "high",
                     "target_live_config", pd.Series([predicted[i] for i in hit]))
        s = Session(bind=c)
        sl.record(s, t, r, sink, {}, None, get_dictionary("s4hana"), records=len(zterm))
    return SimpleNamespace(t=t, r=r, export=export)


def upload(eng, w, data: bytes, cmap: dict | None = None, table: str | None = "LFB1") -> str:
    """Create and ingest one log; returns the log id (``status`` says whether it parsed)."""
    with eng.begin() as c:
        _as(c, w.t)
        s = Session(bind=c)
        lid = sl.create_log(s, w.t, w.r, source="upload", export_id=w.export, filename="log.csv",
                            column_map=cmap or CMAP, hkey="h", target_table=table)
        sl.ingest_log(s, w.t, lid, data)
    return lid


def compare_and_learn(eng, w) -> tuple[dict, dict]:
    with eng.begin() as c:
        _as(c, w.t)
        s = Session(bind=c)
        m = sl.compare(s, w.t, w.r)
        return m, sl.learn(s, w.t, m["match_id"])


def one(eng, tid: str, sql: str, **p):
    with eng.begin() as c:
        _as(c, tid)
        return c.execute(text(sql), p).fetchall()
