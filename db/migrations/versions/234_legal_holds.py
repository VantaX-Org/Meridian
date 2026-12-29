"""legal_holds: a hold that stops every purge for a tenant or for one version

Revision ID: 234
Revises: 233
Create Date: 2026-12-29

An active hold (released_at IS NULL) blocks the version purge, the nightly retention task and the whole-tenant purge
(api/services/legal_hold.py). A hold is never deleted: releasing it records who, when and why.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "234"
down_revision: str | None = "233"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS legal_holds (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            scope text NOT NULL CHECK (scope IN ('tenant', 'version')),
            version_id uuid,
            reason text NOT NULL CHECK (length(btrim(reason)) > 0),
            placed_by text,
            placed_at timestamptz NOT NULL DEFAULT now(),
            released_by text,
            released_at timestamptz,
            release_reason text,
            CHECK ((scope = 'version') = (version_id IS NOT NULL)),
            CHECK (released_at IS NULL OR length(btrim(coalesce(release_reason, ''))) > 0)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS legal_holds_active_idx ON legal_holds (tenant_id) WHERE released_at IS NULL")
    op.execute("ALTER TABLE legal_holds ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE legal_holds FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON legal_holds")
    op.execute("""
        CREATE POLICY tenant_isolation ON legal_holds
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS legal_holds")
