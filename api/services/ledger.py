"""Decision ledger service (migration 197, 200): append-only, hash-chained record of steward decisions.

Rows are written by the database: the capture triggers of migration 200 (steward decisions, batch approvals), the
chain trigger of migration 197 (numbering and hashes) and, from this module, ``backfill`` and carry-forward anchors.
This module reads the ledger, verifies it, anchors its head in the audit chain and erases a data subject's payload.
Sessions are sync and carry the tenant's RLS context; routes call through ``AsyncSession.run_sync``.
docs/phase2/W1-foundation-spec.md section 6.
"""
from __future__ import annotations

import csv
import hmac
import io
import json
from hashlib import sha256
from typing import Iterator

from sqlalchemy import text

ACTIVE = ("accept", "fix_value", "reject", "waive")

# What a caller may see of a row. The input hash is never returned, only whether the row has one (anchored).
_PUBLIC = ("ledger_seq AS seq, decision, origin, reason, module, check_id, grain, record_key, field_set, field, "
           "value_before, value_after, note, input_hash IS NOT NULL AS anchored, snapshot_version_id, rule_hash, "
           "actor_label, approver_label, decided_at, row_hash, scope")


def _row(r) -> dict:
    d = dict(r._mapping)
    d["decided_at"] = d["decided_at"].isoformat() if d.get("decided_at") else None
    d["snapshot_version_id"] = str(d["snapshot_version_id"]) if d.get("snapshot_version_id") else None
    d["field_set"] = list(d.get("field_set") or [])
    return d


def tenant_key(session, tenant_id: str) -> bytes:
    k = session.execute(text("SELECT ledger_hash_key FROM tenants WHERE id = CAST(:t AS uuid)"),
                        {"t": str(tenant_id)}).scalar()
    if k is None:
        raise LookupError("tenant has no ledger key")
    return bytes(k)


def keyed(key: bytes, digest: bytes) -> bytes:
    """HMAC-SHA256(key, digest)."""
    return hmac.digest(key, digest, "sha256")  # the one-shot C path: 400,000 rows cost about a second


def _anchor_row(session, t: dict):
    return session.execute(text(
        "SELECT (after_json->>'through_seq')::bigint, created_at FROM audit_log "
        "WHERE tenant_id = CAST(:t AS uuid) AND action = 'ledger.anchor' ORDER BY chain_seq DESC LIMIT 1"), t).fetchone()


def head(session, tenant_id: str) -> dict:
    """last_seq, last_hash, anchored_seq, anchored_at."""
    t = {"t": str(tenant_id)}
    h = session.execute(text("SELECT last_seq, last_hash FROM ledger_chain_head WHERE tenant_id = CAST(:t AS uuid)"),
                        t).fetchone()
    a = _anchor_row(session, t)
    return {"last_seq": int(h[0]) if h else 0, "last_hash": h[1] if h else "0" * 64,
            "anchored_seq": int(a[0]) if a else None, "anchored_at": a[1].isoformat() if a else None}


def anchor(session, tenant_id: str, actor=None) -> int | None:
    """Write the ledger head into the audit chain. The anchored seq, or None when nothing was added since the last."""
    from api.services.purge import write_audit_row

    h = head(session, tenant_id)
    if not h["last_seq"] or (h["anchored_seq"] or 0) >= h["last_seq"]:
        return None
    write_audit_row(session, str(tenant_id), actor, "ledger.anchor", "decision_ledger", str(h["last_seq"]),
                    {"through_seq": h["last_seq"], "through_hash": h["last_hash"],
                     "rows_since_last_anchor": h["last_seq"] - (h["anchored_seq"] or 0)})
    return h["last_seq"]


def verify(session, tenant_id: str) -> dict:
    """Recompute every row hash, walk the links from genesis to the head, and check every anchor in audit_log."""
    from api.services.audit_chain import check_chain

    t = {"t": str(tenant_id)}
    # an erasure nulls the payload and keeps payload_hash, so such a row still verifies; it is counted
    rows = [dict(r._mapping) for r in session.execute(text(
        "SELECT l.ledger_seq AS chain_seq, l.prev_hash, l.row_hash, "
        "ledger_row_hash(l) = l.row_hash AND (l.payload_hash = ledger_payload_hash(l.note, l.value_before, "
        "l.value_after, l.judged_values) OR (l.note IS NULL AND l.value_before IS NULL AND l.value_after IS NULL "
        "AND l.judged_values IS NULL)) AS hash_ok, "
        "l.note IS NULL AND l.value_before IS NULL AND l.value_after IS NULL AND l.judged_values IS NULL "
        "AND l.payload_hash <> ledger_payload_hash(NULL, NULL, NULL, NULL) AS erased "
        "FROM decision_ledger l WHERE l.tenant_id = CAST(:t AS uuid) ORDER BY l.ledger_seq"), t)]
    h = session.execute(text("SELECT last_seq, last_hash FROM ledger_chain_head WHERE tenant_id = CAST(:t AS uuid)"),
                        t).fetchone()
    out = check_chain(rows, {"last_seq": h[0], "last_hash": h[1]} if h else None, [])
    if h is None and rows:
        out["ok"] = False
        out["errors"].append("the ledger has rows but no chain head")
    anchors = session.execute(text(
        "SELECT (after_json->>'through_seq')::bigint, after_json->>'through_hash' FROM audit_log "
        "WHERE tenant_id = CAST(:t AS uuid) AND action = 'ledger.anchor'"), t).fetchall()
    by_seq = {r["chain_seq"]: r["row_hash"] for r in rows}
    for seq, digest in anchors:
        if by_seq.get(seq) != digest:
            out["errors"].append(f"anchor of ledger row {seq} does not match the ledger")
            out["ok"] = False
    out["anchors_checked"] = len(anchors)
    out["payloads_erased"] = sum(1 for r in rows if r["erased"])
    return out


def list_rows(session, tenant_id: str, *, module=None, check_id=None, record_key=None, decision=None,
              actor=None, after_seq: int | None = None, limit: int = 100) -> list[dict]:
    """Newest first. ``after_seq`` is the cursor: rows with a lower seq than it."""
    return [_row(r) for r in session.execute(text(f"""
        SELECT {_PUBLIC} FROM decision_ledger
         WHERE tenant_id = CAST(:t AS uuid)
           AND (CAST(:m AS text) IS NULL OR module = :m) AND (CAST(:c AS text) IS NULL OR check_id = :c)
           AND (CAST(:k AS text) IS NULL OR record_key = :k) AND (CAST(:d AS text) IS NULL OR decision = :d)
           AND (CAST(:a AS text) IS NULL OR actor_label ILIKE :a)
           AND (CAST(:s AS bigint) IS NULL OR ledger_seq < :s)
         ORDER BY ledger_seq DESC LIMIT :lim"""),
        {"t": str(tenant_id), "m": module, "c": check_id, "k": record_key, "d": decision,
         "a": f"%{actor}%" if actor else None, "s": after_seq, "lim": max(1, min(int(limit), 500))})]


def trail(session, tenant_id: str, scope: str | None, module: str, record_key: str) -> list[dict]:
    """Every ledger row of one record, oldest first. Without a scope, every scope that holds the record."""
    return [_row(r) for r in session.execute(text(f"""
        SELECT {_PUBLIC} FROM decision_ledger
         WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND record_key = :k
           AND (CAST(:sc AS text) IS NULL OR scope = :sc)
         ORDER BY ledger_seq"""), {"t": str(tenant_id), "m": module, "k": record_key, "sc": scope})]


def as_of(session, tenant_id: str, scope: str, ledger_seq: int) -> Iterator[dict]:
    """The newest ledger row per (check_id, key) up to and including ``ledger_seq``: the current decision of each
    key at that position (``decision`` may be withdraw or reopen: filter on ACTIVE). Streamed; ``key_hash`` is the
    identity and ``input_hash`` the keyed hash, both bytes."""
    res = session.connection().execution_options(stream_results=True).execute(text("""
        SELECT DISTINCT ON (check_id, key_hash) check_id, key_hash, record_key, module, grain, decision, origin,
               input_hash, snapshot_version_id, rule_hash, ledger_seq, issue_id, decided_at, actor_label,
               approver_label
          FROM decision_ledger
         WHERE tenant_id = CAST(:t AS uuid) AND scope = :s AND ledger_seq <= :q
         ORDER BY check_id, key_hash, ledger_seq DESC"""), {"t": str(tenant_id), "s": scope, "q": int(ledger_seq)})
    for r in res:
        yield {**dict(r._mapping), "scope": scope}


def rebuild_current(session, tenant_id: str) -> int:
    """Rebuild the projection from the ledger (what the triggers of migration 197 maintain). Erased keys stay out."""
    t = {"t": str(tenant_id)}
    session.execute(text("DELETE FROM decision_current WHERE tenant_id = CAST(:t AS uuid)"), t)
    return session.execute(text("""
        WITH d AS (
            SELECT DISTINCT ON (scope, check_id, key_hash) * FROM decision_ledger
             WHERE tenant_id = CAST(:t AS uuid) AND origin <> 'anchor'
             ORDER BY scope, check_id, key_hash, ledger_seq DESC),
        a AS (
            SELECT DISTINCT ON (scope, check_id, key_hash) * FROM decision_ledger
             WHERE tenant_id = CAST(:t AS uuid) ORDER BY scope, check_id, key_hash, ledger_seq DESC)
        INSERT INTO decision_current (tenant_id, scope, check_id, key_hash, record_key, module, grain, ledger_id,
               ledger_seq, decision, origin, reason, input_hash, snapshot_version_id, issue_id, actor_user_id,
               actor_label, decided_at)
        SELECT a.tenant_id, a.scope, a.check_id, a.key_hash, coalesce(d.record_key, a.record_key),
               coalesce(d.module, a.module), coalesce(d.grain, a.grain), a.id, a.ledger_seq,
               coalesce(d.decision, a.decision), coalesce(d.origin, a.origin), coalesce(d.reason, a.reason),
               a.input_hash, a.snapshot_version_id, coalesce(d.issue_id, a.issue_id),
               coalesce(d.actor_user_id, a.actor_user_id), coalesce(d.actor_label, a.actor_label),
               coalesce(d.decided_at, a.decided_at)
          FROM a LEFT JOIN d USING (scope, check_id, key_hash)
         WHERE coalesce(d.record_key, a.record_key) IS NOT NULL"""), t).rowcount or 0


def erase_subject(session, tenant_id: str, record_keys: list[str], user_names: list[str] | None = None) -> int:
    """Null the key and payload of a subject's ledger rows (the chain still verifies), delete their projection and
    reviews, and null ``changed_by`` of reviews that name one of ``user_names``. Rows nulled."""
    p = {"t": str(tenant_id), "k": list(record_keys or []), "u": list(user_names or [])}
    session.execute(text("SET LOCAL app.subject_erasure = 'on'"))
    n = 0
    if p["k"]:
        n = session.execute(text(
            "UPDATE decision_ledger SET record_key = NULL, note = NULL, value_before = NULL, value_after = NULL, "
            "judged_values = NULL WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(:k)"), p).rowcount or 0
        session.execute(text(
            "DELETE FROM decision_current WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(:k)"), p)
        session.execute(text(
            "DELETE FROM decision_reviews WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(:k)"), p)
    if p["u"]:
        session.execute(text(
            "UPDATE decision_reviews SET changed_by = NULL WHERE tenant_id = CAST(:t AS uuid) "
            "AND changed_by = ANY(:u)"), p)
    session.execute(text("SET LOCAL app.subject_erasure = 'off'"))
    return n


_BACKFILL_COLS = """tenant_id, scope, module, check_id, grain, record_key, key_hash, field_set, snapshot_version_id,
       decision, origin, reason, note, value_before, value_after, field, judged_values, rule_hash, rule_set,
       actor_user_id, actor_label, approver_user_id, approver_label, source_table, issue_id, batch_id, decided_at"""


def backfill(session, tenant_id: str) -> dict:
    """Write the decisions that exist without a ledger row (spec 13.1). Idempotent: a key that already has a
    ``decision_current`` row is skipped. No input hash: the first run after the upgrade anchors each row (trust on
    first use). Ends with an anchor and an audit row."""
    from api.services.purge import write_audit_row

    p = {"t": str(tenant_id)}
    issues = session.execute(text(f"""
        INSERT INTO decision_ledger ({_BACKFILL_COLS})
        SELECT ri.tenant_id, ri.scope, ri.module, ri.check_id, ri.grain, ri.record_key,
               ledger_key_hash(ri.tenant_id, ri.scope, ri.record_key), coalesce(x.fs, '{{}}'), ri.last_seen_version,
               CASE ri.resolution WHEN 'false_positive' THEN 'reject' ELSE 'waive' END, 'backfill', ri.resolution,
               e.note, NULL, NULL, NULL, x.jv, (SELECT f.details->>'rule_hash' FROM findings f
                 WHERE f.version_id = ri.last_seen_version AND f.check_id = ri.check_id),
               (SELECT v.metadata->>'rule_set' FROM analysis_versions v WHERE v.id = ri.last_seen_version),
               e.user_id, coalesce(e.user_label, 'system'), NULL, NULL, 'backfill', ri.id, NULL,
               coalesce(e.created_at, ri.updated_at, now())
          FROM record_issues ri
          LEFT JOIN LATERAL (SELECT user_id, user_label, note, created_at FROM record_issue_events
                              WHERE issue_id = ri.id AND action = 'status' AND to_value = 'accepted'
                              ORDER BY created_at DESC LIMIT 1) e ON true
          LEFT JOIN LATERAL (SELECT fr.field_values AS jv,
                                    (SELECT coalesce(array_agg(k ORDER BY k COLLATE "C"), '{{}}')
                                       FROM jsonb_object_keys(coalesce(fr.field_values, '{{}}'::jsonb)) k) AS fs
                               FROM finding_records fr
                              WHERE fr.version_id = ri.last_seen_version AND fr.check_id = ri.check_id
                                AND fr.record_key = ri.record_key) x ON true
         WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.status = 'accepted'
           AND ri.resolution IN ('false_positive', 'accepted_risk') AND ri.scope NOT LIKE 'sandbox:%'
           AND NOT EXISTS (SELECT 1 FROM decision_current dc WHERE dc.tenant_id = ri.tenant_id AND dc.scope = ri.scope
                              AND dc.check_id = ri.check_id
                              AND dc.key_hash = ledger_key_hash(ri.tenant_id, ri.scope, ri.record_key))
         ORDER BY coalesce(e.created_at, ri.updated_at, now()), ri.id"""), p).rowcount or 0
    items = session.execute(text(f"""
        INSERT INTO decision_ledger ({_BACKFILL_COLS})
        SELECT q.* FROM (
          SELECT DISTINCT ON (it.scope, it.check_id, it.record_key)
                 it.tenant_id, it.scope, it.module, it.check_id, it.grain, it.record_key,
                 ledger_key_hash(it.tenant_id, it.scope, it.record_key), coalesce(x.fs, '{{}}'),
                 ri.last_seen_version,
                 CASE WHEN it.proposal_source IN ('steward', 'manual') THEN 'fix_value' ELSE 'accept' END,
                 'backfill', it.proposal_source, NULL, it.current_value, it.proposed_value, it.field, x.jv,
                 (SELECT f.details->>'rule_hash' FROM findings f
                   WHERE f.version_id = ri.last_seen_version AND f.check_id = it.check_id),
                 (SELECT v.metadata->>'rule_set' FROM analysis_versions v WHERE v.id = ri.last_seen_version),
                 b.created_by, coalesce(b.created_by_label, 'system'), b.approved_by, b.approved_by_label,
                 'backfill', it.issue_id, b.id, coalesce(b.approved_at, now()) AS decided_at
            FROM remediation_items it
            JOIN remediation_batches b ON b.id = it.batch_id
            LEFT JOIN record_issues ri ON ri.id = it.issue_id
            LEFT JOIN LATERAL (SELECT fr.field_values AS jv,
                                      (SELECT coalesce(array_agg(k ORDER BY k COLLATE "C"), '{{}}')
                                         FROM jsonb_object_keys(coalesce(fr.field_values, '{{}}'::jsonb)) k) AS fs
                                 FROM finding_records fr
                                WHERE fr.version_id = ri.last_seen_version AND fr.check_id = it.check_id
                                  AND fr.record_key = it.record_key) x ON true
           WHERE it.tenant_id = CAST(:t AS uuid) AND b.status IN ('approved', 'awaiting_load', 'exported')
             AND btrim(coalesce(it.proposed_value, '')) <> '' AND it.scope NOT LIKE 'sandbox:%'
             AND NOT EXISTS (SELECT 1 FROM decision_current dc WHERE dc.tenant_id = it.tenant_id
                                AND dc.scope = it.scope AND dc.check_id = it.check_id
                                AND dc.key_hash = ledger_key_hash(it.tenant_id, it.scope, it.record_key))
           ORDER BY it.scope, it.check_id, it.record_key, b.approved_at DESC NULLS LAST) q
         ORDER BY q.decided_at"""), p).rowcount or 0
    anchored = anchor(session, tenant_id)
    out = {"issues": issues, "items": items, "anchored_seq": anchored}
    if issues or items:
        write_audit_row(session, str(tenant_id), None, "ledger.backfill", "decision_ledger", str(anchored or 0), out)
    return out


_EXPORT_COLS = ("seq", "decision", "origin", "reason", "scope", "module", "check_id", "grain", "record_key",
                "field_set", "field", "value_before", "value_after", "note", "anchored", "snapshot_version_id",
                "rule_hash", "actor_label", "approver_label", "decided_at", "row_hash")


def export(session, tenant_id: str, fmt: str) -> Iterator[bytes]:
    """'jsonl' or 'csv', in ledger_seq order, without input hashes. Read in pages so a large ledger streams."""
    if fmt not in ("jsonl", "csv"):
        raise ValueError("format must be jsonl or csv")
    if fmt == "csv":
        buf = io.StringIO()
        csv.writer(buf).writerow(_EXPORT_COLS)
        yield buf.getvalue().encode()
    seq = 0
    while True:
        rows = [_row(r) for r in session.execute(text(f"""
            SELECT {_PUBLIC} FROM decision_ledger WHERE tenant_id = CAST(:t AS uuid) AND ledger_seq > :s
             ORDER BY ledger_seq LIMIT 1000"""), {"t": str(tenant_id), "s": seq})]
        if not rows:
            return
        seq = rows[-1]["seq"]
        if fmt == "jsonl":
            yield "".join(json.dumps({c: r.get(c) for c in _EXPORT_COLS}, default=str) + "\n" for r in rows).encode()
        else:
            buf = io.StringIO()
            w = csv.writer(buf)
            for r in rows:
                w.writerow(["|".join(r[c]) if c == "field_set" else ("" if r.get(c) is None else r.get(c))
                            for c in _EXPORT_COLS])
            yield buf.getvalue().encode()
