"""Record-level contracts judged on the changed records of a delta extraction
(docs/phase2/W5-scale-aletheia-spec.md section 7.3). SPINE STUB: signatures only; lane C owns this file and fills it.
"""
from __future__ import annotations

from collections.abc import Iterator


def validate(record_contract: dict, dictionary) -> list[str]:
    raise NotImplementedError


def compile_clauses(contract: dict, dictionary, overrides: dict) -> list[dict]:
    raise NotImplementedError


def changed_rows(con, session, tenant_id: str, version_id: str, table: str, columns: list[str],
                 batch_rows: int = 200_000) -> Iterator["pd.DataFrame"]:  # noqa: F821
    raise NotImplementedError


def schema_drift(session, tenant_id: str, version_id: str, tables: list[str]) -> list[dict]:
    raise NotImplementedError


def stream_terms(session, tenant_id: str, version_id: str, contract: dict) -> list[dict]:
    raise NotImplementedError


def evaluate(session, tenant_id: str, version_id: str) -> dict:
    raise NotImplementedError


def backfill(session, tenant_id: str, contract_id: str, version_id: str) -> dict:
    raise NotImplementedError


def list_violations(session, tenant_id: str, contract_id: str, *, status="open", clause=None, limit=50,
                    after=None) -> dict:
    raise NotImplementedError


def summary(session, tenant_id: str, contract_id: str) -> dict:
    raise NotImplementedError


def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict:
    raise NotImplementedError


def erase_subject(session, tenant_id: str, record_keys: list[str], user_names: list[str] | None = None) -> int:
    raise NotImplementedError
