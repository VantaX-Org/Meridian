"""Shared helpers of the lane C Postgres tests (cutover seed, capture, simulate, routes). Skipped without
MERIDIAN_TEST_DB_URL. Test tenants stay behind on purpose."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests import workflow_seed as seed

PG = pytest.mark.skipif(not os.environ.get("MERIDIAN_TEST_DB_URL"), reason="MERIDIAN_TEST_DB_URL not set")
T0 = datetime(2026, 11, 1, 8, 0, tzinfo=timezone.utc)


def new_wave(eng, modules, stage="mock1"):
    """(tenant dict, wave id, wave object as the services read it)."""
    w = seed.seed_tenant(eng)
    wid = str(uuid.uuid4())
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("INSERT INTO migration_waves (id, tenant_id, name, modules, stage) VALUES (:w, :t, 'Wave C', :m, :s)"),
                  {"w": wid, "t": w["tid"], "m": modules, "s": stage})
    return w, wid, SimpleNamespace(id=wid, name="Wave C", modules=modules, stage=stage, target_date=None)


def session(eng, tid) -> Session:
    s = Session(eng)
    s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tid)})
    return s


def add_run(eng, w, wid, modules, stage, *, minutes=30, records=1000, status="analysed", day=0, version=None):
    """A finished migration run of the wave stamped with ``stage`` (the stage trigger stamps it from the wave, so the
    column is written after the insert). Returns the run id."""
    rid = str(uuid.uuid4())
    a = T0 + timedelta(days=day)
    gap = {m: {"records": records} for m in modules}
    with seed.tenant_conn(eng, w["tid"]) as c:
        c.execute(text("""INSERT INTO migration_runs (id, tenant_id, mode, modules, status, wave_id, started_at, completed_at,
                              gap_summary, source_version_id)
                          VALUES (:r, :t, 'source_to_destination', :m, :st, :w, :a, :b, CAST(:g AS jsonb), :v)"""),
                  {"r": rid, "t": w["tid"], "m": modules, "st": status, "w": wid, "a": a,
                   "b": a + timedelta(minutes=minutes), "g": json.dumps(gap), "v": version})
        c.execute(text("UPDATE migration_runs SET stage = :s WHERE id = :r"), {"s": stage, "r": rid})
    return rid


def step_ids(eng, tid, wid):
    with seed.tenant_conn(eng, tid) as c:
        return {r[0]: r[1] for r in c.execute(text("SELECT name, id::text FROM cutover_steps WHERE wave_id = :w"),
                                              {"w": wid})}
