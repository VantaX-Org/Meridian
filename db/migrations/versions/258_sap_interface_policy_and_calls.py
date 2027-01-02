"""SAP interface policy per system, and the per-run ledger of SAP interface calls

Revision ID: 258
Revises: 257
Create Date: 2027-01-02

sap_systems.interface_policy is the system's clean-core policy (sap/interface_register.py): released, classic or any.
NULL means the deployment's MERIDIAN_INTERFACE_POLICY, else any, so every system that exists today keeps calling
what it called before. A new S/4HANA Cloud system is registered with released (api/routes/systems.py).

sap_interface_calls keeps, per run, how often each SAP interface was called, refused by the policy or failed: the
interface (a function module or a register family), the HTTP method (RFC for a function module), SAP's state, the
policy in force, the system's type and technical user, and the first and last time. No parameter, key or value.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "258"
down_revision: str | None = "257"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE sap_systems ADD COLUMN IF NOT EXISTS interface_policy text")
    op.execute("ALTER TABLE sap_systems DROP CONSTRAINT IF EXISTS sap_systems_interface_policy_check")
    op.execute("ALTER TABLE sap_systems ADD CONSTRAINT sap_systems_interface_policy_check "
               "CHECK (interface_policy IS NULL OR interface_policy IN ('released', 'classic', 'any'))")
    op.execute("""
        CREATE TABLE IF NOT EXISTS sap_interface_calls (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid REFERENCES sap_systems(id) ON DELETE CASCADE,
            run_kind text NOT NULL,
            run_id text NOT NULL,
            interface text NOT NULL,
            kind text NOT NULL CHECK (kind IN ('rfc', 'http')),
            method text NOT NULL,
            state text NOT NULL,
            policy text NOT NULL,
            system_type text NOT NULL DEFAULT '',
            technical_user text NOT NULL DEFAULT '',
            calls integer NOT NULL DEFAULT 0,
            refused integer NOT NULL DEFAULT 0,
            errors integer NOT NULL DEFAULT 0,
            first_at timestamptz,
            last_at timestamptz,
            recorded_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, run_kind, run_id, interface, method, system_type, technical_user, policy)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sap_interface_calls_system "
               "ON sap_interface_calls (tenant_id, system_id, recorded_at DESC)")
    op.execute("ALTER TABLE sap_interface_calls ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sap_interface_calls FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sap_interface_calls")
    op.execute("CREATE POLICY tenant_isolation ON sap_interface_calls "
               "USING (tenant_id = current_setting('app.tenant_id', true)::uuid) "
               "WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sap_interface_calls")
    op.execute("ALTER TABLE sap_systems DROP CONSTRAINT IF EXISTS sap_systems_interface_policy_check")
    op.execute("ALTER TABLE sap_systems DROP COLUMN IF EXISTS interface_policy")
