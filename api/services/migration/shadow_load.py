"""Shadow load orchestration (docs/phase2/W4-programme-spec.md sections 5.5, 5.6, 5.8). Lane A builds this module."""
from __future__ import annotations

from typing import Any


def record(session: Any, tenant_id: str, run_id: str, sink: Any, config: Any, plan: Any, dictionary: Any) -> dict:
    raise NotImplementedError("lane A")  # called by run_migration


def groups(session: Any, tenant_id: str, run_id: str, *, module: str | None = None, predictor: str | None = None,
           org_unit: str | None = None) -> list[dict]:
    raise NotImplementedError("lane A")


def records(session: Any, tenant_id: str, run_id: str, *, predictor: str, target_field: str | None = None,
            limit: int, after: str | None) -> list[dict]:
    raise NotImplementedError("lane A")


def ingest_log(session: Any, tenant_id: str, log_id: str, data: bytes) -> dict:
    raise NotImplementedError("lane A")


def compare(session: Any, tenant_id: str, run_id: str, export_id: str | None = None) -> dict:
    raise NotImplementedError("lane A")


def learn(session: Any, tenant_id: str, match_id: str) -> dict:
    raise NotImplementedError("lane A")  # steps 5 to 7 of section 5.6


def rank(groups: list[dict], blast: dict | None) -> list[dict]:
    raise NotImplementedError("lane A")  # blast: see section 2, the W3 adapter


def store_reconciliation_log(session: Any, tenant_id: str, run_id: str, reconciliation_id: str, export_id: str | None,
                             keys: dict) -> str | None:
    """Spine addition (not in spec section 5.8): called by ``run_reconciliation`` with the ``keys_out`` that
    ``post_load.reconcile`` filled. Stores each missing record of a comparable table as an actual failure with no
    message, as a ``load_logs`` row with source ``reconciliation``. Returns the log id, or None when the flag is off."""
    raise NotImplementedError("lane A")
