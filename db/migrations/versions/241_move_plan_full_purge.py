"""move_plans.full_purge: the entities a move plan loads with purgeType=full

Revision ID: 241
Revises: 240
Create Date: 2027-01-01

Every SuccessFactors upsert of a move sends purgeType incremental unless its plan lists the entity here. A full
purge deletes every time slice of each key sent (SAP SuccessFactors API Reference Guide, OData V2, p.161), so it
is the plan's explicit choice, covered by the plan hash that the four-eyes approval binds to.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "241"
down_revision: str | None = "240"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS full_purge jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS full_purge")
