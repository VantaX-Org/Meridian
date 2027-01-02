"""config_snapshots: RLS forced, one tenant_isolation policy with USING and WITH CHECK

Revision ID: 237
Revises: 236
Create Date: 2027-01-02

config_snapshots holds each system's configuration and the reference lists a customer uploads on site (official
postal codes REF_POSTAL, SWIFT directory REF_BIC; api/routes/system_objects.py). It was created in 032 with RLS
enabled but not forced and a USING-only policy that errors when no tenant is set. It now gets the policy every newer
table carries (as 236 did for the Aletheia tables): forced, tenant_isolation, USING and WITH CHECK on the session's
tenant with missing_ok, so a session without a tenant reads and writes nothing. tenant_id is already NOT NULL.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "237"
down_revision: str | None = "236"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE config_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE config_snapshots FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS config_snapshots_rls ON config_snapshots")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON config_snapshots")
    op.execute("CREATE POLICY tenant_isolation ON config_snapshots "
               "USING (tenant_id = current_setting('app.tenant_id', true)::uuid) "
               "WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON config_snapshots")
    op.execute("ALTER TABLE config_snapshots NO FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY config_snapshots_rls ON config_snapshots "
               "USING (tenant_id = current_setting('app.tenant_id')::uuid)")
