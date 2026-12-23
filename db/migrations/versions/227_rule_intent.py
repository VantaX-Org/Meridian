"""intent check: a plain-language rule's reading in words and the real records that test it

Revision ID: 227
Revises: 226
Create Date: 2026-12-23

Phase 2 wave 5, spine (docs/phase2/W5-scale-aletheia-spec.md section 5.4). Written as migration 241 in the
specification. draft_id has no foreign key so the record outlives the draft.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "227"
down_revision: str | None = "226"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("rule_intent_checks", "rule_tests")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rule_intent_checks (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            draft_id uuid NOT NULL,
            module text NOT NULL,
            description text,
            paraphrase text,
            paraphrase_complete boolean,
            rule_body jsonb,
            rule_hash text NOT NULL,
            version_id uuid,
            status text NOT NULL DEFAULT 'building',
            gate_review_id uuid,
            created_by uuid,
            created_by_label text,
            approved_by uuid,
            approved_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            approved_at timestamptz,
            CONSTRAINT ck_rule_intent_checks_status
                CHECK (status IN ('building','open','approved','mismatch','stale','error')),
            CONSTRAINT uq_rule_intent_checks_draft UNIQUE (tenant_id, draft_id, rule_hash)
        )""")
    op.execute("""
        CREATE TABLE rule_tests (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            intent_id uuid NOT NULL REFERENCES rule_intent_checks(id) ON DELETE CASCADE,
            rule_id text,
            ordinal integer NOT NULL DEFAULT 0,
            kind text NOT NULL,
            grain text,
            record_key text,
            key_hash bytea NOT NULL,
            field_values jsonb,
            input_hash bytea,
            change_note text,
            actual text,
            expected text,
            answered_by uuid,
            answered_by_label text,
            answered_at timestamptz,
            CONSTRAINT ck_rule_tests_kind CHECK (kind IN ('real_fail','real_pass','out_of_scope','derived_fail')),
            CONSTRAINT ck_rule_tests_expected CHECK (expected IS NULL OR expected IN ('fail','pass','out_of_scope')),
            CONSTRAINT uq_rule_tests_key UNIQUE (intent_id, kind, key_hash)
        )""")
    op.execute("CREATE INDEX ix_rule_tests_rule ON rule_tests (tenant_id, rule_id) WHERE rule_id IS NOT NULL")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
