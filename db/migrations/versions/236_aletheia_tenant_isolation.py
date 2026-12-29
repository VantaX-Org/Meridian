"""aletheia tables: one tenant_isolation policy with USING and WITH CHECK

Revision ID: 236
Revises: 235
Create Date: 2026-12-29

aletheia_actions (123) and survivorship_decisions (129) were created with RLS enabled and forced, but their policy
had a USING clause only and read the tenant with current_setting('app.tenant_id'), which errors when no tenant is
set. Each now gets the policy every newer table carries: tenant_isolation, USING and WITH CHECK on the session's
tenant, missing_ok so a session without a tenant reads and writes nothing. Both tables already carry tenant_id NOT
NULL, so nothing is backfilled. Isolation for one tenant is unchanged.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "236"
down_revision: str | None = "235"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("aletheia_actions", "survivorship_decisions")


def upgrade() -> None:
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {t}_rls ON {t}")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} "
                   "USING (tenant_id = current_setting('app.tenant_id', true)::uuid) "
                   "WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)")


def downgrade() -> None:
    for t in _TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"DROP POLICY IF EXISTS {t}_rls ON {t}")
        op.execute(f"CREATE POLICY {t}_rls ON {t} USING (tenant_id = current_setting('app.tenant_id')::uuid)")
