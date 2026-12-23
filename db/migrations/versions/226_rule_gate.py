"""precision gate: sample reviews of induced rules and the records a steward judged

Revision ID: 226
Revises: 225
Create Date: 2026-12-23

Phase 2 wave 5, spine (docs/phase2/W5-scale-aletheia-spec.md section 4.2). Written as migration 240 in the
specification. Both tables sit under forced row security (policy <table>_rls, as migration 071).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "226"
down_revision: str | None = "225"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("rule_gate_reviews", "rule_gate_samples")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rule_gate_reviews (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            source text NOT NULL,
            source_ref text NOT NULL,
            module text NOT NULL,
            rule_id text,
            rule_hash text NOT NULL,
            rule_body jsonb NOT NULL,
            version_id uuid,
            manifest_sha256 text,
            population bigint,
            hits bigint,
            sample_size integer NOT NULL DEFAULT 0,
            sample_seed text,
            census boolean NOT NULL DEFAULT false,
            strata jsonb,
            status text NOT NULL DEFAULT 'sampling',
            correct integer NOT NULL DEFAULT 0,
            wrong integer NOT NULL DEFAULT 0,
            unsure integer NOT NULL DEFAULT 0,
            "precision" numeric,
            precision_low numeric,
            thresholds jsonb NOT NULL DEFAULT '{}'::jsonb,
            reason text,
            intent_id uuid,
            created_by uuid,
            created_by_label text NOT NULL DEFAULT 'system',
            closed_by uuid,
            closed_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            CONSTRAINT ck_rule_gate_reviews_source
                CHECK (source IN ('learned','promotion','authored','lifecycle','pack','extractor')),
            CONSTRAINT ck_rule_gate_reviews_status
                CHECK (status IN ('sampling','open','passed','provisional','failed','revoked','grandfathered','error')),
            CONSTRAINT uq_rule_gate_reviews_candidate UNIQUE (tenant_id, source, source_ref, rule_hash)
        )""")
    op.execute("CREATE INDEX ix_rule_gate_reviews_status ON rule_gate_reviews (tenant_id, status, module)")
    op.execute("CREATE INDEX ix_rule_gate_reviews_rule ON rule_gate_reviews (tenant_id, rule_id) "
               "WHERE rule_id IS NOT NULL")
    op.execute("""
        CREATE TABLE rule_gate_samples (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            review_id uuid NOT NULL REFERENCES rule_gate_reviews(id) ON DELETE CASCADE,
            ordinal integer NOT NULL,
            grain text,
            record_key text,
            key_hash bytea NOT NULL,
            field_values jsonb,
            origin text NOT NULL DEFAULT 'sample',
            verdict text,
            note text,
            verdict_by uuid,
            verdict_by_label text,
            verdict_at timestamptz,
            CONSTRAINT ck_rule_gate_samples_origin CHECK (origin IN ('sample','intent_test','top_up')),
            CONSTRAINT ck_rule_gate_samples_verdict CHECK (verdict IS NULL OR verdict IN ('correct','wrong','unsure')),
            CONSTRAINT uq_rule_gate_samples_key UNIQUE (review_id, key_hash)
        )""")
    op.execute("CREATE INDEX ix_rule_gate_samples_review ON rule_gate_samples (tenant_id, review_id, ordinal)")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
