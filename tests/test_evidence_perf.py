"""Evidence budgets (docs/phase2/W4-programme-spec.md section 12): ``build_pack`` totals over 5,000,000 rows, 15
tables, 200 organisational units in 300 s; ``verify_pack`` of two 50 MB attachments in 5 s (Postgres).
Opt-in: `pytest -m perf tests/test_evidence_perf.py -s`."""
import hashlib
import time

import duckdb
import numpy as np
import pandas as pd
import pytest

from api.services import evidence, evidence_totals as T
from sap.ddic import get_dictionary
from tests.test_evidence_support import PG, build_and_seal, owner, s, seed_export, session, store  # noqa: F401

pytestmark = pytest.mark.perf


def test_totals_over_five_million_rows_within_300_seconds():
    d = get_dictionary("s4hana")
    tables = ["KNB1", "LFB1", "SKB1", "ANLA", "BSID", "BSIK", "EKKO", "MARC", "MARD", "KNVV", "MVKE", "VBAK", "LFM1",
              "CSKS", "MBEW"]
    rows, units = 5_000_000 // len(tables), 200
    rng = np.random.default_rng(3)
    con = duckdb.connect()
    t0 = time.time()
    for t in tables:
        org, _ = T.org_unit_column(t)
        keys = [k for k in d.table(t).keys]
        df = pd.DataFrame({k: np.arange(rows).astype(str) if i == 0 else "1" for i, k in enumerate(keys)})
        df[org] = rng.integers(0, units, rows).astype(str)
        con.register("v", df)
        fields = list(df.columns)
        T.row_hash_total(con, "v", fields, org)
        T.key_hash_total(con, "v", t, d, org)
        T.value_totals(con, "v", t, d, org)
    assert time.time() - t0 < 300


@PG
def test_verify_pack_with_two_50mb_attachments_within_5_seconds(s, owner, store):
    pack = build_and_seal(owner, s, seed_export(owner, s)["export_id"])
    big = {}
    for name in ("rules.jsonl", "decisions.jsonl"):
        key = next(k for k in store if k.endswith(name))
        store[key] = b"x" * (50 << 20)
        big[name] = hashlib.sha256(store[key]).hexdigest()
    # the stored hashes now differ: the check still has to read both files in full, which is what is timed
    t0 = time.time()
    with session(owner, s["tid"]) as ses:
        evidence.verify_pack(ses, s["tid"], pack["id"], record=False)
    assert time.time() - t0 < 5
