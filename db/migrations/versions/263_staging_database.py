"""The Migration Cockpit's remote SAP HANA staging schema per target system

Revision ID: 263
Revises: 261
Create Date: 2027-01-02

sap_systems.staging_db holds the staging schema a target's Migration Cockpit uses, for the staging path hana_sql
(api/services/migration/staging_hana.py): host, port, user, schema, encrypt, validate_certificate and
password_encrypted (api/services/credential_store.encrypt_password, per tenant). NULL: no staging schema, so the
target loads through the Cockpit's own template file. Part of the live-write gate's target fingerprint when set.

sap_interface_calls.kind also takes 'sql' (register entries of kind sql, sap/interface_register.py).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "263"
down_revision: str | None = "261"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE sap_systems ADD COLUMN IF NOT EXISTS staging_db jsonb")
    op.execute("ALTER TABLE sap_interface_calls DROP CONSTRAINT IF EXISTS sap_interface_calls_kind_check")
    op.execute("ALTER TABLE sap_interface_calls ADD CONSTRAINT sap_interface_calls_kind_check "
               "CHECK (kind IN ('rfc', 'http', 'sql'))")


def downgrade() -> None:
    op.execute("ALTER TABLE sap_interface_calls DROP CONSTRAINT IF EXISTS sap_interface_calls_kind_check")
    op.execute("DELETE FROM sap_interface_calls WHERE kind = 'sql'")
    op.execute("ALTER TABLE sap_interface_calls ADD CONSTRAINT sap_interface_calls_kind_check "
               "CHECK (kind IN ('rfc', 'http'))")
    op.execute("ALTER TABLE sap_systems DROP COLUMN IF EXISTS staging_db")
