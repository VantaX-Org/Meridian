"""auto_cleanse_settings, auto_cleanse_runs and auto_cleanse_changes: unattended auto-cleanse

Revision ID: 196
Revises: 195
Create Date: 2026-12-09

Per-tenant opt-in for unattended cleansing (default off, with a confidence floor and a blast-radius cap), one row per
dry-run or applied run with its report, and one row per planned change holding the old and the new value: that row is
the rollback record. All three tables carry tenant_id under row level security.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "196"
down_revision: Union[str, None] = "195"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("auto_cleanse_settings", "auto_cleanse_runs", "auto_cleanse_changes")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE auto_cleanse_settings (
            tenant_id uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            min_lower_bound double precision NOT NULL DEFAULT 0.95 CHECK (min_lower_bound BETWEEN 0 AND 1),
            max_records integer NOT NULL DEFAULT 100 CHECK (max_records BETWEEN 1 AND 500),
            max_share double precision NOT NULL DEFAULT 0.05 CHECK (max_share > 0 AND max_share <= 1),
            updated_by text,
            updated_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("""
        CREATE TABLE auto_cleanse_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            batch_id uuid NOT NULL REFERENCES remediation_batches(id) ON DELETE CASCADE,
            kind text NOT NULL DEFAULT 'forward' CHECK (kind IN ('forward', 'rollback')),
            of_run_id uuid REFERENCES auto_cleanse_runs(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'dry_run'
                CHECK (status IN ('dry_run', 'queued', 'blocked', 'rolled_back')),
            report jsonb NOT NULL DEFAULT '{}',
            block_reason text,
            writeback_run_id uuid REFERENCES writeback_runs(id) ON DELETE SET NULL,
            created_by text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            applied_at timestamptz,
            applied_by text
        )""")
    op.execute("CREATE INDEX ix_auto_cleanse_runs_tenant ON auto_cleanse_runs (tenant_id, created_at)")
    op.execute("""
        CREATE TABLE auto_cleanse_changes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            run_id uuid NOT NULL REFERENCES auto_cleanse_runs(id) ON DELETE CASCADE,
            item_id uuid,
            system_id text NOT NULL,
            module text NOT NULL,
            record_key text NOT NULL,
            field text NOT NULL,
            old_value jsonb,
            new_value jsonb,
            confidence_low double precision
        )""")
    op.execute("CREATE INDEX ix_auto_cleanse_changes_run ON auto_cleanse_changes (tenant_id, run_id)")
    for t in _TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {t}_rls ON {t}")
        op.execute(f"CREATE POLICY {t}_rls ON {t} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
                   f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
