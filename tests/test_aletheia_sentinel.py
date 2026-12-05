"""Aletheia sentinel for one object: the verdict on the latest run from the spiking novelty layer, the learned drift
ranges and the deterministic z-score, each degrading on its own. The engine is stubbed; no database."""
import uuid
from typing import Any

import pytest
from fastapi import HTTPException

from api.deps import Tenant
from api.routes import aletheia_engine as route
from api.services import aletheia_engine as engine
from api.services import aletheia_sentinel as sn


def _runs(scores: list[float]) -> list[dict]:
    return [{"version_id": f"v{i}", "label": f"Run {i + 1}", "run_at": f"2026-11-{i + 1:02d}T08:00:00+00:00",
             "composite": c, "failing_rules": 10, "affected_records": 100, "critical": 0, "high": 1, "blockers": 0,
             "auto_fixable_pct": None, "dimensions": {}, "modules": {"material_master": c}}
            for i, c in enumerate(scores)]


OFF = {"available": False, "reason": "not_configured"}


@pytest.fixture
def engine_off(monkeypatch):
    monkeypatch.setattr(engine, "surprises", lambda runs: OFF)
    monkeypatch.setattr(engine, "learn_trend", lambda runs: OFF)


def test_steady_without_engine(engine_off) -> None:
    out = sn.sentinel(_runs([70, 70.5, 69.8, 70.2, 70.1, 70.3]), "material_master")
    assert out["verdict"] == "steady" and out["basis"] == []
    assert out["novelty"]["available"] is False and out["novelty"]["reason"] == "not_configured"
    assert out["drift"]["reason"] == "not_configured" and out["deterministic"]["available"] is True
    assert out["latest"]["version_id"] == "v5" and out["novelty"]["evidence"]["runs"] == 6
    assert "spiking" in out["novelty"]["evidence"]["method"]
    assert "no record values" in out["deterministic"]["evidence"]["inputs"][0]


def test_unusual_from_the_deterministic_layer(engine_off) -> None:
    out = sn.sentinel(_runs([70, 70.5, 69.8, 70.2, 70.1, 50]), "material_master")
    assert out["verdict"] == "unusual"
    assert {b["metric"] for b in out["basis"]} >= {"composite"}
    assert out["deterministic"]["anomalies"][0]["version_id"] == "v5"


def test_too_few_runs(engine_off) -> None:
    out = sn.sentinel(_runs([70, 71]), "material_master")
    assert out["verdict"] == "too_few_runs" and out["deterministic"]["reason"] == "too_few_runs"


def test_novel_outranks_drift_and_drift_outranks_unusual(monkeypatch) -> None:
    runs = _runs([70, 70.5, 69.8, 70.2, 70.1, 50])
    novel = {"available": True, "surprises": [
        {"metric": "failing_rules", "version_id": "v5", "expected": 10, "observed": 30, "z": 5.0, "severity": "high"},
        {"metric": "composite", "version_id": "v2", "expected": 70, "observed": 70.5, "z": 2.6, "severity": "medium"}],
        "methodology": ["m"], "metrics": ["composite"]}
    learned = {"available": True, "ranges": [
        {"metric": "composite", "mean": 70, "low": 69, "high": 71, "n": 6, "latest": 50, "outside": True},
        {"metric": "critical", "mean": 0, "low": 0, "high": 0, "n": 6, "latest": 0, "outside": False}]}
    monkeypatch.setattr(engine, "surprises", lambda r: novel)
    monkeypatch.setattr(engine, "learn_trend", lambda r: learned)
    out = sn.sentinel(runs, "material_master")
    assert out["verdict"] == "novel"
    assert out["basis"] == [{"metric": "failing_rules", "expected": 10, "observed": 30, "z": 5.0}]
    assert out["drift"]["ranges"][0]["metric"] == "composite"  # breached ranges first
    monkeypatch.setattr(engine, "surprises", lambda r: {**novel, "surprises": novel["surprises"][1:]})
    out = sn.sentinel(runs, "material_master")
    assert out["verdict"] == "drift" and out["basis"][0]["low"] == 69 and out["basis"][0]["observed"] == 50


@pytest.mark.anyio
async def test_route_reads_the_object_trend_and_validates(monkeypatch, engine_off) -> None:
    seen: list[Any] = []

    async def fake_agg(db, tenant, fn, *a):
        seen.append((fn, a))
        return {"lineage": "SYS1", "runs": _runs([70, 70.5, 69.8, 70.2, 70.1, 70.3])}

    monkeypatch.setattr(route, "_agg", fake_agg)
    tenant = Tenant(uuid.uuid4(), "T", [])
    out = await route.get_sentinel("material_master", None, None, 12, None, tenant)
    body = route.Sentinel.model_validate(out)
    assert body.verdict == "steady" and body.module == "material_master" and body.lineage == "SYS1"
    assert seen[0][1] == (None, None, 12, "material_master")  # the per-object trend
    with pytest.raises(HTTPException) as e:
        await route.get_sentinel("not_a_module", None, None, 12, None, tenant)
    assert e.value.status_code == 422
