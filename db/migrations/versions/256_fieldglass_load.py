"""SAP Fieldglass as a load destination (phase P4, docs/load/gaps.md R14): connector settings per system, uploads per run

Revision ID: 256
Revises: 254
Create Date: 2027-01-01

fieldglass_connectors keeps, per Fieldglass system and connector of the library Meridian loads (sap/fieldglass.py,
sap/dictionaries/fieldglass_connectors.yaml), the tenant's own settings: its upload connector name (a standard or a
custom variant name, the last part of /api/vc/connector/<name>), the download connector that reads the object back,
the connector's version type (API-V1.0, API-A-V1.0, BULK-DELTA-V1.0; BULK-FULL is refused at upload), the Type header
value when the tenant's differs, and the template file downloaded from the tenant's Upload Data page (its header rows
only are read: column labels and [c] custom fields; a template holds no record).

fieldglass_uploads keeps each upload file a migration run sent: the object, the file's sha256, its record count, the
status (received, failed, in_doubt), the HTTP code and the message. No field value.

Revises 254: the parallel P4 slice (Ariba, Concur) may take 255; the merge renumbers.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "256"
down_revision: str | None = "254"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("fieldglass_connectors", "fieldglass_uploads")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS fieldglass_connectors (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            object text NOT NULL,
            connector_name text,
            download_name text,
            version text,
            type_header text,
            template text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (system_id, object)
        )""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS fieldglass_uploads (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            object text NOT NULL,
            file_sha256 text NOT NULL,
            records int NOT NULL,
            status text NOT NULL,
            http_code int,
            message text,
            uploaded_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (run_id, object, file_sha256)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_fieldglass_uploads_run ON fieldglass_uploads (tenant_id, run_id)")
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {t}
            USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fieldglass_uploads")
    op.execute("DROP TABLE IF EXISTS fieldglass_connectors")
