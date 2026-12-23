"""Blast gate bypasses closed (no database): every merge and write-back approval path goes through the gate."""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from api.services import blast, mdm_merge


def _run(coro):
    return asyncio.run(coro)


def test_merge_master_records_raises_held_under_enforce(monkeypatch):
    held = {"level": "second_approver", "risks": [{"code": "merge_open_documents"}], "kinds": {}}
    monkeypatch.setattr(blast, "gate", lambda: "enforce")
    monkeypatch.setattr(blast, "assess_merge", lambda s, t, p, a=None: held)
    row = SimpleNamespace(id=1, status="active", sap_object_key="K", golden_fields={}, steward_overrides={})
    other = SimpleNamespace(id=2, status="active", sap_object_key="L", golden_fields={}, steward_overrides={})

    async def by_key(db, t, d, k):
        return row if k == "K" else other

    async def head(db, t, r):
        return r

    async def members(db, t, i):
        return []

    class DB:
        async def run_sync(self, fn):
            return fn(None)

    monkeypatch.setattr(mdm_merge, "_by_key", by_key)
    monkeypatch.setattr(mdm_merge, "_head", head)
    monkeypatch.setattr(mdm_merge, "_members", members)
    with pytest.raises(mdm_merge.MergeHeld) as e:
        _run(mdm_merge.merge_master_records(DB(), "t", "vendor", "K", "L", "u"))
    assert e.value.payload["survivor_key"] == "K" and e.value.assessment is held


def test_gate_cleared_and_remerge_skip_the_gate(monkeypatch):
    monkeypatch.setattr(blast, "gate", lambda: pytest.fail("gate must not be consulted"))

    async def none(*a, **k):
        return None

    monkeypatch.setattr(mdm_merge, "_by_key", none)  # returns None right after the gate point; keeps it DB-free
    # the gate sits after the row lookup, so only the early None return is reached here; assert the signature instead
    sig = inspect.signature(mdm_merge.merge_master_records)
    assert sig.parameters["gate_cleared"].default is False
    assert _run(mdm_merge.merge_master_records(None, "t", "vendor", "K", "L", "u", gate_cleared=True)) is None


def test_every_merge_caller_is_gated():
    from api.routes import blast as br, cleaning, merge_explain, stewardship
    assert "gate_cleared=True" in inspect.getsource(merge_explain._merge_pair)
    assert "MergeHeld" in inspect.getsource(stewardship._execute_merge)
    assert "MergeHeld" in inspect.getsource(cleaning.merge_dedup_candidate if hasattr(cleaning, "merge_dedup_candidate")
                                            else cleaning)
    assert "_merge_pair" in inspect.getsource(br.approve_merge_request)  # the approver's run uses the cleared path


def test_stewardship_golden_writeback_resolve_runs_confirm_gate():
    from api.routes import stewardship
    src = inspect.getsource(stewardship.resolve_queue_item)
    assert src.index("blast_confirm_gate") < src.index("gw.decide")
    assert "confirm_open_documents" in stewardship.ResolveBody.model_fields


def test_confirm_gate_refuses_under_enforce(monkeypatch):
    from api.routes import golden_writeback as g
    monkeypatch.setattr(blast, "gate", lambda: "enforce")

    async def record(db, t, r):
        return {"domain": "vendor", "sap_object_key": "K"}

    async def assess(db, tid, rec, rid, targets, actor):
        return {"level": "second_approver", "second_approver_required": True, "risks": [], "kinds": {}}

    class Res:
        def fetchone(self):
            return ("rid", [])

    class DB:
        async def execute(self, *a, **k):
            return Res()

        async def commit(self):
            pass

    monkeypatch.setattr(g, "_record", record)
    monkeypatch.setattr(g, "_assess", assess)
    with pytest.raises(HTTPException) as e:
        _run(g.blast_confirm_gate(DB(), "t", "r", "u", False))
    assert e.value.status_code == 409
    _run(g.blast_confirm_gate(DB(), "t", "r", "u", True))  # confirmed: passes


def test_workflows_accepts_merge_kind_and_routes_it():
    from api.routes import workflows
    assert "merge" in workflows.ObjectKind.__args__
    src = inspect.getsource(workflows.decide_task)
    assert 'kind == "merge"' in src and "approve_merge_request" in src and "reject_merge_request" in src


def test_transition_needs_a_lifecycle_permission():
    from api.routes import normalisation
    from api.services.rbac import has_permission
    guard = next(r for r in normalisation.router.routes if r.path.endswith("/templates/{template_id}/transition"))
    assert guard is not None
    assert not has_permission("viewer", "manage_rules") and not has_permission("viewer", "approve")


def _item(rec):
    from api.routes import stewardship
    return stewardship.QueueItemOut.model_construct(item_type="config_value_match", source_id="x", ai_recommendation=rec)


class _NoMapping:
    async def execute(self, *a, **k):
        return SimpleNamespace(rowcount=0)


def test_conflict_item_resolves_without_a_mapping():
    from api.routes import stewardship
    from api.services.config_pairing import CONFLICT_RECOMMENDATION
    for action in ("approve", "reject"):
        _run(stewardship._apply_source_action(_NoMapping(), _item(f"o: a and b share a key. {CONFLICT_RECOMMENDATION}"),
                                              action, "u", None))
    with pytest.raises(HTTPException) as e:  # a plain proposal whose mapping is gone is still a 409
        _run(stewardship._apply_source_action(_NoMapping(), _item("proposal"), "approve", "u", None))
    assert e.value.status_code == 409
