"""A huge table is read one key range at a time, so the worker never holds all of it."""
import re
from collections.abc import Iterator
from types import SimpleNamespace

import pandas as pd
import pytest

from api.services import connectivity_manager as cm
from api.services.source_design import dictionary_for
from sap.rfc import READ_TABLE, RFCConnector

KEYS = [f"{i:05d}" for i in range(5000)]


class FakeConn:
    """RFC_READ_TABLE over 5000 rows with WHERE on MATNR; returns rows unsorted."""

    def call(self, fm: str, **p) -> dict:
        names = [f["FIELDNAME"] for f in p["FIELDS"]]
        meta, off = [], 0
        for n in names:
            meta.append({"FIELDNAME": n, "OFFSET": str(off), "LENGTH": "300" if n != "MATNR" else "5"})
            off += int(meta[-1]["LENGTH"])
        if p.get("NO_DATA") == "X":
            return {"FIELDS": meta, "DATA": []}
        where = " ".join(o["TEXT"] for o in p.get("OPTIONS") or [])
        rows = KEYS
        for op, v in re.findall(r"MATNR\s*(>=|>|<|=)\s*'(\d+)'", where):
            rows = [k for k in rows if {">=": k >= v, ">": k > v, "<": k < v, "=": k == v}[op]]
        rows = rows[::-1][p["ROWSKIPS"]:][:p["ROWCOUNT"] or None]
        return {"FIELDS": meta,
                "DATA": [{"WA": "".join(k if n == "MATNR" else f"{n}-{k}".ljust(300) for n in names)} for k in rows]}


def _connector() -> RFCConnector:
    r = RFCConnector(parallel=1)
    r._conn, r._read_function, r._password = FakeConn(), READ_TABLE, "secret"
    return r


def test_chunks_are_bounded_and_equal_the_full_read() -> None:
    args = ("MARC", ["MATNR", "A", "B", "C"], ["MATNR"])
    chunks = list(_connector().read_table_chunks(*args, page_size=1000))
    assert len(chunks) > 1 and max(len(c) for c in chunks) < 1000
    got = pd.concat(chunks).sort_values("MATNR", ignore_index=True)
    full = _connector().read_table_full(*args, page_size=1000).sort_values("MATNR", ignore_index=True)
    pd.testing.assert_frame_equal(got, full)


def test_capped_read_stops_early() -> None:
    chunks = list(_connector().read_table_chunks("MARC", ["MATNR", "A"], ["MATNR"], max_rows=1200, page_size=1000))
    assert 1200 <= sum(len(c) for c in chunks) < 2200


def test_manager_streams_a_large_counted_table_to_the_sink(monkeypatch: pytest.MonkeyPatch) -> None:
    class Manager(RFCConnector):
        def count_rows(self, tables: list[str]) -> dict[str, int]:
            return {"MARC": len(KEYS)}

        def read_table_chunks(self, table: str, fields: list[str], key_fields: list[str],
                              **kw) -> Iterator[pd.DataFrame]:
            for part in (KEYS[:3000], KEYS[3000:]):
                yield pd.DataFrame({f: part for f in fields})

        def read_table_full(self, table: str, fields: list[str], key_fields: list[str],
                            **kw) -> pd.DataFrame:
            assert table != "MARC", "MARC must not be read whole"
            return pd.DataFrame(columns=fields)

        def read_table(self, *a, **kw) -> pd.DataFrame:
            return pd.DataFrame()

        def close(self) -> None:
            pass

    mgr = cm.ConnectivityManager.__new__(cm.ConnectivityManager)
    mgr.session = None
    base = dictionary_for(None, None, "ecc")
    monkeypatch.setattr("api.services.source_design.dictionary_for", lambda *a: base)
    monkeypatch.setattr(cm, "STREAM_ROWS", 100)
    monkeypatch.setattr(mgr, "_load_system", lambda i: SimpleNamespace(system_type="ecc"), raising=False)
    monkeypatch.setattr(mgr, "_build_connection_params", lambda r: {}, raising=False)
    monkeypatch.setattr(mgr, "_get_connector", lambda *a: Manager(parallel=1), raising=False)
    monkeypatch.setattr("checks.field_status_rules.load_config", lambda *a: {})
    got: dict[str, tuple] = {}

    def sink(table: str, df, entry: dict) -> None:
        got[table] = (isinstance(df, pd.DataFrame), pd.concat([df] if isinstance(df, pd.DataFrame) else list(df)), entry)

    mgr.extract("sys", ["material_master"], sink=sink)
    whole, df, entry = got["MARC"]
    assert not whole and len(df) == len(KEYS) and all(c.startswith("MARC.") for c in df.columns)
    assert (entry["status"], entry["rows"], entry["complete"]) == ("live", len(KEYS), True)
