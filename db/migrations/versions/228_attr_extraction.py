"""attributes from text: extraction runs, review rows, the lexicon, uploaded text sources

Revision ID: 228
Revises: 227
Create Date: 2026-12-23

Phase 2 wave 5, spine (docs/phase2/W5-scale-aletheia-spec.md section 6.7). Written as migration 242 in the
specification. The proposals themselves are a Parquet artefact (attrs/<tenant>/<run>/proposals.parquet).

remediation_items.ck_remediation_items_source (migration 221) gains 'attribute_extraction': an accepted value
becomes a draft remediation item, so a second person approves it (section 6.8).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "228"
down_revision: str | None = "227"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("attr_extraction_runs", "attr_extractions", "attr_lexicon", "attr_sources")
_BEFORE = "proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated', 'dormant')"
_AFTER = ("proposal_source IN ('rule', 'steward', 'manual', 'cleaning', 'simulation', 'propagated', 'dormant', "
          "'attribute_extraction')")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE attr_extraction_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            version_id uuid NOT NULL,
            module text NOT NULL,
            status text NOT NULL DEFAULT 'queued',
            model_kind text,
            model_name text,
            counts jsonb NOT NULL DEFAULT '{}'::jsonb,
            object_key text,
            sha256 text,
            error text,
            requested_by uuid,
            requested_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CONSTRAINT ck_attr_extraction_runs_status CHECK (status IN ('queued','running','done','failed'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_attr_extraction_runs_active ON attr_extraction_runs (tenant_id, version_id, module) "
               "WHERE status IN ('queued','running')")
    op.execute("""
        CREATE TABLE attr_extractions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            run_id uuid NOT NULL REFERENCES attr_extraction_runs(id) ON DELETE CASCADE,
            module text NOT NULL,
            object_key text,
            key_hash bytea NOT NULL,
            target_kind text NOT NULL,
            target text NOT NULL,
            target_name text,
            value text,
            unit text,
            source text,
            language text,
            span_start integer,
            span_end integer,
            span_text text,
            context_text text,
            method text NOT NULL,
            confidence numeric,
            outcome text NOT NULL,
            existing_value text,
            status text NOT NULL DEFAULT 'open',
            corrected_value text,
            decided_by uuid,
            decided_by_label text,
            decided_at timestamptz,
            item_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_attr_extractions_target_kind CHECK (target_kind IN ('characteristic','field')),
            CONSTRAINT ck_attr_extractions_outcome
                CHECK (outcome IN ('review','conflict','ambiguous','unit_unknown','sample')),
            CONSTRAINT ck_attr_extractions_status
                CHECK (status IN ('open','accepted','corrected','rejected','superseded'))
        )""")
    op.execute("CREATE INDEX ix_attr_extractions_queue ON attr_extractions (tenant_id, module, status, target)")
    op.execute("CREATE INDEX ix_attr_extractions_run ON attr_extractions (tenant_id, run_id)")
    op.execute("""
        CREATE TABLE attr_lexicon (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            module text NOT NULL,
            target text NOT NULL,
            token text NOT NULL,
            value text NOT NULL,
            support bigint NOT NULL DEFAULT 0,
            confidence numeric NOT NULL,
            source text NOT NULL DEFAULT 'mined',
            enabled boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_attr_lexicon_source CHECK (source IN ('mined','steward')),
            CONSTRAINT uq_attr_lexicon_token UNIQUE (tenant_id, module, target, token)
        )""")
    op.execute("""
        CREATE TABLE attr_sources (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            module text NOT NULL,
            kind text NOT NULL DEFAULT 'upload',
            file_id uuid NOT NULL,
            label text,
            created_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_attr_sources_kind CHECK (kind IN ('upload'))
        )""")
    op.execute("CREATE INDEX ix_attr_sources_module ON attr_sources (tenant_id, module)")
    for t in TABLES:
        _rls(t)
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _AFTER)


def downgrade() -> None:
    op.drop_constraint("ck_remediation_items_source", "remediation_items", type_="check")
    op.execute("UPDATE remediation_items SET proposal_source = 'manual' WHERE proposal_source = 'attribute_extraction'")
    op.create_check_constraint("ck_remediation_items_source", "remediation_items", _BEFORE)
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
