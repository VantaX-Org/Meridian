"""cleaning loop: propagated fixes and auto-apply thresholds

Revision ID: 193
Revises: 192
Create Date: 2026-12-08

remediation_items.parent_item_id links a fix offered to a sibling record (another plant, sales area or company code
extension of the same key, or a merged duplicate) to the approved fix it came from; proposal_source gains
'propagated' for those items. They go through the same maker-checker as any other fix.

cleansing_modes.threshold is the calibrated confidence (0 to 1) at or above which auto mode accepts a rule proposal
for the object or rule; empty keeps the old bar of a high rating (0.9).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "193"
down_revision: str | None = "192"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("remediation_items", sa.Column(
        "parent_item_id", UUID(as_uuid=True), sa.ForeignKey("remediation_items.id", ondelete="SET NULL"),
        nullable=True))
    op.create_index("ix_remediation_items_parent", "remediation_items", ["parent_item_id"])
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items",
                               "proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', "
                               "'propagated')")
    op.add_column("cleansing_modes", sa.Column("threshold", sa.Numeric(4, 3), nullable=True))
    op.create_check_constraint("ck_cleansing_modes_threshold", "cleansing_modes",
                               "threshold IS NULL OR (threshold >= 0 AND threshold <= 1)")


def downgrade() -> None:
    op.drop_constraint("ck_cleansing_modes_threshold", "cleansing_modes", type_="check")
    op.drop_column("cleansing_modes", "threshold")
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.execute("UPDATE remediation_items SET proposal_source = 'manual' WHERE proposal_source = 'propagated'")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items",
                               "proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation')")
    op.drop_index("ix_remediation_items_parent", table_name="remediation_items")
    op.drop_column("remediation_items", "parent_item_id")
