"""Shared by the lane B Postgres tests (readiness forecast, snapshots, stage plan, certificate, routes): the step 9
seed (one tenant, ECC, one finished run of material_master of 1000 records, a wave 'Wave 1' at the default 95 %
readiness) plus helpers for issues, decisions and a hand-written predicted Parquet."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.m2_step9_seed import seed_step9


def today():
    return datetime.now(timezone.utc).date()


def seed(owner, **kw) -> dict:
    s = seed_step9(owner, **kw)
    with owner.begin() as c:
        c.execute(text("UPDATE analysis_versions SET dqs_summary = jsonb_set(dqs_summary, "
                       "'{material_master,clean_records}', '{\"records\": 1000}') WHERE id = :v"), {"v": s["run"]})
    return s


def session(owner, tid) -> Session:
    ses = Session(owner)
    ses.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tid)})
    return ses


def wave_row(ses, s):
    from api.services import readiness_forecast as rf

    return rf._load(ses, s["tid"], s["wave"])


def issue(owner, s, key, check="MM001", severity="critical", status="open", days_ago=60, resolution=None):
    with owner.begin() as c:
        c.execute(text(
            "INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, severity, status, resolution, "
            "first_seen_version, last_seen_version, first_seen_at) VALUES (:t, :s, 'material_master', :c, :k, :sev, "
            ":st, :r, :v, :v, now() - make_interval(days => :d))"),
            {"t": s["tid"], "s": s["ecc"], "c": check, "k": key, "sev": severity, "st": status, "r": resolution,
             "v": s["run"], "d": days_ago})


def draft_batch_item(owner, s, key, check="MM001"):
    with owner.begin() as c:
        b = c.execute(text("INSERT INTO remediation_batches (tenant_id, name, status) VALUES (:t, 'b', 'draft') "
                           "RETURNING id"), {"t": s["tid"]}).scalar()
        c.execute(text("INSERT INTO remediation_items (tenant_id, batch_id, scope, module, check_id, record_key) "
                       "VALUES (:t, :b, :s, 'material_master', :c, :k)"),
                  {"t": s["tid"], "b": b, "s": s["ecc"], "c": check, "k": key})


def review(owner, s, key, status="open", check="MM001"):
    from tests.test_ledger_support import put_ledger

    lid = put_ledger(owner, s["tid"], key=key, scope=s["ecc"], module="material_master", check_id=check, grain="MARA",
                     origin="steward", decision="accept")
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": s["tid"]})
        c.execute(text(
            "INSERT INTO decision_reviews (tenant_id, ledger_id, scope, module, check_id, grain, record_key, key_hash, "
            "kind, status, version_id) SELECT :t, id, scope, module, check_id, grain, record_key, key_hash, "
            "'input_changed', :st, :v FROM decision_ledger WHERE id = :l"),
            {"t": s["tid"], "st": status, "v": s["run"], "l": lid})


def predicted(monkeypatch, tmp_path, rows: list[dict]):
    """A hand-written Parquet with the columns of lane A's predicted.parquet that lane B reads (shadow_predictors.COLUMNS)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from api.config import settings
    from api.services import readiness_forecast as rf
    from api.services.migration import shadow_store

    monkeypatch.setattr(settings, "duckdb_temp_dir", str(tmp_path / "duck"))
    cols = ("module", "source_table", "record_key", "predictor", "severity", "provisional")  # the columns B reads
    pq.write_table(pa.table({c: [r[c] for r in rows] for c in cols}), tmp_path / "predicted.parquet")

    def view(con, tenant_id, run_id):
        con.execute(f"CREATE OR REPLACE VIEW pred_v AS SELECT * FROM read_parquet('{tmp_path}/predicted.parquet')")
        return "pred_v"

    monkeypatch.setattr(shadow_store, "predicted_view", view)
    monkeypatch.setattr(rf, "_shadow_run", lambda *_a: "shadow-run")


def pred(key, table="MARA", severity="critical", provisional=False, predictor="SL-NR"):
    return {"module": "material_master", "source_table": table, "record_key": key, "predictor": predictor,
            "severity": severity,
            "provisional": provisional}


def ledger_row(owner, s, key, origin="steward", check="MM001", days_ago=0):
    from tests.test_ledger_support import put_ledger

    return put_ledger(owner, s["tid"], key=key, scope=s["ecc"], module="material_master", check_id=check,
                      grain="MARA", origin=origin, decision="accept", decided_at=days_ago)
