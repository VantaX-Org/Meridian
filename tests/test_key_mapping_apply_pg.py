"""The agreed key mapping reaches load_value_maps (docs/phase2/W6-closeout-spec.md section 4.4) on real Postgres.

The mapping file is written to a local filesystem (MERIDIAN_SNAPSHOT_FS). Skipped without MERIDIAN_TEST_DB_URL."""
from __future__ import annotations

import json
import os
import uuid

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from api.config import settings
from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

KEY = "KNA1.KUNNR"
MODULE = "sd_customer_master"


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_SNAPSHOT_FS", f"local:{tmp_path / 'fs'}")
    monkeypatch.setattr(settings, "minio_bucket_uploads", "uploads")
    monkeypatch.setattr(settings, "key_mapping_apply", True)
    eng = sup.owner_engine()
    tid = sup.tenant(eng)
    with eng.begin() as c:
        sup.as_tenant(c, tid)
        src, tgt = [str(c.execute(text("INSERT INTO sap_systems (tenant_id, name, system_type, base_url) "
                                       "VALUES (:t, :n, 'ecc', 'https://x.test') RETURNING id"),
                                  {"t": tid, "n": f"s{i}-{uuid.uuid4().hex[:6]}"}).scalar()) for i in range(2)]
    prefix = f"staging/{tid}/_keymaps/run/"
    d = tmp_path / "fs" / "uploads" / prefix
    d.mkdir(parents=True)
    pq.write_table(pa.table({KEY: ["0000001000", "0000001001"], "source_system_id": [src, src],
                             "target_key": ["0000011000", "0000011001"], "basis": ["rule:offset", "rule:offset"]}),
                   d / "mapping.customer.parquet")
    return type("W", (), {"eng": eng, "tid": tid, "src": src, "tgt": tgt, "prefix": prefix})()


def scenario(w, tid=None, status="agreed", target=None, name="s"):
    tid = tid or w.tid
    with w.eng.begin() as c:
        sup.as_tenant(c, tid)
        sid = str(c.execute(text(
            "INSERT INTO key_merge_scenarios (tenant_id, name, kind, target_system_id, sources, objects, status, agreed_at) "
            "VALUES (:t, :n, 'system', :g, CAST(:s AS jsonb), '{customer}', :st, now()) RETURNING id"),
            {"t": tid, "n": name + uuid.uuid4().hex[:4], "g": target or w.tgt, "s": json.dumps([{"system_id": w.src}]),
             "st": status}).scalar())
        c.execute(text("INSERT INTO key_forecast_runs (tenant_id, scenario_id, status, result_prefix) "
                       "VALUES (:t, :s, 'done', :p)"), {"t": tid, "s": sid, "p": w.prefix})
    return sid


def test_agreed_scenario_is_applied_under_confirmed_overrides(w):
    from workers.tasks.run_migration import load_value_maps
    scenario(w)
    with w.eng.begin() as c:
        sup.as_tenant(c, w.tid)
        c.execute(text("INSERT INTO transfer_value_mappings (tenant_id, module, target_field, source_value, target_value, "
                       "source_system_id, target_system_id, status) VALUES (:t, :m, :f, '0000001000', '0000055555', "
                       "CAST(:s AS uuid), CAST(:g AS uuid), 'confirmed')"),
                  {"t": w.tid, "m": MODULE, "f": KEY, "s": w.src, "g": w.tgt})
    report: dict = {}
    with sup.session(w.eng, w.tid) as s:
        maps = load_value_maps(s, MODULE, w.src, w.tgt, report)
        assert maps[KEY] == {"0000001000": "0000055555", "0000001001": "0000011001"}   # the decided exception wins
        assert report["objects"]["customer"]["applied"] is True and report["objects"]["customer"]["mapped"] == 2
        assert load_value_maps(s, MODULE, w.src, None).get(KEY, {}).get("0000001001") is None


def test_unagreed_scenario_contributes_nothing(w):
    from workers.tasks.run_migration import load_value_maps
    scenario(w, status="forecast")
    with sup.session(w.eng, w.tid) as s:
        assert KEY not in load_value_maps(s, MODULE, w.src, w.tgt)


def test_another_tenants_scenario_contributes_nothing(w):
    from workers.tasks.run_migration import load_value_maps
    other = sup.tenant(w.eng)
    with w.eng.begin() as c:
        sup.as_tenant(c, other)
        osrc, otgt = [str(c.execute(text("INSERT INTO sap_systems (tenant_id, name, system_type, base_url) "
                                         "VALUES (:t, :n, 'ecc', 'https://y.test') RETURNING id"),
                                    {"t": other, "n": f"o{i}-{uuid.uuid4().hex[:6]}"}).scalar()) for i in range(2)]
    w2 = type("W2", (), {"eng": w.eng, "tid": other, "src": osrc, "tgt": otgt, "prefix": w.prefix})()
    scenario(w2, tid=other)
    with sup.session(w.eng, w.tid) as s:    # this tenant asks with the other tenant's system ids
        assert KEY not in load_value_maps(s, MODULE, osrc, otgt)
