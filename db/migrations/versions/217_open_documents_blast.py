"""open_document_totals, blast_assessments, merge_requests; merge workflow kind; evidence links

Revision ID: 217
Revises: 216
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.3; the spec calls this migration 222).
* workflow_definitions.object_kind (migration 119, ck_workflow_definitions_kind) gains 'merge'. workflow_instances and
  workflow_events have no kind constraint.
* write_back_log.blast_assessment_id and proven_cost_results.evidence_run_id link a request or an exposure row to its evidence.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "217"
down_revision: str | None = "216"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("open_document_totals", "blast_assessments", "merge_requests")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")

def upgrade() -> None:
    op.execute("""
        CREATE TABLE open_document_totals (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            object text NOT NULL,
            kind text NOT NULL,
            object_id text NOT NULL,
            org_key text NOT NULL DEFAULT '',
            doc_count bigint NOT NULL DEFAULT 0,
            row_count bigint NOT NULL DEFAULT 0,
            by_currency jsonb,
            oldest_date date,
            newest_date date,
            next_due_date date,
            flags jsonb NOT NULL DEFAULT '{}'::jsonb,
            sample_docs text[] NOT NULL DEFAULT '{}',
            PRIMARY KEY (evidence_run_id, object, kind, object_id, org_key)
        )""")
    op.execute("CREATE INDEX ix_open_document_totals_object ON open_document_totals "
               "(tenant_id, system_id, object, object_id)")
    op.execute("""
        CREATE TABLE blast_assessments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid REFERENCES sap_systems(id) ON DELETE CASCADE,
            subject_kind text NOT NULL,
            subject_id text NOT NULL,
            content_sha256 text NOT NULL,
            evidence_run_id uuid REFERENCES process_evidence_runs(id) ON DELETE SET NULL,
            evidence_date date,
            records integer NOT NULL DEFAULT 0,
            kinds jsonb NOT NULL DEFAULT '{}'::jsonb,
            risks jsonb NOT NULL DEFAULT '[]'::jsonb,
            level text NOT NULL DEFAULT 'none',
            gate text NOT NULL DEFAULT 'warn',
            computed_at timestamptz NOT NULL DEFAULT now(),
            computed_by uuid,
            CONSTRAINT uq_blast_assessments_subject UNIQUE (tenant_id, subject_kind, subject_id, content_sha256),
            CONSTRAINT ck_blast_assessments_subject_kind CHECK (subject_kind IN
                ('fix_batch', 'merge', 'writeback_request', 'golden_writeback', 'dormant', 'record')),
            CONSTRAINT ck_blast_assessments_level CHECK (level IN ('none', 'info', 'second_approver', 'unknown'))
        )""")
    op.execute("CREATE INDEX ix_blast_assessments_latest ON blast_assessments "
               "(tenant_id, subject_kind, subject_id, computed_at DESC)")
    op.execute("""
        CREATE TABLE merge_requests (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            match_score_id uuid NOT NULL,
            domain text NOT NULL,
            survivor_key text NOT NULL,
            merged_key text NOT NULL,
            overrides jsonb NOT NULL DEFAULT '{}'::jsonb,
            reason text,
            payload_sha256 text NOT NULL,
            assessment_id uuid REFERENCES blast_assessments(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'pending',
            requested_by uuid NOT NULL,
            requested_by_label text,
            decided_by uuid,
            decided_by_label text,
            decision_note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            decided_at timestamptz,
            expires_at timestamptz,
            CONSTRAINT ck_merge_requests_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'merged', 'failed'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_merge_requests_pending ON merge_requests (tenant_id, match_score_id) "
               "WHERE status = 'pending'")
    op.execute("CREATE INDEX ix_merge_requests_status ON merge_requests (tenant_id, status, created_at DESC)")
    for t in _TABLES:
        _rls(t)

    op.execute("ALTER TABLE write_back_log ADD COLUMN IF NOT EXISTS blast_assessment_id uuid "
               "REFERENCES blast_assessments(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE proven_cost_results ADD COLUMN IF NOT EXISTS evidence_run_id uuid "
               "REFERENCES process_evidence_runs(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE workflow_definitions DROP CONSTRAINT IF EXISTS ck_workflow_definitions_kind")
    op.execute("ALTER TABLE workflow_definitions ADD CONSTRAINT ck_workflow_definitions_kind "
               "CHECK (object_kind IN ('fix_batch', 'change_request', 'merge'))")


def downgrade() -> None:
    op.execute("DELETE FROM proven_cost_results WHERE metric LIKE 'exposure\\_%'")
    op.execute("ALTER TABLE proven_cost_results DROP COLUMN IF EXISTS evidence_run_id")
    op.execute("ALTER TABLE write_back_log DROP COLUMN IF EXISTS blast_assessment_id")
    # merge workflow rows: instances cascade to tasks and events; events without an instance go by kind.
    op.execute("DELETE FROM workflow_events WHERE object_kind = 'merge'")
    op.execute("DELETE FROM workflow_instances WHERE object_kind = 'merge'")
    op.execute("DELETE FROM workflow_definitions WHERE object_kind = 'merge'")
    op.execute("ALTER TABLE workflow_definitions DROP CONSTRAINT IF EXISTS ck_workflow_definitions_kind")
    op.execute("ALTER TABLE workflow_definitions ADD CONSTRAINT ck_workflow_definitions_kind "
               "CHECK (object_kind IN ('fix_batch', 'change_request'))")
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
