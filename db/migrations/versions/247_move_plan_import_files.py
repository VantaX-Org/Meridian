"""move_plans.import_files: the SF import CSVs written for a move plan (SF load slice L13)

Revision ID: 247
Revises: 246
Create Date: 2027-01-01

A customer who loads through Admin Center instead of OData gets the move's rows as SuccessFactors import files
(api/services/migration/export.sf_import_files). The zip goes to object storage; this column holds its status,
object name, SHA-256 and per-file summary (entity set, import, purge type, header basis, counts), no values.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "247"
down_revision: str | None = "246"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS import_files jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS import_files")
