"""key_mapping_overrides.proposed_by: who proposed an exception, apart from who decided it

Revision ID: 214
Revises: 213
Create Date: 2026-12-23

Phase 2 wave 2. Until now the proposer's label sat in decided_by_label while a row was proposed, and a decision
overwrote it. Four eyes needs both, so the proposer gets its own column. Open steward proposals are carried over.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "214"
down_revision: str | None = "213"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE key_mapping_overrides ADD COLUMN IF NOT EXISTS proposed_by text")
    op.execute("UPDATE key_mapping_overrides SET proposed_by = decided_by_label, decided_by = NULL, decided_by_label = NULL "
               "WHERE status = 'proposed' AND origin = 'steward' AND proposed_by IS NULL AND decided_by_label IS NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE key_mapping_overrides DROP COLUMN IF EXISTS proposed_by")
