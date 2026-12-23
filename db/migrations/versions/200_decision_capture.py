"""decision capture: deferred triggers that fill the decision ledger

Revision ID: 200
Revises: 199
Create Date: 2026-12-23

Phase 2 wave 1, feature C (docs/phase2/W1-foundation-spec.md section 6.3). Two deferred constraint triggers append
ledger rows at commit, so no writer can forget and the order in which a writer updates the issue and inserts its
event does not matter:

* decision_capture_event on record_issue_events (status, decision_reopened, decision_carried)
* decision_capture_batch on remediation_batches (draft -> approved, approved -> draft)

Both functions are SECURITY DEFINER, never raise on missing data, and skip scopes that start with ``sandbox:``.
Rollback switch: ALTER TABLE ... DISABLE TRIGGER (spec section 13.2).
"""
from collections.abc import Sequence

from alembic import op

revision: str = "200"
down_revision: str | None = "199"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION ledger_key_hash(t uuid, s text, k text) RETURNS bytea
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT sha256((SELECT ledger_hash_key FROM tenants WHERE id = t)
                          || convert_to(s || E'\\x1f' || coalesce(k, ''), 'UTF8'))
        $$""")

    op.execute(r"""
        CREATE OR REPLACE FUNCTION decision_capture_event() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public AS $$
        DECLARE
            i record; f record; cur record;
            dec text; org text; why text; kh bytea; vsn uuid;
            jv jsonb := NULL; ih bytea := NULL; fs text[] := '{}'; rh text := NULL; rs text := NULL;
        BEGIN
            SELECT * INTO i FROM record_issues WHERE id = NEW.issue_id;
            IF NOT FOUND OR i.scope LIKE 'sandbox:%' THEN RETURN NULL; END IF;
            kh := ledger_key_hash(i.tenant_id, i.scope, i.record_key);
            SELECT * INTO cur FROM decision_current
             WHERE tenant_id = i.tenant_id AND scope = i.scope AND check_id = i.check_id AND key_hash = kh;

            IF NEW.action = 'status' THEN
                IF NEW.to_value = 'accepted' THEN
                    dec := CASE i.resolution WHEN 'false_positive' THEN 'reject' WHEN 'accepted_risk' THEN 'waive' END;
                    org := CASE WHEN coalesce(NEW.note, '') LIKE '[review]%' THEN 'review' ELSE 'steward' END;
                ELSIF NEW.from_value = 'accepted' AND NEW.to_value IS DISTINCT FROM 'accepted'
                      AND cur.decision IN ('reject', 'waive', 'reopen') THEN
                    dec := 'withdraw';
                    org := CASE WHEN NEW.note = 'Decision undone' THEN 'undo' ELSE 'steward' END;
                END IF;
            ELSIF NEW.action = 'decision_reopened' THEN
                dec := 'reopen'; org := 'input_changed';
            ELSIF NEW.action = 'decision_carried' THEN
                dec := CASE i.resolution WHEN 'false_positive' THEN 'reject' WHEN 'accepted_risk' THEN 'waive' END;
                org := 'carry';
            END IF;
            IF dec IS NULL THEN RETURN NULL; END IF;

            vsn := CASE WHEN NEW.action = 'decision_reopened' THEN NEW.version_id ELSE i.last_seen_version END;
            SELECT fr.field_values, fr.input_hash,
                   (SELECT coalesce(array_agg(k ORDER BY k COLLATE "C"), '{}')
                      FROM jsonb_object_keys(coalesce(fr.field_values, '{}'::jsonb)) k)
              INTO jv, ih, fs
              FROM finding_records fr
             WHERE fr.version_id = i.last_seen_version AND fr.check_id = i.check_id AND fr.record_key = i.record_key;
            SELECT details->>'rule_hash' INTO rh FROM findings
             WHERE version_id = i.last_seen_version AND check_id = i.check_id;
            SELECT metadata->>'rule_set' INTO rs FROM analysis_versions WHERE id = i.last_seen_version;
            why := CASE i.resolution WHEN 'false_positive' THEN 'false_positive'
                                     WHEN 'accepted_risk' THEN 'accepted_risk' END;
            IF dec = 'reopen' THEN why := 'input_changed'; END IF;

            INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, key_hash, field_set,
                   input_hash, snapshot_version_id, decision, origin, reason, note, judged_values, rule_hash, rule_set,
                   actor_user_id, actor_label, source_table, source_id, issue_id, decided_at)
            VALUES (i.tenant_id, i.scope, i.module, i.check_id, i.grain, i.record_key, kh, coalesce(fs, '{}'),
                    ih, vsn, dec, org, why, NEW.note, jv, rh, rs,
                    CASE WHEN org IN ('carry', 'input_changed') THEN NULL ELSE NEW.user_id END,
                    CASE WHEN org IN ('carry', 'input_changed') THEN 'system' ELSE coalesce(NEW.user_label, 'system') END,
                    'record_issue_events', NEW.id, i.id, coalesce(NEW.created_at, now()))
            ON CONFLICT (tenant_id, source_table, source_id, decision, origin) WHERE source_id IS NOT NULL DO NOTHING;
            RETURN NULL;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS decision_capture_event ON record_issue_events")
    op.execute("""
        CREATE CONSTRAINT TRIGGER decision_capture_event AFTER INSERT ON record_issue_events
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (NEW.action IN ('status', 'decision_reopened', 'decision_carried'))
        EXECUTE FUNCTION decision_capture_event()""")

    op.execute(r"""
        CREATE OR REPLACE FUNCTION decision_capture_batch() RETURNS trigger LANGUAGE plpgsql
        SECURITY DEFINER SET search_path = public AS $$
        BEGIN
            IF OLD.status = 'draft' AND NEW.status = 'approved' THEN
                INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, key_hash,
                       field_set, input_hash, snapshot_version_id, decision, origin, reason, field, value_before,
                       value_after, judged_values, rule_hash, rule_set, actor_user_id, actor_label, approver_user_id,
                       approver_label, source_table, source_id, issue_id, batch_id, decided_at)
                SELECT it.tenant_id, it.scope, it.module, it.check_id, it.grain, it.record_key,
                       ledger_key_hash(it.tenant_id, it.scope, it.record_key),
                       coalesce(x.fs, '{}'), x.ih, ri.last_seen_version,
                       CASE WHEN it.proposal_source IN ('steward', 'manual') THEN 'fix_value' ELSE 'accept' END,
                       'approval', it.proposal_source, it.field, it.current_value, it.proposed_value, x.jv,
                       (SELECT f.details->>'rule_hash' FROM findings f
                         WHERE f.version_id = ri.last_seen_version AND f.check_id = it.check_id),
                       (SELECT v.metadata->>'rule_set' FROM analysis_versions v WHERE v.id = ri.last_seen_version),
                       NEW.created_by, coalesce(NEW.created_by_label, 'system'), NEW.approved_by,
                       NEW.approved_by_label, 'remediation_items',
                       -- the item id, unless this item was approved before (sent back, approved again): a derived id,
                       -- so the unique index only refuses a repeat of the same capture
                       CASE WHEN EXISTS (SELECT 1 FROM decision_ledger x
                                          WHERE x.tenant_id = it.tenant_id AND x.source_table = 'remediation_items'
                                            AND x.source_id = it.id AND x.origin = 'approval')
                            THEN CAST(md5(it.id::text || coalesce(NEW.approved_at::text, now()::text)) AS uuid)
                            ELSE it.id END, it.issue_id, NEW.id,
                       coalesce(NEW.approved_at, now())
                  FROM remediation_items it
                  LEFT JOIN record_issues ri ON ri.id = it.issue_id
                  LEFT JOIN LATERAL (
                       SELECT fr.field_values AS jv, fr.input_hash AS ih,
                              (SELECT coalesce(array_agg(k ORDER BY k COLLATE "C"), '{}')
                                 FROM jsonb_object_keys(coalesce(fr.field_values, '{}'::jsonb)) k) AS fs
                         FROM finding_records fr
                        WHERE fr.version_id = ri.last_seen_version AND fr.check_id = it.check_id
                          AND fr.record_key = it.record_key) x ON true
                 WHERE it.batch_id = NEW.id AND it.scope NOT LIKE 'sandbox:%'
                   AND btrim(coalesce(it.proposed_value, '')) <> ''
                 ORDER BY it.id
                ON CONFLICT (tenant_id, source_table, source_id, decision, origin) WHERE source_id IS NOT NULL DO NOTHING;
            ELSIF OLD.status = 'approved' AND NEW.status = 'draft' THEN
                INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, key_hash,
                       field_set, input_hash, snapshot_version_id, decision, origin, reason, actor_user_id,
                       actor_label, source_table, source_id, issue_id, batch_id, decided_at)
                SELECT l.tenant_id, l.scope, l.module, l.check_id, l.grain, l.record_key, l.key_hash, l.field_set,
                       l.input_hash, l.snapshot_version_id, 'withdraw', 'steward', 'batch_sent_back',
                       OLD.approved_by, coalesce(OLD.approved_by_label, 'system'), 'remediation_items',
                       NULL, l.issue_id, NEW.id, now()
                  FROM decision_current dc
                  JOIN decision_ledger l ON l.id = dc.ledger_id
                 WHERE dc.tenant_id = NEW.tenant_id AND dc.decision IN ('accept', 'fix_value')
                   AND l.batch_id = NEW.id AND l.scope NOT LIKE 'sandbox:%'
                 ORDER BY l.ledger_seq;
            END IF;
            RETURN NULL;
        END $$""")
    op.execute("DROP TRIGGER IF EXISTS decision_capture_batch ON remediation_batches")
    op.execute("""
        CREATE CONSTRAINT TRIGGER decision_capture_batch AFTER UPDATE ON remediation_batches
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (OLD.status IS DISTINCT FROM NEW.status)
        EXECUTE FUNCTION decision_capture_batch()""")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS decision_capture_batch ON remediation_batches")
    op.execute("DROP TRIGGER IF EXISTS decision_capture_event ON record_issue_events")
    op.execute("DROP FUNCTION IF EXISTS decision_capture_batch()")
    op.execute("DROP FUNCTION IF EXISTS decision_capture_event()")
    op.execute("DROP FUNCTION IF EXISTS ledger_key_hash(uuid, text, text)")
