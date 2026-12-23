"""decision reviews, carry-forward runs and source guard runs

Revision ID: 198
Revises: 197
Create Date: 2026-12-23

Phase 2 wave 1, features D and E (docs/phase2/W1-foundation-spec.md sections 7.4 and 8.3).

* decision_reviews: one queue for a standing decision that needs a second look, because the judged values changed
  in a new run (input_changed) or the record was edited in SAP since the decision (source_edit). One live review
  (open or shadow) per ledger decision.
* carry_forward_runs: what carry-forward did in one run, one row per version.
* source_guard_runs: what the source edit guard checked after one delta extraction, one row per version.

Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, BYTEA, JSONB, UUID

revision: str = "198"
down_revision: str | None = "197"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("decision_reviews", "carry_forward_runs", "source_guard_runs")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def _pk() -> sa.Column:
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _tenant() -> sa.Column:
    return sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "decision_reviews", _pk(), _tenant(),
        sa.Column("ledger_id", UUID(as_uuid=True), sa.ForeignKey("decision_ledger.id"), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("check_id", sa.Text(), nullable=False),
        sa.Column("grain", sa.Text(), nullable=True),
        sa.Column("record_key", sa.Text(), nullable=True),
        sa.Column("key_hash", BYTEA, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("before_values", JSONB, nullable=True),
        sa.Column("after_values", JSONB, nullable=True),
        sa.Column("changed_fields", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("timing", sa.Text(), nullable=True),
        sa.Column("match", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.Text(), nullable=True),
        sa.Column("changed_tcode", sa.Text(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_number", sa.Text(), nullable=True),
        sa.Column("change_count", sa.Integer(), nullable=True),
        sa.Column("issue_id", UUID(as_uuid=True), nullable=True),
        sa.Column("item_id", UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_to", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_by", UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_by_label", sa.Text(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        _now("created_at"), _now("updated_at"),
        sa.CheckConstraint("kind IN ('input_changed', 'source_edit')", name="ck_decision_reviews_kind"),
        sa.CheckConstraint("status IN ('open', 'shadow', 'confirmed', 'revised', 'dismissed', 'superseded')",
                           name="ck_decision_reviews_status"),
        sa.CheckConstraint("timing IS NULL OR timing IN ('after_decision', 'before_decision', 'unknown')",
                           name="ck_decision_reviews_timing"),
        sa.CheckConstraint('"match" IS NULL OR "match" IN (\'record\', \'object\')', name="ck_decision_reviews_match"),
    )
    op.execute("CREATE UNIQUE INDEX uq_decision_reviews_live ON decision_reviews (tenant_id, ledger_id) "
               "WHERE status IN ('open', 'shadow')")
    op.create_index("ix_decision_reviews_status", "decision_reviews", ["tenant_id", "status", "kind", "module"])
    op.create_index("ix_decision_reviews_assignee", "decision_reviews", ["tenant_id", "assigned_to", "status"])

    op.create_table(
        "carry_forward_runs", _pk(), _tenant(),
        sa.Column("version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("ledger_seq_at", sa.BigInteger(), nullable=True),
        *[sa.Column(c, sa.Integer(), nullable=False, server_default="0")
          for c in ("considered", "carried", "reapplied", "reopened", "anchored", "unanchored", "rule_changed")],
        sa.Column("duration_s", sa.Float(), nullable=True),
        _now("created_at"),
        sa.UniqueConstraint("tenant_id", "version_id", name="uq_carry_forward_runs_version"),
    )
    op.create_table(
        "source_guard_runs", _pk(), _tenant(),
        sa.Column("version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("baseline_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("decisions_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flagged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("flagged_named", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tables_compared", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tables_not_compared", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("changedocs", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("detail", JSONB, nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        _now("created_at"),
        sa.CheckConstraint("status IN ('done', 'skipped', 'failed')", name="ck_source_guard_runs_status"),
        sa.UniqueConstraint("tenant_id", "version_id", name="uq_source_guard_runs_version"),
    )
    for t in _TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
