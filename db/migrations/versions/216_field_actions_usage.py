"""field_actions (L6), field_usage and field_exclusion_proposals

Revision ID: 216
Revises: 215
Create Date: 2026-12-23

Phase 2 wave 3 spine (docs/phase2/W3-process-spec.md section 4.2; the spec calls this migration 221).
No user name is stored: only user group, user type and distinct user counts. Aggregates cascade with their evidence run.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "216"
down_revision: str | None = "215"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("field_actions", "field_usage", "field_exclusion_proposals")

def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE field_actions (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            objectclas text NOT NULL,
            tcode text NOT NULL DEFAULT '',
            table_name text NOT NULL,
            field text NOT NULL,
            action text NOT NULL,
            role_class text NOT NULL DEFAULT '',
            user_type text NOT NULL DEFAULT '',
            event_count bigint NOT NULL DEFAULT 0,
            object_count bigint NOT NULL DEFAULT 0,
            user_count integer NOT NULL DEFAULT 0,
            first_at date,
            last_at date,
            l5_id text,
            l4_id text,
            in_dictionary boolean NOT NULL DEFAULT false,
            PRIMARY KEY (evidence_run_id, objectclas, tcode, table_name, field, action, role_class, user_type),
            CONSTRAINT ck_field_actions_action CHECK (action IN ('create', 'change', 'delete'))
        )""")
    op.execute("CREATE INDEX ix_field_actions_field ON field_actions (tenant_id, system_id, table_name, field)")
    op.execute("CREATE INDEX ix_field_actions_tcode ON field_actions (tenant_id, system_id, tcode)")
    op.execute("CREATE INDEX ix_field_actions_l5 ON field_actions (tenant_id, system_id, l5_id)")
    op.execute("""
        CREATE TABLE field_usage (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            evidence_run_id uuid NOT NULL REFERENCES process_evidence_runs(id) ON DELETE CASCADE,
            module text NOT NULL,
            table_name text NOT NULL,
            field text NOT NULL,
            write_events bigint NOT NULL DEFAULT 0,
            write_objects bigint NOT NULL DEFAULT 0,
            write_steps integer NOT NULL DEFAULT 0,
            read_steps integer NOT NULL DEFAULT 0,
            writers jsonb NOT NULL DEFAULT '[]'::jsonb,
            readers text[] NOT NULL DEFAULT '{}',
            first_write_at date,
            last_write_at date,
            total_rows bigint,
            filled_rows bigint,
            distinct_values integer,
            filled_recent bigint,
            recent_rows bigint,
            master_version_id uuid,
            rule_count integer NOT NULL DEFAULT 0,
            state text NOT NULL DEFAULT 'unknown',
            PRIMARY KEY (evidence_run_id, table_name, field),
            CONSTRAINT ck_field_usage_state
                CHECK (state IN ('used', 'written_not_read', 'filled_never_changed', 'unused', 'unknown'))
        )""")
    op.execute("CREATE INDEX ix_field_usage_module ON field_usage (tenant_id, system_id, module, state)")
    op.execute("""
        CREATE TABLE field_exclusion_proposals (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            module text NOT NULL,
            table_name text NOT NULL,
            field text NOT NULL,
            reason text NOT NULL,
            evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
            evidence_run_id uuid REFERENCES process_evidence_runs(id) ON DELETE SET NULL,
            fingerprint text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            owner_user_id uuid,
            decided_by uuid,
            decided_by_label text,
            decided_at timestamptz,
            decision_note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_field_exclusion_proposals_fp UNIQUE (tenant_id, system_id, fingerprint),
            CONSTRAINT ck_field_exclusion_proposals_reason
                CHECK (reason IN ('never_filled', 'never_changed_one_value', 'not_in_any_step')),
            CONSTRAINT ck_field_exclusion_proposals_status
                CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn'))
        )""")
    op.execute("CREATE INDEX ix_field_exclusion_proposals_status ON field_exclusion_proposals "
               "(tenant_id, system_id, status)")
    for t in _TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
