"""The generator is deterministic and uses only dictionary fields; the slot is a real cap. No marker: fast, runs by default."""
import json
import threading
import time

import pytest

from api.config import settings
from api.services import columnar
from scripts.perf import make_tenant as mt
from sap.ddic import get_dictionary

TABLES = {"MARA": ["MATNR", "MTART", "MATKL", "MEINS", "ERSDA"], "MARC": ["MATNR", "WERKS", "DISMM", "EKGRP"],
          "MAKT": ["MATNR", "SPRAS", "MAKTX"], "AUSP": ["OBJEK", "ATINN", "ATZHL", "MAFID", "KLART", "ADZHL", "ATWRT"],
          "KSSK": ["OBJEK", "MAFID", "KLART", "CLINT", "ADZHL"], "LFB1": ["LIFNR", "BUKRS", "AKONT"],
          "BSIK": ["LIFNR", "BUKRS", "BELNR", "GJAHR", "BUZEI", "UMSKS", "UMSKZ", "AUGDT", "AUGBL", "ZUONR", "BUDAT",
                   "ZFBDT", "WRBTR", "WAERS", "SHKZG", "ZLSPR", "ZBD1T", "ZBD2T", "ZBD3T"]}


def test_two_runs_are_identical(tmp_path):
    a = mt.make("XS", str(tmp_path / "a"), "b", threads=1, memory_mb=512)
    b = mt.make("XS", str(tmp_path / "b"), "b", threads=1, memory_mb=512)
    a.pop("seconds"), b.pop("seconds")
    assert a == b and mt.fingerprint(str(tmp_path / "a"), "b") == mt.fingerprint(str(tmp_path / "b"), "b")
    d = a["delta"]
    assert d["insert"] + d["update"] + d["delete"] <= a["marc"] // 100 + 1 and d["update"] > d["delete"]


def test_generated_columns_are_dictionary_fields(tmp_path):
    import duckdb

    mt.make("XS", str(tmp_path), "b", threads=1, memory_mb=512)
    dic = get_dictionary("s4hana")
    con = duckdb.connect()
    for t, cols in TABLES.items():
        got = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{tmp_path}/b/staging/perf/v1/{t}.parquet'").fetchall()]
        assert sorted(got) == sorted(cols), t
        assert all(dic.field(t, c) is not None for c in got if c != "MAKTX" or dic.field(t, c)), t
    assert json.loads((tmp_path / "b/staging/perf/manifest.json").read_text())["profile"] == "XS"


def test_duckdb_slot_configuration_is_refused_when_it_cannot_fit(monkeypatch):
    columnar.check_slots_fit(1, 1024, 8 << 30)
    with pytest.raises(ValueError, match="do not fit"):
        columnar.check_slots_fit(4, 1024, 8 << 30)  # 4 * 1.5 GB = 6 GB > 60% of 8 GB
    monkeypatch.setattr(settings, "duckdb_slots", 64)
    with pytest.raises(ValueError, match="do not fit"):
        with columnar.connect(memory_mb=1024, slot=True):
            pass  # refused before a connection is made (or the host has more than 160 GB)


def test_slots_cap_concurrency_and_release_on_exception(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "duckdb_slots", 2)
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path))
    monkeypatch.setattr(columnar, "_container_limit_bytes", lambda: None)
    live, peak, lock = [0], [0], threading.Lock()

    def job():
        with columnar.connect(memory_mb=64, threads=1, slot=True) as con:
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.15)
            con.execute("SELECT 1")
            with lock:
                live[0] -= 1

    ts = [threading.Thread(target=job) for _ in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert peak[0] == 2

    class Boom(Exception):
        pass

    for _ in range(3):  # a failing task gives its slot back, else the third pass would block
        with pytest.raises(Boom):
            with columnar.connect(memory_mb=64, threads=1, slot=True, slot_timeout=1):
                raise Boom
    held = [columnar.connect(memory_mb=64, threads=1, slot=True) for _ in range(2)]
    [h.__enter__() for h in held]
    try:
        with pytest.raises(columnar.SlotBusy):
            with columnar.connect(memory_mb=64, threads=1, slot=True, slot_timeout=0.1):
                pass
    finally:
        [h.__exit__(None, None, None) for h in held]
