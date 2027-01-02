"""tenants: the app role cannot SELECT the secret columns; definer functions hand out one tenant's secret

Revision ID: 238
Revises: 237
Create Date: 2027-01-02

tenants is global (no tenant_id, no RLS): sign-in reads a tenant's jwt_secret by id before any tenant is set. Until
now meridian_app held table-level SELECT (040), so every tenant's jwt_secret, sso_config (sealed OIDC client secret),
llm_config (sealed model API key) and ledger_hash_key were guarded only by query discipline.

After this migration meridian_app holds SELECT on every other column only (a table-level grant would override a
column revoke, so the table grant is replaced by column grants). It keeps table-level INSERT, UPDATE and DELETE:
a write of a secret leaks nothing, and an UPDATE that reads the column (COALESCE(jwt_secret, ...)) must go
through the functions below. The secrets are read through SECURITY DEFINER functions owned by the migration owner:

* tenant_jwt_secret(id): the jwt_secret of one tenant, with no tenant context (sign-in verifies a token before it
  knows the tenant). Only that column, only that id.
* tenant_llm_config(id), tenant_sso_config(id), tenant_ledger_key(id): the column of one tenant, and only when id is
  the session's tenant (app.tenant_id); otherwise they raise insufficient_privilege, loudly, never a silent NULL.

A column added to tenants later is not readable by meridian_app until its migration grants it:
GRANT SELECT (new_column) ON tenants TO meridian_app (tests/test_tenant_secret_columns_pg.py fails until then).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "238"
down_revision: str | None = "237"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SECRET_COLUMNS = ("jwt_secret", "sso_config", "llm_config", "ledger_hash_key")
# (function, column, return type) of the functions that need the session's tenant
SCOPED = (("tenant_llm_config", "llm_config", "jsonb"), ("tenant_sso_config", "sso_config", "jsonb"),
          ("tenant_ledger_key", "ledger_hash_key", "bytea"))
_SECRETS_SQL = ", ".join(f"'{c}'" for c in SECRET_COLUMNS)


def _app_role(sql: str) -> None:
    """Run ``sql`` (a plpgsql body) only when meridian_app exists (a dev or test database may not have it)."""
    op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meridian_app') THEN {sql} END IF; END $$")


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION tenant_jwt_secret(t uuid) RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            SELECT jwt_secret FROM public.tenants WHERE id = t
        $$""")
    for fn, col, typ in SCOPED:
        op.execute(f"""
            CREATE OR REPLACE FUNCTION {fn}(t uuid) RETURNS {typ}
            LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
            BEGIN
                IF t IS NULL OR t IS DISTINCT FROM NULLIF(current_setting('app.tenant_id', true), '')::uuid THEN
                    RAISE EXCEPTION '{fn}: tenant % is not the session tenant', t USING ERRCODE = 'insufficient_privilege';
                END IF;
                RETURN (SELECT {col} FROM public.tenants WHERE id = t);
            END $$""")
    for fn in ("tenant_jwt_secret", *(f for f, _, _ in SCOPED)):
        op.execute(f"REVOKE ALL ON FUNCTION {fn}(uuid) FROM PUBLIC")
        _app_role(f"GRANT EXECUTE ON FUNCTION {fn}(uuid) TO meridian_app;")
    _app_role(f"""
        REVOKE SELECT ON tenants FROM meridian_app;
        EXECUTE (SELECT format('GRANT SELECT (%s) ON tenants TO meridian_app', string_agg(quote_ident(attname), ', '))
                   FROM pg_attribute WHERE attrelid = 'public.tenants'::regclass AND attnum > 0 AND NOT attisdropped
                    AND attname NOT IN ({_SECRETS_SQL}));""")


def downgrade() -> None:
    # A table-level REVOKE also removes the column grants; then the table grant of 040 comes back.
    _app_role("REVOKE SELECT ON tenants FROM meridian_app; GRANT SELECT ON tenants TO meridian_app;")
    for fn in ("tenant_jwt_secret", *(f for f, _, _ in SCOPED)):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}(uuid)")
