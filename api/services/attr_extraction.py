"""Attributes from text (docs/phase2/W5-scale-aletheia-spec.md section 6.8).
SPINE STUB: signatures only; lane B owns this file and fills it.
"""
from __future__ import annotations


def sources(module: str) -> list[dict]:
    raise NotImplementedError


def targets(con, session, tenant_id: str, version_id: str, module: str) -> list[dict]:
    raise NotImplementedError


def parse(text: str, target: dict, units: dict) -> list[dict]:
    raise NotImplementedError


def mine_lexicon(con, session, tenant_id: str, version_id: str, module: str) -> int:
    raise NotImplementedError


def run(session, tenant_id: str, run_id: str) -> dict:
    raise NotImplementedError


def page(session, tenant_id: str, run_id: str, *, status="open", target=None, outcome=None, limit=50,
         after=None) -> dict:
    raise NotImplementedError


def for_object(session, tenant_id: str, module: str, object_key: str) -> list[dict]:
    raise NotImplementedError


def decide(session, tenant_id: str, ids: list[str], action: str, corrected: dict | None, actor) -> dict:
    raise NotImplementedError


def accept_bulk(session, tenant_id: str, run_id: str, target: str, method: str, actor) -> dict:
    raise NotImplementedError


def calibration(session, tenant_id: str, module: str) -> list[dict]:
    raise NotImplementedError


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    raise NotImplementedError
