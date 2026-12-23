"""dormant_candidates: records, extensions and configuration values with no activity and no open document

Revision ID: 218
Revises: 217
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.4; the spec calls this migration 223).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "218"
down_revision: str | None = "217"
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
        CREATE TABLE dormant_candidates (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            object text NOT NULL,
            level text NOT NULL,
            table_name text NOT NULL,
            object_id text NOT NULL,
            org_key text NOT NULL DEFAULT '',
            created_on date,
            last_activity_at date,
            last_activity_kind text,
            open_documents bigint NOT NULL DEFAULT 0,
            blockers jsonb NOT NULL DEFAULT '{}'::jsonb,
            not_checked text[] NOT NULL DEFAULT '{}',
            flagged boolean NOT NULL DEFAULT false,
            eligible boolean NOT NULL DEFAULT false,
            status text NOT NULL DEFAULT 'candidate',
            fingerprint text NOT NULL,
            owner_user_id uuid,
            decided_by uuid,
            decided_by_label text,
            decided_at timestamptz,
            decision_note text,
            batch_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_dormant_candidates_fp UNIQUE (tenant_id, system_id, fingerprint),
            CONSTRAINT ck_dormant_candidates_level CHECK (level IN ('record', 'extension', 'config_value')),
            CONSTRAINT ck_dormant_candidates_status
                CHECK (status IN ('candidate', 'proposed', 'approved', 'rejected', 'superseded'))
        )""")
    op.execute("CREATE INDEX ix_dormant_candidates_list ON dormant_candidates "
               "(tenant_id, system_id, object, level, status, eligible)")
    _rls("dormant_candidates")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS dormant_candidates")
