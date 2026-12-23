"""Open documents, blast radius assessments and the second approver (docs/phase2/W3-process-spec.md section 7).

Spine stub: signatures are the contract, bodies belong to lane C. RISKS is the data table of spec section 7.3.
"""
from __future__ import annotations

RISKS: tuple[dict, ...] = ()  # lane C: code, fires-when field lists, level; validated against the dictionary by a test


def build(con, session, run: dict) -> dict:
    """Stage "open_documents": fills open_document_totals from the catalogue."""
    raise NotImplementedError("blast.build: lane C")


def catalogue(system_type: str) -> list[dict]:
    """The entries of spec section 5.4 valid for the system type."""
    raise NotImplementedError("blast.catalogue: lane C")


def for_record(session, tenant_id: str, system_id: str, module: str, record_key: str) -> dict:
    raise NotImplementedError("blast.for_record: lane C")


def documents(session, tenant_id: str, system_id: str, object: str, object_id: str, kind: str, *,
              org_key: str = "", limit: int = 50, after: str | None = None) -> dict:
    raise NotImplementedError("blast.documents: lane C")


def assess(session, tenant_id: str, subject_kind: str, subject_id: str, changes: list[dict], *,
           content_sha256: str, actor=None) -> dict:
    """Writes and returns a blast_assessments row."""
    raise NotImplementedError("blast.assess: lane C")


def latest(session, tenant_id: str, subject_kind: str, subject_id: str) -> dict | None:
    raise NotImplementedError("blast.latest: lane C")


def needs_second_approver(assessment: dict | None, gate: str) -> bool:
    raise NotImplementedError("blast.needs_second_approver: lane C")


def facts(assessment: dict | None) -> dict:
    """Workflow facts: blast_level, blast_codes, open_documents."""
    raise NotImplementedError("blast.facts: lane C")
