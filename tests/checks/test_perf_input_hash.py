"""Cost of the input digests on 400,000 failing rows (docs/phase2/W1-foundation-spec.md section 14).

Opt-in: ``pytest -m perf tests/checks/test_perf_input_hash.py -s``. Budget: at most 3 s for 400,000 rows of three
judged fields (digests and the worker's keyed hash together), and at most 5% of the wall time of the 400k check
run (tests/checks/test_perf_400k.py)."""
import hmac
import time

import numpy as np
import pandas as pd
import pytest

from checks.base import input_digests

pytestmark = pytest.mark.perf

ROWS = 400_000
BUDGET_SECONDS = 3.0


def test_400k_rows_three_fields():
    rng = np.random.default_rng(11)
    df = pd.DataFrame({
        "LFA1.NAME1": rng.choice(["ACME", "Globex ", "Initech", "", None, "Zoë"], ROWS),
        "LFA1.STCD1": [f"{i:010d}" for i in rng.integers(0, 10**9, ROWS)],
        "LFA1.KTOKK": rng.choice(["KRED", "0001", "XXXX"], ROWS),
    })
    t0 = time.perf_counter()
    fields, digests = input_digests(df, list(df.columns))
    secs = time.perf_counter() - t0
    print(f"\n[perf] input digests: {ROWS:,} rows x {len(fields)} fields in {secs:.2f}s")
    assert len(digests) == ROWS and len(fields) == 3
    assert secs < BUDGET_SECONDS
    # what the worker adds before storing: the tenant's key over each digest (api/services/ledger.keyed, which needs
    # sqlalchemy, absent from the perf job: the same call spelled out)
    key = b"k" * 32
    t1 = time.perf_counter()
    hashes = [hmac.digest(key, d, "sha256").hex() for d in digests]
    keyed_secs = time.perf_counter() - t1
    print(f"[perf] keyed hashes: {ROWS:,} in {keyed_secs:.2f}s")
    assert len(hashes) == ROWS and secs + keyed_secs < BUDGET_SECONDS
