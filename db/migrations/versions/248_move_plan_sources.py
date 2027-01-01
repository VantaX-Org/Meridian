"""move_plans.source_profile and move_plan_sources: a move from a profiled file or database (SF load join-up)

Revision ID: 248
Revises: 247
Create Date: 2027-01-01

A move can start from a source that is not a registered SAP system: an HR or payroll export, a workbook, an
uploaded SQLite database, or a table of a registered read-only database connection (external_db_connections),
read under its profiles (api/services/migration/source_profiles.py). The plan then has no source system:
``source_system_id`` becomes nullable and ``source_profile`` holds {kind, profiles, connection_id, file_name,
sha256} (column names and read settings, no values). An uploaded file is kept once per plan in
``move_plan_sources`` so the worker reads the same bytes at plan, pre-flight, load and reconcile.

JSON is kept as text so the same SQL runs in the tests' SQLite.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "248"
down_revision: str | None = "247"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE move_plans ALTER COLUMN source_system_id DROP NOT NULL")
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS source_profile text")
    op.execute("""
        CREATE TABLE IF NOT EXISTS move_plan_sources (
            plan_id uuid PRIMARY KEY REFERENCES move_plans(id) ON DELETE CASCADE,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            file_name text,
            sha256 text NOT NULL,
            data bytea NOT NULL,
            uploaded_by text,
            uploaded_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("ALTER TABLE move_plan_sources ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE move_plan_sources FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON move_plan_sources")
    op.execute("""
        CREATE POLICY tenant_isolation ON move_plan_sources
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS move_plan_sources")
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS source_profile")
    op.execute("DELETE FROM move_plans WHERE source_system_id IS NULL")
    op.execute("ALTER TABLE move_plans ALTER COLUMN source_system_id SET NOT NULL")
