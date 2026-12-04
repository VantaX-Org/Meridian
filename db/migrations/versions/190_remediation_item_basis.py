"""remediation item basis

Revision ID: 189
Revises: 188
Create Date: 2026-12-03

remediation_items.basis holds the evidence behind a proposed value in plain words, for
example "MTART=ERSA -> BKLAS 3000 in 4,812 of 4,900 peers" for a blank filled from a
mined house rule (checks/auto_fix.py impute_peer). The steward sees it beside the value.

origin_source and origin_confidence keep the source and confidence the item was drafted with.
A steward edit overwrites proposal_source and confidence, so without them a rejected machine
proposal could not be counted against the source that made it. api/services/fix_calibration.py
reads them to learn how often stewards keep each kind of proposal.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "189"
down_revision: Union[str, None] = "188"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("remediation_items", sa.Column("basis", sa.Text(), nullable=True))
    op.add_column("remediation_items", sa.Column("origin_source", sa.Text(), nullable=True))
    op.add_column("remediation_items", sa.Column("origin_confidence", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("remediation_items", "origin_confidence")
    op.drop_column("remediation_items", "origin_source")
    op.drop_column("remediation_items", "basis")
