"""snapshot manifest: a sealed, write-once record of what each extraction stored

Revision ID: 196
Revises: 195
Create Date: 2026-12-23

Phase 2 wave 1, feature A (docs/phase2/W1-foundation-spec.md section 4). No object bytes move: a snapshot is an
extraction version plus a manifest of every stored object with its sha256, row count and schema hash.

* snapshot_manifests: one row per version, written once. No foreign key to analysis_versions, so the manifest
  outlives a purged version.
* snapshot_objects: one row per stored object generation (table, delta set, change documents). An erasure rewrite
  appends generation + 1 and leaves generation 1 as it was.
* snapshot_events: append-only history (tombstone, compacted, verified, verify_failed, purged). Counts and digests
  only, never a record key or value.

All three: tenant_id, ENABLE + FORCE row-level security, the tenant policy, and a write-once guard. UPDATE and
TRUNCATE are always refused; DELETE is refused unless the transaction set app.snapshot_purge = 'on', which only the
tenant purge (api/routes/retention._purge_tenant) does.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID  # noqa: F401

revision: str = "196"
down_revision: str | None = "195"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("snapshot_manifests", "snapshot_objects", "snapshot_events")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def _pk() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _tenant() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "snapshot_manifests", _pk(), _tenant(),
        sa.Column("version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("system_id", sa.Text(), nullable=True),
        sa.Column("system_type", sa.Text(), nullable=True),
        sa.Column("source_label", sa.Text(), nullable=True),
        sa.Column("baseline_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("extraction_mode", sa.Text(), nullable=False),
        sa.Column("prefix", sa.Text(), nullable=False),
        sa.Column("table_count", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("manifest_sha256", sa.Text(), nullable=False),
        sa.Column("sealed_by", sa.Text(), nullable=False),
        sa.Column("engine_version", sa.Text(), nullable=True),
        sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("extraction_mode IN ('full', 'delta', 'upload')", name="ck_snapshot_manifests_mode"),
        sa.CheckConstraint("sealed_by IN ('extraction', 'backfill')", name="ck_snapshot_manifests_sealed_by"),
        sa.UniqueConstraint("tenant_id", "version_id", name="uq_snapshot_manifests_version"),
    )
    op.create_table(
        "snapshot_objects", _pk(), _tenant(),
        sa.Column("manifest_id", UUID(as_uuid=True), sa.ForeignKey("snapshot_manifests.id"), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("schema_hash", sa.Text(), nullable=False),
        sa.Column("supersedes", UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("kind IN ('table', 'delta', 'changedocs')", name="ck_snapshot_objects_kind"),
        sa.CheckConstraint("reason IS NULL OR reason = 'erasure'", name="ck_snapshot_objects_reason"),
        sa.UniqueConstraint("manifest_id", "kind", "table_name", "generation", name="uq_snapshot_objects_generation"),
    )
    op.create_index("ix_snapshot_objects_manifest", "snapshot_objects", ["tenant_id", "manifest_id"])
    op.create_table(
        "snapshot_events", _pk(), _tenant(),
        sa.Column("manifest_id", UUID(as_uuid=True), sa.ForeignKey("snapshot_manifests.id"), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("table_name", sa.Text(), nullable=True),
        sa.Column("detail", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("actor_label", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("event IN ('tombstone', 'compacted', 'verified', 'verify_failed', 'purged')",
                           name="ck_snapshot_events_event"),
    )
    op.create_index("ix_snapshot_events_manifest", "snapshot_events", ["tenant_id", "manifest_id", "created_at"])

    for t in _TABLES:
        _rls(t)

    op.execute("""
        CREATE OR REPLACE FUNCTION snapshot_write_once() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND (current_setting('app.snapshot_purge', true) = 'on'
                                     OR NOT EXISTS (SELECT 1 FROM tenants WHERE id = OLD.tenant_id)) THEN
                RETURN OLD;  -- a purge, or the rows going with their tenant (ON DELETE CASCADE)
            END IF;
            RAISE EXCEPTION '% is write-once (% refused)', TG_TABLE_NAME, TG_OP;
        END $$""")
    for t in _TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_write_once ON {t}")
        op.execute(f"CREATE TRIGGER {t}_write_once BEFORE UPDATE OR DELETE ON {t} "
                   f"FOR EACH ROW EXECUTE FUNCTION snapshot_write_once()")
        op.execute(f"DROP TRIGGER IF EXISTS {t}_no_truncate ON {t}")
        op.execute(f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
                   f"FOR EACH STATEMENT EXECUTE FUNCTION snapshot_write_once()")


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("DROP FUNCTION IF EXISTS snapshot_write_once()")
