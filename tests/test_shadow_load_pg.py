"""Shadow load against real Postgres (skipped without MERIDIAN_TEST_DB_URL): record -> groups -> rank, a staging log,
and subject erasure refreshing the stored hash. The Parquet goes to a local directory (MERIDIAN_SNAPSHOT_FS)."""
from __future__ import annotations

import os
import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services.migration import shadow_load as sl
from api.services.migration import shadow_predictors as sp
from api.services.migration import shadow_store as ss
from sap.ddic import get_dictionary
from tests.test_migration_222_225_pg import _alembic, _as, _run, _tenant

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")


@pytest.fixture(scope="module")
def eng():
    url = os.environ["MERIDIAN_TEST_DB_URL"]
    _alembic(url, "upgrade", "head")
    e = create_engine(url)
    yield e
    e.dispose()


@pytest.fixture(autouse=True)
def _local(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")


def _record(s: Session, t: str, r: str) -> dict:
    sink = sp.ShadowSink(b"k" * 32, "live")
    df = pd.DataFrame({"LFB1.LIFNR": ["1", "2"], "LFB1.ZTERM": ["Z099", "Z099"]})
    sink.module = "accounts_payable"
    sink.begin_table("LFB1", df, pd.Series(["LIFNR=1", "LIFNR=2"]))
    sink.add("LFB1", pd.Series(["LIFNR=1", "LIFNR=2"]), "check_table_value", "LFB1.ZTERM", "high",
             "target_live_config", pd.Series(["Z099", "Z099"]))
    return sl.record(s, t, r, sink, {}, None, get_dictionary("s4hana"), records=2)


def test_record_groups_rank_and_erasure(eng):
    t = _tenant(eng)
    with eng.begin() as c:
        _as(c, t)
        r = _run(c, t, None)
        s = Session(bind=c)
        out = _record(s, t, r)
        assert out["rows"] == 2 and out["predicted_fail"] == 2
        g = sl.groups(s, t, r)
        assert [(x["predictor"], x["target_field"], x["records"]) for x in g] == [("SL-CT", "ZTERM", 2)]
        assert sl.rank(g, None)[0]["open_documents"] is None
        assert [x["record_key"] for x in sl.records(s, t, r, predictor="SL-CT", limit=1)] == ["LIFNR=1"]
        log = sl.store_staging_log(s, t, r, [{"table": "LFB1", "messages": [{"type": "E", "message": "bad"}]}])
        assert log
        before = s.execute(text("SELECT sha256 FROM load_shadow_runs WHERE run_id = :r"), {"r": r}).scalar()
        assert sl.erase_subject(s, t, r, {"LIFNR=1"}) == 1
        after = s.execute(text("SELECT sha256 FROM load_shadow_runs WHERE run_id = :r"), {"r": r}).scalar()
        assert before != after and after == ss.sha256_of(ss.predicted_key(t, r))
        _ = uuid
