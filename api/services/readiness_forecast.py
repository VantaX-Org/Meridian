"""Readiness forecast: counts, throughput, exit dates (docs/phase2/W4-programme-spec.md section 6.6). Lane B builds
this module. Reads the database; the pure arithmetic is in insights_readiness and run_prediction."""
from __future__ import annotations

from datetime import date
from typing import Any


def not_ready_sets(session: Any, tenant_id: str, wave: Any) -> dict[str, dict[str, set[str]]]:
    raise NotImplementedError("lane B")  # module -> class -> anchor record keys


def org_units_of(session: Any, tenant_id: str, wave: Any, module: str) -> dict[str, set[str]]:
    raise NotImplementedError("lane B")  # 'kind:code' -> anchor keys (DuckDB over the snapshot)


def counts(session: Any, tenant_id: str, wave: Any) -> list[tuple[str, str | None, Any]]:
    raise NotImplementedError("lane B")  # (dimension, module, ReadinessCount)


def weekly(session: Any, tenant_id: str, wave: Any, module: str, today: date) -> dict[str, dict[str, list[float]]]:
    raise NotImplementedError("lane B")


def snapshot(session: Any, tenant_id: str, wave_id: str, today: date | None = None) -> dict:
    raise NotImplementedError("lane B")  # writes both tables; idempotent


def read(session: Any, tenant_id: str, wave_id: str, *, dimension: str = "object", module: str | None = None) -> dict:
    raise NotImplementedError("lane B")


def history(session: Any, tenant_id: str, wave_id: str, module: str | None, days: int = 90) -> list[dict]:
    raise NotImplementedError("lane B")


def next_deadline(session: Any, tenant_id: str, wave: Any) -> tuple[str | None, date | None]:
    raise NotImplementedError("lane B")
