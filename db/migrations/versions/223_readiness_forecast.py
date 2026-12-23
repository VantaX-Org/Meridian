"""readiness forecast: stage plan, stage events, run stage stamp, daily readiness snapshots and forecasts

Revision ID: 223
Revises: 222
Create Date: 2026-12-23

Phase 2 wave 4, spine (docs/phase2/W4-programme-spec.md sections 6.3 and 6.5). Written as migration 231 in the
specification.

* wave_stage_plan: planned start, end, posting date and parallel load cap per stage of a wave.
* wave_stage_events: one row per stage change, filled by an AFTER UPDATE OF stage trigger on migration_waves. The
  migration writes one first row per existing wave as (NULL -> current stage, now()) so the current stage has a start.
* migration_runs.stage: stamped from the wave's stage by a BEFORE INSERT trigger when the run has a wave and no stage.
  Existing runs stay NULL. load_logs.stage is stamped the same way.
* readiness_snapshots, readiness_forecasts: one set per wave per day.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "223"
down_revision: str | None = "222"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("wave_stage_plan", "wave_stage_events", "readiness_snapshots", "readiness_forecasts")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE wave_stage_plan (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            stage text NOT NULL,
            planned_start timestamptz,
            planned_end timestamptz,
            posting_date date,
            parallel_loads integer NOT NULL DEFAULT 0,
            note text,
            updated_by uuid,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (wave_id, stage),
            CONSTRAINT ck_wave_stage_plan_stage CHECK (stage IN ('mock1', 'mock2', 'dress', 'cutover')),
            CONSTRAINT ck_wave_stage_plan_window CHECK (planned_end IS NULL OR planned_start IS NULL
                                                        OR planned_end > planned_start),
            CONSTRAINT ck_wave_stage_plan_parallel CHECK (parallel_loads >= 0)
        )""")
    op.execute("""
        CREATE TABLE wave_stage_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            from_stage text,
            to_stage text NOT NULL,
            changed_by uuid,
            changed_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_wave_stage_events_wave ON wave_stage_events (tenant_id, wave_id, changed_at)")
    # before row-level security is forced on the table, so the owner can write for every tenant
    op.execute("INSERT INTO wave_stage_events (tenant_id, wave_id, from_stage, to_stage, changed_at) "
               "SELECT tenant_id, id, NULL, stage, now() FROM migration_waves")

    op.execute("""
        CREATE TABLE readiness_snapshots (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            taken_on date NOT NULL,
            dimension text NOT NULL,
            ref text NOT NULL,
            module text,
            records bigint NOT NULL DEFAULT 0,
            ready bigint NOT NULL DEFAULT 0,
            open_rule bigint NOT NULL DEFAULT 0,
            open_decision bigint NOT NULL DEFAULT 0,
            open_load bigint NOT NULL DEFAULT 0,
            score numeric,
            run_id uuid,
            migration_run_id uuid,
            CONSTRAINT ck_readiness_snapshots_dimension CHECK (dimension IN ('object', 'org_unit', 'process')),
            CONSTRAINT uq_readiness_snapshots UNIQUE NULLS NOT DISTINCT (wave_id, taken_on, dimension, ref, module)
        )""")
    op.execute("CREATE INDEX ix_readiness_snapshots_wave ON readiness_snapshots (tenant_id, wave_id, taken_on DESC)")
    op.execute("""
        CREATE TABLE readiness_forecasts (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            wave_id uuid NOT NULL REFERENCES migration_waves(id) ON DELETE CASCADE,
            taken_on date NOT NULL,
            module text NOT NULL,
            status text NOT NULL,
            exit_p50 date,
            exit_early date,
            exit_late date,
            deadline date,
            deadline_stage text,
            required_per_week numeric,
            by_class jsonb NOT NULL DEFAULT '{}'::jsonb,
            confidence text NOT NULL DEFAULT 'none',
            reasons jsonb NOT NULL DEFAULT '[]'::jsonb,
            PRIMARY KEY (wave_id, taken_on, module),
            CONSTRAINT ck_readiness_forecasts_status CHECK (status IN
                ('ready', 'on_track', 'at_risk', 'will_miss', 'not_converging', 'no_history', 'no_deadline'))
        )""")
    for t in TABLES:
        _rls(t)

    op.execute("ALTER TABLE migration_runs ADD COLUMN IF NOT EXISTS stage text")

    op.execute("""
        CREATE OR REPLACE FUNCTION wave_stage_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.stage IS DISTINCT FROM OLD.stage THEN
                INSERT INTO wave_stage_events (tenant_id, wave_id, from_stage, to_stage)
                VALUES (NEW.tenant_id, NEW.id, OLD.stage, NEW.stage);
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS migration_waves_stage_event ON migration_waves")
    op.execute("CREATE TRIGGER migration_waves_stage_event AFTER UPDATE OF stage ON migration_waves "
               "FOR EACH ROW EXECUTE FUNCTION wave_stage_event()")
    # a wave created after this migration has its first stage recorded too
    op.execute("""
        CREATE OR REPLACE FUNCTION wave_stage_first_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO wave_stage_events (tenant_id, wave_id, from_stage, to_stage)
            VALUES (NEW.tenant_id, NEW.id, NULL, NEW.stage);
            RETURN NEW;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS migration_waves_first_stage ON migration_waves")
    op.execute("CREATE TRIGGER migration_waves_first_stage AFTER INSERT ON migration_waves "
               "FOR EACH ROW EXECUTE FUNCTION wave_stage_first_event()")

    op.execute("""
        CREATE OR REPLACE FUNCTION stamp_run_stage() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.stage IS NULL AND NEW.wave_id IS NOT NULL THEN
                SELECT stage INTO NEW.stage FROM migration_waves WHERE id = NEW.wave_id;
            END IF;
            RETURN NEW;
        END $$""")
    for t, trg in (("migration_runs", "migration_runs_stage"), ("load_logs", "load_logs_stage")):
        op.execute(f"DROP TRIGGER IF EXISTS {trg} ON {t}")
        op.execute(f"CREATE TRIGGER {trg} BEFORE INSERT ON {t} FOR EACH ROW EXECUTE FUNCTION stamp_run_stage()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS load_logs_stage ON load_logs")
    op.execute("DROP TRIGGER IF EXISTS migration_runs_stage ON migration_runs")
    op.execute("DROP TRIGGER IF EXISTS migration_waves_first_stage ON migration_waves")
    op.execute("DROP TRIGGER IF EXISTS migration_waves_stage_event ON migration_waves")
    for f in ("stamp_run_stage", "wave_stage_first_event", "wave_stage_event"):
        op.execute(f"DROP FUNCTION IF EXISTS {f}()")
    op.execute("ALTER TABLE migration_runs DROP COLUMN IF EXISTS stage")
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
