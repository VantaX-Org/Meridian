"""Perf budget of docs/phase2/W2-semantic-spec.md section 15 (run with ``pytest -m perf``).

400,000 source customers against 400,000 target customers, four identity fields, 200 number range intervals: the
classification, the rules and the result file take at most 30 s, and the process grows by at most the DuckDB memory
limit plus 256 MB.
"""
import resource
import sys
import time

import pandas as pd
import pyarrow as pa
import pytest

from api.config import settings
from api.services import columnar, key_forecast as kf
from api.services.golden_keys import KEY_OBJECTS

pytestmark = pytest.mark.perf
N = 400_000
BUDGET_S = 30.0


def _rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024


def _side(con, name, system, keys, tag):
    n = len(keys)
    df = pd.DataFrame({"KNA1.KUNNR": keys, "KNA1.KTOKD": ["0001"] * n,
                       "KNA1.NAME1": [f"{tag} NAME {i % 1000}" for i in range(n)],
                       "KNA1.LAND1": ["DE"] * n, "KNA1.ORT01": [f"CITY {i % 50}" for i in range(n)],
                       "KNA1.PSTLZ": [f"{10000 + i % 9000}" for i in range(n)],
                       "KNA1.ERDAT": ["20260601"] * n}).astype("string")
    con.register(f"{name}_KNA1", pa.Table.from_pandas(df, preserve_index=False))
    s = kf.Side(system, f"v-{name}")
    s.views["KNA1"] = f"{name}_KNA1"
    s.columns["KNA1"] = kf.describe(con, f"{name}_KNA1")
    return s


def test_400k_by_400k_within_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    ko = KEY_OBJECTS["customer"]
    rows = [{"OBJECT": "DEBITOR", "NRRANGENR": f"{i:02d}", "EXTERNIND": "X" if i % 2 else "",
             "FROMNUMBER": f"{i * 5_000_000:010d}", "TONUMBER": f"{i * 5_000_000 + 4_999_999:010d}",
             "NRLEVEL": f"{i * 5_000_000 + 1000:020d}"} for i in range(1, 201)]
    cfg = kf.range_config(ko, {"NRIV": rows, "T077D": [{"KTOKD": "0001", "NUMKR": "02"}]}, "DEBITOR")
    with columnar.connect() as con:
        limit_mb = columnar.API_MEMORY_MB
        src = _side(con, "s", "s1", [str(i) for i in range(1, N + 1)], "S")
        tgt = _side(con, "t", "t1", [str(i) for i in range(N // 2, N + N // 2)], "T")   # half of the numbers collide
        before = _rss_mb()
        t0 = time.perf_counter()
        c = kf.classify_source(con, ko, tgt, src, tag="p", width=10, cfg=cfg)
        out = kf.apply_rules_sql(con, c, ko, {"0001": {"strategy": "offset", "params": {"offset": 10_000_000}}}, "p")
        n = kf.write_collisions(con, ko, [(out, "s1")], str(tmp_path / "customer.parquet"))
        took = time.perf_counter() - t0
        grew = _rss_mb() - before
    print(f"\nkey forecast 400k x 400k: {took:.1f} s, rss growth {grew:.0f} MB (limit {limit_mb} MB + 256 MB), rows {n}")
    assert n == N
    assert took <= BUDGET_S
    assert grew <= limit_mb + 256
