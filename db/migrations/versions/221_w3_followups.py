"""Wave 3 follow-ups: 'dormant' as a remediation item source, first and last date on fix-after-create patterns

Revision ID: 221
Revises: 220
Create Date: 2026-12-23

* remediation_items.ck_remediation_items_source (migration 194) gains 'dormant': the draft items of a dormant record
  batch say where they came from (api/services/pruning.py PROPOSAL_SOURCE).
* fix_after_create_patterns.first_at / last_at: the dates of the first and the last fix of the pattern, shown as the
  evidence window of a proposal.
* learned_rule_proposals.confidence may be NULL: a fix-after-create proposal with no master snapshot to count the
  records still holding the old value has no confidence (spec 8.2; learned_rule_review.lift handles NULL).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "221"
down_revision: str | None = "220"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = "proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated')"
_AFTER = "proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated', 'dormant')"


def upgrade() -> None:
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _AFTER)
    op.execute("ALTER TABLE fix_after_create_patterns ADD COLUMN IF NOT EXISTS first_at date, "
               "ADD COLUMN IF NOT EXISTS last_at date")
    op.execute("ALTER TABLE learned_rule_proposals ALTER COLUMN confidence DROP NOT NULL")


def downgrade() -> None:
    op.execute("UPDATE learned_rule_proposals SET confidence = 0 WHERE confidence IS NULL")
    op.execute("ALTER TABLE learned_rule_proposals ALTER COLUMN confidence SET NOT NULL")
    op.execute("ALTER TABLE fix_after_create_patterns DROP COLUMN IF EXISTS last_at, DROP COLUMN IF EXISTS first_at")
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.execute("UPDATE remediation_items SET proposal_source = 'manual' WHERE proposal_source = 'dormant'")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _BEFORE)
