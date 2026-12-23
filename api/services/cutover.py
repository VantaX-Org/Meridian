"""Cutover simulation: runbook, timings, schedule, critical path (docs/phase2/W4-programme-spec.md section 7.5).
Lane C builds this module. ``schedule`` is pure."""
from __future__ import annotations

from datetime import datetime
from typing import Any

KINDS = ("extract", "check", "fix", "analyse", "export", "load", "reconcile", "manual")


def seed(session: Any, tenant_id: str, wave: Any) -> int:
    raise NotImplementedError("lane C")  # steps added


def steps(session: Any, tenant_id: str, wave_id: str) -> list[dict]:
    raise NotImplementedError("lane C")


def upsert_step(session: Any, tenant_id: str, wave_id: str, body: dict, actor: Any) -> dict:
    raise NotImplementedError("lane C")  # refuses a cycle


def remove_step(session: Any, tenant_id: str, step_id: str, actor: Any) -> None:
    raise NotImplementedError("lane C")


def capture(session: Any, tenant_id: str, wave_id: str, stage: str) -> dict:
    raise NotImplementedError("lane C")  # captured, skipped


def record_manual(session: Any, tenant_id: str, step_id: str, stage: str, started_at: datetime,
                  finished_at: datetime | None, ok: bool | None, note: str | None, actor: Any) -> dict:
    raise NotImplementedError("lane C")


def durations(session: Any, tenant_id: str, wave: Any, steps: list[dict]) -> dict[str, dict]:
    raise NotImplementedError("lane C")  # step id -> p50, low, high, basis, confidence


def schedule(steps: list[dict], durations: dict[str, dict], parallel_loads: int = 0) -> dict:
    raise NotImplementedError("lane C")  # pure


def simulate(session: Any, tenant_id: str, wave: Any, overrides: dict | None = None, save: bool = False,
             actor: Any = None) -> dict:
    raise NotImplementedError("lane C")


def stage_summary(session: Any, tenant_id: str, wave_id: str) -> list[dict]:
    raise NotImplementedError("lane C")  # per stage: actual start, end, duration, steps timed
