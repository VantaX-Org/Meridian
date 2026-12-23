"""shadow load: per-record load predictions, ingested load logs, comparisons and what they taught

Revision ID: 222
Revises: 221
Create Date: 2026-12-23

Phase 2 wave 4, spine (docs/phase2/W4-programme-spec.md section 5.4). Written as migration 230 in the specification;
numbered 222 here because Waves 1 to 3 left the head at 221 (W3 integration).

Tables: load_shadow_runs, load_shadow_groups, load_logs, load_shadow_matches, load_message_map, load_learned_rules,
load_predictor_stats. The predictions themselves are Parquet (migration-shadow/<tenant>/<run>/), not rows.
All tables carry tenant_id with forced row-level security. The two tables keyed on a nullable target_system_id use
UNIQUE NULLS NOT DISTINCT (Postgres 15 or later; 16 ships) in place of a primary key, which cannot hold a NULL.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "222"
down_revision: str | None = "221"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("load_shadow_runs", "load_shadow_groups", "load_logs", "load_shadow_matches", "load_message_map",
          "load_learned_rules", "load_predictor_stats")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE load_shadow_runs (
            run_id uuid PRIMARY KEY REFERENCES migration_runs(id) ON DELETE CASCADE,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            target_system_id uuid,
            config_basis text NOT NULL,
            catalogue_sha256 text NOT NULL,
            object_key text NOT NULL,
            sha256 text NOT NULL,
            records bigint NOT NULL DEFAULT 0,
            predicted_fail bigint NOT NULL DEFAULT 0,
            predicted_provisional bigint NOT NULL DEFAULT 0,
            not_evaluated jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_load_shadow_runs_basis CHECK (config_basis IN ('live', 'baseline'))
        )""")
    op.execute("""
        CREATE TABLE load_shadow_groups (
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            module text NOT NULL,
            predictor text NOT NULL,
            target_table text NOT NULL,
            target_field text NOT NULL,
            org_unit text NOT NULL,
            severity text NOT NULL,
            basis text NOT NULL,
            provisional boolean NOT NULL DEFAULT false,
            records bigint NOT NULL DEFAULT 0,
            msg_class text,
            msg_no text,
            msg_support numeric,
            samples text[] NOT NULL DEFAULT '{}',
            CONSTRAINT pk_load_shadow_groups PRIMARY KEY
                (run_id, module, predictor, target_table, target_field, org_unit, severity)
        )""")
    op.execute("CREATE INDEX ix_load_shadow_groups_run ON load_shadow_groups (tenant_id, run_id, records DESC)")
    op.execute("""
        CREATE TABLE load_logs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            export_id uuid,
            wave_id uuid,
            stage text,
            source text NOT NULL,
            filename text,
            column_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            header_key text,
            target_table text,
            started_at timestamptz,
            finished_at timestamptz,
            lines bigint NOT NULL DEFAULT 0,
            records bigint NOT NULL DEFAULT 0,
            failed_records bigint NOT NULL DEFAULT 0,
            unresolved_keys bigint NOT NULL DEFAULT 0,
            object_key text,
            sha256 text,
            status text NOT NULL DEFAULT 'queued',
            error_detail text,
            created_by uuid,
            created_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_load_logs_source CHECK (source IN ('upload', 'staging_load', 'reconciliation')),
            CONSTRAINT ck_load_logs_status CHECK (status IN ('queued', 'parsed', 'compared', 'failed'))
        )""")
    op.execute("CREATE INDEX ix_load_logs_run ON load_logs (tenant_id, run_id, created_at DESC)")
    op.execute("CREATE INDEX ix_load_logs_headers ON load_logs (tenant_id, header_key) WHERE header_key IS NOT NULL")
    op.execute("""
        CREATE TABLE load_shadow_matches (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            run_id uuid NOT NULL REFERENCES migration_runs(id) ON DELETE CASCADE,
            export_id uuid,
            stage text,
            log_ids uuid[] NOT NULL DEFAULT '{}',
            reconciliation_id uuid,
            successes text NOT NULL DEFAULT 'measured',
            scope_records bigint NOT NULL DEFAULT 0,
            tp bigint NOT NULL DEFAULT 0,
            fp bigint NOT NULL DEFAULT 0,
            fn bigint NOT NULL DEFAULT 0,
            tn bigint NOT NULL DEFAULT 0,
            match_rate numeric,
            precision numeric,
            recall numeric,
            by_predictor jsonb NOT NULL DEFAULT '[]'::jsonb,
            by_message jsonb NOT NULL DEFAULT '[]'::jsonb,
            unpredicted jsonb NOT NULL DEFAULT '[]'::jsonb,
            unresolved_keys bigint NOT NULL DEFAULT 0,
            held_back_predicted bigint NOT NULL DEFAULT 0,
            learned jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_load_shadow_matches_successes CHECK (successes IN ('measured', 'inferred'))
        )""")
    op.execute("CREATE INDEX ix_load_shadow_matches_run ON load_shadow_matches (tenant_id, run_id, created_at DESC)")
    op.execute("""
        CREATE TABLE load_message_map (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            target_system_id uuid,
            predictor text NOT NULL,
            target_table text NOT NULL,
            target_field text NOT NULL,
            msg_class text NOT NULL,
            msg_no text NOT NULL,
            msg_text text,
            support bigint NOT NULL DEFAULT 0,
            of bigint NOT NULL DEFAULT 0,
            last_match_id uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_load_message_map UNIQUE NULLS NOT DISTINCT
                (tenant_id, target_system_id, predictor, target_table, target_field, msg_class, msg_no)
        )""")
    op.execute("""
        CREATE TABLE load_learned_rules (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            target_system_id uuid,
            target_table text NOT NULL,
            target_field text NOT NULL,
            value_digest bytea NOT NULL,
            value_shown text,
            msg_class text NOT NULL DEFAULT '',
            msg_no text NOT NULL DEFAULT '',
            msg_text text,
            support bigint NOT NULL DEFAULT 0,
            contradicted bigint NOT NULL DEFAULT 0,
            status text NOT NULL DEFAULT 'active',
            first_match_id uuid,
            last_match_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_load_learned_rules_status CHECK (status IN ('active', 'withdrawn', 'dismissed')),
            CONSTRAINT uq_load_learned_rules UNIQUE NULLS NOT DISTINCT
                (tenant_id, target_system_id, target_table, target_field, value_digest, msg_class, msg_no)
        )""")
    op.execute("CREATE INDEX ix_load_learned_rules_active ON load_learned_rules (tenant_id, target_system_id, status)")
    op.execute("""
        CREATE TABLE load_predictor_stats (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            target_system_id uuid,
            predictor text NOT NULL,
            predicted bigint NOT NULL DEFAULT 0,
            confirmed bigint NOT NULL DEFAULT 0,
            matches integer NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_load_predictor_stats UNIQUE NULLS NOT DISTINCT (tenant_id, target_system_id, predictor)
        )""")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
