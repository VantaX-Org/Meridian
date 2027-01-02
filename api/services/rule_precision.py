"""Rule precision from the decision ledger (docs/phase2/W2-semantic-spec.md section 6.2). Migration 211.

Precision is the share of human-judged records that were real, per rule revision: a standing ``reject`` is a false
positive; ``accept``, ``fix_value`` and ``waive`` are real. One person's burst inside one minute counts for at most
``bulk_cap`` decisions, so a bulk click cannot carry a verdict. It is not recall: an issue a later run found fixed,
with no human decision, is not counted (api/services/pilot_scorecard.py counts those and is left as it is).
"""
from __future__ import annotations

import json
import statistics
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from api.services import fix_calibration, ledger, rule_identity
from api.services.pilot_scorecard import TARGET_PRECISION

if TYPE_CHECKING:
    from api.services.purge import Actor


REAL = ("accept", "fix_value", "waive")
FALSE_POSITIVE = ("reject",)
POLICY_KEY = "rule_tuning.policy"
SUGGESTED_FLOOR = 0.8
DEFAULTS: dict[str, Any] = {"floor": None, "min_decisions": fix_calibration.MIN_N, "confidence": 0.95,
                            "min_actors": 2, "bulk_cap": 25, "agreed_by": None, "agreed_by_label": None,
                            "agreed_at": None}
_BOUNDS = {"min_decisions": (10, 1000), "confidence": (0.8, 0.99), "min_actors": (1, 5), "bulk_cap": (1, 1000)}
# steward judgments only: carry and anchor rows copy a judgment, they are not one
_JUDGED = "('steward', 'approval', 'review', 'backfill')"


def _f(x: Any) -> Any:
    return float(x) if isinstance(x, Decimal) else x


def _iso(x: Any) -> Any:
    return x.isoformat() if hasattr(x, "isoformat") else x


def as_actor(actor: Any):
    """A purge.Actor from an Actor or a ``{"user_id", "label"}`` dict (what the routes of decision_reviews pass)."""
    from api.services.purge import Actor
    if isinstance(actor, Actor):
        return actor
    a = actor or {}
    return Actor(user_id=a.get("user_id"), email=a.get("label") or a.get("email"), method="API", path="rule-tuning")


def actor_label(actor: Any) -> str:
    return as_actor(actor).email or "system"


def known_user(session, tenant_id: str, user_id: str | None) -> str | None:
    """The user id when it names a user of the tenant (the audit and decided_by columns take real users only)."""
    if not user_id:
        return None
    try:
        return session.execute(text("SELECT id::text FROM users WHERE id = CAST(:u AS uuid) "
                                    "AND tenant_id = CAST(:t AS uuid)"), {"u": str(user_id), "t": str(tenant_id)}
                               ).scalar()
    except Exception:  # noqa: BLE001 - not a uuid
        session.rollback()
        return None


def policy(session, tenant_id: str) -> dict:
    row = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                          {"t": str(tenant_id), "k": POLICY_KEY}).fetchone()
    v = row[0] if row and isinstance(row[0], dict) else {}
    return {**DEFAULTS, **{k: v[k] for k in DEFAULTS if k in v}}


def set_policy(session, tenant_id: str, body: dict, actor: "Actor") -> dict:
    """Validate and store the fields of ``body`` (the others keep their value). Agreeing a floor stamps who agreed
    it and when; the write is audited as ``rule_tuning.policy``. Raises ValueError with the reason."""
    cur = policy(session, tenant_id)
    new = dict(cur)
    for k, v in body.items():
        if k not in ("floor", *_BOUNDS) or v is None and k != "floor":
            continue
        if v is not None and k == "floor":
            if not 0.5 <= float(v) <= TARGET_PRECISION:
                raise ValueError(f"floor must be between 0.5 and {TARGET_PRECISION}")
        elif v is not None:
            lo, hi = _BOUNDS[k]
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
        new[k] = v
    a = as_actor(actor)
    uid = known_user(session, tenant_id, a.user_id)
    if new["floor"] is not None and new["floor"] != cur["floor"]:
        from datetime import datetime, timezone
        new.update(agreed_by=uid, agreed_by_label=a.email or "system",
                   agreed_at=datetime.now(timezone.utc).isoformat())
    elif new["floor"] is None:
        new.update(agreed_by=None, agreed_by_label=None, agreed_at=None)
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_by, updated_at) "
        "VALUES (CAST(:t AS uuid), :k, CAST(:v AS jsonb), CAST(:u AS uuid), now()) "
        "ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, "
        "updated_at = now()"), {"t": str(tenant_id), "k": POLICY_KEY, "v": json.dumps(new), "u": uid})
    from api.services.purge import Actor, write_audit_row
    write_audit_row(session, str(tenant_id), Actor(user_id=uid, email=a.email, method=a.method, path=a.path),
                    "rule_tuning.policy", "tenant_settings", POLICY_KEY, {"before": cur, "after": new})
    return new


def z_of(confidence: float) -> float:
    """z of a two-sided interval, to three places (0.95 gives the 1.96 the Wilson interval of fix_calibration uses)."""
    return round(statistics.NormalDist().inv_cdf(0.5 + confidence / 2), 3)


def interval(real: int, n: int, confidence: float) -> tuple[float, float]:
    return fix_calibration.wilson(real, n, z_of(confidence))


# ── measuring ────────────────────────────────────────────────────────────────

_STANDING = f"""
    WITH cur AS (
        SELECT dc.scope, dc.check_id, dc.key_hash, dc.decision, dc.module FROM decision_current dc
         WHERE dc.tenant_id = CAST(:t AS uuid) AND dc.decision = ANY(CAST(:active AS text[]))
           AND dc.scope NOT LIKE 'sandbox:%'
           AND (CAST(:ids AS text[]) IS NULL OR dc.check_id = ANY(CAST(:ids AS text[])))
    ), judged AS (
        SELECT c.check_id, c.module, c.decision, COALESCE(j.rule_hash, '') AS rh, j.actor_user_id, j.decided_at
          FROM cur c JOIN LATERAL (
              SELECT l.rule_hash, l.actor_user_id, l.decided_at FROM decision_ledger l
               WHERE l.tenant_id = CAST(:t AS uuid) AND l.scope = c.scope AND l.check_id = c.check_id
                 AND l.key_hash = c.key_hash AND l.origin IN {_JUDGED} AND l.decision = ANY(CAST(:active AS text[]))
               ORDER BY l.ledger_seq DESC LIMIT 1) j ON true
    ), grp AS (
        SELECT check_id, rh, (decision = 'reject') AS fp, actor_user_id, date_trunc('minute', decided_at) AS m,
               min(module) AS module, count(*) AS n
          FROM judged GROUP BY check_id, rh, (decision = 'reject'), actor_user_id, date_trunc('minute', decided_at)
    )
    SELECT check_id, rh, min(module) AS module,
           COALESCE(sum(n) FILTER (WHERE NOT fp), 0) AS "real", COALESCE(sum(n) FILTER (WHERE fp), 0) AS reject,
           COALESCE(sum(LEAST(n, :cap)) FILTER (WHERE NOT fp), 0) AS real_eff,
           COALESCE(sum(LEAST(n, :cap)) FILTER (WHERE fp), 0) AS reject_eff,
           count(DISTINCT actor_user_id) AS actors
      FROM grp GROUP BY check_id, rh"""

# a decision standing on the record: the projection row at the keyed hash the ledger trigger computes
_HAS_DECISION = """EXISTS (SELECT 1 FROM decision_current dc WHERE dc.tenant_id = ri.tenant_id
                   AND dc.scope = ri.scope AND dc.check_id = ri.check_id
                   AND dc.key_hash = sha256(tn.ledger_hash_key || convert_to(ri.scope || chr(31) || ri.record_key, 'UTF8'))
                   AND dc.decision = ANY(CAST(:active AS text[])))"""
_NO_DECISION = "NOT " + _HAS_DECISION

_QUEUE_REAL = f"""
    SELECT q.check_id, q.rule_hash AS rh, min(q.module) AS module, count(*) AS n
      FROM rule_review_queue q JOIN record_issues ri ON ri.id = q.issue_id CROSS JOIN tenant_ledger_key(CAST(:t AS uuid)) tn(ledger_hash_key)
     WHERE q.tenant_id = CAST(:t AS uuid) AND q.status = 'confirmed_real'
       AND (CAST(:ids AS text[]) IS NULL OR q.check_id = ANY(CAST(:ids AS text[]))) AND {_NO_DECISION}
     GROUP BY q.check_id, q.rule_hash"""

_OPEN = f"""
    SELECT ri.check_id, min(ri.module) AS module, count(*) AS n
      FROM record_issues ri CROSS JOIN tenant_ledger_key(CAST(:t AS uuid)) tn(ledger_hash_key)
     WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.status IN ('open', 'in_progress') AND ri.scope NOT LIKE 'sandbox:%'
       AND (CAST(:ids AS text[]) IS NULL OR ri.check_id = ANY(CAST(:ids AS text[]))) AND {_NO_DECISION}
     GROUP BY ri.check_id"""


def measure(session, tenant_id: str, check_ids: list[str] | None = None) -> int:
    """Rebuild ``rule_precision`` (all rules, or ``check_ids``): one row per rule revision with standing decisions,
    plus the current revision of every rule that has open issues nobody has decided. Returns the rules measured."""
    pol = policy(session, tenant_id)
    p = {"t": str(tenant_id), "ids": check_ids, "cap": int(pol["bulk_cap"]), "active": list(ledger.ACTIVE)}
    rows: dict[tuple[str, str], dict] = {}

    def row(cid: str, rh: str, module: str | None) -> dict:
        r = rows.setdefault((cid, rh), {"check_id": cid, "rh": rh, "module": module or "unknown", "real": 0,
                                        "reject": 0, "queue_real": 0, "real_eff": 0, "reject_eff": 0, "actors": 0,
                                        "open_undecided": 0})
        return r

    for r in session.execute(text(_STANDING), p):
        row(r.check_id, r.rh, r.module).update(real=int(r.real), reject=int(r.reject), real_eff=int(r.real_eff),
                                               reject_eff=int(r.reject_eff), actors=int(r.actors))
    for r in session.execute(text(_QUEUE_REAL), p):
        x = row(r.check_id, r.rh or "", r.module)
        x["queue_real"] += int(r.n)
        x["real_eff"] += int(r.n)
    cur = rule_identity.current(session, tenant_id, check_ids)
    revs = {(r.check_id, r.rule_hash): r.revision for r in session.execute(text(
        "SELECT check_id, rule_hash, revision FROM rule_revisions WHERE tenant_id = CAST(:t AS uuid) "
        "AND (CAST(:ids AS text[]) IS NULL OR check_id = ANY(CAST(:ids AS text[])))"), p)}
    for r in session.execute(text(_OPEN), p):
        rh = (cur.get(r.check_id) or {}).get("rule_hash", "")
        row(r.check_id, rh, r.module)["open_undecided"] = int(r.n)
    for cid in {k[0] for k in rows}:  # decisions made before hashes were tracked belong to the current revision
        if c := cur.get(cid):
            row(cid, c["rule_hash"], c["module"])
    seq = session.execute(text("SELECT COALESCE(max(last_seq), 0) FROM ledger_chain_head "
                               "WHERE tenant_id = CAST(:t AS uuid)"), p).scalar() or 0
    out = []
    for (cid, rh), x in rows.items():
        n = x["real_eff"] + x["reject_eff"]
        lo, hi = interval(x["real_eff"], n, pol["confidence"]) if n else (None, None)
        c = cur.get(cid)
        out.append({"t": str(tenant_id), "c": cid, "h": rh, "rev": revs.get((cid, rh)), "m": x["module"],
                    "cur": (c["rule_hash"] == rh) if c else rh == "", "real": x["real"], "rej": x["reject"],
                    "qr": x["queue_real"], "re": x["real_eff"], "je": x["reject_eff"], "a": x["actors"],
                    "pr": round(x["real_eff"] / n, 4) if n else None, "lo": lo, "hi": hi,
                    "o": x["open_undecided"], "seq": int(seq)})
    session.execute(text("DELETE FROM rule_precision WHERE tenant_id = CAST(:t AS uuid) "
                         "AND (CAST(:ids AS text[]) IS NULL OR check_id = ANY(CAST(:ids AS text[])))"), p)
    if out:
        session.execute(text("""
            INSERT INTO rule_precision (tenant_id, check_id, rule_hash, revision, module, is_current, "real", reject,
                   queue_real, real_eff, reject_eff, actors, "precision", wilson_low, wilson_high, open_undecided,
                   ledger_seq_at)
            VALUES (CAST(:t AS uuid), :c, :h, :rev, :m, :cur, :real, :rej, :qr, :re, :je, :a, :pr, :lo, :hi, :o, :seq)"""),
                        out)
    return len({k[0] for k in rows})


# ── reading ──────────────────────────────────────────────────────────────────

def _rows(session, tenant_id: str, check_ids: list[str] | None = None) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in session.execute(text(
            'SELECT check_id, rule_hash, revision, module, is_current, "real", reject, queue_real, real_eff, '
            'reject_eff, actors, open_undecided, ledger_seq_at, computed_at FROM rule_precision '
            "WHERE tenant_id = CAST(:t AS uuid) AND (CAST(:ids AS text[]) IS NULL OR check_id = ANY(CAST(:ids AS text[]))) "
            "ORDER BY check_id, revision NULLS FIRST"), {"t": str(tenant_id), "ids": check_ids}):
        out.setdefault(r.check_id, []).append(dict(r._mapping))
    return out


def _evidence(rows: list[dict], pol: dict) -> dict | None:
    """The counts a demotion is judged on: the current revision's row, plus the decisions made before hashes were
    tracked (rule_hash '') while the current revision is the first (or the rule has none), since that is the only
    logic the tenant ran. Actors are the larger of the rows: distinct people cannot be summed, and under-counting
    can only withhold a demotion."""
    cur = next((r for r in rows if r["is_current"]), None)
    if cur is None:
        return None
    parts = [cur]
    if cur["rule_hash"] != "" and cur["revision"] in (None, 1):
        parts += [r for r in rows if r["rule_hash"] == ""]
    s = lambda k: sum(r[k] for r in parts)  # noqa: E731
    n = s("real_eff") + s("reject_eff")
    lo, hi = interval(s("real_eff"), n, pol["confidence"]) if n else (None, None)
    return {"check_id": cur["check_id"], "module": cur["module"], "rule_hash": cur["rule_hash"],
            "revision": cur["revision"], "real": s("real"), "reject": s("reject"), "queue_real": s("queue_real"),
            "real_eff": s("real_eff"), "reject_eff": s("reject_eff"), "n_eff": n,
            "actors": max(r["actors"] for r in parts), "precision": round(s("real_eff") / n, 4) if n else None,
            "wilson_low": lo, "wilson_high": hi, "open_undecided": cur["open_undecided"],
            "ledger_seq_at": cur["ledger_seq_at"], "computed_at": cur["computed_at"]}


def evidence(session, tenant_id: str, check_id: str) -> dict | None:
    """The counts a demotion is judged on for one rule (its current revision), or None when it was not measured."""
    return _evidence(_rows(session, tenant_id, [check_id]).get(check_id, []), policy(session, tenant_id))


def all_evidence(session, tenant_id: str, pol: dict | None = None) -> dict[str, dict]:
    pol = pol or policy(session, tenant_id)
    return {cid: ev for cid, rows in _rows(session, tenant_id).items() if (ev := _evidence(rows, pol))}


def live_states(session, tenant_id: str) -> dict[str, dict]:
    """check_id -> its live demotion row (shadow, proposed or advisory)."""
    return {r.check_id: dict(r._mapping) for r in session.execute(text(
        "SELECT id::text AS id, check_id, rule_hash, state, floor, \"precision\", n_eff, created_at "
        "FROM rule_demotions WHERE tenant_id = CAST(:t AS uuid) AND state IN ('shadow', 'proposed', 'advisory')"),
        {"t": str(tenant_id)})}


def demotion_dict(r: Any) -> dict:
    m = r._mapping if hasattr(r, "_mapping") else r
    return {"id": str(m["id"]), "check_id": m["check_id"], "state": m["state"], "restore_reason": m["restore_reason"],
            "floor": _f(m["floor"]), "precision": _f(m["precision"]), "wilson_low": _f(m["wilson_low"]),
            "wilson_high": _f(m["wilson_high"]), "n_eff": m["n_eff"], "actors": m["actors"],
            "proposed_because": m["proposed_because"], "decided_by_label": m["decided_by_label"],
            "note": m["note"], "created_at": _iso(m["created_at"]), "ended_at": _iso(m["ended_at"])}


DEMOTION_COLS = ('id, check_id, state, restore_reason, floor, "precision", wilson_low, wilson_high, n_eff, actors, '
                 "proposed_because, decided_by_label, note, created_at, ended_at")


def has_tuning_proposal(session, tenant_id: str, check_id: str) -> bool:
    """checks/self_tune.py has a proposal for the rule from its steward verdicts (that module is unchanged)."""
    from checks import lifecycle, self_tune
    issues = [(r.record_key, r.steward_verdict, r.context if isinstance(r.context, dict) else None)
              for r in session.execute(text(
                  "SELECT record_key, steward_verdict, context FROM record_issues WHERE tenant_id = CAST(:t AS uuid) "
                  "AND check_id = :c AND steward_verdict IN ('false_positive', 'real')"),
                  {"t": str(tenant_id), "c": check_id})]
    if not issues:
        return False
    body = lifecycle.load_active_versions(session).get(check_id, {})
    return self_tune.propose(check_id, lifecycle.effective(check_id, body), body, issues) is not None


def _describe(session, tenant_id: str, check_ids: list[str]) -> dict[str, dict]:
    """severity and message of each rule: the newest finding, else the shipped rule."""
    out = {r.check_id: {"severity": r.severity, "message": r.message} for r in session.execute(text(
        "SELECT DISTINCT ON (check_id) check_id, severity, details->>'message' AS message FROM findings "
        "WHERE tenant_id = CAST(:t AS uuid) AND check_id = ANY(CAST(:ids AS text[])) "
        "ORDER BY check_id, created_at DESC"), {"t": str(tenant_id), "ids": check_ids})}
    from checks import lifecycle
    for cid in check_ids:
        d = out.setdefault(cid, {"severity": None, "message": None})
        if d["severity"] is None or d["message"] is None:
            hit = lifecycle.shipped_rule(cid)
            if hit:
                d["severity"] = d["severity"] or hit[0].get("severity")
                d["message"] = d["message"] or hit[0].get("message")
    return out


def _item(ev: dict, pol: dict, live: dict | None, desc: dict, proposal: bool) -> dict:
    rated = ev["n_eff"] >= pol["min_decisions"]
    return {"check_id": ev["check_id"], "module": ev["module"], "severity": desc.get("severity"),
            "message": desc.get("message"), "revision": ev["revision"], "rule_hash": ev["rule_hash"] or None,
            "real": ev["real"], "reject": ev["reject"], "queue_real": ev["queue_real"], "n_eff": ev["n_eff"],
            "actors": ev["actors"], "precision": ev["precision"], "wilson_low": ev["wilson_low"],
            "wilson_high": ev["wilson_high"], "rated": rated,
            "state": live["state"] if live else ("measured" if rated else "unrated"),
            "open_undecided": ev["open_undecided"], "has_tuning_proposal": proposal,
            "computed_at": _iso(ev["computed_at"])}


def list_rules(session, tenant_id: str, *, state: str | None = None, module: str | None = None,
               limit: int = 50, after: str | None = None) -> dict:
    """Rules by check id, ``limit`` a page after the check id ``after``. ``state``: measured (rated), unrated, or a
    live demotion state (shadow, proposed, advisory). Returns ``{"items": [...], "next": check_id | None}``."""
    pol = policy(session, tenant_id)
    live = live_states(session, tenant_id)
    evs = all_evidence(session, tenant_id, pol)
    ids = sorted(c for c, e in evs.items()
                 if (after is None or c > after) and (module is None or e["module"] == module)
                 and (state is None or (state == "measured" and e["n_eff"] >= pol["min_decisions"])
                      or (state == "unrated" and e["n_eff"] < pol["min_decisions"])
                      or (state in ("shadow", "proposed", "advisory") and live.get(c, {}).get("state") == state)))
    page = ids[:limit]
    desc = _describe(session, tenant_id, page) if page else {}
    items = [_item(evs[c], pol, live.get(c), desc[c], c in live and has_tuning_proposal(session, tenant_id, c))
             for c in page]
    return {"items": items, "next": page[-1] if len(ids) > limit else None}


def detail(session, tenant_id: str, check_id: str) -> dict | None:
    """The rule's evidence, every revision it ran with and its demotion history; None when it never ran."""
    pol = policy(session, tenant_id)
    rows = _rows(session, tenant_id, [check_id]).get(check_id, [])
    revisions = rule_identity.history(session, tenant_id, check_id)
    if not rows and not revisions:
        return None
    ev = _evidence(rows, pol)
    if ev is None:
        cur = revisions[-1] if revisions else {}
        ev = {"check_id": check_id, "module": cur.get("module") or (rows[0]["module"] if rows else "unknown"),
              "rule_hash": cur.get("rule_hash", ""), "revision": cur.get("revision"), "real": 0, "reject": 0,
              "queue_real": 0, "real_eff": 0, "reject_eff": 0, "n_eff": 0, "actors": 0, "precision": None,
              "wilson_low": None, "wilson_high": None, "open_undecided": 0, "ledger_seq_at": 0,
              "computed_at": None}
    by_hash = {r["rule_hash"]: r for r in rows}
    demotions = [demotion_dict(r) for r in session.execute(text(
        f"SELECT {DEMOTION_COLS} FROM rule_demotions WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c "
        "ORDER BY created_at DESC"), {"t": str(tenant_id), "c": check_id})]
    live = live_states(session, tenant_id).get(check_id)
    out_revs = []
    for rv in revisions:
        m = by_hash.get(rv["rule_hash"]) or {}
        n = (m.get("real_eff") or 0) + (m.get("reject_eff") or 0)
        out_revs.append({"revision": rv["revision"], "rule_hash": rv["rule_hash"], "source": rv["source"],
                         "tenant_version": rv["tenant_version"], "first_seen_at": _iso(rv["first_seen_at"]),
                         "real": m.get("real", 0), "reject": m.get("reject", 0),
                         "precision": round(m["real_eff"] / n, 4) if n else None})
    return {"rule": _item(ev, pol, live, _describe(session, tenant_id, [check_id])[check_id],
                          has_tuning_proposal(session, tenant_id, check_id)),
            "revisions": out_revs, "demotions": demotions}
