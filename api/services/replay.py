"""Replay: re-run a rule set on a past snapshot and prove the result (migration 199, docs/phase2 section 9.5).

Spine stub: signatures are the contract, bodies belong to lane C.
"""
from __future__ import annotations

from typing import Iterable, Iterator


def record_original(session, tenant_id: str, version_id: str) -> str | None:
    raise NotImplementedError("replay.record_original: lane C")


def request(session, tenant_id: str, version_id: str, *, rules: str = "as_run", ledger_seq: int | None = None,
            modules: list[str] | None = None, actor=None) -> dict:
    """Creates the row, returns id and job id."""
    raise NotImplementedError("replay.request: lane C")


def execute(session, tenant_id: str, replay_id: str) -> dict:
    raise NotImplementedError("replay.execute: lane C")


def canonical_findings(rows: Iterable[dict]) -> Iterator[bytes]:
    raise NotImplementedError("replay.canonical_findings: lane C")


def canonical_records(rows: Iterable[dict]) -> Iterator[bytes]:
    raise NotImplementedError("replay.canonical_records: lane C")


def worklist_state(decision: str | None, decision_hash: bytes | None, record_hash: bytes | None) -> str:
    raise NotImplementedError("replay.worklist_state: lane C")


def diff_page(session, tenant_id: str, replay_id: str, kind: str, change: str, limit: int,
              after: str | None) -> dict:
    raise NotImplementedError("replay.diff_page: lane C")


def open_part(session, tenant_id: str, replay_id: str, part: str) -> Iterator[bytes]:
    raise NotImplementedError("replay.open_part: lane C")
