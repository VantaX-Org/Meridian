"""A steward merge across systems and the key forecast (docs/phase2/W2-semantic-spec.md section 8.10), on real Postgres.

Runs with MERIDIAN_TEST_DB_URL; skipped otherwise. Not run in the environment that built it (no local Postgres).
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tests import test_replay_support as sup

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")
DOMAIN = "sd_customer_master"


class W:
    def __init__(self):
        self.eng = sup.owner_engine()
        self.tid = sup.tenant(self.eng)
        self.user = sup.user(self.eng, self.tid, "steward")
        with self.eng.begin() as c:
            sup.as_tenant(c, self.tid)
            self.src, self.tgt = (str(c.execute(text(
                "INSERT INTO sap_systems (tenant_id, name, system_type, base_url) VALUES (:t, :n, 'ecc', 'https://x.test') "
                "RETURNING id"), {"t": self.tid, "n": f"sys-{n}-{uuid.uuid4().hex[:6]}"}).scalar()) for n in ("src", "tgt"))
            self.scenario = str(c.execute(text(
                "INSERT INTO key_merge_scenarios (tenant_id, name, kind, target_system_id, sources, objects) "
                "VALUES (:t, :n, 'system', :tg, CAST(:s AS jsonb), ARRAY['customer']) RETURNING id"),
                {"t": self.tid, "n": f"sc-{uuid.uuid4().hex[:6]}", "tg": self.tgt,
                 "s": json.dumps([{"system_id": self.src}])}).scalar())

    def record(self, key: str, system: str) -> None:
        contrib = {"NAME1": {"value": key, "source_system_id": system}}
        with self.eng.begin() as c:
            sup.as_tenant(c, self.tid)
            c.execute(text("INSERT INTO master_records (tenant_id, domain, sap_object_key, golden_fields, source_contributions, "
                           "status) VALUES (:t, :d, :k, '{}'::jsonb, CAST(:c AS jsonb), 'golden')"),
                      {"t": self.tid, "d": DOMAIN, "k": key, "c": json.dumps(contrib)})

    def overrides(self) -> list[tuple]:
        with self.eng.begin() as c:
            sup.as_tenant(c, self.tid)
            return [tuple(r) for r in c.execute(text(
                "SELECT source_key, target_key, origin, status, merge_event_id::text FROM key_mapping_overrides "
                "WHERE scenario_id = :s ORDER BY source_key"), {"s": self.scenario})]


def run(w: W, fn):
    """``fn(db)`` on a fresh async session of the test database, in the tenant, committed afterwards."""
    async def main():
        aeng = create_async_engine(w.eng.url.set(drivername="postgresql+asyncpg"))
        try:
            async with async_sessionmaker(aeng, expire_on_commit=False)() as db:
                await db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": w.tid})
                out = await fn(db)
                await db.commit()
                return out
        finally:
            await aeng.dispose()
    return asyncio.run(main())


def merge(w: W, survivor: str, merged: str, **kw):
    from api.services import mdm_merge
    return run(w, lambda db: mdm_merge.merge_master_records(db, w.tid, DOMAIN, survivor, merged, w.user, **kw))


def test_cross_system_merge_writes_confirmed_override():
    w = W()
    w.record("1000", w.tgt)
    w.record("2000", w.src)
    res = merge(w, "1000", "2000")
    assert res is not None
    (row,) = w.overrides()
    assert (row[0].lstrip("0"), row[1].lstrip("0"), row[2], row[3]) == ("2000", "1000", "merge", "confirmed")
    assert row[4]


def test_unmerge_and_undo_reject_the_override():
    from api.services import mdm_merge
    w = W()
    w.record("1000", w.tgt)
    w.record("2000", w.src)
    res = merge(w, "1000", "2000")
    assert w.overrides()[0][3] == "confirmed"
    run(w, lambda db: mdm_merge.undo_last_merge(db, w.tid, str(res["survivor_id"]), w.user, None))
    assert w.overrides()[0][3] == "rejected"


def test_same_system_merge_writes_nothing():
    w = W()
    w.record("1000", w.tgt)
    w.record("1001", w.tgt)
    merge(w, "1000", "1001")
    assert w.overrides() == []


def test_override_failure_never_fails_the_merge(monkeypatch):
    from api.services import mdm_merge

    async def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(mdm_merge, "_write_overrides", boom)
    w = W()
    w.record("1000", w.tgt)
    w.record("2000", w.src)
    assert merge(w, "1000", "2000") is not None
    assert w.overrides() == []


def test_key_impact_is_read_only():
    from api.services import mdm_merge
    w = W()
    w.record("1000", w.tgt)
    w.record("2000", w.src)
    out = run(w, lambda db: mdm_merge.key_impact(db, w.tid, DOMAIN, "1000", "2000"))
    assert out["cross_system"] is True
    assert [(s["id"], s["source_key"].lstrip("0"), s["target_key"].lstrip("0")) for s in out["scenarios"]] == [
        (w.scenario, "2000", "1000")]
    assert w.overrides() == []
