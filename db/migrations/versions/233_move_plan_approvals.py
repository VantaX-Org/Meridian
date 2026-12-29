"""move_plan_approvals: four-eyes approval of a live instance move, bound to the plan and its pre-flight

Revision ID: 233
Revises: 232
Create Date: 2026-12-29

A live (dry_run = false) move run writes to the target system. It needs an approval by a user other than the one
who prepared the plan and other than the one who starts the run. The approval is bound to a hash of the plan and
its pre-flight (preflight_hash): a plan rebuilt or a pre-flight re-run needs a new decision.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "233"
down_revision: str | None = "232"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS move_plan_approvals (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            plan_id uuid NOT NULL REFERENCES move_plans(id) ON DELETE CASCADE,
            preflight_hash text NOT NULL,
            decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
            decided_by uuid NOT NULL REFERENCES users(id),
            comment text,
            decided_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (plan_id, preflight_hash)
        )""")
    op.execute("ALTER TABLE move_plan_approvals ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE move_plan_approvals FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON move_plan_approvals")
    op.execute("""
        CREATE POLICY tenant_isolation ON move_plan_approvals
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS move_plan_approvals")
