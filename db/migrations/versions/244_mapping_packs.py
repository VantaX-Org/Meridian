"""mapping_packs: a tenant's edited mapping packs, one row per saved version; move_plans.mapping_pack

Revision ID: 244
Revises: 243
Create Date: 2027-01-01

A mapping pack (api/services/migration/mapping_packs.py) maps a source shape to the canonical HR model and on to a
destination. Meridian ships packs under sap/dictionaries/mapping_packs/; a consultant's edit is saved here as a new
version of the pack id, never an overwrite, with its SHA-256, who saved it and why: the versions are the pack's
audit trail (each save is also written to audit_log by api/routes/mapping_packs.py). Mapping rules and value
codes only, never employee data.

move_plans.mapping_pack names the pack a move applies at its mapping stage ({"pack": id, "version": n|null};
null version: the latest saved, else the shipped pack). NULL: no pack, the identity SF-to-SF move.

JSON is kept as text so the same SQL runs in the tests' SQLite.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "244"
down_revision: str | None = "243"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS mapping_packs (
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            pack_id text NOT NULL,
            version integer NOT NULL CHECK (version >= 1),
            body text NOT NULL,
            sha256 text NOT NULL,
            note text,
            saved_by text,
            saved_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, pack_id, version)
        )""")
    op.execute("ALTER TABLE mapping_packs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE mapping_packs FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON mapping_packs")
    op.execute("""
        CREATE POLICY tenant_isolation ON mapping_packs
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")
    op.execute("ALTER TABLE move_plans ADD COLUMN IF NOT EXISTS mapping_pack text")


def downgrade() -> None:
    op.execute("ALTER TABLE move_plans DROP COLUMN IF EXISTS mapping_pack")
    op.execute("DROP TABLE IF EXISTS mapping_packs")
