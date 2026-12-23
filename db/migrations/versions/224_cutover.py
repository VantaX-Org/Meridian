"""cutover simulation: the runbook of a wave, timings per rehearsal, stored simulations

Revision ID: 224
Revises: 223
Create Date: 2026-12-23

Phase 2 wave 4, spine (docs/phase2/W4-programme-spec.md sections 7.1, 7.2 and 7.4). Written as migration 232 in the
specification.

A trigger refuses a depends_on that names a step of another wave. A cycle is refused by the service (it names the
steps), because a trigger cannot report a cycle in words.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "224"
down_revision: str | None = "223"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("cutover_steps", "cutover_step_runs", "cutover_simulations")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE cutover_steps (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            seq integer NOT NULL,
            name text NOT NULL,
            kind text NOT NULL,
            module text,
            owner_label text,
            depends_on uuid[] NOT NULL DEFAULT '{}',
            auto boolean NOT NULL DEFAULT false,
            fixed_minutes numeric,
            scales_with text NOT NULL DEFAULT 'none',
            in_window boolean NOT NULL DEFAULT true,
            removed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_cutover_steps_kind CHECK (kind IN
                ('extract', 'check', 'fix', 'analyse', 'export', 'load', 'reconcile', 'manual')),
            CONSTRAINT ck_cutover_steps_scales CHECK (scales_with IN ('none', 'records')),
            CONSTRAINT ck_cutover_steps_minutes CHECK (fixed_minutes IS NULL OR fixed_minutes >= 0),
            CONSTRAINT uq_cutover_steps_name UNIQUE (wave_id, name)
        )""")
    op.execute("CREATE INDEX ix_cutover_steps_wave ON cutover_steps (tenant_id, wave_id, seq)")
    op.execute("""
        CREATE OR REPLACE FUNCTION cutover_steps_same_wave() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF cardinality(NEW.depends_on) > 0 AND EXISTS (
                SELECT 1 FROM unnest(NEW.depends_on) d
                 WHERE NOT EXISTS (SELECT 1 FROM cutover_steps s WHERE s.id = d AND s.wave_id = NEW.wave_id)) THEN
                RAISE EXCEPTION 'a cutover step may depend only on steps of its own wave';
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS cutover_steps_same_wave ON cutover_steps")
    op.execute("CREATE TRIGGER cutover_steps_same_wave BEFORE INSERT OR UPDATE OF depends_on ON cutover_steps "
               "FOR EACH ROW EXECUTE FUNCTION cutover_steps_same_wave()")

    op.execute("""
        CREATE TABLE cutover_step_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            step_id uuid NOT NULL REFERENCES cutover_steps(id) ON DELETE CASCADE,
            stage text NOT NULL,
            source text NOT NULL,
            ref_kind text,
            ref_id text,
            started_at timestamptz NOT NULL,
            finished_at timestamptz,
            records bigint,
            ok boolean,
            note text,
            entered_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_cutover_step_runs_stage CHECK (stage IN ('mock1', 'mock2', 'dress', 'cutover')),
            CONSTRAINT ck_cutover_step_runs_source CHECK (source IN ('auto', 'manual', 'log')),
            CONSTRAINT ck_cutover_step_runs_times CHECK (finished_at IS NULL OR finished_at >= started_at),
            CONSTRAINT uq_cutover_step_runs UNIQUE NULLS NOT DISTINCT (step_id, stage, ref_kind, ref_id)
        )""")
    op.execute("CREATE INDEX ix_cutover_step_runs_step ON cutover_step_runs (tenant_id, step_id, started_at DESC)")
    op.execute("""
        CREATE TABLE cutover_simulations (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            basis_stage text,
            window_seconds bigint,
            duration_p50 bigint,
            duration_low bigint,
            duration_high bigint,
            verdict text NOT NULL,
            critical_path uuid[] NOT NULL DEFAULT '{}',
            steps jsonb NOT NULL DEFAULT '[]'::jsonb,
            volume jsonb NOT NULL DEFAULT '{}'::jsonb,
            overrides jsonb,
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_cutover_simulations_verdict CHECK (verdict IN
                ('fits', 'tight', 'over', 'no_window', 'incomplete'))
        )""")
    op.execute("CREATE INDEX ix_cutover_simulations_wave ON cutover_simulations (tenant_id, wave_id, created_at DESC)")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute("DROP FUNCTION IF EXISTS cutover_steps_same_wave()")
