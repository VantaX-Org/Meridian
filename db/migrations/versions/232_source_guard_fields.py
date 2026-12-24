"""field detail in the source edit guard

Revision ID: 232
Revises: 231
Create Date: 2026-12-24

Phase 2 wave 6 (docs/phase2/W6-closeout-spec.md section 3.4). decision_reviews.judged_field_changed says whether a
field the decision judged was among the fields changed in SAP; source_guard_runs records how much field detail the
run had and how many reviews it opened with the judged field changed.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "232"
down_revision: str | None = "231"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE decision_reviews ADD COLUMN IF NOT EXISTS judged_field_changed boolean")
    op.execute("ALTER TABLE source_guard_runs ADD COLUMN IF NOT EXISTS field_detail text NOT NULL DEFAULT 'none'")
    op.execute("ALTER TABLE source_guard_runs ADD COLUMN IF NOT EXISTS flagged_judged integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE source_guard_runs DROP CONSTRAINT IF EXISTS ck_source_guard_runs_field_detail")
    op.execute("ALTER TABLE source_guard_runs ADD CONSTRAINT ck_source_guard_runs_field_detail "
               "CHECK (field_detail IN ('none','partial','full'))")


def downgrade() -> None:
    op.execute("ALTER TABLE source_guard_runs DROP CONSTRAINT IF EXISTS ck_source_guard_runs_field_detail")
    op.execute("ALTER TABLE source_guard_runs DROP COLUMN IF EXISTS flagged_judged")
    op.execute("ALTER TABLE source_guard_runs DROP COLUMN IF EXISTS field_detail")
    op.execute("ALTER TABLE decision_reviews DROP COLUMN IF EXISTS judged_field_changed")
