"""sf_generated_tables: a generated table definition per SuccessFactors set with data, stored per system

Revision ID: 238
Revises: 237
Create Date: 2026-12-30

The extract generates a definition (keys, typed properties, labels, effective dating, picklists, module tag, parents)
for every set with data that the hand-written dictionary does not map, cust_ MDF objects included (sap/sf_tables.py).
They are one tenant's own objects, so they live here per system, never in the repository's YAML.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "238"
down_revision: str | None = "237"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS sf_generated_tables (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            set_name text NOT NULL,
            definition jsonb NOT NULL,
            generated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (system_id, set_name)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sf_generated_tables_tenant ON sf_generated_tables (tenant_id, system_id)")
    op.execute("ALTER TABLE sf_generated_tables ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sf_generated_tables FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sf_generated_tables")
    op.execute("""
        CREATE POLICY tenant_isolation ON sf_generated_tables
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sf_generated_tables")
