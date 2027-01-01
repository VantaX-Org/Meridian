"""Bind a filled-workbook staging load's four-eyes approval to the workbook's bytes (P1 join-up)

Revision ID: 252
Revises: 251
Create Date: 2027-01-01

migration_runs.staging_filled keeps the last filled collection workbook dry-run on the run: its sha256, file name,
who sent it and when, the rows per table and the dry-run findings counts (never a field value), so the approver sees
which file they approve. load_approvals.workbook_sha256 names the workbook an approval covers; NULL is the approval of
the run's cleaned tables, as before. One decision per run and workbook: the UNIQUE (run_id) of migration 180 becomes
a unique index on (run_id, coalesce(workbook_sha256, '')). Both columns are nullable; nothing is backfilled.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "252"
down_revision: str | None = "251"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE migration_runs ADD COLUMN IF NOT EXISTS staging_filled JSONB")
    op.execute("ALTER TABLE load_approvals ADD COLUMN IF NOT EXISTS workbook_sha256 TEXT")
    op.execute("ALTER TABLE load_approvals DROP CONSTRAINT IF EXISTS load_approvals_run_id_key")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_load_approvals_run_workbook "
               "ON load_approvals (run_id, coalesce(workbook_sha256, ''))")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_load_approvals_run_workbook")
    op.execute("DELETE FROM load_approvals WHERE workbook_sha256 IS NOT NULL")
    op.execute("ALTER TABLE load_approvals DROP COLUMN IF EXISTS workbook_sha256")
    op.execute("ALTER TABLE load_approvals ADD CONSTRAINT load_approvals_run_id_key UNIQUE (run_id)")
    op.execute("ALTER TABLE migration_runs DROP COLUMN IF EXISTS staging_filled")
