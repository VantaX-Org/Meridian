"""fix_after_create_patterns: fields users change in SAP soon after creating a record

Revision ID: 220
Revises: 219
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.6; the spec calls this migration 225).
learned_rule_proposals.source has no check constraint at head (migration 109 added it as plain text, 188 changed only
ck_learned_rule_kind), so 'source_fixes' needs no constraint change; kinds null and invalid_value are already allowed.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "220"
down_revision: str | None = "219"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")

def upgrade() -> None:
    op.execute("""
        CREATE TABLE fix_after_create_patterns (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            objectclas text NOT NULL,
            table_name text NOT NULL,
            field text NOT NULL,
            pattern text NOT NULL,
            value_old text,
            value_new text,
            value_key text NOT NULL DEFAULT '',
            records bigint NOT NULL DEFAULT 0,
            created_in_window bigint NOT NULL DEFAULT 0,
            left_unfixed bigint,
            median_days numeric,
            same_user_share numeric,
            by_role jsonb NOT NULL DEFAULT '{}'::jsonb,
            tcode_create text,
            tcode_change text,
            sample_keys text[] NOT NULL DEFAULT '{}',
            proposal_id uuid REFERENCES learned_rule_proposals(id) ON DELETE SET NULL,
            PRIMARY KEY (evidence_run_id, table_name, field, pattern, value_key),
            CONSTRAINT ck_fix_after_create_patterns_pattern CHECK (pattern IN ('blank_then_filled', 'value_corrected'))
        )""")
    op.execute("CREATE INDEX ix_fix_after_create_patterns_field ON fix_after_create_patterns "
               "(tenant_id, system_id, table_name, field)")
    _rls("fix_after_create_patterns")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fix_after_create_patterns")
