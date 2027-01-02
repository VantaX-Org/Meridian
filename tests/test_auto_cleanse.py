"""Unattended auto-cleanse: eligibility, blast-radius cap, default off, and no SAP write while live write-back is off."""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from api.services import auto_cleanse as ac

TID = str(uuid.uuid4())
CFG = {"enabled": True, "min_lower_bound": 0.9, "max_records": 100, "max_share": 1.0}
# one block covering the "high" score with 200 decisions, 199 kept: Wilson lower bound ~0.97
CURVES = {"rule": [{"lo": 0.0, "hi": 1.0, "p": 0.995, "k": 199, "n": 200}]}


def item(n, **kw):
    return {"id": f"i{n}", "scope": "sys", "module": "material", "record_key": f"MATNR={n}", "field": "MARC.PLIFZ",
            "current_value": "0", "proposed_value": "12", "proposal_source": "rule", "origin_source": "rule",
            "origin_confidence": "high", "confidence": "high", **kw}


def pick(items, curves=CURVES, cfg=CFG, supported=lambda i: True):
    return ac.select_eligible(items, curves, cfg, supported)


def test_eligible_needs_calibrated_lower_bound():
    chosen, skipped = pick([item(1)])
    assert len(chosen) == 1 and not skipped
    # too few decisions: the rule's own "high" label is not enough
    thin = {"rule": [{"lo": 0.0, "hi": 1.0, "p": 1.0, "k": 5, "n": 5}]}
    assert pick([item(1)], thin)[0] == []
    # calibrated but under the floor
    assert pick([item(1)], cfg={**CFG, "min_lower_bound": 0.999})[0] == []
    # steward overrode the value, no BAPI mapping: not eligible
    assert pick([item(1, proposal_source="manual")])[0] == []
    assert pick([item(1)], supported=lambda i: False)[0] == []


def test_blast_radius_cap():
    items = [item(n) for n in range(40)]
    assert len(pick(items, cfg={**CFG, "max_records": 7})[0]) == 7
    assert len(pick(items, cfg={**CFG, "max_share": 0.1})[0]) == 4  # 10% of 40
    assert len(pick(items * 20, cfg={**CFG, "max_records": 500})[0]) <= ac.HARD_CAP
    assert ac.cap({**CFG, "max_records": 10_000}, 100_000) == ac.HARD_CAP


def test_default_off():
    assert ac.DEFAULTS["enabled"] is False


class Res:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeDB:
    """Answers by SQL text and records every statement; commit is counted."""

    def __init__(self, enabled=True):
        self.sql: list[str] = []
        self.enabled = enabled

    async def execute(self, stmt, params=None):
        q = str(stmt)
        self.sql.append(q)
        if "FROM auto_cleanse_runs" in q:
            return Res([(uuid.uuid4(), uuid.uuid4(), "forward", self.status, None)])
        if "FROM auto_cleanse_changes" in q and q.lstrip().startswith("SELECT system_id"):
            return Res([("sys", "material", "MATNR=1", "MARC.PLIFZ", "0", "12")])
        if "FROM auto_cleanse_settings" in q:
            return Res([(self.enabled, 0.95, 100, 0.05, None, None)])
        return Res([])

    async def commit(self):
        pass

    async def run_sync(self, fn):
        return {}


def run(coro):
    return asyncio.run(coro)


def test_apply_blocked_when_live_writeback_off(monkeypatch):
    monkeypatch.setattr(ac.app_settings, "live_writeback_enabled", False)
    db, sent = FakeDB(), []
    db.status = "dry_run"
    with pytest.raises(ac.Blocked, match="Live write-back is off"):
        run(ac.apply(db, TID, str(uuid.uuid4()), "u", enqueue=lambda *a: sent.append(a)))
    assert sent == []
    assert not any("INSERT INTO writeback_run" in q for q in db.sql)
    assert any("status = 'blocked'" in q for q in db.sql)


def test_rollback_blocked_when_live_writeback_off(monkeypatch):
    monkeypatch.setattr(ac.app_settings, "live_writeback_enabled", False)
    db, sent = FakeDB(), []
    db.status = "queued"
    with pytest.raises(ac.Blocked):
        run(ac.rollback(db, TID, str(uuid.uuid4()), "u", enqueue=lambda *a: sent.append(a)))
    assert sent == [] and not any("INSERT INTO writeback_run" in q for q in db.sql)


def test_apply_and_rollback_send_when_flag_on(monkeypatch):
    monkeypatch.setattr(ac.app_settings, "live_writeback_enabled", True)

    async def not_held(*a, **k):
        return False
    monkeypatch.setattr("api.services.sandbox.held_back", not_held)
    db, sent = FakeDB(), []
    db.status = "dry_run"
    out = run(ac.apply(db, TID, str(uuid.uuid4()), "u", enqueue=lambda *a: sent.append(a)))
    assert out["status"] == "queued" and len(sent) == 1
    assert any("INSERT INTO writeback_run_records" in q for q in db.sql)
    db.status = "queued"
    out = run(ac.rollback(db, TID, str(uuid.uuid4()), "u", enqueue=lambda *a: sent.append(a)))
    assert len(sent) == 2 and any("'rolled_back'" in q for q in db.sql)


def test_plan_refused_when_tenant_not_opted_in():
    db = FakeDB(enabled=False)
    with pytest.raises(ac.Blocked, match="off for this tenant"):
        run(ac.plan(db, TID, str(uuid.uuid4()), "u"))
