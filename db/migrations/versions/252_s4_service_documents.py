"""s4_service_documents: the $metadata of each released OData service of an S/4HANA Cloud destination, per system

Revision ID: 252
Revises: 251
Create Date: 2027-01-01

An S/4HANA Cloud Public Edition system exposes one service per communication scenario (API_BUSINESS_PARTNER under
SAP_COM_0008, docs/load/gaps.md [R10]). Each service's $metadata is kept here with the scenario it belongs to and the path it
was read from; sap/s4_catalogue.merge joins them into the destination's load catalogue and sap/s4_target_rules turns
that into target rules (stored in sf_target_rules, migration 243). Schema only, never data.

251 is taken by a parallel slice; this revises 250 and the merge renumbers the chain.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "252"
down_revision: str | None = "251"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS s4_service_documents (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            service text NOT NULL,
            scenario text,
            service_path text,
            edmx text,
            metadata_hash text,
            fetched_at timestamptz,
            UNIQUE (system_id, service)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_s4_service_documents_tenant ON s4_service_documents (tenant_id, system_id)")
    op.execute("ALTER TABLE s4_service_documents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE s4_service_documents FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON s4_service_documents")
    op.execute("""
        CREATE POLICY tenant_isolation ON s4_service_documents
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS s4_service_documents")
