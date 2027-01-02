"""The review queue: a sampler that picks the records whose verdict settles a rule's precision best
(docs/phase2/W2-semantic-spec.md section 7). Migration 211.

Rules are chosen where a few more decisions would settle whether they are above or below the agreed floor; inside a
rule the records are taken in a keyed pseudo-random order spread over their context values, so the measured
precision is not biased by stewards doing the easy records first. The queue holds no record key: it points at the
issue.
"""
from __future__ import annotations

import hashlib
import hmac
import math
from typing import Any

from sqlalchemy import text

from api.services import ledger, rule_identity, rule_precision as rp
from api.services.pilot_scorecard import TARGET_PRECISION

SEVERITY_WEIGHT = {"critical": 4.0, "high": 3.0, "medium": 2.0, "low": 1.0, "info": 0.5}
MAX_CANDIDATES = 2000
EXPIRE_DAYS = 30
NONE_STRATUM = "(none)"


def rule_weight(e: dict, policy: dict, demoted: bool) -> tuple[str, float] | None:
    """(reason, weight) of a rule that has open undecided issues, or None when more decisions would settle nothing.
    ``e`` is the rule's evidence plus its ``severity``; ``demoted`` is a live advisory or proposed demotion."""
    open_n = e.get("open_undecided", 1)
    if open_n is not None and open_n < 1:
        return None
    sev = SEVERITY_WEIGHT.get((e.get("severity") or "").lower(), 1.0)
    if demoted:  # always reviewed, so a demoted rule can earn its way back
        return "recheck", 1.0 * sev
    spread = math.log10(1 + (open_n or 1))
    n, need = e.get("n_eff") or 0, policy["min_decisions"]
    if n < need:
        return "unrated", (1 - n / need) * sev * spread
    lo, hi = e["wilson_low"], e["wilson_high"]
    floor = policy.get("floor")
    contested = [x for x in (floor, TARGET_PRECISION) if x is not None]
    if any(lo <= x <= hi for x in contested) or (floor is not None and hi < floor):
        return "near_floor", (hi - lo) * sev * spread
    return None


def order_key(salt: str, record_key: str) -> str:
    """md5 hex of salt and key: the order the SQL candidate read uses (``md5(salt || record_key)``)."""
    return hashlib.md5((salt + record_key).encode(), usedforsecurity=False).hexdigest()


def pick_records(candidates: list[dict], decided_by_stratum: dict[str, int], quota: int) -> list[dict]:
    """Up to ``quota`` candidates: repeatedly take the context value with the fewest decided plus picked records that
    still has an unpicked candidate (ties by value) and from it the candidate with the smallest ``order_key``.
    A candidate carries ``strata`` (its context values, ``[]`` for none); each pick counts for all of them. Returns
    copies with ``stratum`` set to the value picked from (None for no context)."""
    pools: dict[str, list[dict]] = {}
    for c in sorted(candidates, key=lambda c: c["order_key"]):
        for s in c.get("strata") or [NONE_STRATUM]:
            pools.setdefault(s, []).append(c)
    count, taken = dict(decided_by_stratum), set()
    out: list[Any] = []
    while len(out) < quota:
        live = [s for s, pool in pools.items() if any(id(c) not in taken for c in pool)]
        if not live:
            break
        s = min(live, key=lambda s: (count.get(s, 0), s))
        c = next(c for c in pools[s] if id(c) not in taken)
        taken.add(id(c))
        for x in c.get("strata") or [NONE_STRATUM]:
            count[x] = count.get(x, 0) + 1
        out.append({**c, "stratum": None if s == NONE_STRATUM else s})
    return out


def _salt(session, tenant_id: str) -> str:
    return hmac.new(ledger.tenant_key(session, tenant_id), b"review-queue", hashlib.sha256).hexdigest()


_CANDIDATES = f"""
    SELECT ri.id::text AS issue_id, ri.record_key, ri.context, ri.assigned_to::text AS assigned_to,
           md5(CAST(:salt AS text) || ri.record_key) AS order_key
      FROM record_issues ri
      JOIN findings f ON f.version_id = ri.last_seen_version AND f.check_id = ri.check_id AND f.tenant_id = ri.tenant_id
      CROSS JOIN tenant_ledger_key(CAST(:t AS uuid)) tn(ledger_hash_key)
     WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.check_id = :c AND ri.status IN ('open', 'in_progress')
       AND ri.scope NOT LIKE 'sandbox:%'
       AND (CAST(:h AS text) IS NULL OR COALESCE(f.rule_hash, f.details->>'rule_hash') = :h)
       AND NOT EXISTS (SELECT 1 FROM rule_review_queue q WHERE q.tenant_id = ri.tenant_id AND q.issue_id = ri.id
                        AND (q.status = 'pending'
                             OR (q.rule_hash = :qh AND q.status IN ('skipped', 'confirmed_real'))))
       AND {rp._NO_DECISION}
     ORDER BY md5(CAST(:salt AS text) || ri.record_key) LIMIT {MAX_CANDIDATES}"""


def _strata(rule: dict, allowed: set[str], record_key: str, context: Any) -> list[str]:
    from checks import self_tune
    return sorted(f"{col}={v}" for col, v in self_tune.candidates(
        rule, allowed, record_key, context if isinstance(context, dict) else None))


def plan(session, tenant_id: str) -> dict:
    """Refill the queue; idempotent (a second call adds nothing while the quotas are met)."""
    from api.config import settings
    from checks import lifecycle
    from checks.record_context import columns as context_columns
    if not settings.review_queue:
        return {"status": "disabled"}
    tid = str(tenant_id)
    close(session, tid)
    pol = rp.policy(session, tid)
    evs = {c: e for c, e in rp.all_evidence(session, tid, pol).items() if e["open_undecided"] > 0}
    if not evs:
        return {"status": "ok", "queued": 0, "rules": 0}
    demoted = {c for c, d in rp.live_states(session, tid).items() if d["state"] in ("advisory", "proposed")}
    lifecycle.shipped_rules()  # read the catalogue once: _describe and effective below would each search it per rule
    desc = rp._describe(session, tid, sorted(evs))
    weights = []
    for cid, e in evs.items():
        if w := rule_weight({**e, "severity": desc[cid]["severity"]}, pol, cid in demoted):
            weights.append((w[0] != "recheck", -w[1], cid, w[0]))
    weights.sort()  # recheck first, then the heaviest; ties by check id
    cur = rule_identity.current(session, tid)
    owners = session.execute(text(
        "SELECT kind, ref, COALESCE(steward_user_id, owner_user_id)::text AS u FROM data_owners "
        "WHERE tenant_id = CAST(:t AS uuid) AND COALESCE(steward_user_id, owner_user_id) IS NOT NULL"),
        {"t": tid}).fetchall()
    steward = {(o.kind, o.ref): o.u for o in owners}
    per_steward, per_rule = settings.review_queue_per_steward, settings.review_queue_per_rule
    budget = per_steward * (len({o.u for o in owners}) + 1)
    pend_rule = {r.check_id: r.n for r in session.execute(text(
        "SELECT check_id, count(*) AS n FROM rule_review_queue WHERE tenant_id = CAST(:t AS uuid) "
        "AND status = 'pending' GROUP BY check_id"), {"t": tid})}
    pend_who = {r.u: r.n for r in session.execute(text(
        "SELECT assigned_to::text AS u, count(*) AS n FROM rule_review_queue WHERE tenant_id = CAST(:t AS uuid) "
        "AND status = 'pending' GROUP BY assigned_to"), {"t": tid})}
    pending = sum(pend_rule.values())
    recheck_pending = session.execute(text(
        "SELECT count(*) FROM rule_review_queue WHERE tenant_id = CAST(:t AS uuid) AND status = 'pending' "
        "AND reason = 'recheck'"), {"t": tid}).scalar() or 0
    reserve = max(0, math.ceil(budget / 10) - recheck_pending)  # a demoted rule always gets a tenth of the budget
    bodies = lifecycle.load_active_versions(session)
    assigned_in = {r[0] for r in session.execute(text(  # rules with an issue assigned to someone by name
        "SELECT DISTINCT check_id FROM record_issues WHERE tenant_id = CAST(:t AS uuid) AND assigned_to IS NOT NULL "
        "AND status IN ('open', 'in_progress')"), {"t": tid})}
    verdicts: dict[str, list] = {}  # the newest MAX_CANDIDATES judged issues of each rule, in one pass over the table
    for r in session.execute(text(
            "SELECT check_id, record_key, context FROM (SELECT check_id, record_key, context, row_number() OVER "
            "(PARTITION BY check_id ORDER BY updated_at DESC) AS rn FROM record_issues WHERE tenant_id = CAST(:t AS uuid) "
            "AND check_id = ANY(CAST(:cids AS text[])) AND steward_verdict IS NOT NULL) x WHERE rn <= :n"),
            {"t": tid, "cids": sorted(evs), "n": MAX_CANDIDATES}):
        verdicts.setdefault(r.check_id, []).append(r)
    salt, rules = _salt(session, tid), 0
    rows: list[Any] = []
    for _, neg_w, cid, reason in weights:
        e = evs[cid]
        room = min(per_rule, e["open_undecided"]) - pend_rule.get(cid, 0)
        left = budget - pending - len(rows)
        room = min(room, max(left, reserve) if reason == "recheck" else left)
        if room <= 0:
            continue
        owner = steward.get(("rule", cid)) or steward.get(("object", e["module"]))
        if cid not in assigned_in and pend_who.get(owner, 0) >= per_steward:
            continue  # every issue of this rule goes to an assignee already at the cap: nothing to read
        h = (cur.get(cid) or {}).get("rule_hash")
        found = session.execute(text(_CANDIDATES), {"t": tid, "c": cid, "h": h, "qh": h or "", "salt": salt,
                                                    "active": list(ledger.ACTIVE)}).fetchall()
        if not found:
            continue
        rule = lifecycle.effective(cid, bodies.get(cid, {}))
        allowed = set(context_columns(rule))
        cands = [{**dict(r._mapping), "strata": _strata(rule, allowed, r.record_key, r.context)} for r in found]
        decided: dict[str, int] = {}
        for r in verdicts.get(cid, ()):
            for s in _strata(rule, allowed, r.record_key, r.context) or [NONE_STRATUM]:
                decided[s] = decided.get(s, 0) + 1
        from checks.self_tune import MIN_SUPPORT
        module = e["module"]
        placed = 0
        for c in pick_records(cands, decided, room):
            who = c["assigned_to"] or steward.get(("rule", cid)) or steward.get(("object", module))
            if pend_who.get(who, 0) >= per_steward:  # an assignee at the cap is skipped for this run
                continue
            pend_who[who] = pend_who.get(who, 0) + 1
            why = reason
            if reason == "near_floor" and c["stratum"] and decided.get(c["stratum"], 0) < MIN_SUPPORT:
                why = "stratum"
            rows.append({"t": tid, "c": cid, "h": h or "", "m": module, "i": c["issue_id"], "s": c["stratum"],
                         "r": why, "p": round(-neg_w, 6), "o": c["order_key"], "a": who})
            placed += 1
        rules += bool(placed)
    if rows:
        session.execute(text("""
            INSERT INTO rule_review_queue (tenant_id, check_id, rule_hash, module, issue_id, stratum, reason, priority,
                                           order_key, assigned_to)
            VALUES (CAST(:t AS uuid), :c, :h, :m, CAST(:i AS uuid), :s, :r, :p, :o, CAST(:a AS uuid))
            ON CONFLICT (tenant_id, issue_id) WHERE status = 'pending' DO NOTHING"""), rows)
    return {"status": "ok", "queued": len(rows), "rules": rules}


def close(session, tenant_id: str) -> dict:
    """Pending rows whose key has a standing decision become ``decided``; those whose issue is resolved, whose rule
    changed or that are older than 30 days become ``expired``."""
    p = {"t": str(tenant_id), "active": list(ledger.ACTIVE), "days": EXPIRE_DAYS}
    decided = session.execute(text(f"""
        UPDATE rule_review_queue q SET status = 'decided', decided_at = now()
          FROM record_issues ri, tenant_ledger_key(CAST(:t AS uuid)) tn(ledger_hash_key)
         WHERE q.tenant_id = CAST(:t AS uuid) AND q.status = 'pending' AND ri.id = q.issue_id
           AND {rp._HAS_DECISION}"""), p).rowcount or 0
    expired = session.execute(text("""
        UPDATE rule_review_queue q SET status = 'expired', decided_at = now()
          FROM record_issues ri
         WHERE q.tenant_id = CAST(:t AS uuid) AND q.status = 'pending' AND ri.id = q.issue_id
           AND (ri.status NOT IN ('open', 'in_progress') OR q.created_at < now() - make_interval(days => :days)
                OR (SELECT r.rule_hash FROM rule_revisions r WHERE r.tenant_id = q.tenant_id AND r.check_id = q.check_id
                     ORDER BY r.last_seen_at DESC, r.revision DESC LIMIT 1) <> q.rule_hash)"""), p).rowcount or 0
    return {"decided": decided, "expired": expired}


def list_items(session, tenant_id: str, *, assignee: str | None, check_id: str | None, status: str = "pending",
               limit: int = 50, after: str | None = None) -> dict:
    """Queue rows, heaviest first, ``limit`` a page after the id ``after``: ``{"items", "next", "total"}``."""
    from checks import lifecycle
    close(session, tenant_id)
    p = {"t": str(tenant_id), "st": status, "a": assignee, "c": check_id}
    where = ("q.tenant_id = CAST(:t AS uuid) AND q.status = :st AND (CAST(:a AS uuid) IS NULL OR q.assigned_to = CAST(:a AS uuid)) "
             "AND (CAST(:c AS text) IS NULL OR q.check_id = :c)")
    total = session.execute(text(f"SELECT count(*) FROM rule_review_queue q WHERE {where}"), p).scalar() or 0
    rows = session.execute(text(f"""
        SELECT q.id::text AS id, q.issue_id::text AS issue_id, q.check_id, q.module, q.stratum, q.reason,
               q.assigned_to::text AS assigned_to, q.created_at, ri.record_key, f.details->>'message' AS rule_message,
               fr.field_values
          FROM rule_review_queue q JOIN record_issues ri ON ri.id = q.issue_id
          LEFT JOIN findings f ON f.version_id = ri.last_seen_version AND f.check_id = q.check_id
                              AND f.tenant_id = q.tenant_id
          LEFT JOIN finding_records fr ON fr.version_id = ri.last_seen_version AND fr.check_id = q.check_id
                                      AND fr.record_key = ri.record_key
         WHERE {where} AND (CAST(:after AS uuid) IS NULL OR (q.priority, q.id) <
               (SELECT a.priority, a.id FROM rule_review_queue a WHERE a.id = CAST(:after AS uuid)))
         ORDER BY q.priority DESC, q.id DESC LIMIT :n"""), {**p, "after": after, "n": limit + 1}).fetchall()
    items = []
    for r in rows[:limit]:
        d = dict(r._mapping)
        d["created_at"] = d["created_at"].isoformat()
        d["rule_message"] = d["rule_message"] or ((lifecycle.shipped_rule(d["check_id"]) or ({},))[0].get("message"))
        items.append(d)
    return {"items": items, "next": items[-1]["id"] if len(rows) > limit else None, "total": total}


def summary(session, tenant_id: str, user_id: str | None) -> dict:
    """Pending rows overall, for the caller, over how many rules and by reason."""
    close(session, tenant_id)
    p = {"t": str(tenant_id), "u": user_id}
    by = {r.reason: r.n for r in session.execute(text(
        "SELECT reason, count(*) AS n FROM rule_review_queue WHERE tenant_id = CAST(:t AS uuid) "
        "AND status = 'pending' GROUP BY reason"), p)}
    rules, mine = session.execute(text(
        "SELECT count(DISTINCT check_id), count(*) FILTER (WHERE assigned_to = CAST(:u AS uuid)) "
        "FROM rule_review_queue WHERE tenant_id = CAST(:t AS uuid) AND status = 'pending'"), p).fetchone()
    return {"pending": sum(by.values()), "mine": mine, "rules": rules,
            "by_reason": {k: by.get(k, 0) for k in ("unrated", "near_floor", "stratum", "recheck")}}


def verdict(session, tenant_id: str, ids: list[str], verdict: str, note: str | None, actor: Any) -> dict:
    """``real``: the record is a real issue (kept on the queue row and counted until a ledger decision on the key
    replaces it; ``record_issues.steward_verdict`` is set where empty, so self-tune sees it). ``skip``: cannot judge
    (a note is required); the record is not queued again for this revision. Raises ValueError for a bad request."""
    if verdict not in ("real", "skip"):
        raise ValueError("verdict must be real or skip")
    if verdict == "skip" and not (note or "").strip():
        raise ValueError("A note is required to skip.")
    a = rp.as_actor(actor)
    uid = rp.known_user(session, tenant_id, a.user_id)
    tid, updated, skipped = str(tenant_id), 0, []
    for qid in ids:
        q = session.execute(text(
            "SELECT id::text AS id, issue_id::text AS issue_id, status FROM rule_review_queue "
            "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid) FOR UPDATE"), {"i": str(qid), "t": tid}
        ).fetchone()
        if q is None or q.status != "pending":
            skipped.append({"id": str(qid), "reason": "not_found" if q is None else "not_pending"})
            continue
        session.execute(text(
            "UPDATE rule_review_queue SET status = :s, decided_by = CAST(:u AS uuid), decided_by_label = :l, "
            "note = :n, decided_at = now() WHERE id = CAST(:i AS uuid)"),
            {"s": "confirmed_real" if verdict == "real" else "skipped", "u": uid, "l": a.email or "system",
             "n": (note or "").strip() or None, "i": q.id})
        if verdict == "real":
            session.execute(text("UPDATE record_issues SET steward_verdict = 'real' WHERE id = CAST(:i AS uuid) "
                                 "AND steward_verdict IS NULL"), {"i": q.issue_id})
            session.execute(text(
                "INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, to_value, note) "
                "VALUES (CAST(:t AS uuid), CAST(:i AS uuid), CAST(:u AS uuid), :l, 'verdict', 'real', :n)"),
                {"t": tid, "i": q.issue_id, "u": uid, "l": a.email or "system", "n": (note or "").strip() or None})
        updated += 1
    return {"updated": updated, "skipped": skipped}
