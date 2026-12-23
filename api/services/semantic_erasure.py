"""Erasure of a data subject's keys from the wave 2 tables (docs/phase2/W2-semantic-spec.md section 14.2). Spine stub;
lane B fills the body. Called once from api/services/subject_requests.erase beside the ledger's erase_subject.
"""
from __future__ import annotations


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> dict:
    raise NotImplementedError
