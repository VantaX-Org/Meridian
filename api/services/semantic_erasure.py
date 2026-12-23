"""Erasure of a data subject's keys from the wave 2 tables (docs/phase2/W2-semantic-spec.md section 14.2). Called once
from api/services/subject_requests.erase beside the ledger's erase_subject.

Key mapping overrides name a source key and sometimes a target key, so a subject's key is deleted from them. The forecast's
result files sit under ``staging/<tenant>/_keymaps/``, which the erasure scan, the suppression filter and the tenant sweep
already cover; the review queue holds no key (it references the issue).
"""
from __future__ import annotations

from sqlalchemy import text


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> dict:
    keys = sorted({str(k).strip() for k in record_keys if str(k).strip()})
    if not keys:
        return {"key_mapping_overrides": 0}
    n = session.execute(text(
        "DELETE FROM key_mapping_overrides WHERE tenant_id = CAST(:t AS uuid) AND (source_key = ANY(CAST(:k AS text[])) "
        "OR target_key = ANY(CAST(:k AS text[])))"), {"t": str(tenant_id), "k": keys}).rowcount
    return {"key_mapping_overrides": int(n or 0)}
