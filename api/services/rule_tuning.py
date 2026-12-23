"""Demotion of rules that are wrong too often, and their restoration (docs/phase2/W2-semantic-spec.md section 6.3 to
6.5). Migration 211.

A rule is demoted (made advisory: it still runs and its records stay reviewable, but it is out of the score, gates,
clean-record count, service levels and automatic assignment) only when the 95% Wilson upper bound of its precision
is below a floor a named person agreed, on enough decisions from enough people. It is restored when the lower bound
reaches the floor, when its logic changes, or when a person says so. The demotion applies from the next run.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from api.services import rule_identity, rule_precision as rp
from api.services.purge import Actor, write_audit_row

SYSTEM = Actor(user_id=None, email="system", method="TASK", path="workers.tasks.rule_tuning")
LIVE = ("shadow", "proposed", "advisory")


class DemotionNotFound(LookupError):
    pass


class WrongState(Exception):
    """The demotion is not in a state the action applies to."""


def advisory_ids(session, tenant_id: str) -> set[str]:
    """Rules with a live ``advisory`` row, and only while MERIDIAN_RULE_TUNING is ``on``."""
    return set(advisory_info(session, tenant_id))


def advisory_info(session, tenant_id: str) -> dict[str, dict]:
    """check_id -> the ``details.advisory`` the run stamps on the rule's finding. Empty unless MERIDIAN_RULE_TUNING is
    ``on`` (rollback: ``shadow`` makes every live row a record only)."""
    from api.config import settings
    if settings.rule_tuning != "on":
        return {}
    return {r.check_id: {"since": r.created_at.isoformat(), "precision": rp._f(r.precision), "floor": rp._f(r.floor)}
            for r in session.execute(text(
                'SELECT check_id, created_at, "precision", floor FROM rule_demotions '
                "WHERE tenant_id = CAST(:t AS uuid) AND state = 'advisory'"), {"t": str(tenant_id)})}


def _live(session, tenant_id: str) -> dict[str, dict]:
    return {r.check_id: dict(r._mapping) for r in session.execute(text(
        "SELECT id::text AS id, check_id, rule_hash, state, floor, severity, n_eff FROM rule_demotions "
        "WHERE tenant_id = CAST(:t AS uuid) AND state IN ('shadow', 'proposed', 'advisory')"), {"t": str(tenant_id)})}


def _holds(session, tenant_id: str) -> dict[tuple[str, str], int]:
    return {(r.check_id, r.rule_hash): r.h for r in session.execute(text(
        "SELECT check_id, rule_hash, max(hold_n) AS h FROM rule_demotions WHERE tenant_id = CAST(:t AS uuid) "
        "AND hold_n IS NOT NULL GROUP BY check_id, rule_hash"), {"t": str(tenant_id)})}


def _audit(session, tenant_id: str, actor: Actor, action: str, check_id: str, after: dict) -> None:
    write_audit_row(session, tenant_id, actor, action, "rule", check_id, after)


def _close(session, tenant_id: str, row: dict, reason: str, audit: bool) -> None:
    session.execute(text("UPDATE rule_demotions SET state = 'restored', restore_reason = :r, ended_at = now(), "
                         "updated_at = now(), notified_at = CASE WHEN :n THEN NULL ELSE notified_at END "
                         "WHERE id = CAST(:i AS uuid)"), {"r": reason, "n": audit, "i": row["id"]})
    if audit:
        _audit(session, tenant_id, SYSTEM, "rule.restored", row["check_id"],
               {"reason": reason, "rule_hash": row["rule_hash"], "was": row["state"]})


def evaluate(session, tenant_id: str, mode: str) -> dict:
    """Open, promote and close demotions from the measured precision (``rule_precision.measure`` ran first).
    ``mode`` is MERIDIAN_RULE_TUNING: ``shadow`` records what would be demoted and changes nothing else."""
    from api.config import settings
    if mode == "off":
        return {"status": "off"}
    tid = str(tenant_id)
    pol = rp.policy(session, tid)
    if pol["floor"] is None:
        return {"status": "no_floor"}
    floor, on = float(pol["floor"]), mode == "on"
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('rule_tuning:' || :t))"), {"t": tid})
    evs = rp.all_evidence(session, tid, pol)
    live, holds = _live(session, tid), _holds(session, tid)
    cur = rule_identity.current(session, tid)
    out: dict[str, Any] = {"status": "ok", "mode": mode, "opened": 0, "proposed": 0, "shadow": 0, "restored": 0, "notified": 0}
    notify: list[str] = []

    def judged(ev: dict) -> bool:
        return (ev["n_eff"] >= pol["min_decisions"] and ev["wilson_high"] is not None and ev["wilson_high"] < floor
                and ev["n_eff"] >= holds.get((ev["check_id"], ev["rule_hash"]), 0))

    todo = [c for c, ev in evs.items() if judged(ev) and (c not in live or live[c]["state"] == "shadow" and on)]
    sev = rp._describe(session, tid, todo) if todo else {}

    def verdict(ev: dict) -> tuple[str, str | None]:
        because = ("critical" if sev[ev["check_id"]]["severity"] == "critical" and not settings.rule_tuning_demote_critical
                   else "single_actor" if ev["actors"] < pol["min_actors"] else None)
        return ("shadow" if not on else "proposed" if because else "advisory"), because

    for cid, row in live.items():  # close and promote what is already live
        ev, c = evs.get(cid), cur.get(cid)
        if c and c["rule_hash"] != row["rule_hash"]:
            _close(session, tid, row, "rule_changed", on and row["state"] != "shadow")
        elif ev and ev["wilson_low"] is not None and ev["wilson_low"] >= floor:
            _close(session, tid, row, "precision_recovered", on and row["state"] != "shadow")
        else:
            if not (cid in todo and row["state"] == "shadow"):
                continue
            assert ev is not None  # a live row that reached here was in todo, so it has evidence
            state, because = verdict(ev)
            session.execute(text("UPDATE rule_demotions SET state = :s, proposed_because = :b, updated_at = now() "
                                 "WHERE id = CAST(:i AS uuid)"), {"s": state, "b": because, "i": row["id"]})
            _audit(session, tid, SYSTEM, "rule.demoted" if state == "advisory" else "rule.demotion_proposed", cid,
                   {"state": state, "proposed_because": because, "wilson_high": ev["wilson_high"], "floor": floor})
            out["opened" if state == "advisory" else "proposed"] += 1
            notify.append(row["id"])
            continue
        out["restored"] += 1
        if on and row["state"] != "shadow":
            notify.append(row["id"])
    for cid in todo:  # a new demotion
        ev = evs[cid]
        if cid in live:
            continue
        state, because = verdict(ev)
        did = str(uuid.uuid4())
        session.execute(text("""
            INSERT INTO rule_demotions (id, tenant_id, check_id, rule_hash, module, severity, state, floor,
                   "precision", wilson_low, wilson_high, n_eff, actors, ledger_seq_at, proposed_because)
            VALUES (CAST(:i AS uuid), CAST(:t AS uuid), :c, :h, :m, :sev, :s, :fl, :p, :lo, :hi, :n, :a, :seq, :b)"""),
                        {"i": did, "t": tid, "c": cid, "h": ev["rule_hash"], "m": ev["module"],
                         "sev": sev[cid]["severity"], "s": state, "fl": floor, "p": ev["precision"],
                         "lo": ev["wilson_low"], "hi": ev["wilson_high"], "n": ev["n_eff"], "a": ev["actors"],
                         "seq": ev["ledger_seq_at"], "b": because})
        if state == "shadow":
            out["shadow"] += 1
            continue
        _audit(session, tid, SYSTEM, "rule.demoted" if state == "advisory" else "rule.demotion_proposed", cid,
               {"state": state, "proposed_because": because, "rule_hash": ev["rule_hash"], "n_eff": ev["n_eff"],
                "precision": ev["precision"], "wilson_high": ev["wilson_high"], "floor": floor})
        out["opened" if state == "advisory" else "proposed"] += 1
        notify.append(did)
    if notify:
        out["notified"] = notify_owners(session, tid, notify)
    return out


def _get(session, tenant_id: str, demotion_id: str) -> dict:
    try:
        uuid.UUID(str(demotion_id))
    except ValueError:
        raise DemotionNotFound(demotion_id) from None
    r = session.execute(text(
        "SELECT id::text AS id, check_id, rule_hash, state, n_eff, floor FROM rule_demotions "
        "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid) FOR UPDATE"),
        {"i": str(demotion_id), "t": str(tenant_id)}).fetchone()
    if r is None:
        raise DemotionNotFound(demotion_id)
    return dict(r._mapping)


def _out(session, tenant_id: str, demotion_id: str) -> dict:
    return rp.demotion_dict(session.execute(text(
        f"SELECT {rp.DEMOTION_COLS} FROM rule_demotions WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"i": demotion_id, "t": str(tenant_id)}).fetchone())


def _decide(session, tenant_id: str, row: dict, actor: Any, sets: str, params: dict, action: str) -> dict:
    a = rp.as_actor(actor)
    uid = rp.known_user(session, tenant_id, a.user_id)
    session.execute(text(f"UPDATE rule_demotions SET {sets}, decided_by = CAST(:u AS uuid), decided_by_label = :l, "
                         "updated_at = now() WHERE id = CAST(:i AS uuid)"),
                    {**params, "u": uid, "l": a.email or "system", "i": row["id"]})
    _audit(session, str(tenant_id), Actor(user_id=uid, email=a.email, method=a.method, path=a.path), action,
           row["check_id"], {"from": row["state"], "rule_hash": row["rule_hash"], "note": params.get("note")})
    return _out(session, tenant_id, row["id"])


def _hold(session, tenant_id: str, row: dict) -> int:
    """The decision count after which the same revision may be demoted again: now plus ``min_decisions``."""
    ev = rp.evidence(session, str(tenant_id), row["check_id"])
    return int((ev["n_eff"] if ev else row["n_eff"]) or 0) + int(rp.policy(session, str(tenant_id))["min_decisions"])


def confirm(session, tenant_id: str, demotion_id: str, actor: "Actor") -> dict:
    """A proposed demotion becomes advisory (a person with ``approve`` agreed with the evidence)."""
    row = _get(session, tenant_id, demotion_id)
    if row["state"] != "proposed":
        raise WrongState(row["state"])
    out = _decide(session, tenant_id, row, actor, "state = 'advisory', notified_at = NULL", {}, "rule.demoted")
    try:  # a demoted rule's sample review no longer stands: its next activation needs a new one (precision gate)
        from api.services import rule_gate
        with session.begin_nested():
            rule_gate.revoke(session, tenant_id, row["check_id"], "demoted for low precision")
    except Exception:  # noqa: BLE001 - no gate tables before migration 226; never fail the demotion
        pass
    notify_owners(session, str(tenant_id), [row["id"]])
    return out


def restore(session, tenant_id: str, demotion_id: str, note: str, actor: "Actor") -> dict:
    """An advisory rule counts again from the next run. The same evidence does not demote it again."""
    if not (note or "").strip():
        raise ValueError("A note is required.")
    row = _get(session, tenant_id, demotion_id)
    if row["state"] != "advisory":
        raise WrongState(row["state"])
    return _decide(session, tenant_id, row, actor,
                   "state = 'restored', restore_reason = 'manual', ended_at = now(), note = :note, hold_n = :h",
                   {"note": note.strip(), "h": _hold(session, tenant_id, row)}, "rule.restored")


def dismiss(session, tenant_id: str, demotion_id: str, note: str, actor: "Actor") -> dict:
    """Decline a proposed (or shadow) demotion; the same evidence does not propose it again."""
    if not (note or "").strip():
        raise ValueError("A note is required.")
    row = _get(session, tenant_id, demotion_id)
    if row["state"] not in ("proposed", "shadow"):
        raise WrongState(row["state"])
    return _decide(session, tenant_id, row, actor,
                   "state = 'dismissed', ended_at = now(), note = :note, hold_n = :h",
                   {"note": note.strip(), "h": _hold(session, tenant_id, row)}, "rule.dismissed")


# ── owners ───────────────────────────────────────────────────────────────────

_TYPES = {"advisory": "rule_demoted", "proposed": "rule_demotion_proposed", "restored": "rule_restored"}


def _recipients(session, tenant_id: str, check_id: str, module: str) -> list[str]:
    """The rule's owner and steward, else the object's, else every active user who may manage rules."""
    for kind, ref in (("rule", check_id), ("object", module)):
        ids = [r[0] for r in session.execute(text(
            "SELECT DISTINCT u::text FROM data_owners d CROSS JOIN LATERAL (VALUES (d.owner_user_id), "
            "(d.steward_user_id)) v(u) WHERE d.tenant_id = CAST(:t AS uuid) AND d.kind = :k AND d.ref = :r "
            "AND u IS NOT NULL"), {"t": tenant_id, "k": kind, "r": ref})]
        if ids:
            return sorted(ids)
    from api.services.rbac import has_permission
    return sorted(str(r.id) for r in session.execute(text(
        "SELECT id, role FROM users WHERE tenant_id = CAST(:t AS uuid) AND is_active"), {"t": tenant_id}) if
        has_permission(r.role, "manage_rules"))


def notify_owners(session, tenant_id: str, demotion_ids: list[str]) -> int:
    """One in-app notification per owner of each demotion not yet notified. Counts only: no record key or value.
    Returns the notifications sent; ``notified_at`` makes a second call send nothing."""
    from api.services.notifications import create_notification_sync
    tid, sent = str(tenant_id), 0
    for d in session.execute(text(
            'SELECT id::text AS id, check_id, module, state, restore_reason, "precision", n_eff, floor '
            "FROM rule_demotions WHERE tenant_id = CAST(:t AS uuid) AND id = ANY(CAST(:ids AS uuid[])) "
            "AND notified_at IS NULL AND state IN ('advisory', 'proposed', 'restored')"),
            {"t": tid, "ids": [str(i) for i in demotion_ids]}).fetchall():
        n, p = d.n_eff or 0, float(d.precision) if d.precision is not None else None
        if d.state == "restored":
            title, body = f"Rule {d.check_id} counts again", f"Rule {d.check_id} is back in the score ({d.restore_reason})."
        else:
            reject = n - round((p or 0) * n)
            verb = "is advisory" if d.state == "advisory" else "may become advisory"
            title = f"Rule {d.check_id} {verb}"
            body = (f"Stewards judged {reject} of {n} reviewed records not an issue. Precision "
                    f"{p:.0%}, agreed floor {float(d.floor):.0%}." if p is not None and d.floor is not None
                    else f"Stewards judged {reject} of {n} reviewed records not an issue.")
        for u in _recipients(session, tid, d.check_id, d.module):
            create_notification_sync(tid, u, _TYPES[d.state], title, body, f"/rules?view=precision&rule={d.check_id}",
                                     session)
            sent += 1
        session.execute(text("UPDATE rule_demotions SET notified_at = now() WHERE id = CAST(:i AS uuid)"),
                        {"i": d.id})
    return sent
