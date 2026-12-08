"""job history

Revision ID: 193
Revises: 192
Create Date: 2026-12-08

job_history: every finished job of the tenant job registry (api/services/jobs.py). The registry lives in Redis with
a 7-day TTL and keeps the 200 most recent jobs per tenant, so older downloads, analyses and syncs vanished from the
Jobs list. finish_job and mark_cancelled copy the final job here (upsert by job id, the whole job shape in ``job``);
GET /jobs tops its list up from this table and GET /jobs/{id} falls back to it. Rows older than 90 days are pruned
on write (jobs.HISTORY_KEEP_DAYS). Tenant-scoped with ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "193"
down_revision: str | None = "192"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_history",
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("job", JSONB(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("tenant_id", "job_id", name="pk_job_history"),
    )
    op.create_index("ix_job_history_tenant_finished", "job_history", ["tenant_id", sa.text("finished_at DESC")])
    op.execute("ALTER TABLE job_history ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE job_history FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY job_history_rls ON job_history "
               "USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def downgrade() -> None:
    op.drop_table("job_history")
