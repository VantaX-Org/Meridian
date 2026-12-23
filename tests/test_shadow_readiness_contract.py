"""Lane B reads what lane A writes: the readiness forecast takes its "open load" records from predicted.parquet
(columns module, record_key, severity, provisional, predictor). A real sink and a real write, no hand-built file."""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from api.config import settings
from api.services import readiness_forecast as rf
from api.services.migration import shadow_predictors as sp
from api.services.migration import shadow_store


def test_load_keys_are_the_firm_blocking_predictions_of_the_module(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path}")
    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    sink = sp.ShadowSink(b"k" * 32, "live", directory=str(tmp_path))
    sink.module = "accounts_payable"
    keys = pd.Series([f"LIFNR={i}" for i in range(4)])
    sink.begin_table("LFB1", pd.DataFrame({"LFB1.ZTERM": ["Z099"] * 4}), keys)
    sink.add("LFB1", keys[:2], "check_table_value", "LFB1.ZTERM", "high", "target_live_config", pd.Series(["Z099"] * 2))
    sink.add("LFB1", keys[2:3], "check_table_value", "LFB1.ZTERM", "medium", "target_live_config", pd.Series(["Z099"]))
    shadow_store.write_predicted("t1", "r1", sink.finish())
    sink.cleanup()
    monkeypatch.setattr(rf, "_shadow_run", lambda *_a: "r1")
    got = rf._load_keys(None, "t1", SimpleNamespace(id="w"), "accounts_payable", ())
    # LIFNR=0 and 1 are blocking; LIFNR=2 is a check table miss at medium, which fails the load whatever its severity
    # (shadow_load._block); LIFNR=3 was not predicted
    assert got == {"LIFNR=0", "LIFNR=1", "LIFNR=2"}
    assert rf._load_keys(None, "t1", SimpleNamespace(id="w"), "material_master", ()) == set()
