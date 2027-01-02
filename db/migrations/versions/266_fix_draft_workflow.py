"""Fix drafts are approved through the four-eyes workflow

Revision ID: 266
Revises: 264
Create Date: 2027-01-02

workflow_definitions.object_kind (migration 119, ck_workflow_definitions_kind, widened by 217 for 'merge') gains
'fix_draft': an Aletheia fix draft (api/services/fix_drafter.py, api/services/fix_drafts_bulk.py) is approved by a
second person through the same workflow as fix batches, change requests and merges. workflow_instances and
workflow_events keep object_kind as free text, so only the definitions constraint changes.

Downgrade deletes the fix_draft workflow rows (instances cascade to tasks) and narrows the constraint again.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "266"
down_revision: str | None = "264"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = "'fix_batch', 'change_request', 'merge'"


def upgrade() -> None:
    op.execute("ALTER TABLE workflow_definitions DROP CONSTRAINT IF EXISTS ck_workflow_definitions_kind")
    op.execute("ALTER TABLE workflow_definitions ADD CONSTRAINT ck_workflow_definitions_kind "
               f"CHECK (object_kind IN ({_KINDS}, 'fix_draft'))")


def downgrade() -> None:
    op.execute("DELETE FROM workflow_events WHERE object_kind = 'fix_draft'")
    op.execute("DELETE FROM workflow_instances WHERE object_kind = 'fix_draft'")
    op.execute("DELETE FROM workflow_definitions WHERE object_kind = 'fix_draft'")
    op.execute("ALTER TABLE workflow_definitions DROP CONSTRAINT IF EXISTS ck_workflow_definitions_kind")
    op.execute(f"ALTER TABLE workflow_definitions ADD CONSTRAINT ck_workflow_definitions_kind CHECK (object_kind IN ({_KINDS}))")
