"""key and number collision forecast: scenarios, runs, mapping rules and per-record overrides

Revision ID: 212
Revises: 211
Create Date: 2026-12-23

Phase 2 wave 2, part C (docs/phase2/W2-semantic-spec.md section 8.5). Row-level results are Parquet objects under
staging/<tenant>/_keymaps/, not rows. Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "212"
down_revision: str | None = "211"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("key_merge_scenarios", "key_forecast_runs", "key_mapping_rules", "key_mapping_overrides")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE key_merge_scenarios (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name text NOT NULL,
            kind text NOT NULL,
            target_system_id uuid NOT NULL REFERENCES sap_systems(id) ON DELETE CASCADE,
            target_version_id uuid,
            target_org text,
            sources jsonb NOT NULL DEFAULT '[]'::jsonb,
            objects text[] NOT NULL DEFAULT '{}',
            status text NOT NULL DEFAULT 'draft',
            agreed_by uuid,
            agreed_by_label text,
            agreed_at timestamptz,
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_key_merge_scenarios_name UNIQUE (tenant_id, name),
            CONSTRAINT ck_key_merge_scenarios_kind CHECK (kind IN ('system', 'company_code', 'plant')),
            CONSTRAINT ck_key_merge_scenarios_status CHECK (status IN ('draft', 'forecast', 'agreed', 'archived'))
        )""")

    op.execute("""
        CREATE TABLE key_forecast_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            scenario_id uuid NOT NULL REFERENCES key_merge_scenarios(id) ON DELETE CASCADE,
            status text NOT NULL DEFAULT 'queued',
            inputs jsonb,
            summary jsonb,
            ranges jsonb,
            segments jsonb,
            coverage jsonb,
            result_prefix text,
            result_sha256 text,
            task_id text,
            error text,
            requested_by uuid,
            requested_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CONSTRAINT ck_key_forecast_runs_status CHECK (status IN ('queued', 'running', 'done', 'failed'))
        )""")
    op.execute("CREATE INDEX ix_key_forecast_runs_scenario ON key_forecast_runs "
               "(tenant_id, scenario_id, created_at DESC)")

    op.execute("""
        CREATE TABLE key_mapping_rules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            scenario_id uuid NOT NULL REFERENCES key_merge_scenarios(id) ON DELETE CASCADE,
            object text NOT NULL,
            source_system_id uuid NOT NULL,
            group_value text NOT NULL DEFAULT '',
            strategy text NOT NULL,
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            basis jsonb,
            status text NOT NULL DEFAULT 'proposed',
            proposed_by_label text,
            decided_by uuid,
            decided_by_label text,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_key_mapping_rules UNIQUE (scenario_id, object, source_system_id, group_value),
            CONSTRAINT ck_key_mapping_rules_strategy CHECK (strategy IN ('keep', 'offset', 'external_range',
                                                                         'renumber_internal')),
            CONSTRAINT ck_key_mapping_rules_status CHECK (status IN ('proposed', 'confirmed', 'rejected'))
        )""")

    op.execute("""
        CREATE TABLE key_mapping_overrides (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            scenario_id uuid NOT NULL REFERENCES key_merge_scenarios(id) ON DELETE CASCADE,
            object text NOT NULL,
            source_system_id uuid NOT NULL,
            source_key text NOT NULL,
            action text NOT NULL,
            target_key text,
            origin text NOT NULL DEFAULT 'steward',
            merge_event_id uuid,
            status text NOT NULL DEFAULT 'proposed',
            note text,
            decided_by uuid,
            decided_by_label text,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_key_mapping_overrides UNIQUE (scenario_id, object, source_system_id, source_key),
            CONSTRAINT ck_key_mapping_overrides_action CHECK (action IN ('map_to_existing', 'new_number', 'keep',
                                                                         'exclude')),
            CONSTRAINT ck_key_mapping_overrides_origin CHECK (origin IN ('forecast', 'steward', 'merge')),
            CONSTRAINT ck_key_mapping_overrides_status CHECK (status IN ('proposed', 'confirmed', 'rejected'))
        )""")
    op.execute("CREATE INDEX ix_key_mapping_overrides_merge ON key_mapping_overrides (tenant_id, merge_event_id) "
               "WHERE merge_event_id IS NOT NULL")

    for t in _TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
