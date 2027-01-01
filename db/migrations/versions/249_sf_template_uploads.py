"""sf_template_uploads: filled data-collection templates accepted for a move plan (SF load slice L7)

Revision ID: 249
Revises: 248
Create Date: 2027-01-01

A data-collection template (api/services/migration/sf_templates.py) comes back filled. Its cells are checked
against the destination's target rules; what passes is kept here per move plan, one row per file: the destination
rows per entity set (records, JSON {set: {keys, dates, rows}}), the check report (counts and cell positions, no
values), who uploaded it, when, and the file's SHA-256. The move's mapping stage merges the rows into the plan
(mapping_packs.merge_uploads); every template cell is tagged with the upload id, so this row is its provenance.

JSON is kept as text so the same SQL runs in the tests' SQLite.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "249"
down_revision: str | None = "248"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS sf_template_uploads (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id),
            plan_id uuid NOT NULL REFERENCES move_plans(id) ON DELETE CASCADE,
            file_name text,
            sha256 text NOT NULL,
            uploaded_by text,
            uploaded_at timestamptz NOT NULL DEFAULT now(),
            records text NOT NULL,
            report text NOT NULL
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_sf_template_uploads_plan ON sf_template_uploads (tenant_id, plan_id)")
    op.execute("ALTER TABLE sf_template_uploads ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sf_template_uploads FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sf_template_uploads")
    op.execute("""
        CREATE POLICY tenant_isolation ON sf_template_uploads
        USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sf_template_uploads")
