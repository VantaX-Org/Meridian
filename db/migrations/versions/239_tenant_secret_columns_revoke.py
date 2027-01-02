"""tenants: meridian_app can no longer SELECT the secret columns

Revision ID: 239
Revises: 238
Create Date: 2027-01-02

238 moved every read of jwt_secret, sso_config, llm_config and ledger_hash_key to its SECURITY DEFINER functions but
left meridian_app's table SELECT, so an image rollback to a build from before 238 could still sign in. This release
revokes it (db/sql/tenant_secret_grants.sql, which scripts/restore.sh also reapplies after a restore):
meridian_app keeps SELECT on every other column and table-level INSERT, UPDATE and DELETE.

Rolling back past this release: downgrade to 238 first (update.sh --rollback --with-db), then older images work.
A column added to tenants later needs GRANT SELECT (col) ON tenants TO meridian_app in its own migration
(tests/test_tenant_secret_columns_pg.py fails until it has one).
"""
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "239"
down_revision: str | None = "238"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# db/ ships in the api image (docker/Dockerfile.api.prod), so the migration and restore.sh read the same file
GRANTS_SQL = Path(__file__).resolve().parents[2] / "sql" / "tenant_secret_grants.sql"


def upgrade() -> None:
    op.execute(GRANTS_SQL.read_text())


def downgrade() -> None:
    # a table-level REVOKE also removes the column grants; then the table grant of 040 comes back
    op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meridian_app') THEN "
               "REVOKE SELECT ON tenants FROM meridian_app; GRANT SELECT ON tenants TO meridian_app; END IF; END $$")
