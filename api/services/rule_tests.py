"""Intent check tests of a plain-language rule (docs/phase2/W5-scale-aletheia-spec.md section 5.5).
SPINE STUB: signatures only; lane A owns this file and fills it.
"""
from __future__ import annotations


def open_check(session, tenant_id: str, draft_id: str, description: str, actor) -> dict:
    raise NotImplementedError


def fill(session, tenant_id: str, intent_id: str, paraphrase: dict, tests: list[dict], version_id: str) -> None:
    raise NotImplementedError


def answer(session, tenant_id: str, intent_id: str, answers: list[dict], actor) -> dict:
    raise NotImplementedError


def approve(session, tenant_id: str, intent_id: str, actor, read_rule_text: bool = False) -> dict:
    raise NotImplementedError


def get(session, tenant_id: str, intent_id: str) -> dict:
    raise NotImplementedError


def for_draft(session, tenant_id: str, draft_id: str, rule_hash: str) -> dict | None:
    raise NotImplementedError


def replay(session, tenant_id: str, rule_id: str, body: dict) -> dict:
    raise NotImplementedError


def bind_rule(session, tenant_id: str, intent_id: str, rule_id: str) -> None:
    raise NotImplementedError


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    raise NotImplementedError
