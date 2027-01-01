"""Move reconciliation (slice L8): before-images of the target, the per-record report, undo runs

Revision ID: 247
Revises: 246
Create Date: 2027-01-01

move_before_images: the target's rows a live move is about to write, read before the first live run touches
them (one entry per person on an effective-dated set, per record key on any other; an empty list means the
target held nothing there). The first image of a plan wins, so a resumed or retried run never stores the load's
own rows as the before state. move_recon_records: one row per record sent, joined with SF's answer and the
re-read. move_runs.kind gains 'undo': an undo is a new live run behind the same four-eyes gates.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "247"
down_revision: str | None = "246"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = {
    "move_before_images": """
        id bigserial PRIMARY KEY,
        tenant_id uuid NOT NULL REFERENCES tenants(id),
        plan_id uuid NOT NULL REFERENCES move_plans(id) ON DELETE CASCADE,
        run_id uuid REFERENCES move_runs(id) ON DELETE SET NULL,
        entity text NOT NULL,
        image_key text NOT NULL,
        rows jsonb NOT NULL DEFAULT '[]'::jsonb,
        taken_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (plan_id, entity, image_key)""",
    "move_recon_records": """
        id bigserial PRIMARY KEY,
        tenant_id uuid NOT NULL REFERENCES tenants(id),
        recon_id uuid NOT NULL REFERENCES move_reconciliations(id) ON DELETE CASCADE,
        entity text NOT NULL,
        record_key text NOT NULL,
        sf_key text NOT NULL,
        sent_status text,
        http_code int,
        message text,
        found boolean NOT NULL,
        diff_fields text[] NOT NULL DEFAULT '{}'""",
}


def upgrade() -> None:
    for name, cols in _TABLES.items():
        op.execute(f"CREATE TABLE IF NOT EXISTS {name} ({cols})")
        op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {name}")
        op.execute(f"""CREATE POLICY tenant_isolation ON {name}
            USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_move_recon_records_recon ON move_recon_records (recon_id, entity)")
    op.execute("ALTER TABLE move_reconciliations ADD COLUMN IF NOT EXISTS requested_by uuid")
    op.execute("ALTER TABLE move_runs DROP CONSTRAINT IF EXISTS move_runs_kind_check")
    op.execute("ALTER TABLE move_runs ADD CONSTRAINT move_runs_kind_check "
               "CHECK (kind IN ('load', 'retry', 'delta', 'undo'))")


def downgrade() -> None:
    op.execute("DELETE FROM move_runs WHERE kind = 'undo'")
    op.execute("ALTER TABLE move_runs DROP CONSTRAINT IF EXISTS move_runs_kind_check")
    op.execute("ALTER TABLE move_runs ADD CONSTRAINT move_runs_kind_check CHECK (kind IN ('load', 'retry', 'delta'))")
    op.execute("ALTER TABLE move_reconciliations DROP COLUMN IF EXISTS requested_by")
    for name in reversed(list(_TABLES)):
        op.execute(f"DROP TABLE IF EXISTS {name}")
