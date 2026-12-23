"""rule tuning: rule_precision, rule_demotions, rule_review_queue

Revision ID: 211
Revises: 210
Create Date: 2026-12-23

Phase 2 wave 2, part B (docs/phase2/W2-semantic-spec.md section 6.1).

* rule_precision: the measurement, one row per rule revision, rebuilt by the measure step.
* rule_demotions: current state and history; one live row (shadow, proposed, advisory) per rule.
* rule_review_queue: the active-learning sampler; one pending row per issue. The record key is read through the
  issue and is not copied.
* ix_record_issues_check_open: partial index for the queue's candidate read, built CONCURRENTLY.

Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

from alembic import op

from db.migration_lock import drop_invalid_index

revision: str = "211"
down_revision: str | None = "210"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("rule_precision", "rule_demotions", "rule_review_queue")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rule_precision (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            check_id text NOT NULL,
            rule_hash text NOT NULL DEFAULT '',
            revision integer,
            module text NOT NULL,
            is_current boolean NOT NULL DEFAULT false,
            "real" integer NOT NULL DEFAULT 0,
            reject integer NOT NULL DEFAULT 0,
            queue_real integer NOT NULL DEFAULT 0,
            real_eff integer NOT NULL DEFAULT 0,
            reject_eff integer NOT NULL DEFAULT 0,
            actors integer NOT NULL DEFAULT 0,
            "precision" numeric,
            wilson_low numeric,
            wilson_high numeric,
            open_undecided integer NOT NULL DEFAULT 0,
            ledger_seq_at bigint NOT NULL DEFAULT 0,
            computed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, check_id, rule_hash)
        )""")

    op.execute("""
        CREATE TABLE rule_demotions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            check_id text NOT NULL,
            rule_hash text NOT NULL DEFAULT '',
            module text NOT NULL,
            severity text,
            state text NOT NULL,
            restore_reason text,
            floor numeric,
            "precision" numeric,
            wilson_low numeric,
            wilson_high numeric,
            n_eff integer,
            actors integer,
            ledger_seq_at bigint,
            proposed_because text,
            hold_n integer,
            decided_by uuid,
            decided_by_label text,
            note text,
            notified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            ended_at timestamptz,
            CONSTRAINT ck_rule_demotions_state CHECK (state IN ('shadow', 'proposed', 'advisory', 'restored', 'dismissed')),
            CONSTRAINT ck_rule_demotions_restore CHECK (restore_reason IS NULL
                OR restore_reason IN ('rule_changed', 'precision_recovered', 'manual')),
            CONSTRAINT ck_rule_demotions_because CHECK (proposed_because IS NULL
                OR proposed_because IN ('critical', 'single_actor'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_rule_demotions_live ON rule_demotions (tenant_id, check_id) "
               "WHERE state IN ('shadow', 'proposed', 'advisory')")
    op.execute("CREATE INDEX ix_rule_demotions_state ON rule_demotions (tenant_id, state)")

    op.execute("""
        CREATE TABLE rule_review_queue (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            check_id text NOT NULL,
            rule_hash text NOT NULL DEFAULT '',
            module text NOT NULL,
            issue_id uuid NOT NULL REFERENCES record_issues(id) ON DELETE CASCADE,
            stratum text,
            reason text NOT NULL,
            priority numeric NOT NULL DEFAULT 0,
            order_key text NOT NULL,
            assigned_to uuid REFERENCES users(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'pending',
            decided_by uuid,
            decided_by_label text,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            decided_at timestamptz,
            CONSTRAINT ck_rule_review_queue_reason CHECK (reason IN ('unrated', 'near_floor', 'stratum', 'recheck')),
            CONSTRAINT ck_rule_review_queue_status CHECK (status IN ('pending', 'decided', 'confirmed_real',
                                                                      'skipped', 'expired'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_rule_review_queue_pending ON rule_review_queue (tenant_id, issue_id) "
               "WHERE status = 'pending'")
    op.execute("CREATE INDEX ix_rule_review_queue_assignee ON rule_review_queue "
               "(tenant_id, assigned_to, status, priority DESC)")
    op.execute("CREATE INDEX ix_rule_review_queue_rule ON rule_review_queue (tenant_id, check_id, status)")

    for t in _TABLES:
        _rls(t)

    with op.get_context().autocommit_block():
        drop_invalid_index("ix_record_issues_check_open")
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_record_issues_check_open "
                   "ON record_issues (tenant_id, check_id) WHERE status IN ('open', 'in_progress')")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_record_issues_check_open")
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
