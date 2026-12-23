"""rule result identity: rule_hash, rule_revision, snapshot_id and advisory on findings, and rule_revisions

Revision ID: 210
Revises: 200
Create Date: 2026-12-23

Phase 2 wave 2, part A (docs/phase2/W2-semantic-spec.md section 5.1).

* findings gains rule_hash, rule_revision, snapshot_id (all NULL until written or back-filled) and advisory.
  Adding a nullable column and a constant-default boolean is a catalogue change on Postgres 11 and later, so the
  upgrade takes no long lock. Back-fill is done by the nightly task, not here.
* rule_revisions: one row per tenant, rule and logic hash ever run.
* Index ix_findings_tenant_check_hash. findings is large, so it is built CONCURRENTLY outside the transaction.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

from db.migration_lock import drop_invalid_index

revision: str = "210"
down_revision: str | None = "200"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("ALTER TABLE findings ADD COLUMN IF NOT EXISTS rule_hash text")
    op.execute("ALTER TABLE findings ADD COLUMN IF NOT EXISTS rule_revision integer")
    op.execute("ALTER TABLE findings ADD COLUMN IF NOT EXISTS snapshot_id uuid")
    op.execute("ALTER TABLE findings ADD COLUMN IF NOT EXISTS advisory boolean NOT NULL DEFAULT false")

    op.create_table(
        "rule_revisions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("check_id", sa.Text(), nullable=False),
        sa.Column("rule_hash", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("tenant_version", sa.Integer(), nullable=True),
        sa.Column("app_version", sa.Text(), nullable=True),
        sa.Column("first_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("source IN ('shipped', 'tenant_version', 'authored', 'generated')",
                           name="ck_rule_revisions_source"),
        sa.UniqueConstraint("tenant_id", "check_id", "rule_hash", name="uq_rule_revisions_hash"),
        sa.UniqueConstraint("tenant_id", "check_id", "revision", name="uq_rule_revisions_revision"),
    )
    _rls("rule_revisions")

    with op.get_context().autocommit_block():
        drop_invalid_index("ix_findings_tenant_check_hash")
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_findings_tenant_check_hash "
                   "ON findings (tenant_id, check_id, rule_hash)")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_findings_tenant_check_hash")
    op.execute("DROP TABLE IF EXISTS rule_revisions")
    for c in ("advisory", "snapshot_id", "rule_revision", "rule_hash"):
        op.execute(f"ALTER TABLE findings DROP COLUMN IF EXISTS {c}")
