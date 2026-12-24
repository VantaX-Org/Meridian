"""report rebuild: what a stored report was rendered from, and the record of each rebuild

Revision ID: 231
Revises: 230
Create Date: 2026-12-24

Phase 2 wave 6 (docs/phase2/W6-closeout-spec.md section 2.3). report_files gains the render clock, the digests of
the render inputs and the renderer string; report_rebuilds is the append-only record of each rebuild check.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "231"
down_revision: str | None = "230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS render_at timestamptz")
    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS render_inputs jsonb")
    op.execute("ALTER TABLE report_files ADD COLUMN IF NOT EXISTS renderer text")
    op.execute("""
        CREATE TABLE report_rebuilds (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            file_id uuid NOT NULL REFERENCES report_files(id) ON DELETE CASCADE,
            replay_id uuid,
            status text NOT NULL,
            original_sha256 text NOT NULL,
            sha256 text,
            inputs_changed text[] NOT NULL DEFAULT '{}',
            findings_match boolean,
            guarantee jsonb NOT NULL DEFAULT '{}'::jsonb,
            error text,
            duration_s double precision,
            requested_by uuid,
            requested_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_report_rebuilds_status CHECK (status IN ('match','mismatch','inputs_changed','failed'))
        )""")
    op.execute("CREATE INDEX ix_report_rebuilds_file ON report_rebuilds (tenant_id, file_id, created_at DESC)")
    op.execute("ALTER TABLE report_rebuilds ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE report_rebuilds FORCE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS report_rebuilds_rls ON report_rebuilds")
    op.execute("CREATE POLICY report_rebuilds_rls ON report_rebuilds USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               "WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS report_rebuilds")
    for c in ("renderer", "render_inputs", "render_at"):
        op.execute(f"ALTER TABLE report_files DROP COLUMN IF EXISTS {c}")
