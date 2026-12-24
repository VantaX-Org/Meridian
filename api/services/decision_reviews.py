"""Decision reviews: the one queue for decisions that need a second look (migration 198, docs/phase2 section 7.5).

Carry-forward files ``input_changed`` reviews (the judged values changed since the sign-off) and the source edit guard
files ``source_edit`` ones (the record was edited in SAP). Sync sessions that carry the tenant's RLS context.
"""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import text


_RESOLUTION = {"reject": ("false_positive", "false_positive"), "waive": ("accepted_risk", "real")}
_ACTIONS = ("confirm", "revise", "dismiss")


def open_review(session, tenant_id: str, ledger_id: str, kind: str, version_id: str, *, status: str = "open",
                before: dict | None = None, after: dict | None = None, changed_fields: list[str] | None = None,
                timing: str | None = None, match: str | None = None, changed_by: str | None = None,
                changed_tcode: str | None = None, changed_at: datetime | None = None,
                change_number: str | None = None, change_count: int | None = None,
                judged_field_changed: bool | None = None) -> str | None:
    """The review id, or None when a live review (open or shadow) already covers the decision."""
    row = session.execute(text("""
        INSERT INTO decision_reviews (tenant_id, ledger_id, scope, module, check_id, grain, record_key, key_hash, kind,
               status, version_id, before_values, after_values, changed_fields, timing, match, changed_by,
               changed_tcode, changed_at, change_number, change_count, judged_field_changed, issue_id, assigned_to)
        SELECT l.tenant_id, l.id, l.scope, l.module, l.check_id, l.grain, l.record_key, l.key_hash, :kind, :status,
               CAST(:vid AS uuid), CAST(:before AS jsonb), CAST(:after AS jsonb), CAST(:fields AS text[]), :timing,
               :match, :by, :tcode, :at, :cn, :cc, :jfc, l.issue_id,
               (SELECT u.id FROM users u WHERE u.id = coalesce(
                    (SELECT ri.assigned_to FROM record_issues ri WHERE ri.id = l.issue_id), l.actor_user_id))
          FROM decision_ledger l WHERE l.id = CAST(:lid AS uuid) AND l.tenant_id = CAST(:tid AS uuid)
        ON CONFLICT (tenant_id, ledger_id) WHERE status IN ('open', 'shadow') DO NOTHING
        RETURNING id::text"""),
        {"tid": str(tenant_id), "lid": str(ledger_id), "kind": kind, "status": status, "vid": str(version_id),
         "before": json.dumps(before) if before is not None else None,
         "after": json.dumps(after) if after is not None else None,
         "fields": "{" + ",".join('"' + f.replace('"', '\\"') + '"' for f in (changed_fields or [])) + "}",
         "timing": timing, "match": match, "by": changed_by, "tcode": changed_tcode, "at": changed_at,
         "cn": change_number, "cc": change_count, "jfc": judged_field_changed}).fetchone()
    return row[0] if row else None


def _review(r) -> dict:
    d = dict(r._mapping)
    for k in ("id", "version_id", "issue_id"):
        d[k] = str(d[k]) if d.get(k) else None
    for k in ("decided_at", "changed_at", "created_at"):
        d[k] = d[k].isoformat() if d.get(k) else None
    d["changed_fields"] = list(d.get("changed_fields") or [])
    return d


_SELECT = """
    SELECT r.id, r.kind, r.status, r.module, r.check_id, f.details->>'message' AS rule_message, r.grain, r.record_key,
           l.decision, l.decided_at, l.actor_label AS decided_by, r.before_values, r.after_values, r.changed_fields,
           r.timing, r.match, r.changed_by, r.changed_tcode, r.changed_at, r.change_count, r.judged_field_changed, r.version_id, r.issue_id,
           r.created_at
      FROM decision_reviews r
      JOIN decision_ledger l ON l.id = r.ledger_id
      LEFT JOIN findings f ON f.version_id = r.version_id AND f.check_id = r.check_id
"""


def list_reviews(session, tenant_id: str, *, kind=None, status="open", module=None, assignee=None, judged=None,
                 limit: int = 50, after: str | None = None) -> dict:
    """Newest first. ``assignee`` is a user id (the ``mine`` filter); ``after`` the id of the last row of the page."""
    p = {"t": str(tenant_id), "k": kind, "s": status, "m": module, "a": assignee, "after": after, "j": judged,
         "lim": max(1, min(int(limit), 500))}
    where = """r.tenant_id = CAST(:t AS uuid) AND (CAST(:k AS text) IS NULL OR r.kind = :k)
               AND (CAST(:s AS text) IS NULL OR r.status = :s) AND (CAST(:m AS text) IS NULL OR r.module = :m)
               AND (CAST(:a AS text) IS NULL OR r.assigned_to = CAST(:a AS uuid))
               AND (CAST(:j AS boolean) IS NULL OR r.judged_field_changed = CAST(:j AS boolean))"""
    total = session.execute(text(f"SELECT count(*) FROM decision_reviews r WHERE {where}"), p).scalar() or 0
    rows = session.execute(text(f"""{_SELECT} WHERE {where}
           AND (CAST(:after AS text) IS NULL OR (r.created_at, r.id) < (SELECT created_at, id FROM decision_reviews
                                                                          WHERE id = CAST(:after AS uuid)))
         ORDER BY r.created_at DESC, r.id DESC LIMIT :lim"""), p).fetchall()
    items = [_review(r) for r in rows]
    return {"items": items, "next": items[-1]["id"] if len(items) == p["lim"] else None, "total": total}


def summary(session, tenant_id: str, user_id: str | None) -> dict:
    """Open by kind, mine, shadow, oldest."""
    r = session.execute(text("""
        SELECT count(*) FILTER (WHERE status = 'open' AND kind = 'input_changed'),
               count(*) FILTER (WHERE status = 'open' AND kind = 'source_edit'),
               count(*) FILTER (WHERE status = 'open' AND CAST(:u AS text) IS NOT NULL
                                  AND assigned_to = CAST(:u AS uuid)),
               count(*) FILTER (WHERE status = 'shadow'), min(created_at) FILTER (WHERE status = 'open')
          FROM decision_reviews WHERE tenant_id = CAST(:t AS uuid)"""),
        {"t": str(tenant_id), "u": user_id}).fetchone()
    return {"open": {"input_changed": r[0], "source_edit": r[1]}, "mine": r[2], "shadow": r[3],
            "oldest_at": r[4].isoformat() if r[4] else None}


def _actor(actor) -> tuple[str | None, str]:
    """(user id, label) of a dict, an object with user_id and label/email, or None."""
    if actor is None:
        return None, "system"
    g = (lambda k: actor.get(k)) if isinstance(actor, dict) else (lambda k: getattr(actor, k, None))
    return g("user_id"), g("label") or g("email") or "system"


def _skip(skipped: list, rid: str, why: str) -> None:
    skipped.append({"id": str(rid), "reason": why})


def resolve(session, tenant_id: str, ids: list[str], action: str, note: str, actor) -> dict:
    """confirm, revise or dismiss each review. Permission (``approve``) is the route's check; a blank note on
    ``confirm`` is refused here too. Parts that cannot be applied come back in ``skipped``."""
    from api.services import worklist

    if action not in _ACTIONS:
        raise ValueError("action must be confirm, revise or dismiss")
    note = (note or "").strip()
    if action == "confirm" and not note:
        raise ValueError("a note is required to confirm")
    uid, label = _actor(actor)
    t = str(tenant_id)
    updated = 0
    skipped: list[dict] = []
    touched: list[str] = []
    for rid in dict.fromkeys(str(i) for i in ids):
        r = session.execute(text("""
            SELECT r.id, r.kind, r.status, r.issue_id, r.ledger_id, r.version_id, l.decision, l.batch_id,
                   l.source_table, l.source_id
              FROM decision_reviews r JOIN decision_ledger l ON l.id = r.ledger_id
             WHERE r.id = CAST(:i AS uuid) AND r.tenant_id = CAST(:t AS uuid) FOR UPDATE OF r"""),
            {"i": rid, "t": t}).fetchone()
        if r is None:
            _skip(skipped, rid, "not found")
            continue
        if r.status != "open":
            _skip(skipped, rid, f"already {r.status}")
            continue
        if action == "dismiss" and r.kind != "source_edit":
            _skip(skipped, rid, "only a source edit can be dismissed")
            continue
        new_status = {"confirm": "confirmed", "revise": "revised", "dismiss": "dismissed"}[action]
        if r.kind == "input_changed" and action in ("confirm", "revise"):
            err = _apply_decision(session, t, r, action, note, uid, label)
            if err:
                _skip(skipped, rid, err)
                continue
            if r.issue_id:
                touched.append(str(r.issue_id))
        session.execute(text("""
            UPDATE decision_reviews SET status = :s, resolved_by = CAST(:u AS uuid), resolved_by_label = :l,
                   resolution_note = :n, resolved_at = now(), updated_at = now() WHERE id = CAST(:i AS uuid)"""),
            {"s": new_status, "u": uid, "l": label, "n": note or None, "i": rid})
        updated += 1
    if touched:
        worklist.refresh_issues(session, t, touched)
    return {"updated": updated, "skipped": skipped}


def _apply_decision(session, t: str, r, action: str, note: str, uid, label: str) -> str | None:
    """Confirm: sign the decision off again on the new values. Revise: withdraw it. A rejected or waived decision
    goes through its issue and a status event (the capture trigger writes the ledger row); an accepted or fixed one
    has no issue state to move, so its row is written here. Returns a reason when it cannot be applied."""
    p = {"t": t, "i": str(r.issue_id) if r.issue_id else None, "u": uid, "l": label}
    if r.decision in _RESOLUTION:
        if not r.issue_id:
            return "the issue no longer exists"
        issue = session.execute(text("SELECT status FROM record_issues WHERE id = CAST(:i AS uuid)"), p).fetchone()
        if issue is None:
            return "the issue no longer exists"
        res, verdict = _RESOLUTION[r.decision]
        if action == "confirm":
            if issue.status == "accepted":
                return None  # signed off again meanwhile
            session.execute(text("""
                UPDATE record_issues SET status = 'accepted', resolution = :res, steward_verdict = :v,
                       resolved_at = now(), updated_at = now() WHERE id = CAST(:i AS uuid)"""),
                {**p, "res": res, "v": verdict})
            frm, to = issue.status, "accepted"
        else:
            session.execute(text("""
                UPDATE record_issues SET status = 'open', resolution = NULL, resolved_at = NULL,
                       steward_verdict = NULL, updated_at = now()
                 WHERE id = CAST(:i AS uuid) AND status <> 'open'"""), p)
            # from 'accepted' so the capture trigger sees a withdrawn sign-off even when carry-forward had
            # already reopened the issue
            frm, to = "accepted", "open"
        session.execute(text("""
            INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, from_value, to_value,
                   note, version_id)
            VALUES (CAST(:t AS uuid), CAST(:i AS uuid), CAST(:u AS uuid), :l, 'status', :f, :to, :n,
                    CAST(:v AS uuid))"""),
            {**p, "f": frm, "to": to, "v": str(r.version_id), "n": f"[review] {note}".strip()})
        return None
    # accept / fix_value: one ledger row written directly, from the new finding record when confirming
    session.execute(text("""
        INSERT INTO decision_ledger (tenant_id, scope, module, check_id, grain, record_key, key_hash, field_set,
               input_hash, snapshot_version_id, decision, origin, reason, note, value_before, value_after, field,
               judged_values, rule_hash, rule_set, actor_user_id, actor_label, approver_user_id, approver_label,
               source_table, source_id, issue_id, batch_id, decided_at)
        SELECT l.tenant_id, l.scope, l.module, l.check_id, l.grain, l.record_key, l.key_hash,
               CASE WHEN :confirm THEN coalesce(x.fs, l.field_set) ELSE l.field_set END,
               CASE WHEN :confirm THEN x.ih END, CASE WHEN :confirm THEN CAST(:v AS uuid) ELSE l.snapshot_version_id END,
               CASE WHEN :confirm THEN l.decision ELSE 'withdraw' END, 'review', l.reason, :n,
               l.value_before, l.value_after, l.field, CASE WHEN :confirm THEN x.jv ELSE l.judged_values END,
               l.rule_hash, l.rule_set, CAST(:u AS uuid), :l, l.approver_user_id, l.approver_label,
               'decision_reviews', CAST(:rid AS uuid), l.issue_id, l.batch_id, now()
          FROM decision_ledger l
          LEFT JOIN LATERAL (SELECT fr.field_values AS jv, fr.input_hash AS ih,
                                    (SELECT coalesce(array_agg(k ORDER BY k COLLATE "C"), '{}')
                                       FROM jsonb_object_keys(coalesce(fr.field_values, '{}'::jsonb)) k) AS fs
                               FROM finding_records fr
                              WHERE fr.version_id = CAST(:v AS uuid) AND fr.check_id = l.check_id
                                AND fr.record_key = l.record_key) x ON true
         WHERE l.id = CAST(:lid AS uuid)"""),
        {"confirm": action == "confirm", "v": str(r.version_id), "n": note or None, "u": uid, "l": label,
         "rid": str(r.id), "lid": str(r.ledger_id)})
    return None
