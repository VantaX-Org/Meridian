"""The load contract: one per-record load ledger for every destination, the approved payloads, the reconciliations
per destination, and the load jobs the worker runs

Revision ID: 264
Revises: 260
Create Date: 2027-01-02

load_records keeps each record Meridian wrote to a destination of the load contract (api/services/migration/
destinations.py), per run and destination: the object, the record's key, the operation, the status, the HTTP code
and message, the destination's key, a Concur provision id, the sha256 of the approved payload it was sent in, the
upload file it went in (Fieldglass), the job that sent it, and a small detail object. No field value. It replaces
s4_load_records (254), cloud_load_records (257), fieldglass_uploads (256, one row per file) and the audit-only
record of a Migration Cockpit staging load (audit_log action staging_load). Every row of those is copied; the three
old tables become views of load_records with the same columns, kept readable for one release.

load_payloads keeps the records a dry run checked, content-addressed by their sha256 (what a second user approves,
load_approvals.workbook_sha256); an approval pins its payload. A load and a reconciliation read the payload from here.

load_reconciliations keeps every reconciliation per run and destination (migration_runs.staging_reconcile kept only
the last one of any destination).

load_jobs keeps each load the Celery worker runs (workers/tasks/run_destination_load.py): the payload it sends, its
status and result. At most one queued or running job per run and destination (a partial unique index), so two
concurrent load requests for one run never both start.

Downgrade drops the views, rebuilds the three tables as 254, 256 and 257 made them, copies their rows back (a
Fieldglass per-record row folds back into its file), and drops the new tables. Rows with no old home (staging rows,
payloads, reconciliations, jobs) are dropped by a downgrade; the audit_log rows they came from stay.

Copies run per tenant with app.tenant_id set, unless the migrating role reads past row-level security (112's rule).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "264"
down_revision: str | None = "260"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("load_records", "load_payloads", "load_reconciliations", "load_jobs")
_POLICY = ("CREATE POLICY tenant_isolation ON {t} USING (tenant_id = current_setting('app.tenant_id', true)::uuid) "
           "WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)")

# destination of an old row from its run's target system type
_S4_DEST = "CASE WHEN st.system_type = 'btp' THEN 'btp' ELSE 's4hana_cloud' END"
_CLOUD_DEST = "CASE WHEN st.system_type IN ('ariba', 'concur') THEN st.system_type ELSE 'cloud_load' END"
_TARGET = "JOIN migration_runs r ON r.id = x.run_id LEFT JOIN sap_systems st ON st.id = r.dest_system_id"

COPY_UP = (
    f"""INSERT INTO load_records (tenant_id, run_id, destination, object, record_key, operation, status, http_code,
                                  message, target_key, created_at, updated_at)
        SELECT x.tenant_id, x.run_id, {_S4_DEST}, x.entity_set, x.record_key, x.operation, x.status, x.http_code,
               x.message, x.target_key, x.updated_at, x.updated_at
        FROM s4_load_records x {_TARGET} WHERE x.tenant_id = COALESCE(CAST(:t AS uuid), x.tenant_id)
        ON CONFLICT (run_id, destination, object, record_key) DO NOTHING""",
    f"""INSERT INTO load_records (tenant_id, run_id, destination, object, record_key, operation, status, http_code,
                                  message, target_key, provision_id, created_at, updated_at)
        SELECT x.tenant_id, x.run_id, {_CLOUD_DEST}, x.object, x.record_key, x.operation, x.status, x.http_code,
               x.message, x.target_key, x.provision_id, x.updated_at, x.updated_at
        FROM cloud_load_records x {_TARGET} WHERE x.tenant_id = COALESCE(CAST(:t AS uuid), x.tenant_id)
        ON CONFLICT (run_id, destination, object, record_key) DO NOTHING""",
    """INSERT INTO load_records (tenant_id, run_id, destination, object, record_key, operation, status, http_code,
                                 message, file_sha256, detail, created_at, updated_at)
        SELECT x.tenant_id, x.run_id, 'fieldglass', x.object, 'file:' || x.file_sha256, 'upload', x.status,
               x.http_code, x.message, x.file_sha256, jsonb_build_object('grain', 'file', 'records', x.records),
               x.uploaded_at, x.uploaded_at
        FROM fieldglass_uploads x WHERE x.tenant_id = COALESCE(CAST(:t AS uuid), x.tenant_id)
        ON CONFLICT (run_id, destination, object, record_key) DO NOTHING""",
    # a staging load's audit row, one ledger row per table it reached (the audit row keeps no record keys); the
    # newest load of a table wins, the audit rows stay as they are
    """INSERT INTO load_records (tenant_id, run_id, destination, object, record_key, operation, status, message,
                                 payload_sha256, detail, created_at, updated_at)
        SELECT DISTINCT ON (r.id, res->>'table')
               a.tenant_id, r.id, 'staging', res->>'table', 'table:' || (res->>'table'), 'staging_load',
               COALESCE(res->>'status', 'unknown'), res->>'reason', a.after_json->>'workbook_sha256',
               jsonb_build_object('grain', 'table', 'rows', res->'rows', 'move_object', a.after_json->>'move_object',
                                  'pack', a.after_json->>'pack', 'audit_id', a.id::text),
               a.created_at, a.created_at
        FROM audit_log a
        JOIN migration_runs r ON CAST(r.id AS text) = a.entity_id AND r.tenant_id = a.tenant_id
        CROSS JOIN LATERAL jsonb_array_elements(COALESCE(a.after_json->'results', '[]'::jsonb)) res
        WHERE a.action = 'staging_load' AND res->>'table' IS NOT NULL
          AND a.tenant_id = COALESCE(CAST(:t AS uuid), a.tenant_id)
        ORDER BY r.id, res->>'table', a.created_at DESC
        ON CONFLICT (run_id, destination, object, record_key) DO NOTHING""",
)

VIEWS = {
    "s4_load_records": """
        SELECT id, tenant_id, run_id, object AS entity_set, record_key, operation, status, http_code, message,
               target_key, updated_at
        FROM load_records WHERE destination IN ('s4hana_cloud', 'btp')""",
    "cloud_load_records": """
        SELECT id, tenant_id, run_id, object, record_key, operation, status, http_code, message, target_key,
               provision_id, updated_at
        FROM load_records WHERE destination IN ('ariba', 'concur', 'cloud_load')""",
    "fieldglass_uploads": """
        SELECT min(id) AS id, tenant_id, run_id, object, file_sha256,
               (count(*) FILTER (WHERE record_key NOT LIKE 'file:%')
                + coalesce(sum((detail->>'records')::int) FILTER (WHERE record_key LIKE 'file:%'), 0))::int AS records,
               min(status) AS status, max(http_code) AS http_code, max(message) AS message,
               max(updated_at) AS uploaded_at
        FROM load_records WHERE destination = 'fieldglass' AND file_sha256 IS NOT NULL
        GROUP BY tenant_id, run_id, object, file_sha256""",
}

OLD_DDL = {
    "s4_load_records": """
        CREATE TABLE s4_load_records (
            id bigserial PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE, entity_set text NOT NULL,
            record_key text NOT NULL, operation text, status text NOT NULL, http_code int, message text,
            target_key text, updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE (run_id, entity_set, record_key))""",
    "cloud_load_records": """
        CREATE TABLE cloud_load_records (
            id bigserial PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE, object text NOT NULL,
            record_key text NOT NULL, operation text, status text NOT NULL, http_code int, message text,
            target_key text, provision_id text, updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, object, record_key))""",
    "fieldglass_uploads": """
        CREATE TABLE fieldglass_uploads (
            id bigserial PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE, object text NOT NULL,
            file_sha256 text NOT NULL, records int NOT NULL, status text NOT NULL, http_code int, message text,
            uploaded_at timestamptz NOT NULL DEFAULT now(), UNIQUE (run_id, object, file_sha256))""",
}
OLD_INDEX = {
    "s4_load_records": "CREATE INDEX ix_s4_load_records_run ON s4_load_records (tenant_id, run_id, status)",
    "cloud_load_records": "CREATE INDEX ix_cloud_load_records_run ON cloud_load_records (tenant_id, run_id, status)",
    "fieldglass_uploads": "CREATE INDEX ix_fieldglass_uploads_run ON fieldglass_uploads (tenant_id, run_id)",
}
COPY_DOWN = (
    """INSERT INTO s4_load_records (tenant_id, run_id, entity_set, record_key, operation, status, http_code, message,
                                    target_key, updated_at)
        SELECT tenant_id, run_id, object, record_key, operation, status, http_code, message, target_key, updated_at
        FROM load_records WHERE destination IN ('s4hana_cloud', 'btp')
          AND tenant_id = COALESCE(CAST(:t AS uuid), tenant_id)""",
    """INSERT INTO cloud_load_records (tenant_id, run_id, object, record_key, operation, status, http_code, message,
                                       target_key, provision_id, updated_at)
        SELECT tenant_id, run_id, object, record_key, operation, status, http_code, message, target_key,
               provision_id, updated_at
        FROM load_records WHERE destination IN ('ariba', 'concur', 'cloud_load')
          AND tenant_id = COALESCE(CAST(:t AS uuid), tenant_id)""",
    """INSERT INTO fieldglass_uploads (tenant_id, run_id, object, file_sha256, records, status, http_code, message,
                                       uploaded_at)
        SELECT tenant_id, run_id, object, file_sha256,
               (count(*) FILTER (WHERE record_key NOT LIKE 'file:%')
                + coalesce(sum((detail->>'records')::int) FILTER (WHERE record_key LIKE 'file:%'), 0))::int,
               min(status), max(http_code), max(message), max(updated_at)
        FROM load_records WHERE destination = 'fieldglass' AND file_sha256 IS NOT NULL
          AND tenant_id = COALESCE(CAST(:t AS uuid), tenant_id)
        GROUP BY tenant_id, run_id, object, file_sha256""",
)


def _rls(t: str) -> None:
    op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
    op.execute(_POLICY.format(t=t))


def _per_tenant(statements: Sequence[str]) -> None:
    """Run each copy once when the role reads past RLS (all tenants at once), else once per tenant with its
    app.tenant_id set (migration 112's rule)."""
    bind = op.get_bind()
    bypass = bind.execute(sa.text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).scalar()
    tenants: list = [None] if bypass else [r[0] for r in bind.execute(sa.text("SELECT id::text FROM tenants"))]
    for tid in tenants:
        if tid is not None:
            bind.execute(sa.text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        for sql in statements:
            bind.execute(sa.text(sql), {"t": tid})


def upgrade() -> None:
    op.execute("""
        CREATE TABLE load_records (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            destination text NOT NULL,
            object text NOT NULL,
            record_key text NOT NULL,
            operation text,
            status text NOT NULL,
            http_code int,
            message text,
            target_key text,
            provision_id text,
            payload_sha256 text,
            file_sha256 text,
            job_id uuid,
            detail jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, destination, object, record_key)
        )""")
    op.execute("CREATE INDEX ix_load_records_run ON load_records (tenant_id, run_id, destination, status)")
    op.execute("""
        CREATE TABLE load_payloads (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            destination text NOT NULL,
            body text NOT NULL,
            records int NOT NULL,
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            approved_by uuid,
            approved_at timestamptz,
            PRIMARY KEY (tenant_id, sha256)
        )""")
    op.execute("CREATE INDEX ix_load_payloads_run ON load_payloads (tenant_id, run_id, destination)")
    op.execute("""
        CREATE TABLE load_reconciliations (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            destination text NOT NULL,
            payload_sha256 text,
            result jsonb NOT NULL,
            reconciled_by text,
            reconciled_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_load_reconciliations_run ON load_reconciliations (tenant_id, run_id, destination, "
               "reconciled_at DESC)")
    op.execute("""
        CREATE TABLE load_jobs (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            destination text NOT NULL,
            payload_sha256 text NOT NULL,
            options jsonb NOT NULL DEFAULT '{}'::jsonb,
            status text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'stopped', 'refused', 'skipped',
                                                   'failed')),
            result jsonb,
            error text,
            error_status int,
            started_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz
        )""")
    op.execute("CREATE UNIQUE INDEX ux_load_jobs_active ON load_jobs (run_id, destination) "
               "WHERE status IN ('queued', 'running')")
    op.execute("CREATE INDEX ix_load_jobs_run ON load_jobs (tenant_id, run_id, destination, created_at DESC)")
    _rls("load_records")
    _rls("load_payloads")
    _rls("load_reconciliations")
    _rls("load_jobs")
    _per_tenant(COPY_UP)
    for old, sql in VIEWS.items():
        op.execute(f"DROP TABLE {old}")
        op.execute(f"CREATE VIEW {old} WITH (security_invoker = true) AS {sql}")


def downgrade() -> None:
    for old in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {old}")
        op.execute(OLD_DDL[old])
        op.execute(OLD_INDEX[old])
        _rls(old)
    _per_tenant(COPY_DOWN)
    for t in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
