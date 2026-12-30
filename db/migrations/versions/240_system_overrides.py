"""system_overrides and system_catalogue_cache: per-tenant, per-system extract corrections and the cached catalogue

Revision ID: 240
Revises: 239
Create Date: 2026-12-30

system_overrides replaces the per-system YAML under sap/dictionaries/overrides/ (keyed by system id alone, shipped
with the code): source overrides (TABLE.FIELD to Entity.property), entity set aliases, excluded sets, the label
locale and the page size of one system, keyed by tenant and system and edited in the system screen. Every change is
written to audit_log (api/routes/system_overrides.py).

system_catalogue_cache holds the system's last $metadata document with its SHA-256 and ETag, and the last pre-flight
taken against that document. A changed document (new hash) clears the pre-flight. Schema and counts only, never data.

JSON is kept as text so the same SQL runs in the tests' SQLite.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "240"
down_revision: str | None = "239"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("system_overrides", "system_catalogue_cache")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS system_overrides (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            sources text NOT NULL DEFAULT '{}',
            set_aliases text NOT NULL DEFAULT '{}',
            excluded_sets text NOT NULL DEFAULT '[]',
            locale text,
            page_size integer CHECK (page_size BETWEEN 1 AND 1000),
            updated_by text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, system_id)
        )""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS system_catalogue_cache (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            metadata_hash text NOT NULL,
            etag text,
            edmx text NOT NULL,
            fetched_at timestamptz NOT NULL DEFAULT now(),
            checked_at timestamptz NOT NULL DEFAULT now(),
            preflight text,
            preflight_at timestamptz,
            PRIMARY KEY (tenant_id, system_id)
        )""")
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {t}
            USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    for t in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {t}")
