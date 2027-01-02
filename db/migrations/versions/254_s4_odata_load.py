"""S/4HANA Cloud OData load (slice P2.3): value lists per service document, per-record load status per run

Revision ID: 254
Revises: 253
Create Date: 2027-01-01

s4_service_documents.target_values keeps the value-help values read from the destination for that service's
value_list target rules (sap/s4_load.read_value_lists), as JSON {metadata_hash, values}, the way migration 241 keeps
a SuccessFactors destination's live values: a list read against an older document is not used. Codes only.

s4_load_records keeps each record of a migration run's OData load into S/4HANA Cloud: the set, the record's key, the
operation the key read chose (create or update), the status (created, updated, failed, skipped, in_doubt), the
HTTP code and message, and the key the destination holds it under (for the read-back). No field value.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "254"
down_revision: str | None = "253"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE s4_service_documents ADD COLUMN IF NOT EXISTS target_values text")
    op.execute("ALTER TABLE s4_service_documents ADD COLUMN IF NOT EXISTS target_values_at timestamptz")
    op.execute("""
        CREATE TABLE IF NOT EXISTS s4_load_records (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            entity_set text NOT NULL,
            record_key text NOT NULL,
            operation text,
            status text NOT NULL,
            http_code int,
            message text,
            target_key text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, entity_set, record_key)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_s4_load_records_run ON s4_load_records (tenant_id, run_id, status)")
    op.execute("ALTER TABLE s4_load_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE s4_load_records FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON s4_load_records")
    op.execute("""
        CREATE POLICY tenant_isolation ON s4_load_records
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS s4_load_records")
    op.execute("ALTER TABLE s4_service_documents DROP COLUMN IF EXISTS target_values_at")
    op.execute("ALTER TABLE s4_service_documents DROP COLUMN IF EXISTS target_values")
