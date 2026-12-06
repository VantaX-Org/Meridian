"""policy submit gates

Revision ID: 192
Revises: 191
Create Date: 2026-12-06

policy_submit_gates: a policy pack class that blocks a change request at submit. When a request touches a field of a
gated class (the class must be applied, policy_field_classes) and the rules on the proposal fail one of the class's
rules (or a rule on one of its fields) at or above min_severity, POST /change-requests/{id}/submit answers 422 with
the class, its authority and the failing rules (api/services/policy_packs.py submit_blocks).

A separate table rather than a column on policy_field_classes: applying a pack again deletes and re-inserts those
rows, and a gate must survive that. Tenant-scoped with ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "192"
down_revision: str | None = "191"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "policy_submit_gates",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pack_id", sa.Text(), nullable=False),
        sa.Column("class_id", sa.Text(), nullable=False),
        sa.Column("min_severity", sa.Text(), nullable=False, server_default="critical"),
        sa.Column("set_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("set_by_label", sa.Text(), nullable=True),
        sa.Column("set_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("min_severity IN ('critical', 'high', 'medium', 'low')", name="ck_policy_submit_gates_sev"),
        sa.UniqueConstraint("tenant_id", "pack_id", "class_id", name="uq_policy_submit_gates_class"),
    )
    op.execute("ALTER TABLE policy_submit_gates ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE policy_submit_gates FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY policy_submit_gates_rls ON policy_submit_gates "
               "USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def downgrade() -> None:
    op.drop_table("policy_submit_gates")
