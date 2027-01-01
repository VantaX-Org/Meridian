"""move_policies: a move project's policy per tenant and project; move_plans.project and move_plans.policy

Revision ID: 248
Revises: 247
Create Date: 2027-01-01

A project's decisions (countries left out, active status codes, which move defaults apply, source-wins stages,
entities the source lacks, Job Profile Builder label properties, allowed first values) are data, never code
(api/services/migration/move_policy.py). One row per tenant and project; body is the policy as JSON text so the
same SQL runs in the tests' SQLite. A plan copies the resolved policy when it is made (move_plans.policy), so a
later edit never changes a plan already approved. Each save is also written to audit_log.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "248"
down_revision: str | None = "247"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS move_policies (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            project text NOT NULL,
            body text NOT NULL,
            updated_by text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, project)
        )""")
    op.execute("ALTER TABLE move_policies ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE move_policies FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON move_policies")
    op.execute("""
        CREATE POLICY tenant_isolation ON move_policies
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS project text")
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS policy jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS policy")
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS project")
    op.execute("DROP TABLE IF EXISTS move_policies")
