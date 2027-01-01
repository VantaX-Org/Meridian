"""'undo' as a remediation item source: the draft batch that undoes an ABAP load (slice P1.5)

Revision ID: 250
Revises: 249
Create Date: 2027-01-01

remediation_items.ck_remediation_items_source (migration 228) gains 'undo': the items of a batch drafted from a
load reconciliation's undo plan (api/services/migration/sap_reconcile.py PROPOSAL_SOURCE) say where they came from.
The batch is then approved and sent like any other.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "250"
down_revision: str | None = "249"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated', 'dormant', "
           "'attribute_extraction')")
_AFTER = ("proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated', 'dormant', "
          "'attribute_extraction', 'undo')")


def upgrade() -> None:
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _AFTER)


def downgrade() -> None:
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.execute("UPDATE remediation_items SET proposal_source = 'manual' WHERE proposal_source = 'undo'")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _BEFORE)
