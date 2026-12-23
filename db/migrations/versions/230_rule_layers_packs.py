"""rule layers (region, country), pack export and import history, pack signing and trusted keys

Revision ID: 230
Revises: 229
Create Date: 2026-12-23

Phase 2 wave 5, spine (docs/phase2/W5-scale-aletheia-spec.md section 8.2). Written as migration 244 in the
specification. pack_signing_keys is separate from W4's signing_keys: that table's purpose check admits only
'evidence', and a pack key is exported as a public key a peer tenant must trust out of band.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "230"
down_revision: str | None = "229"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("rule_layers", "rule_layer_entries", "rule_pack_exports", "rule_pack_imports", "pack_signing_keys",
          "pack_trusted_keys")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE rule_layers (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            kind text NOT NULL,
            code text NOT NULL,
            name text NOT NULL,
            countries text[] NOT NULL DEFAULT '{}',
            created_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_rule_layers_kind CHECK (kind IN ('region','country')),
            CONSTRAINT uq_rule_layers_code UNIQUE (tenant_id, kind, code)
        )""")
    op.execute("""
        CREATE TABLE rule_layer_entries (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            layer_id uuid NOT NULL REFERENCES rule_layers(id) ON DELETE CASCADE,
            rule_id text NOT NULL,
            action text NOT NULL,
            severity text,
            body jsonb,
            note text,
            origin_pack text,
            origin_version text,
            origin_hash text,
            updated_by uuid,
            updated_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_rule_layer_entries_action CHECK (action IN ('disable','severity','body')),
            CONSTRAINT uq_rule_layer_entries UNIQUE (tenant_id, layer_id, rule_id)
        )""")
    op.execute("CREATE INDEX ix_rule_layer_entries_rule ON rule_layer_entries (tenant_id, rule_id)")
    op.execute("""
        CREATE TABLE rule_pack_exports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            pack_id text NOT NULL,
            pack_version text NOT NULL,
            name text,
            layers text[] NOT NULL DEFAULT '{}',
            counts jsonb NOT NULL DEFAULT '{}'::jsonb,
            guard jsonb NOT NULL DEFAULT '{}'::jsonb,
            sha256 text NOT NULL,
            key_id text,
            object_key text,
            created_by_label text,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_rule_pack_exports_pack ON rule_pack_exports (tenant_id, pack_id, created_at DESC)")
    op.execute("""
        CREATE TABLE rule_pack_imports (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            pack_id text NOT NULL,
            pack_version text NOT NULL,
            name text,
            sha256 text NOT NULL,
            signer text NOT NULL DEFAULT 'none',
            key_id text,
            verified boolean NOT NULL DEFAULT false,
            diff jsonb NOT NULL DEFAULT '{}'::jsonb,
            applied jsonb NOT NULL DEFAULT '{}'::jsonb,
            imported_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_rule_pack_imports_signer CHECK (signer IN ('vendor','tenant','none')),
            CONSTRAINT uq_rule_pack_imports UNIQUE (tenant_id, pack_id, pack_version, sha256)
        )""")
    op.execute("""
        CREATE TABLE pack_signing_keys (
            tenant_id uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
            key_id text NOT NULL,
            public_key text NOT NULL,
            private_key_enc text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("""
        CREATE TABLE pack_trusted_keys (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            key_id text NOT NULL,
            public_key text NOT NULL,
            label text NOT NULL,
            added_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_pack_trusted_keys UNIQUE (tenant_id, key_id)
        )""")
    for t in TABLES:
        _rls(t)


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
