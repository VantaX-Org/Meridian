"""Stores a run's SAP interface calls (sap/interface_register.py CallLedger) in sap_interface_calls.

A run opens ``sap.interface_register.recording()`` around its SAP work; every connector made inside it counts its calls
into that ledger, and the run hands the rows here when it ends, whether it succeeded or not, so refusals and failures
are kept too. Idempotent: a row already stored for the same run and key has the counts added (a resumed run).
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import text

_UPSERT = text("""
    INSERT INTO sap_interface_calls
        (tenant_id, system_id, run_kind, run_id, interface, kind, method, state, policy, system_type,
         technical_user, calls, refused, errors, first_at, last_at)
    VALUES (CAST(:tid AS uuid), CAST(:sid AS uuid), :run_kind, :run_id, :interface, :kind, :method, :state, :policy,
            :system_type, :technical_user, :calls, :refused, :errors, :first_at, :last_at)
    ON CONFLICT (tenant_id, run_kind, run_id, interface, method, system_type, technical_user, policy) DO UPDATE SET
        calls = sap_interface_calls.calls + EXCLUDED.calls,
        refused = sap_interface_calls.refused + EXCLUDED.refused,
        errors = sap_interface_calls.errors + EXCLUDED.errors,
        first_at = LEAST(sap_interface_calls.first_at, EXCLUDED.first_at),
        last_at = GREATEST(sap_interface_calls.last_at, EXCLUDED.last_at),
        recorded_at = now()
""")


def store(session: Any, tenant_id: str, system_id: Optional[str], run_kind: str, run_id: str,
          rows: list[dict[str, Any]]) -> int:
    """Write the ledger rows of one run. Returns the number of rows written; the caller commits."""
    for r in rows:
        session.execute(_UPSERT, {"tid": tenant_id, "sid": system_id, "run_kind": run_kind, "run_id": run_id, **r})
    return len(rows)
