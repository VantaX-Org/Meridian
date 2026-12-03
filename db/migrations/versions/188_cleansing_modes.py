"""cleansing modes and fix allocation

Revision ID: 188
Revises: 187
Create Date: 2026-12-03

Each object (module), and optionally a single rule inside it, runs in Manual or Auto
cleansing mode. In Auto mode Meridian accepts the evidence-backed, high-confidence rule
proposals when a batch is built; everything else waits for the steward. A rule row
overrides its object row; no row means Manual.

remediation_items gains assigned_to/assigned_at/assigned_by so a steward can hand a held
fix to someone who reports to them (users.manager_id, migration 119).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "188"
down_revision: Union[str, None] = "187"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "cleansing_modes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.Text(), nullable=True),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("set_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("mode IN ('manual','auto')", name="ck_cleansing_modes_mode"),
    )
    op.execute("CREATE UNIQUE INDEX uq_cleansing_modes_scope ON cleansing_modes "
               "(tenant_id, module, COALESCE(rule_id, ''))")
    op.execute("ALTER TABLE cleansing_modes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE cleansing_modes FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS cleansing_modes_rls ON cleansing_modes")
    op.execute("CREATE POLICY cleansing_modes_rls ON cleansing_modes "
               "USING (tenant_id = current_setting('app.tenant_id')::uuid)")

    op.add_column("remediation_items", sa.Column(
        "assigned_to", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.add_column("remediation_items", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("remediation_items", sa.Column(
        "assigned_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_remediation_items_assigned", "remediation_items", ["tenant_id", "assigned_to"])


def downgrade() -> None:
    op.drop_index("ix_remediation_items_assigned", table_name="remediation_items")
    for c in ("assigned_by", "assigned_at", "assigned_to"):
        op.drop_column("remediation_items", c)
    op.drop_table("cleansing_modes")
