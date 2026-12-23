"""process_evidence_runs: one row per process evidence snapshot read (change documents, documents, open items)

Revision ID: 215
Revises: 214
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.1; the spec calls this migration 220 and the
integrator renumbered it to 215). down_revision 214 is the wave 2 integration migration (key_mapping_overrides.proposed_by).
Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "215"
down_revision: str | None = "214"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE process_evidence_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            version_id uuid,
            status text NOT NULL DEFAULT 'queued',
            changedoc_from date,
            doc_from date,
            evidence_date date,
            values_mode text NOT NULL DEFAULT 'masked',
            coverage jsonb NOT NULL DEFAULT '{}'::jsonb,
            stages jsonb NOT NULL DEFAULT '{}'::jsonb,
            manifest_sha256 text,
            error text,
            requested_by uuid,
            requested_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            finished_at timestamptz,
            CONSTRAINT uq_process_evidence_runs_version UNIQUE (tenant_id, version_id),
            CONSTRAINT ck_process_evidence_runs_status
                CHECK (status IN ('queued', 'extracting', 'building', 'done', 'partial', 'failed')),
            CONSTRAINT ck_process_evidence_runs_values CHECK (values_mode IN ('masked', 'off'))
        )""")
    op.execute("CREATE INDEX ix_process_evidence_runs_system ON process_evidence_runs "
               "(tenant_id, system_id, finished_at DESC)")
    _rls("process_evidence_runs")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS process_evidence_runs")
