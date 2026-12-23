"""signed evidence packs: per-tenant Ed25519 signing keys, write-once packs, verifications, signed certificates

Revision ID: 225
Revises: 224
Create Date: 2026-12-23

Phase 2 wave 4, spine (docs/phase2/W4-programme-spec.md sections 8.5 and 8.6). Written as migration 233 in the
specification.

* signing_keys: only retired_at may change, once; DELETE only under app.snapshot_purge = 'on' (tenant purge).
* evidence_packs: write-once through snapshot_write_once() (migration 196): UPDATE and TRUNCATE refused, DELETE only
  under app.snapshot_purge = 'on'. No foreign key to a run or export: a pack outlives a deleted run.
* evidence_verifications: appended by the nightly task and the verify endpoint.
* wave_certificates gains signature, key_id and key_fingerprint.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "225"
down_revision: str | None = "224"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("signing_keys", "evidence_packs", "evidence_verifications")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid) "
               f"WITH CHECK (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE signing_keys (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            purpose text NOT NULL DEFAULT 'evidence',
            algorithm text NOT NULL DEFAULT 'ed25519',
            public_key bytea NOT NULL,
            fingerprint text NOT NULL,
            private_key_enc bytea NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by_label text,
            retired_at timestamptz,
            CONSTRAINT ck_signing_keys_purpose CHECK (purpose IN ('evidence')),
            CONSTRAINT ck_signing_keys_algorithm CHECK (algorithm IN ('ed25519')),
            CONSTRAINT ck_signing_keys_public_len CHECK (octet_length(public_key) = 32)
        )""")
    op.execute("CREATE UNIQUE INDEX uq_signing_keys_active ON signing_keys (tenant_id, purpose) "
               "WHERE retired_at IS NULL")
    op.execute("""
        CREATE OR REPLACE FUNCTION signing_keys_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                IF current_setting('app.snapshot_purge', true) = 'on' THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'signing_keys rows are never deleted';
            END IF;
            IF OLD.retired_at IS NULL AND NEW.retired_at IS NOT NULL
               AND ROW(NEW.id, NEW.tenant_id, NEW.purpose, NEW.algorithm, NEW.public_key, NEW.fingerprint,
                       NEW.private_key_enc, NEW.created_at, NEW.created_by_label)
                   IS NOT DISTINCT FROM
                   ROW(OLD.id, OLD.tenant_id, OLD.purpose, OLD.algorithm, OLD.public_key, OLD.fingerprint,
                       OLD.private_key_enc, OLD.created_at, OLD.created_by_label) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'signing_keys allows only setting retired_at, once';
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS signing_keys_guard ON signing_keys")
    op.execute("CREATE TRIGGER signing_keys_guard BEFORE UPDATE OR DELETE ON signing_keys "
               "FOR EACH ROW EXECUTE FUNCTION signing_keys_guard()")

    op.execute("""
        CREATE TABLE evidence_packs (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            edition text NOT NULL,
            run_id uuid NOT NULL,
            export_id uuid NOT NULL,
            wave_id uuid,
            stage text,
            reconciliation_id uuid,
            supersedes uuid,
            manifest jsonb NOT NULL,
            manifest_sha256 text NOT NULL,
            signature bytea NOT NULL,
            key_id uuid NOT NULL,
            key_fingerprint text NOT NULL,
            ledger_through_seq bigint,
            ledger_through_hash text,
            audit_seq bigint,
            attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
            totals_agree boolean,
            built_by_label text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_evidence_packs_edition CHECK (edition IN ('handover', 'landed')),
            CONSTRAINT ck_evidence_packs_signature CHECK (octet_length(signature) = 64),
            CONSTRAINT uq_evidence_packs_export UNIQUE NULLS NOT DISTINCT (export_id, edition, reconciliation_id)
        )""")
    op.execute("CREATE INDEX ix_evidence_packs_wave ON evidence_packs (tenant_id, wave_id, created_at DESC)")
    op.execute("DROP TRIGGER IF EXISTS evidence_packs_write_once ON evidence_packs")
    op.execute("CREATE TRIGGER evidence_packs_write_once BEFORE UPDATE OR DELETE ON evidence_packs "
               "FOR EACH ROW EXECUTE FUNCTION snapshot_write_once()")
    op.execute("DROP TRIGGER IF EXISTS evidence_packs_no_truncate ON evidence_packs")
    op.execute("CREATE TRIGGER evidence_packs_no_truncate BEFORE TRUNCATE ON evidence_packs "
               "FOR EACH STATEMENT EXECUTE FUNCTION snapshot_write_once()")

    op.execute("""
        CREATE TABLE evidence_verifications (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            pack_id uuid NOT NULL,
            ok boolean NOT NULL,
            detail jsonb NOT NULL DEFAULT '{}'::jsonb,
            checked_at timestamptz NOT NULL DEFAULT now()
        )""")
    op.execute("CREATE INDEX ix_evidence_verifications_pack ON evidence_verifications "
               "(tenant_id, pack_id, checked_at DESC)")
    for t in TABLES:
        _rls(t)

    op.execute("ALTER TABLE wave_certificates ADD COLUMN IF NOT EXISTS signature bytea")
    op.execute("ALTER TABLE wave_certificates ADD COLUMN IF NOT EXISTS key_id uuid")
    op.execute("ALTER TABLE wave_certificates ADD COLUMN IF NOT EXISTS key_fingerprint text")


def downgrade() -> None:
    for c in ("key_fingerprint", "key_id", "signature"):
        op.execute(f"ALTER TABLE wave_certificates DROP COLUMN IF EXISTS {c}")
    op.execute("DROP TABLE IF EXISTS evidence_verifications")
    # the write-once guard refuses a DELETE, but DROP TABLE is not a row delete
    op.execute("DROP TABLE IF EXISTS evidence_packs")
    op.execute("DROP TABLE IF EXISTS signing_keys")
    op.execute("DROP FUNCTION IF EXISTS signing_keys_guard()")
