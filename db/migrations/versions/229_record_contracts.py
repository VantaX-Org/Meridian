"""record-level contracts: the contract term, per-run results, violations; delta method on extraction_changes

Revision ID: 229
Revises: 228
Create Date: 2026-12-23

Phase 2 wave 5, spine (docs/phase2/W5-scale-aletheia-spec.md sections 7.1, 7.2 and 7.4). Written as migration 243 in
the specification.

* contracts.record_contract jsonb: the term (NULL: the contract behaves as before).
* extraction_changes.method text: 'hash' (NULL on old rows) or 'columnar'. Added in the spine because the
  specification asked lane C to record the method there and the table had no column for it.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "229"
down_revision: str | None = "228"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("contract_record_runs", "contract_record_violations")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("ALTER TABLE contracts ADD COLUMN IF NOT EXISTS record_contract jsonb")
    op.execute("ALTER TABLE extraction_changes ADD COLUMN IF NOT EXISTS method text")
    op.execute("""
        CREATE TABLE contract_record_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            contract_id uuid NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
            contract_version integer NOT NULL DEFAULT 1,
            version_id uuid NOT NULL,
            baseline_version_id uuid,
            status text NOT NULL DEFAULT 'done',
            changed_records bigint NOT NULL DEFAULT 0,
            judged bigint NOT NULL DEFAULT 0,
            violations bigint NOT NULL DEFAULT 0,
            stored bigint NOT NULL DEFAULT 0,
            new_violations bigint NOT NULL DEFAULT 0,
            resolved bigint NOT NULL DEFAULT 0,
            by_clause jsonb NOT NULL DEFAULT '{}'::jsonb,
            stream jsonb NOT NULL DEFAULT '{}'::jsonb,
            schema_changes jsonb NOT NULL DEFAULT '[]'::jsonb,
            tables_not_compared text[] NOT NULL DEFAULT '{}',
            breached boolean NOT NULL DEFAULT false,
            duration_s double precision,
            reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_contract_record_runs_status CHECK (status IN ('done','skipped','failed')),
            CONSTRAINT uq_contract_record_runs UNIQUE (tenant_id, contract_id, version_id)
        )""")
    op.execute("""
        CREATE TABLE contract_record_violations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            contract_id uuid NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
            clause_id text NOT NULL,
            module text NOT NULL,
            table_name text NOT NULL,
            record_key text,
            key_hash bytea NOT NULL,
            op text,
            field text,
            field_values jsonb,
            changed_by text,
            changed_tcode text,
            changed_at timestamptz,
            status text NOT NULL DEFAULT 'open',
            first_version uuid,
            last_version uuid,
            resolved_version uuid,
            resolution text,
            waived_by_label text,
            waive_note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_contract_record_violations_status CHECK (status IN ('open','resolved','waived')),
            CONSTRAINT uq_contract_record_violations UNIQUE (tenant_id, contract_id, clause_id, key_hash)
        )""")
    op.execute("CREATE INDEX ix_contract_record_violations_status "
               "ON contract_record_violations (tenant_id, contract_id, status, clause_id)")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("ALTER TABLE extraction_changes DROP COLUMN IF EXISTS method")
    op.execute("ALTER TABLE contracts DROP COLUMN IF EXISTS record_contract")
