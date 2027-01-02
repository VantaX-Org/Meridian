"""The live-write gate (api/services/live_write_gate.py): approvals bound to the target as it was when approved

Revision ID: 259
Revises: 258
Create Date: 2027-01-02

Every approval that lets Meridian write to a customer's SAP system now keeps the targets it covers, as
{system id: fingerprint} (``bound_targets``): the sha256 of the system's id, type, environment and endpoint fields
when the decision was taken. The gate refuses a write whose target no longer has that fingerprint, so a host, URL,
client or environment edited after the approval voids it. A row approved before this migration has none and must be
approved again.

* load_approvals, move_plan_approvals: the run's or plan's target.
* write_back_log: the system named at submit (a BAPI fix request), frozen with its fixes.
* remediation_batches: every system the batch's items write to, at approval.
* golden_writeback_requests: approved_sha256 (the simulated targets the approver saw) and the targets.
* change_requests: approved_sha256 (the payload), approved_by and the target.
* writeback_runs: records_sha256, the run's records as the send created them; the worker re-checks it.
* sap_systems.production_writes_allowed (default false): a write-back, golden-record, change-request or instance-move
  write to a system whose environment reads as production needs an administrator to have opened that system to
  writes. Migration loads refuse production regardless. Part of the fingerprint.

Revises 257: 258 is reserved for the interface register (feat/cert-interface-register); whichever lands second
re-points its down_revision.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "259"
down_revision: str | None = "258"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("load_approvals", "bound_targets", "jsonb"),
    ("move_plan_approvals", "bound_targets", "jsonb"),
    ("write_back_log", "bound_targets", "jsonb"),
    ("remediation_batches", "bound_targets", "jsonb"),
    ("golden_writeback_requests", "approved_sha256", "text"),
    ("golden_writeback_requests", "bound_targets", "jsonb"),
    ("change_requests", "approved_sha256", "text"),
    ("change_requests", "approved_by", "uuid"),
    ("change_requests", "bound_targets", "jsonb"),
    ("writeback_runs", "records_sha256", "text"),
    ("sap_systems", "production_writes_allowed", "boolean NOT NULL DEFAULT false"),
)


def upgrade() -> None:
    for table, column, kind in _COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")


def downgrade() -> None:
    for table, column, _ in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
