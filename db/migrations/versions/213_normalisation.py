"""normalisation: description templates, the word list, and normalisation runs

Revision ID: 213
Revises: 212
Create Date: 2026-12-23

Phase 2 wave 2, part D (docs/phase2/W2-semantic-spec.md section 9.3).

* description_templates: governed like a rule (draft, in_review, active, retired); one active per scope.
* normalisation_terms: the word list. Seeded per existing tenant with the seven built-in material description
  abbreviations (standardisers.material_description) and the built-in unit words (standardisers.sap_uom), as
  origin = 'seed', status = 'active', so behaviour is unchanged on day one. New tenants are seeded by
  api/services/tenant_seed.py.
* normalisation_runs: the conformance summary of one cleaning run per version and object type.

Tenant-scoped, ENABLE + FORCE row-level security and the tenant policy.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "213"
down_revision: str | None = "212"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("description_templates", "normalisation_terms", "normalisation_runs")

# (governed phrase, approved abbreviation): standardisers.material_description
_ABBREVIATIONS = (
    ("stainless steel", "SS"),
    ("galvanised", "GALV"),
    ("zinc plated", "ZP"),
    ("grade", "GR"),
    ("diameter", "DIA"),
    ("millimetre", "MM"),
    ("kilogram", "KG"),
)

# (variant, internal code): standardisers.sap_uom
_UNITS = (
    ("each", "EA"), ("pcs", "EA"), ("piece", "EA"), ("unit", "EA"), ("ea", "EA"),
    ("kg", "KG"), ("kgs", "KG"), ("kilogram", "KG"),
    ("g", "G"), ("gram", "G"), ("grams", "G"),
    ("l", "L"), ("lt", "L"), ("ltr", "L"), ("litre", "L"), ("liter", "L"),
    ("ml", "ML"), ("millilitre", "ML"),
    ("m", "M"), ("metre", "M"), ("meter", "M"),
    ("m2", "M2"), ("sqm", "M2"), ("square metre", "M2"),
    ("m3", "M3"), ("cbm", "M3"), ("cubic metre", "M3"),
)


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def seed_tenant(conn, tenant_id: str) -> None:
    """Insert the built-in words for one tenant as active seed rows; safe to repeat. The policy needs the tenant
    setting, which is bound for this transaction."""
    rows = ",\n".join(
        [f"('abbreviation', {_q(p)}, {_q(p)}, {_q(a)})" for p, a in _ABBREVIATIONS]
        + [f"('unit', {_q(v)}, {_q(v)}, {_q(c)})" for v, c in _UNITS])
    conn.execute(sa.text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
    conn.execute(sa.text(f"""
        INSERT INTO normalisation_terms (tenant_id, kind, term, term_key, preferred, status, origin)
        SELECT CAST(:t AS uuid), v.kind, v.term, v.term_key, v.preferred, 'active', 'seed'
          FROM (VALUES {rows}) AS v(kind, term, term_key, preferred)
        ON CONFLICT DO NOTHING"""), {"t": tenant_id})


def upgrade() -> None:
    op.execute("""
        CREATE TABLE description_templates (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name text NOT NULL,
            material_type text NOT NULL DEFAULT '',
            material_group text,
            language text NOT NULL DEFAULT 'E',
            version integer NOT NULL DEFAULT 1,
            body jsonb NOT NULL DEFAULT '{}'::jsonb,
            state text NOT NULL DEFAULT 'draft',
            note text,
            created_by uuid,
            created_by_label text,
            approved_by uuid,
            approved_by_label text,
            approved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_description_templates_state CHECK (state IN ('draft', 'in_review', 'active', 'retired'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_description_templates_version ON description_templates "
               "(tenant_id, material_type, COALESCE(material_group, ''), language, version)")
    op.execute("CREATE UNIQUE INDEX uq_description_templates_active ON description_templates "
               "(tenant_id, material_type, COALESCE(material_group, ''), language) WHERE state = 'active'")

    op.execute("""
        CREATE TABLE normalisation_terms (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            kind text NOT NULL,
            language text NOT NULL DEFAULT 'E',
            material_type text NOT NULL DEFAULT '',
            term text NOT NULL,
            term_key text NOT NULL,
            preferred text,
            status text NOT NULL DEFAULT 'proposed',
            origin text NOT NULL DEFAULT 'steward',
            support integer NOT NULL DEFAULT 0,
            against integer NOT NULL DEFAULT 0,
            conflict boolean NOT NULL DEFAULT false,
            evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
            impact_n integer,
            impact_at timestamptz,
            proposed_by uuid,
            decided_by uuid,
            proposed_by_label text,
            decided_by_label text,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_normalisation_terms_kind CHECK (kind IN ('synonym', 'abbreviation', 'noun', 'unit', 'stopword')),
            CONSTRAINT ck_normalisation_terms_status CHECK (status IN ('proposed', 'active', 'rejected', 'retired')),
            CONSTRAINT ck_normalisation_terms_origin CHECK (origin IN ('seed', 'steward', 'learned'))
        )""")
    op.execute("CREATE UNIQUE INDEX uq_normalisation_terms_live ON normalisation_terms "
               "(tenant_id, kind, language, material_type, term_key, COALESCE(preferred, '')) "
               "WHERE status IN ('proposed', 'active')")
    op.execute("CREATE INDEX ix_normalisation_terms_status ON normalisation_terms (tenant_id, status, kind)")

    op.execute("""
        CREATE TABLE normalisation_runs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            version_id uuid NOT NULL,
            object_type text NOT NULL,
            summary jsonb NOT NULL DEFAULT '{}'::jsonb,
            learn_seq bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_normalisation_runs_version UNIQUE (tenant_id, version_id, object_type)
        )""")

    for t in _TABLES:
        _rls(t)

    conn = op.get_bind()
    for (tid,) in conn.execute(sa.text("SELECT id::text FROM tenants")).fetchall():
        seed_tenant(conn, tid)


def downgrade() -> None:
    for t in reversed(_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
