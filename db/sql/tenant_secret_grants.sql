-- meridian_app may not SELECT tenants' secret columns (jwt_secret, sso_config, llm_config, ledger_hash_key); it
-- reads them through the SECURITY DEFINER functions of migration 238. A table-level SELECT would override a column
-- revoke, so the table grant is replaced by a grant on every other column.
-- Applied by the migration that turns it on (the release after 238, so an image rollback to a build from before
-- 238 can still sign in), by scripts/restore.sh after it re-grants the tables, and by tests.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meridian_app') THEN
    REVOKE SELECT ON tenants FROM meridian_app;
    EXECUTE (SELECT format('GRANT SELECT (%s) ON tenants TO meridian_app', string_agg(quote_ident(attname), ', '))
               FROM pg_attribute WHERE attrelid = 'public.tenants'::regclass AND attnum > 0 AND NOT attisdropped
                AND attname NOT IN ('jwt_secret', 'sso_config', 'llm_config', 'ledger_hash_key'));
  END IF;
END $$;
