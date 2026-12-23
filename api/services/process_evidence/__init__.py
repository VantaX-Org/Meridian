"""Process evidence snapshot: one kept extraction of change documents, documents and open items per system.

Spine stub (docs/phase2/W3-process-spec.md section 5.5): signatures are the contract, bodies belong to lane A.
STAGES is complete and is the order the build task runs.
"""
from __future__ import annotations

EVIDENCE_MODULE = "process_evidence"
PURPOSE = "process_evidence"

# (stage name, "module:function"). Each function is ``build(con, session, run: dict) -> dict`` and deletes its own rows
# of the run first (spec section 5.5, 14). Order matters: field_usage reads field_actions, dormant reads open_documents.
STAGES: tuple[tuple[str, str], ...] = (
    ("field_actions", "api.services.process_discovery.field_actions:build"),
    ("field_usage", "api.services.field_usage:build"),
    ("open_documents", "api.services.blast:build"),
    ("fix_after_create", "api.services.fix_mining:build_patterns"),
    ("dormant", "api.services.pruning:build"),
    ("value_behaviour", "api.services.value_behaviour:build"),
)


def start(session, tenant_id: str, system_id: str, actor, *, chain) -> dict:
    """Run row, system lock, extraction then build. Returns {run_id, job_id}."""
    raise NotImplementedError("process_evidence.start: lane A")


def current(session, tenant_id: str, system_id: str) -> dict | None:
    """The newest run of the system with status done or partial."""
    raise NotImplementedError("process_evidence.current: lane A")


def coverage(session, tenant_id: str, run_id: str) -> dict[str, dict]:
    raise NotImplementedError("process_evidence.coverage: lane A")


def is_stale(run: dict | None, max_age_days: int) -> bool:
    raise NotImplementedError("process_evidence.is_stale: lane A")


def views(con, session, run: dict, tables: list[str]) -> dict[str, str]:
    """table -> DuckDB view over the snapshot; a table that was not read is absent."""
    raise NotImplementedError("process_evidence.views: lane A")


def master_view(con, session, tenant_id: str, system_id: str, table: str,
                columns: list[str]) -> tuple[str, str] | None:
    """The newest sealed data quality snapshot holding the table: (view, version_id)."""
    raise NotImplementedError("process_evidence.master_view: lane A")


def tabkey_split(table: str, tabkey: str, dictionary) -> dict[str, str] | None:
    """CDPOS.TABKEY split by DDIC key lengths; None when they do not add up."""
    raise NotImplementedError("process_evidence.tabkey_split: lane A")


def prune(session, tenant_id: str, system_id: str, keep: int) -> int:
    """Purge older evidence versions (purge.purge_version); returns how many."""
    raise NotImplementedError("process_evidence.prune: lane A")
