"""value_behaviour_profiles; transfer_value_mappings.match_basis and evidence

Revision ID: 219
Revises: 218
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.5; the spec calls this migration 224).
Existing and manual rows keep match_basis NULL, read as manual.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "219"
down_revision: str | None = "218"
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
        CREATE TABLE value_behaviour_profiles (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            field text NOT NULL,
            value text NOT NULL,
            documents bigint NOT NULL DEFAULT 0,
            share numeric(7,6) NOT NULL DEFAULT 0,
            partners bigint NOT NULL DEFAULT 0,
            first_at date,
            last_at date,
            features jsonb NOT NULL DEFAULT '{}'::jsonb,
            PRIMARY KEY (evidence_run_id, field, value)
        )""")
    op.execute("CREATE INDEX ix_value_behaviour_profiles_system ON value_behaviour_profiles "
               "(tenant_id, system_id, field)")
    _rls("value_behaviour_profiles")
    op.execute("ALTER TABLE transfer_value_mappings ADD COLUMN IF NOT EXISTS match_basis text")
    op.execute("ALTER TABLE transfer_value_mappings ADD COLUMN IF NOT EXISTS evidence jsonb")
    op.execute("ALTER TABLE transfer_value_mappings DROP CONSTRAINT IF EXISTS ck_transfer_value_mappings_basis")
    op.execute("ALTER TABLE transfer_value_mappings ADD CONSTRAINT ck_transfer_value_mappings_basis "
               "CHECK (match_basis IS NULL OR match_basis IN ('key', 'name', 'behaviour', 'manual'))")


def downgrade() -> None:
    op.execute("ALTER TABLE transfer_value_mappings DROP CONSTRAINT IF EXISTS ck_transfer_value_mappings_basis")
    op.execute("ALTER TABLE transfer_value_mappings DROP COLUMN IF EXISTS evidence")
    op.execute("ALTER TABLE transfer_value_mappings DROP COLUMN IF EXISTS match_basis")
    op.execute("DROP TABLE IF EXISTS value_behaviour_profiles")
