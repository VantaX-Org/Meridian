"""A wide table is read by several processes at once; the result must equal the one-process read."""
import time

import pandas as pd
import pytest

from sap.rfc import READ_TABLE, RFCConnector, _parse_rfc_result
from tests.test_extract_stream_large_tables import FakeConn

FIELDS = ["MATNR", "A", "B", "C"]  # 300 bytes each: A and B+C land in different 512-byte groups


def _fake_child() -> RFCConnector:
    r = RFCConnector(parallel=1)
    r._conn, r._read_function = FakeConn(), READ_TABLE
    return r


def _broken_child() -> RFCConnector:
    raise RuntimeError("no logon")


def _connector(procs: int = 2, factory=_fake_child) -> RFCConnector:
    r = _fake_child()
    r._password, r._child_factory = "secret", factory
    return r


@pytest.fixture
def procs(monkeypatch):
    monkeypatch.setenv("MERIDIAN_RFC_PROCS", "2")


def _all(chunks) -> pd.DataFrame:
    return pd.concat(chunks).sort_values("MATNR", ignore_index=True)


def test_processes_read_the_same_rows_as_one_process(procs, monkeypatch) -> None:
    args = ("MARC", FIELDS, ["MATNR"])
    par = list(_connector().read_table_chunks(*args, page_size=1000))
    monkeypatch.setenv("MERIDIAN_RFC_PROCS", "1")
    ser = list(_connector().read_table_chunks(*args, page_size=1000))
    assert len(par) > 1 and max(len(c) for c in par) < 1000
    pd.testing.assert_frame_equal(_all(par), _all(ser))
    keys = [m for c in par for m in c["MATNR"]]
    assert len(keys) == len(set(keys)) == 5000  # ranges are disjoint and complete


def test_chunks_come_back_in_key_order(procs) -> None:
    firsts = [c["MATNR"].min() for c in _connector().read_table_chunks("MARC", FIELDS, ["MATNR"], page_size=1000)]
    assert firsts == sorted(firsts)


def test_capped_read_stops_early(procs) -> None:
    chunks = list(_connector().read_table_chunks("MARC", FIELDS, ["MATNR"], max_rows=1200, page_size=1000))
    assert 1200 <= sum(len(c) for c in chunks) < 2200


def test_closing_the_generator_stops_the_pool(procs) -> None:
    gen = _connector().read_table_chunks("MARC", FIELDS, ["MATNR"], page_size=1000)
    next(gen)
    gen.close()  # a cancelled run: must not hang or leak


def test_pool_that_cannot_start_falls_back_to_one_process(procs) -> None:
    got = _all(_connector(factory=_broken_child).read_table_chunks("MARC", FIELDS, ["MATNR"], page_size=1000))
    assert len(got) == 5000


def test_parse_matches_the_cell_by_cell_cut() -> None:
    meta = [{"FIELDNAME": "A ", "OFFSET": "0", "LENGTH": "4"}, {"FIELDNAME": "B", "OFFSET": "4", "LENGTH": "3"}]
    for was in (["ab  x  ", "  cd yz", "", "ab"], ["äb  日 z", "x"]):
        got = _parse_rfc_result({"FIELDS": meta, "DATA": [{"WA": w} for w in was]})
        want = pd.DataFrame([[w[0:4].strip(" "), w[4:7].strip(" ")] for w in was], columns=["A", "B"])
        pd.testing.assert_frame_equal(got, want)


@pytest.mark.skipif(not __import__("os").environ.get("BENCH"), reason="set BENCH=1 for the rows/s microbenchmark")
def test_benchmark_rows_per_second(capsys) -> None:
    meta = [{"FIELDNAME": f"F{i}", "OFFSET": str(i * 14), "LENGTH": "14"} for i in range(36)]
    result = {"FIELDS": meta, "DATA": [{"WA": f"{n:014d}" * 36} for n in range(50_000)]}
    t = time.perf_counter(); _parse_rfc_result(result); dt = time.perf_counter() - t
    old = time.perf_counter()
    offs = [(i * 14, i * 14 + 14) for i in range(36)]
    pd.DataFrame([[r["WA"][s:e].strip(" ") for s, e in offs] for r in result["DATA"]])
    old = time.perf_counter() - old
    with capsys.disabled():
        print(f"\nparse 50k rows x 36 fields: old {50_000 / old:,.0f} rows/s, new {50_000 / dt:,.0f} rows/s")


def test_one_group_big_table_is_read_by_processes(procs) -> None:
    got = list(_connector().read_table_chunks("MARC", ["MATNR", "A"], ["MATNR"], page_size=1000))
    assert len(got) > 1 and sum(len(c) for c in got) == 5000
    assert len({m for c in got for m in c["MATNR"]}) == 5000
