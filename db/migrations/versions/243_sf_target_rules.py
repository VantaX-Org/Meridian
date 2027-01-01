"""sf_target_rules: rules generated from a SuccessFactors destination's catalogue and live values, per system and set

Revision ID: 243
Revises: 242
Create Date: 2027-01-01

sap/sf_target_rules.generate turns the destination's $metadata (required, MaxLength, Edm type and facets, picklists,
references, effective dating, country families) and its live picklist values and codes into rules that run on
target-shaped records before a load. They describe one tenant's configuration, so they live here per system, never
in the repository's YAML. ``params`` is the project data the generation used (allowed first values).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "243"
down_revision: str | None = "242"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS sf_target_rules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            set_name text NOT NULL,
            rules jsonb NOT NULL,
            metadata_hash text,
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            gaps jsonb NOT NULL DEFAULT '[]'::jsonb,
            generated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (system_id, set_name)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sf_target_rules_tenant ON sf_target_rules (tenant_id, system_id)")
    op.execute("ALTER TABLE sf_target_rules ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sf_target_rules FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sf_target_rules")
    op.execute("""
        CREATE POLICY tenant_isolation ON sf_target_rules
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sf_target_rules")
