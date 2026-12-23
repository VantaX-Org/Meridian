"""decision ledger: an append-only, hash-chained record of every steward decision

Revision ID: 197
Revises: 196
Create Date: 2026-12-23

Phase 2 wave 1, feature C (docs/phase2/W1-foundation-spec.md section 6). Built line for line on migration 175.

* tenants.ledger_hash_key: 32 random bytes per tenant, the key of key_hash and of the keyed input hash. Independent
  of jwt_secret, so rotating the JWT secret does not reopen every decision. Never rotated.
* finding_records.input_hash: the keyed digest of the values a rule judged (api/services/ledger_carry.py).
* decision_ledger: append-only. A BEFORE INSERT trigger numbers the row per tenant (ledger_seq), links it to the one
  before (prev_hash) and hashes it (row_hash). key_hash identifies the record without its key, so a subject erasure
  can null record_key and the payload (note, value_before, value_after, judged_values) and the row still verifies:
  the row hash covers payload_hash, not the payload, and leaves record_key out.
* ledger_chain_head: the last seq and hash per tenant, read-only for the app role.
* decision_current: the projection, one row per (scope, check_id, key_hash), rebuilt from the ledger at any time.

Capture triggers on record_issue_events and remediation_batches are migration 200 (lane B).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, BYTEA, JSONB, UUID

revision: str = "197"
down_revision: str | None = "196"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GENESIS = "0" * 64
_TABLES = ("decision_ledger", "ledger_chain_head", "decision_current")
_PAYLOAD = ("note", "value_before", "value_after", "judged_values", "record_key")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
    op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN IF NOT EXISTS ledger_hash_key bytea "
               "DEFAULT decode(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 'hex')")
    op.execute("UPDATE tenants SET ledger_hash_key = decode(replace(gen_random_uuid()::text "
               "|| gen_random_uuid()::text, '-', ''), 'hex') WHERE ledger_hash_key IS NULL")
    op.execute("ALTER TABLE tenants ALTER COLUMN ledger_hash_key SET NOT NULL")
    op.execute("ALTER TABLE finding_records ADD COLUMN IF NOT EXISTS input_hash bytea")

    op.create_table(
        "decision_ledger",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ledger_seq", sa.BigInteger(), nullable=False),
        sa.Column("prev_hash", sa.Text(), nullable=False),
        sa.Column("row_hash", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("check_id", sa.Text(), nullable=False),
        sa.Column("grain", sa.Text(), nullable=True),
        sa.Column("record_key", sa.Text(), nullable=True),
        sa.Column("key_hash", BYTEA, nullable=False),
        sa.Column("field_set", ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("input_hash", BYTEA, nullable=True),
        sa.Column("snapshot_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("value_before", sa.Text(), nullable=True),
        sa.Column("value_after", sa.Text(), nullable=True),
        sa.Column("field", sa.Text(), nullable=True),
        sa.Column("judged_values", JSONB, nullable=True),
        sa.Column("rule_hash", sa.Text(), nullable=True),
        sa.Column("rule_set", sa.Text(), nullable=True),
        sa.Column("actor_user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("actor_label", sa.Text(), nullable=False),
        sa.Column("approver_user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("approver_label", sa.Text(), nullable=True),
        sa.Column("source_table", sa.Text(), nullable=False),
        sa.Column("source_id", UUID(as_uuid=True), nullable=True),
        sa.Column("issue_id", UUID(as_uuid=True), nullable=True),
        sa.Column("batch_id", UUID(as_uuid=True), nullable=True),
        sa.Column("supersedes", UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("decision IN ('accept', 'fix_value', 'reject', 'waive', 'withdraw', 'reopen')",
                           name="ck_decision_ledger_decision"),
        sa.CheckConstraint("origin IN ('steward', 'approval', 'carry', 'input_changed', 'review', 'undo', "
                           "'backfill', 'anchor')", name="ck_decision_ledger_origin"),
        sa.UniqueConstraint("tenant_id", "ledger_seq", name="uq_decision_ledger_seq"),
    )
    op.execute("CREATE INDEX ix_decision_ledger_key ON decision_ledger "
               "(tenant_id, scope, check_id, key_hash, ledger_seq DESC)")
    op.create_index("ix_decision_ledger_module", "decision_ledger", ["tenant_id", "module", "decided_at"])
    op.execute("CREATE UNIQUE INDEX uq_decision_ledger_source ON decision_ledger "
               "(tenant_id, source_table, source_id, decision, origin) WHERE source_id IS NOT NULL")

    op.create_table(
        "ledger_chain_head",
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("last_seq", sa.BigInteger(), nullable=False),
        sa.Column("last_hash", sa.Text(), nullable=False),
    )
    op.create_table(
        "decision_current",
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("scope", sa.Text(), primary_key=True),
        sa.Column("check_id", sa.Text(), primary_key=True),
        sa.Column("key_hash", BYTEA, primary_key=True),
        sa.Column("record_key", sa.Text(), nullable=True),
        sa.Column("module", sa.Text(), nullable=False),
        sa.Column("grain", sa.Text(), nullable=True),
        sa.Column("ledger_id", UUID(as_uuid=True), nullable=False),
        sa.Column("ledger_seq", sa.BigInteger(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("input_hash", BYTEA, nullable=True),
        sa.Column("snapshot_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("issue_id", UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("actor_label", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_decision_current_active", "decision_current", ["tenant_id", "scope", "decision"])
    for t in _TABLES:
        _rls(t)

    # The chain trigger runs as the table owner (SECURITY DEFINER): the app role only reads the head, so it can
    # neither move the head nor skip the trigger.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meridian_app') THEN
                REVOKE ALL ON ledger_chain_head FROM meridian_app;
                GRANT SELECT ON ledger_chain_head TO meridian_app;
            END IF;
        END $$""")

    op.execute(r"""
        CREATE OR REPLACE FUNCTION ledger_payload_hash(n text, vb text, va text, jv jsonb) RETURNS text
        LANGUAGE sql IMMUTABLE AS $$
            SELECT encode(sha256(convert_to(jsonb_build_object('note', n, 'value_before', vb, 'value_after', va,
                                                               'judged_values', jv)::text, 'UTF8')), 'hex')
        $$""")
    # Every column except the payload (note, value_before, value_after, judged_values), record_key, row_hash and
    # created_at; payload_hash stands for the payload. NULL becomes a marker no column holds.
    op.execute(r"""
        CREATE OR REPLACE FUNCTION ledger_row_hash(r decision_ledger) RETURNS text LANGUAGE sql IMMUTABLE AS $$
            SELECT encode(sha256(convert_to(concat_ws(E'\x1f',
                coalesce(r.prev_hash, '\N'), r.ledger_seq::text, r.id::text, r.tenant_id::text, r.scope, r.module,
                r.check_id, coalesce(r.grain, '\N'), encode(r.key_hash, 'hex'),
                coalesce(array_to_string(r.field_set, E'\x1e'), '\N'),
                coalesce(encode(r.input_hash, 'hex'), '\N'), coalesce(r.snapshot_version_id::text, '\N'),
                r.decision, r.origin, coalesce(r.reason, '\N'), coalesce(r.field, '\N'),
                coalesce(r.rule_hash, '\N'), coalesce(r.rule_set, '\N'),
                coalesce(r.actor_user_id::text, '\N'), r.actor_label,
                coalesce(r.approver_user_id::text, '\N'), coalesce(r.approver_label, '\N'),
                r.source_table, coalesce(r.source_id::text, '\N'), coalesce(r.issue_id::text, '\N'),
                coalesce(r.batch_id::text, '\N'), coalesce(r.supersedes::text, '\N'),
                (extract(epoch FROM r.decided_at) * 1000000)::bigint::text,
                r.payload_hash), 'UTF8')), 'hex')
        $$""")

    op.execute(f"""
        CREATE OR REPLACE FUNCTION decision_ledger_chain() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public AS $$
        DECLARE h ledger_chain_head%ROWTYPE; k bytea; cur uuid;
        BEGIN
            SELECT ledger_hash_key INTO k FROM tenants WHERE id = NEW.tenant_id;
            NEW.key_hash := sha256(k || convert_to(NEW.scope || E'\\x1f' || coalesce(NEW.record_key, ''), 'UTF8'));
            INSERT INTO ledger_chain_head VALUES (NEW.tenant_id, 0, '{GENESIS}') ON CONFLICT (tenant_id) DO NOTHING;
            SELECT * INTO h FROM ledger_chain_head WHERE tenant_id = NEW.tenant_id FOR UPDATE;
            NEW.ledger_seq := h.last_seq + 1;
            NEW.prev_hash := h.last_hash;
            IF NEW.supersedes IS NULL THEN
                SELECT ledger_id INTO cur FROM decision_current
                 WHERE tenant_id = NEW.tenant_id AND scope = NEW.scope AND check_id = NEW.check_id
                   AND key_hash = NEW.key_hash;
                NEW.supersedes := cur;
            END IF;
            NEW.payload_hash := ledger_payload_hash(NEW.note, NEW.value_before, NEW.value_after, NEW.judged_values);
            NEW.row_hash := ledger_row_hash(NEW);
            UPDATE ledger_chain_head SET last_seq = NEW.ledger_seq, last_hash = NEW.row_hash
             WHERE tenant_id = NEW.tenant_id;
            RETURN NEW;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_chain ON decision_ledger")
    op.execute("CREATE TRIGGER decision_ledger_chain BEFORE INSERT ON decision_ledger "
               "FOR EACH ROW EXECUTE FUNCTION decision_ledger_chain()")

    # An anchor row repeats a decision with its input hash: it moves only the hash columns of the projection.
    op.execute("""
        CREATE OR REPLACE FUNCTION decision_ledger_project() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public AS $$
        BEGIN
            IF NEW.origin = 'anchor' THEN
                UPDATE decision_current SET input_hash = NEW.input_hash,
                       snapshot_version_id = NEW.snapshot_version_id, ledger_id = NEW.id, ledger_seq = NEW.ledger_seq
                 WHERE tenant_id = NEW.tenant_id AND scope = NEW.scope AND check_id = NEW.check_id
                   AND key_hash = NEW.key_hash;
                IF FOUND THEN RETURN NEW; END IF;
            END IF;
            INSERT INTO decision_current (tenant_id, scope, check_id, key_hash, record_key, module, grain, ledger_id,
                   ledger_seq, decision, origin, reason, input_hash, snapshot_version_id, issue_id, actor_user_id,
                   actor_label, decided_at)
            VALUES (NEW.tenant_id, NEW.scope, NEW.check_id, NEW.key_hash, NEW.record_key, NEW.module, NEW.grain,
                    NEW.id, NEW.ledger_seq, NEW.decision, NEW.origin, NEW.reason, NEW.input_hash,
                    NEW.snapshot_version_id, NEW.issue_id, NEW.actor_user_id, NEW.actor_label, NEW.decided_at)
            ON CONFLICT (tenant_id, scope, check_id, key_hash) DO UPDATE SET
                record_key = EXCLUDED.record_key, module = EXCLUDED.module, grain = EXCLUDED.grain,
                ledger_id = EXCLUDED.ledger_id, ledger_seq = EXCLUDED.ledger_seq, decision = EXCLUDED.decision,
                origin = EXCLUDED.origin, reason = EXCLUDED.reason, input_hash = EXCLUDED.input_hash,
                snapshot_version_id = EXCLUDED.snapshot_version_id, issue_id = EXCLUDED.issue_id,
                actor_user_id = EXCLUDED.actor_user_id, actor_label = EXCLUDED.actor_label,
                decided_at = EXCLUDED.decided_at;
            RETURN NEW;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_project ON decision_ledger")
    op.execute("CREATE TRIGGER decision_ledger_project AFTER INSERT ON decision_ledger "
               "FOR EACH ROW EXECUTE FUNCTION decision_ledger_project()")

    # UPDATE, DELETE and TRUNCATE are refused. The one exception is a subject erasure
    # (api/services/subject_requests sets app.subject_erasure = 'on'): it may null the key and the payload.
    op.execute("""
        CREATE OR REPLACE FUNCTION decision_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            -- the rows go with their tenant (ON DELETE CASCADE): by then the tenants row is already gone
            IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM tenants WHERE id = OLD.tenant_id) THEN
                RETURN OLD;
            END IF;
            -- a tenant purge (api/routes/retention._purge_tenant) removes the whole ledger of the tenant
            IF TG_OP = 'DELETE' AND current_setting('app.ledger_purge', true) = 'on' THEN
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE' THEN
                IF current_setting('app.subject_erasure', true) = 'on'
                   AND NEW.record_key IS NULL AND NEW.note IS NULL AND NEW.value_before IS NULL
                   AND NEW.value_after IS NULL AND NEW.judged_values IS NULL
                   AND to_jsonb(NEW) - 'record_key' - 'note' - 'value_before' - 'value_after' - 'judged_values'
                       = to_jsonb(OLD) - 'record_key' - 'note' - 'value_before' - 'value_after' - 'judged_values' THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'decision_ledger is append-only (% refused)', TG_OP;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_guard ON decision_ledger")
    op.execute("CREATE TRIGGER decision_ledger_guard BEFORE UPDATE OR DELETE ON decision_ledger "
               "FOR EACH ROW EXECUTE FUNCTION decision_ledger_guard()")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_no_truncate ON decision_ledger")
    op.execute("CREATE TRIGGER decision_ledger_no_truncate BEFORE TRUNCATE ON decision_ledger "
               "FOR EACH STATEMENT EXECUTE FUNCTION decision_ledger_guard()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_no_truncate ON decision_ledger")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_guard ON decision_ledger")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_project ON decision_ledger")
    op.execute("DROP TRIGGER IF EXISTS decision_ledger_chain ON decision_ledger")
    op.execute("DROP FUNCTION IF EXISTS decision_ledger_guard()")
    op.execute("DROP FUNCTION IF EXISTS decision_ledger_project()")
    op.execute("DROP FUNCTION IF EXISTS decision_ledger_chain()")
    op.execute("DROP FUNCTION IF EXISTS ledger_row_hash(decision_ledger)")
    op.execute("DROP FUNCTION IF EXISTS ledger_payload_hash(text, text, text, jsonb)")
    op.execute("DROP TABLE IF EXISTS decision_current")
    op.execute("DROP TABLE IF EXISTS decision_ledger")
    op.execute("DROP TABLE IF EXISTS ledger_chain_head")
    op.execute("ALTER TABLE finding_records DROP COLUMN IF EXISTS input_hash")
    op.execute("ALTER TABLE tenants DROP COLUMN IF EXISTS ledger_hash_key")
