"""Carry-forward: a standing decision stays while the values it judged are unchanged (docs/phase2 section 7.3).

Runs inside ``run_checks`` right after ``record_issues.track`` for the newest run of a scope. All steps are set-based
SQL over ``decision_current`` joined to this version's ``finding_records`` on (check_id, record_key); the kinds are
classified once into a temp table. ``shadow`` counts and files ``shadow`` reviews and changes no issue; ``on`` acts.
The ledger rows of reapplied and reopened decisions are written by the capture trigger of migration 200 from the
events inserted here.
"""
from __future__ import annotations

import logging
import time

from sqlalchemy import text

from api.services import ledger

logger = logging.getLogger(__name__)

_SQL_CLASSIFY = """
    CREATE TEMP TABLE tmp_carry ON COMMIT DROP AS
    SELECT dc.ledger_id, dc.key_hash, dc.scope, dc.check_id, dc.record_key, dc.module, dc.grain, dc.decision,
           dc.input_hash AS d_hash, fr.input_hash AS f_hash, l.judged_values AS d_values, fr.field_values AS f_values,
           l.rule_hash AS d_rule, f.details->>'rule_hash' AS f_rule, l.actor_user_id AS actor_user_id,
           l.source_table AS l_source_table, l.source_id AS l_source_id, b.status AS batch_status,
           ri.id AS issue_id, ri.status AS issue_status, ri.assigned_to,
           CASE
             WHEN fr.input_hash IS NULL THEN 'unanchored'
             WHEN dc.input_hash IS NULL THEN 'anchor'
             WHEN dc.input_hash = fr.input_hash THEN
               CASE WHEN dc.decision IN ('reject', 'waive') AND ri.status IN ('open', 'in_progress')
                    THEN 'reapplied' ELSE 'carried' END
             WHEN dc.decision IN ('reject', 'waive') AND ri.status = 'accepted' THEN 'reopened'
             WHEN dc.decision IN ('accept', 'fix_value') AND b.status IN ('approved', 'awaiting_load')
                  THEN 'fix_overtaken'
             ELSE 'other'
           END AS kind
      FROM decision_current dc
      JOIN finding_records fr ON fr.version_id = CAST(:vid AS uuid) AND fr.check_id = dc.check_id
                             AND fr.record_key = dc.record_key
      JOIN decision_ledger l ON l.id = dc.ledger_id
      LEFT JOIN record_issues ri ON ri.tenant_id = dc.tenant_id AND ri.scope = dc.scope
                                AND ri.check_id = dc.check_id AND ri.record_key = dc.record_key
      LEFT JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
      LEFT JOIN remediation_batches b ON b.id = l.batch_id
     WHERE dc.tenant_id = CAST(:tid AS uuid) AND dc.scope = :scope
       AND dc.decision IN ('accept', 'fix_value', 'reject', 'waive')
"""

# fields whose two values differ; a change in masked fields only leaves the masked values equal on both sides
_CHANGED = """
    CASE WHEN ARRAY(SELECT k FROM (SELECT jsonb_object_keys(coalesce(c.d_values, '{}'::jsonb)) AS k
                                    UNION SELECT jsonb_object_keys(coalesce(c.f_values, '{}'::jsonb))) ks
                     WHERE c.d_values->>k IS DISTINCT FROM c.f_values->>k) = '{}'
         THEN ARRAY['(masked field)']
         ELSE ARRAY(SELECT k FROM (SELECT jsonb_object_keys(coalesce(c.d_values, '{}'::jsonb)) AS k
                                    UNION SELECT jsonb_object_keys(coalesce(c.f_values, '{}'::jsonb))) ks
                     WHERE c.d_values->>k IS DISTINCT FROM c.f_values->>k ORDER BY k COLLATE "C") END
"""

_NOTE = "The judged values changed since this was signed off"


def _newest(session, tenant_id: str, version_id: str, scope: str) -> bool:
    n = session.execute(text("""
        SELECT id::text FROM analysis_versions
         WHERE tenant_id = CAST(:t AS uuid) AND COALESCE(metadata->>'system_id', 'upload') = :scope
           AND status NOT IN ('failed', 'extracted', 'partial') ORDER BY run_at DESC LIMIT 1"""),
        {"t": str(tenant_id), "scope": scope.removeprefix("sandbox:")}).scalar()
    return not n or n == str(version_id)


def carry_forward(session, tenant_id: str, version_id: str, scope: str, mode: str) -> dict:
    """Classify every standing decision whose record fails in this run; in ``on`` mode act on the result."""
    if mode == "off" or scope.startswith("sandbox:"):
        return {"skipped": "off" if mode == "off" else "sandbox"}
    if not _newest(session, tenant_id, version_id, scope):
        return {"skipped": "not the newest run"}
    t0 = time.perf_counter()
    p = {"tid": str(tenant_id), "vid": str(version_id), "scope": scope}
    on = mode == "on"
    session.execute(text("DROP TABLE IF EXISTS tmp_carry"))
    session.execute(text(_SQL_CLASSIFY), p)
    session.execute(text("CREATE INDEX ON tmp_carry (kind)"))
    counts = dict(session.execute(text("SELECT kind, count(*) FROM tmp_carry GROUP BY kind")).fetchall())
    rule_changed = session.execute(text(
        "SELECT count(*) FROM tmp_carry WHERE kind IN ('carried', 'reapplied') "
        "AND d_rule IS NOT NULL AND f_rule IS NOT NULL AND d_rule <> f_rule")).scalar() or 0
    out = {"mode": mode, "considered": sum(counts.values()), "carried": counts.get("carried", 0),
           "reapplied": counts.get("reapplied", 0), "reopened": counts.get("reopened", 0),
           "fix_overtaken": counts.get("fix_overtaken", 0), "anchored": counts.get("anchor", 0),
           "unanchored": counts.get("unanchored", 0), "rule_changed": rule_changed}
    touched: list[str] = []
    notify: dict[str, int] = {}

    if on:
        # Anchor: trust on first use. Repeat the decision with the first run's input hash.
        session.execute(text("""
            INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, key_hash, field_set,
                   input_hash, snapshot_version_id, decision, origin, reason, note, value_before, value_after, field,
                   judged_values, rule_hash, rule_set, actor_user_id, actor_label, approver_user_id, approver_label,
                   source_table, issue_id, batch_id, decided_at, supersedes)
            SELECT l.tenant_id, l.scope, l.module, l.check_id, l.grain, l.record_key, l.key_hash,
                   ARRAY(SELECT k FROM jsonb_object_keys(coalesce(c.f_values, '{}'::jsonb)) k ORDER BY k COLLATE "C"),
                   c.f_hash, CAST(:vid AS uuid), l.decision, 'anchor', l.reason, NULL, l.value_before, l.value_after,
                   l.field, c.f_values, c.f_rule, (SELECT v.metadata->>'rule_set' FROM analysis_versions v
                                                    WHERE v.id = CAST(:vid AS uuid)),
                   l.actor_user_id, l.actor_label, l.approver_user_id, l.approver_label, 'carry_forward',
                   l.issue_id, l.batch_id, l.decided_at, l.id
              FROM tmp_carry c JOIN decision_ledger l ON l.id = c.ledger_id WHERE c.kind = 'anchor'
             ORDER BY l.ledger_seq"""), p)

        # Reapplied: it had been resolved and came back with the same values.
        n = session.execute(text("""
            WITH hit AS (
                UPDATE record_issues ri
                   SET status = 'accepted', resolved_at = now(), updated_at = now(), resolved_version = NULL,
                       resolution = CASE c.decision WHEN 'reject' THEN 'false_positive' ELSE 'accepted_risk' END,
                       steward_verdict = CASE c.decision WHEN 'reject' THEN 'false_positive' ELSE 'real' END
                  FROM tmp_carry c
                 WHERE c.kind = 'reapplied' AND ri.id = c.issue_id AND ri.status IN ('open', 'in_progress')
                RETURNING ri.id, c.issue_status)
            INSERT INTO record_issue_events (tenant_id, issue_id, action, from_value, to_value, version_id, user_label)
            SELECT CAST(:tid AS uuid), id, 'decision_carried', issue_status, 'accepted', CAST(:vid AS uuid), 'system'
              FROM hit RETURNING issue_id"""), p).fetchall()
        touched += [str(r[0]) for r in n]

        # Reopened: the judged values changed since the sign-off.
        n = session.execute(text("""
            WITH hit AS (
                UPDATE record_issues ri
                   SET status = 'open', resolution = NULL, resolved_version = NULL, resolved_at = NULL,
                       reopened_count = ri.reopened_count + 1, updated_at = now(),
                       sla_started_at = NULL, sla_state = NULL, sla_notified = '{}', ack_due_at = NULL,
                       ack_risk_at = NULL, due_at = NULL, risk_at = NULL, acknowledged_at = NULL,
                       sla_paused_at = NULL, snoozed_until = NULL, snooze_reason = NULL,
                       assigned_at = CASE WHEN ri.assigned_to IS NULL THEN NULL ELSE now() END
                  FROM tmp_carry c
                 WHERE c.kind = 'reopened' AND ri.id = c.issue_id AND ri.status = 'accepted'
                RETURNING ri.id)
            INSERT INTO record_issue_events (tenant_id, issue_id, action, from_value, to_value, note, version_id,
                                             user_label)
            SELECT CAST(:tid AS uuid), id, 'decision_reopened', 'accepted', 'open', :note, CAST(:vid AS uuid),
                   'system' FROM hit RETURNING issue_id"""), {**p, "note": _NOTE}).fetchall()
        touched += [str(r[0]) for r in n]

    # Reviews: one per decision whose values changed. ``shadow`` files them as shadow and touches nothing else.
    status = "open" if on else "shadow"
    where = "c.kind IN ('reopened', 'fix_overtaken')"
    if on:  # a live review of the same decision (a source edit, or last run's shadow) becomes this one
        session.execute(text(f"""
            UPDATE decision_reviews r
               SET kind = 'input_changed', status = 'open', version_id = CAST(:vid AS uuid),
                   before_values = c.d_values, after_values = c.f_values, changed_fields = {_CHANGED},
                   issue_id = coalesce(c.issue_id, r.issue_id), updated_at = now()
              FROM tmp_carry c
             WHERE {where} AND r.tenant_id = CAST(:tid AS uuid) AND r.ledger_id = c.ledger_id
               AND r.status IN ('open', 'shadow')"""), p)
    rows = session.execute(text(f"""
        INSERT INTO decision_reviews (tenant_id, ledger_id, scope, module, check_id, grain, record_key, key_hash, kind,
               status, version_id, before_values, after_values, changed_fields, issue_id, item_id, assigned_to)
        SELECT CAST(:tid AS uuid), c.ledger_id, c.scope, c.module, c.check_id, c.grain, c.record_key, c.key_hash,
               'input_changed', :status, CAST(:vid AS uuid), c.d_values, c.f_values, {_CHANGED}, c.issue_id,
               CASE WHEN c.kind = 'fix_overtaken' AND c.l_source_table = 'remediation_items' THEN c.l_source_id END,
               (SELECT u.id FROM users u WHERE u.id = coalesce(c.assigned_to, c.actor_user_id))
          FROM tmp_carry c WHERE {where}
        ON CONFLICT (tenant_id, ledger_id) WHERE status IN ('open', 'shadow') DO NOTHING
        RETURNING assigned_to"""), {**p, "status": status}).fetchall()
    if on:
        for (who,) in rows:
            if who:
                notify[str(who)] = notify.get(str(who), 0) + 1

    if touched:
        from api.services import worklist
        worklist.refresh_issues(session, tenant_id, touched)
    for who, n in notify.items():
        from api.services.notifications import create_notification_sync
        create_notification_sync(str(tenant_id), who, "decision_review", "Decisions to review",
                                 f"{n} signed-off decision(s) need a second look: the values they judged changed.",
                                 "/work/queues?review=input_changed", session)

    seq = ledger.head(session, tenant_id)["last_seq"]
    out["duration_s"] = round(time.perf_counter() - t0, 3)
    session.execute(text("""
        INSERT INTO carry_forward_runs (tenant_id, version_id, scope, mode, ledger_seq_at, considered, carried,
               reapplied, reopened, anchored, unanchored, rule_changed, duration_s)
        VALUES (CAST(:tid AS uuid), CAST(:vid AS uuid), :scope, :mode, :seq, :considered, :carried, :reapplied,
                :reopened, :anchored, :unanchored, :rule_changed, :duration_s)
        ON CONFLICT (tenant_id, version_id) DO UPDATE SET scope = EXCLUDED.scope, mode = EXCLUDED.mode,
               ledger_seq_at = EXCLUDED.ledger_seq_at, considered = EXCLUDED.considered, carried = EXCLUDED.carried,
               reapplied = EXCLUDED.reapplied, reopened = EXCLUDED.reopened, anchored = EXCLUDED.anchored,
               unanchored = EXCLUDED.unanchored, rule_changed = EXCLUDED.rule_changed,
               duration_s = EXCLUDED.duration_s, created_at = now()"""),
        {**p, "mode": mode, "seq": seq, **{k: out[k] for k in ("considered", "carried", "reapplied", "reopened",
                                                                 "anchored", "unanchored", "rule_changed",
                                                                 "duration_s")}})
    if on:
        ledger.anchor(session, tenant_id)
    return out


def summary(session, tenant_id: str, version_id: str) -> dict | None:
    r = session.execute(text("""
        SELECT mode, considered, carried, reapplied, reopened, anchored, unanchored, rule_changed, ledger_seq_at
          FROM carry_forward_runs WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid)"""),
        {"t": str(tenant_id), "v": str(version_id)}).fetchone()
    return dict(r._mapping) if r else None
