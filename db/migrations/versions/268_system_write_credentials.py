"""A separate SAP write credential per system

Revision ID: 268
Revises: 266
Create Date: 2027-01-02

system_write_credentials holds, per registered system, the technical user Meridian writes to SAP with (write-back,
BAPI calls, S/4HANA Cloud and cloud loads, SQL into the Migration Cockpit's SAP HANA staging schema, the
SuccessFactors move). The read credential (sap_systems.username, system_credentials, the sealed OAuth fields) stays
for extraction and is never used for a write; a system without a row here is refused every live write
(api/services/live_write_gate.py).

username and staging_user are not secret; secret_sealed is a Fernet token over a JSON object of the secrets the
connection sends (password, client_id, client_secret, private_key, api_key, staging_password), sealed with the
deployment data key MERIDIAN_DATA_KEY like the other stored secrets (api/services/crypto.py; reseal_all moves it to a
new key). Row-level security by tenant, forced.

Downgrade drops the table: every stored write credential is lost and live writes are refused until it is set again
after a new upgrade.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "268"
down_revision: str | None = "266"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS system_write_credentials (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL UNIQUE REFERENCES sap_systems(id) ON DELETE CASCADE,
            username text NOT NULL DEFAULT '',
            staging_user text,
            secret_sealed text NOT NULL,
            set_by uuid,
            set_by_email text,
            created_at timestamptz NOT NULL DEFAULT now(),
            rotated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_system_write_credentials_tenant ON system_write_credentials (tenant_id)")
    op.execute("ALTER TABLE system_write_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE system_write_credentials FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON system_write_credentials")
    op.execute("""
        CREATE POLICY tenant_isolation ON system_write_credentials
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS system_write_credentials")
