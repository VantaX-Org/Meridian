"""Shadow load budgets (docs/phase2/W4-programme-spec.md section 12). Opt-in: `pytest -m perf tests/test_shadow_perf.py -s`.
No Postgres. Rows covered: the sink and ``write_predicted`` (3,000,000 prediction rows, 20 s to write), and the
counting core of ``compare`` (2,000,000 load records, 200,000 failures, well inside its 180 s with ``learn``).
Not covered here: the five frame predictors (60 s over 2,000,000 records) and ``ingest_log`` (150 MB CSV)."""
import time

import duckdb
import numpy as np
import pandas as pd
import pytest

from api.services.migration import shadow_load as sl
from api.services.migration import shadow_predictors as sp
from api.services.migration import shadow_store

pytestmark = pytest.mark.perf


def test_sink_and_write_predicted_three_million_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    n = 3_000_000
    sink = sp.ShadowSink(b"k" * 32, "live", directory=str(tmp_path))
    sink.module = "accounts_payable"
    keys = pd.Series([f"LIFNR={i}" for i in range(n)])
    t0 = time.time()
    sink.begin_table("LFB1", pd.DataFrame({"LFB1.ZTERM": ["Z099"] * n}), keys)
    for lo in range(0, n, 500_000):
        part = keys[lo:lo + 500_000]
        sink.add("LFB1", part, "check_table_value", "LFB1.ZTERM", "high", "target_live_config",
                 pd.Series(["Z099"] * len(part)))
    reader = sink.finish()
    t1 = time.time()
    _key, _sha, rows = shadow_store.write_predicted("t", "r", reader)
    sink.cleanup()
    assert rows == n
    assert time.time() - t1 < 20, "write_predicted over budget"
    print(f"sink {t1 - t0:.1f} s, write_predicted {time.time() - t1:.1f} s")


def test_counts_over_two_million_load_records():
    n, bad = 2_000_000, 200_000
    rng = np.random.default_rng(1)
    keys = np.array([f"LIFNR={i}" for i in range(n)], dtype=object)
    failed = keys[rng.choice(n, bad, replace=False)]
    predicted = np.concatenate([failed[: bad // 2], keys[rng.choice(n, bad // 2, replace=False)]])
    con = duckdb.connect()
    con.register("p", pd.DataFrame({"record_key": predicted, "predictor": "SL-CT", "severity": "high",
                                    "provisional": False}))
    con.register("a", pd.DataFrame({"record_key": failed, "msg_type": "E", "msg_class": "F2", "msg_no": "1",
                                    "msg_text": "x", "log_id": "l"}))
    t0 = time.time()
    out = sl.counts(con, "p", "a", pd.DataFrame({"record_key": keys}), pd.DataFrame({"record_key": pd.Series([], dtype="string")}), True)
    assert out["scope_records"] == n and time.time() - t0 < 180
    print(f"counts {time.time() - t0:.1f} s")
