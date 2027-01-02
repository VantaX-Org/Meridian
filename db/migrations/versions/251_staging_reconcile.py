"""The last Migration Cockpit staging reconciliation of a migration run (P1 join-up)

Revision ID: 251
Revises: 250
Create Date: 2027-01-01

migration_runs.staging_reconcile keeps what POST /migration/runs/{id}/staging/reconcile found (slice P1.5's
per-record read-back of the staging tables: counts, and capped rows of record keys and the names of the
fields that differ, never a field value), so the load screen shows
it again. The table's RLS policy already covers the column.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "251"
down_revision: str | None = "250"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE migration_runs ADD COLUMN IF NOT EXISTS staging_reconcile JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE migration_runs DROP COLUMN IF EXISTS staging_reconcile")
