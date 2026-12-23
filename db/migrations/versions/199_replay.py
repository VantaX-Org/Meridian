"""replay: run input bundles, replay runs, report provenance columns

Revision ID: 199
Revises: 198
Create Date: 2026-12-23

Phase 2 wave 1, feature F (docs/phase2/W1-foundation-spec.md section 9.3).

* run_input_bundles: the rule files, overrides and reference values a run used, stored once per sha256.
* replay_runs: one row per original run (digests recorded when it finished) and per replay, with the canonical
  artefact digests, the comparison and the byte-exact guarantee.
* report_files.manifest_sha256, ledger_seq, rule_set: the provenance a stored run report is stamped with.

Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

revision: str = "199"
down_revision: str | None = "198"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("run_input_bundles", "replay_runs")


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
        "run_input_bundles", _pk(), _tenant(),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("rule_set", sa.Text(), nullable=True),
        sa.Column("engine_version", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "sha256", name="uq_run_input_bundles_sha256"),
    )
    op.create_table(
        "replay_runs", _pk(), _tenant(),
        sa.Column("version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("rules", sa.Text(), nullable=False),
        sa.Column("bundle_sha256", sa.Text(), nullable=True),
        sa.Column("rule_set", sa.Text(), nullable=True),
        sa.Column("engine_version", sa.Text(), nullable=True),
        sa.Column("manifest_sha256", sa.Text(), nullable=True),
        sa.Column("ledger_seq", sa.BigInteger(), nullable=False),
        sa.Column("modules", ARRAY(sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("result_prefix", sa.Text(), nullable=True),
        sa.Column("findings_sha256", sa.Text(), nullable=True),
        sa.Column("records_sha256", sa.Text(), nullable=True),
        sa.Column("worklist_sha256", sa.Text(), nullable=True),
        sa.Column("result_sha256", sa.Text(), nullable=True),
        sa.Column("counts", JSONB, nullable=True),
        sa.Column("original_id", UUID(as_uuid=True), nullable=True),
        sa.Column("matches_original", sa.Boolean(), nullable=True),
        sa.Column("diff", JSONB, nullable=True),
        sa.Column("guarantee", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("requested_by", UUID(as_uuid=True), nullable=True),
        sa.Column("requested_by_label", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('original', 'replay')", name="ck_replay_runs_kind"),
        sa.CheckConstraint("rules IN ('as_run', 'current')", name="ck_replay_runs_rules"),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="ck_replay_runs_status"),
    )
    op.execute("CREATE INDEX ix_replay_runs_version ON replay_runs (tenant_id, version_id, created_at DESC)")
    op.execute("CREATE UNIQUE INDEX uq_replay_runs_original ON replay_runs (tenant_id, version_id, bundle_sha256) "
               "WHERE kind = 'original'")
    for t in _TABLES:
        _rls(t)

    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS manifest_sha256 text")
    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS ledger_seq bigint")
    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS rule_set text")


def downgrade() -> None:
    for c in ("rule_set", "ledger_seq", "manifest_sha256"):
        op.execute(f"ALTER TABLE report_files DROP COLUMN IF EXISTS {c}")
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
