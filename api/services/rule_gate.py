"""Precision gate: no induced rule becomes active without a steward's estimate of its precision
(docs/phase2/W5-scale-aletheia-spec.md section 4).

All functions take a sync ``Session`` with the tenant already set (RLS); an async route calls them through
``db.run_sync``. Nothing here commits: the caller does. A review is a sample of the records the rule would flag; a
steward marks each ``correct`` / ``wrong`` / ``unsure`` and closing it turns the counts into a verdict (``decide``).
The gate's ``rule_hash`` is ``checks.lifecycle.rule_hash`` of the body without severity, message and narrative; it is
not W2's ``findings.rule_hash`` and is never compared with it.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("meridian.rule_gate")

SOURCES = ("learned", "promotion", "authored", "lifecycle", "pack", "extractor")
PASSING = ("passed", "provisional", "grandfathered")
Z = 1.959964
MAX_UNSURE = 0.20
THRESHOLD_KEY = "rule_gate.thresholds"
GRANDFATHERED_KEY = "rule_gate.grandfathered_at"
# keys that change wording, not behaviour: an edit to them keeps a review valid
_NOT_LOGIC = {"severity", "message", "narrative", "why_it_matters", "rule_authority", "sap_impact", "fix_map",
              "record_fix_template", "valid_values_with_labels"}
_SEPARATED = ("authored", "lifecycle")  # the maker may not close the review

_COLS = ("id::text AS id, source, source_ref, module, rule_id, rule_hash, rule_body, version_id::text AS version_id, "
         "population, hits, sample_size, census, strata, status, correct, wrong, unsure, \"precision\", precision_low, "
         "thresholds, reason, intent_id::text AS intent_id, created_by::text AS created_by, created_by_label, "
         "closed_by_label, created_at, closed_at")


@dataclass(frozen=True)
class Candidate:
    source: str
    source_ref: str
    module: str
    rule_id: str | None
    body: dict
    maker: dict | None = None  # ``{"user_id", "label"}`` of who wrote it: the person who may not close its review


class GateRequired(Exception):
    """Carries the review dict; routes answer 409 ``{detail: "sample_review_required", review: {...}}``."""

    def __init__(self, review: dict):
        super().__init__("sample_review_required")
        self.review = review


def conflict(g: "GateRequired"):
    """The 409 a route answers when a gate is required: ``{detail: "sample_review_required", review: {...}}``."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=409, content=jsonable_encoder({"detail": "sample_review_required",
                                                                    "review": g.review}))


class ReviewNotFound(LookupError):
    pass


class ReviewBlocked(Exception):
    """The move is refused (409 with ``reason``)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def mode() -> str:
    """off | advise | enforce, from MERIDIAN_RULE_GATE."""
    from api.config import settings

    return settings.rule_gate


# ---------------------------------------------------------------- pure functions

def candidate_hash(body: dict) -> str:
    """16 hex characters over the body minus severity, message, narrative and private (``_``) keys."""
    from checks.lifecycle import rule_hash

    return rule_hash({k: v for k, v in (body or {}).items() if k not in _NOT_LOGIC and not str(k).startswith("_")})


def wilson_low(correct: int, judged: int) -> float:
    from api.services import fix_calibration

    return fix_calibration.wilson(correct, judged, Z)[0]


def decide(correct: int, wrong: int, unsure: int, hits: int, census: bool, th: dict) -> tuple[str, str | None]:
    """(status, reason) of a closed review, section 4.4 of the specification."""
    judged = correct + wrong
    if judged < th["min_evidence"]:
        if wrong == 0:
            return "provisional", "too few failing records to estimate precision"
        return "failed", "too few records and at least one wrong"
    precision = correct / judged
    if census:
        if precision >= th["min_precision"]:
            return "passed", None
        return "failed", f"precision {precision:.0%} is below {th['min_precision']:.0%}"
    low = wilson_low(correct, judged)
    if low >= th["min_low"]:
        return "passed", None
    return "failed", f"the 95% lower bound of precision, {low:.0%}, is below {th['min_low']:.0%}"


# ---------------------------------------------------------------- helpers

def _num(v: Any) -> Any:
    return float(v) if isinstance(v, Decimal) else v


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def _json(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


def _who(session, tenant_id: str, actor: Any) -> tuple[str | None, str]:
    """(user id of the tenant or None, label) of a ``{"user_id", "label"}`` dict or a purge.Actor."""
    if actor is None:
        return None, "system"
    uid = actor.get("user_id") if isinstance(actor, dict) else getattr(actor, "user_id", None)
    label = (actor.get("label") or actor.get("email")) if isinstance(actor, dict) else getattr(actor, "email", None)
    if uid:
        try:
            uid = session.execute(text("SELECT id::text FROM users WHERE id = CAST(:u AS uuid) "
                                       "AND tenant_id = CAST(:t AS uuid)"), {"u": str(uid), "t": str(tenant_id)}).scalar()
        except Exception:  # noqa: BLE001 - not a uuid
            session.rollback()
            uid = None
    return uid, label or "system"


def _audit(session, tenant_id: str, actor: Any, action: str, entity: str, after: dict) -> None:
    from api.services.purge import Actor, write_audit_row

    uid, label = _who(session, tenant_id, actor)
    write_audit_row(session, tenant_id, Actor(user_id=uid, email=label, method="API", path="rule-gate"), action,
                    "rule_gate_review", entity, after)


def _row(r: Any, open_rows: int | None = None) -> dict:
    d = {k: _num(v) for k, v in dict(r._mapping).items()}
    d["rule_body"] = _json(d.get("rule_body")) or {}
    d["rule_message"] = d["rule_body"].get("message")
    d["strata"], d["thresholds"] = _json(d.get("strata")), _json(d.get("thresholds")) or {}
    d["open"] = open_rows if open_rows is not None else max((d.get("sample_size") or 0)
                                                           - d["correct"] - d["wrong"] - d["unsure"], 0)
    for k in ("created_at", "closed_at"):
        d[k] = _iso(d.get(k))
    d.pop("rule_body")
    return d


def _fetch(session, tenant_id: str, review_id: str, lock: bool = False) -> dict:
    try:
        r = session.execute(text(f"SELECT {_COLS} FROM rule_gate_reviews WHERE tenant_id = CAST(:t AS uuid) "
                                 f"AND id = CAST(:i AS uuid){' FOR UPDATE' if lock else ''}"),
                            {"t": str(tenant_id), "i": str(review_id)}).fetchone()
    except Exception:  # noqa: BLE001 - not a uuid
        session.rollback()
        r = None
    if r is None:
        raise ReviewNotFound(review_id)
    return _row(r)


def _body(session, tenant_id: str, review_id: str) -> dict:
    return _json(session.execute(text("SELECT rule_body FROM rule_gate_reviews WHERE id = CAST(:i AS uuid)"),
                                 {"i": review_id}).scalar()) or {}


def _recount(session, tenant_id: str, review_id: str) -> dict:
    """Counts of the verdicts on a review, written back to it."""
    r = session.execute(text(
        "SELECT count(*) FILTER (WHERE verdict = 'correct'), count(*) FILTER (WHERE verdict = 'wrong'), "
        "count(*) FILTER (WHERE verdict = 'unsure'), count(*) FILTER (WHERE verdict IS NULL), count(*) "
        "FROM rule_gate_samples WHERE review_id = CAST(:i AS uuid)"), {"i": review_id}).fetchone()
    c, w, u, o, n = (int(x) for x in r)
    session.execute(text("UPDATE rule_gate_reviews SET correct = :c, wrong = :w, unsure = :u, sample_size = :n "
                         "WHERE id = CAST(:i AS uuid)"), {"c": c, "w": w, "u": u, "n": n, "i": review_id})
    return {"correct": c, "wrong": w, "unsure": u, "open": o, "sample_size": n}


def _queue(task: str, tenant_id: str, *args: Any) -> None:
    """Send a worker task a few seconds after the caller's commit. A broker that is down leaves the review in
    ``sampling``; the daily task and ``POST /rule-gate/reviews`` start it again."""
    try:
        from workers.celery_app import celery_app

        celery_app.send_task(task, args=[str(tenant_id), *map(str, args)], countdown=5)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"{task} not queued: {e}")


# ---------------------------------------------------------------- thresholds

def defaults() -> dict:
    from api.config import settings as s

    return {"sample": s.rule_gate_sample, "min_low": s.rule_gate_min_low, "min_precision": s.rule_gate_min_precision,
            "min_evidence": s.rule_gate_min_evidence, "provisional_days": s.rule_gate_provisional_days}


_BOUNDS = {"sample": (5, 500), "min_low": (0.5, 0.99), "min_precision": (0.5, 1.0), "min_evidence": (1, 500),
           "provisional_days": (1, 365)}


def thresholds(session, tenant_id: str) -> dict:
    """The five values: the environment's, overridden by the tenant setting ``rule_gate.thresholds``."""
    out = defaults()
    v = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                        {"t": str(tenant_id), "k": THRESHOLD_KEY}).scalar()
    v = _json(v) if v else {}
    for k in out:
        if isinstance(v, dict) and isinstance(v.get(k), (int, float)):
            out[k] = v[k]
    return out


def set_thresholds(session, tenant_id: str, body: dict, actor: Any) -> dict:
    """Validate and store the values in ``body`` (the others keep theirs); audited. Raises ValueError."""
    cur = thresholds(session, tenant_id)
    for k, v in body.items():
        if k not in _BOUNDS:
            raise ValueError(f"unknown threshold {k}")
        lo, hi = _BOUNDS[k]
        if not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError(f"{k} must be between {lo} and {hi}")
        cur[k] = int(v) if k in ("sample", "min_evidence", "provisional_days") else float(v)
    uid, label = _who(session, tenant_id, actor)
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_by, updated_at) "
        "VALUES (CAST(:t AS uuid), :k, CAST(:v AS jsonb), CAST(:u AS uuid), now()) "
        "ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, "
        "updated_at = now()"), {"t": str(tenant_id), "k": THRESHOLD_KEY, "v": json.dumps(cur), "u": uid})
    _audit(session, tenant_id, actor, "rule_gate.thresholds", THRESHOLD_KEY, cur)
    return cur


# ---------------------------------------------------------------- reviews

def _find(session, tenant_id: str, cand: Candidate) -> dict | None:
    r = session.execute(text(
        f"SELECT {_COLS} FROM rule_gate_reviews WHERE tenant_id = CAST(:t AS uuid) AND source = :s "
        "AND source_ref = :r AND rule_hash = :h"),
        {"t": str(tenant_id), "s": cand.source, "r": cand.source_ref, "h": candidate_hash(cand.body)}).fetchone()
    return _row(r) if r else None


def open_review(session, tenant_id: str, cand: Candidate, actor: Any = None, intent_id: str | None = None) -> dict:
    """Start (or find) the review of a candidate; idempotent. A revoked or errored review, and a grandfathered or
    provisional one a steward asks to review, starts a fresh sample; the verdict it replaces is kept in
    ``thresholds.prior`` so closing knows the rule is already running. Queues ``draw_sample``."""
    if cand.source not in SOURCES:
        raise ValueError(f"unknown source {cand.source}")
    existing = _find(session, tenant_id, cand)
    if existing is not None and existing["status"] not in ("revoked", "error", "grandfathered", "provisional"):
        return existing
    uid, label = _who(session, tenant_id, actor)
    if existing is None:
        rid = session.execute(text(
            "INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_id, rule_hash, rule_body, "
            "status, intent_id, created_by, created_by_label) VALUES (CAST(:t AS uuid), :s, :r, :m, :rid, :h, "
            "CAST(:b AS jsonb), 'sampling', CAST(:i AS uuid), CAST(:u AS uuid), :l) RETURNING id::text"),
            {"t": str(tenant_id), "s": cand.source, "r": cand.source_ref, "m": cand.module, "rid": cand.rule_id,
             "h": candidate_hash(cand.body), "b": json.dumps(cand.body, default=str), "i": intent_id, "u": uid,
             "l": label}).scalar()
    else:
        rid = existing["id"]
        prior = existing["status"] if existing["status"] in ("grandfathered", "provisional") else None
        session.execute(text("DELETE FROM rule_gate_samples WHERE review_id = CAST(:i AS uuid) "
                             "AND origin <> 'intent_test'"), {"i": rid})
        session.execute(text(
            "UPDATE rule_gate_reviews SET status = 'sampling', reason = NULL, correct = 0, wrong = 0, unsure = 0, "
            "\"precision\" = NULL, precision_low = NULL, closed_at = NULL, closed_by = NULL, closed_by_label = NULL, "
            "thresholds = CAST(:th AS jsonb), created_by = CAST(:u AS uuid), created_by_label = :l, "
            "rule_id = COALESCE(rule_id, :rid), intent_id = COALESCE(CAST(:iid AS uuid), intent_id) "
            "WHERE id = CAST(:i AS uuid)"),
            {"th": json.dumps({"prior": prior} if prior else {}), "u": uid, "l": label, "rid": cand.rule_id,
             "iid": intent_id, "i": rid})
    session.execute(text("UPDATE rule_gate_reviews SET sample_seed = :s WHERE id = CAST(:i AS uuid)"),
                    {"s": format(seed_of(rid), "016x"), "i": rid})
    _queue("workers.tasks.rule_gate.draw_sample", tenant_id, rid)
    return _fetch(session, tenant_id, rid)


def fill_sample(session, tenant_id: str, review_id: str, sample: dict, version_id: str) -> None:
    """Store a ``checks.runner.failing_sample`` result on a review (the worker calls this; ``sample["top_up"]`` marks
    the extra rows of a top-up). No failing record at all closes the review at once as ``provisional``."""
    rv = _fetch(session, tenant_id, review_id, lock=True)
    if not sample.get("evaluated"):
        session.execute(text("UPDATE rule_gate_reviews SET status = 'error', reason = :r WHERE id = CAST(:i AS uuid)"),
                        {"r": (sample.get("reason") or "the rule could not be evaluated")[:500], "i": review_id})
        return
    origin = "top_up" if sample.get("top_up") else "sample"
    n0 = session.execute(text("SELECT count(*) FROM rule_gate_samples WHERE review_id = CAST(:i AS uuid)"),
                         {"i": review_id}).scalar()
    for i, (key, vals) in enumerate(zip(sample.get("keys") or [], sample.get("values") or [])):
        session.execute(text(
            "INSERT INTO rule_gate_samples (tenant_id, review_id, ordinal, grain, record_key, key_hash, field_values, "
            "origin) VALUES (CAST(:t AS uuid), CAST(:r AS uuid), :o, :g, :k, "
            "ledger_key_hash(CAST(:t AS uuid), :sc, :k), CAST(:v AS jsonb), :origin) "
            "ON CONFLICT (review_id, key_hash) DO NOTHING"),
            {"t": str(tenant_id), "r": review_id, "o": int(n0) + i, "g": sample.get("grain"), "k": key,
             "sc": rv["module"], "v": json.dumps(vals, default=str), "origin": origin})
    c = _recount(session, tenant_id, review_id)
    session.execute(text(
        "UPDATE rule_gate_reviews SET version_id = CAST(:v AS uuid), population = :p, hits = :h, census = :c, "
        "strata = CAST(:s AS jsonb), sample_seed = COALESCE(sample_seed, :seed), status = 'open', "
        "manifest_sha256 = (SELECT manifest_sha256 FROM snapshot_manifests WHERE tenant_id = CAST(:t AS uuid) "
        "AND version_id = CAST(:v AS uuid)) "
        "WHERE id = CAST(:i AS uuid)"),
        {"v": version_id, "p": int(sample.get("population") or 0), "h": int(sample.get("hits") or 0),
         "c": bool(sample.get("census")), "s": json.dumps(sample.get("strata")), "seed": sample.get("seed"),
         "i": review_id, "t": str(tenant_id)})
    if int(sample.get("hits") or 0) == 0 and not c["sample_size"]:
        _finish(session, tenant_id, review_id, None)


def seed_of(review_id: str) -> int:
    """The first eight bytes of sha256(review id): the sample seed."""
    import hashlib

    return int.from_bytes(hashlib.sha256(str(review_id).encode()).digest()[:8], "big")


def answer(session, tenant_id: str, review_id: str, answers: list[dict], actor: Any) -> dict:
    """Record verdicts ``[{sample_id, verdict, note}]``. Returns ``{answered, open}``."""
    rv = _fetch(session, tenant_id, review_id, lock=True)
    if rv["status"] != "open":
        raise ReviewBlocked(f"the review is {rv['status']}, not open for answers")
    uid, label = _who(session, tenant_id, actor)
    done = 0
    for a in answers:
        if a.get("verdict") not in ("correct", "wrong", "unsure"):
            raise ValueError("verdict must be correct, wrong or unsure")
        done += session.execute(text(
            "UPDATE rule_gate_samples SET verdict = :v, note = :n, verdict_by = CAST(:u AS uuid), "
            "verdict_by_label = :l, verdict_at = now() WHERE id = CAST(:s AS uuid) "
            "AND review_id = CAST(:r AS uuid)"),
            {"v": a["verdict"], "n": a.get("note"), "u": uid, "l": label, "s": str(a["sample_id"]),
             "r": review_id}).rowcount or 0
    c = _recount(session, tenant_id, review_id)
    return {"answered": done, "open": c["open"]}


def top_up(session, tenant_id: str, review_id: str, actor: Any) -> dict:
    """Draw one more sample on a failed review (once); the verdict is recomputed over all rows at close."""
    rv = _fetch(session, tenant_id, review_id, lock=True)
    if rv["status"] != "failed":
        raise ReviewBlocked(f"only a failed review can be extended; this one is {rv['status']}")
    if session.execute(text("SELECT 1 FROM rule_gate_samples WHERE review_id = CAST(:i AS uuid) AND origin = 'top_up' "
                            "LIMIT 1"), {"i": review_id}).scalar():
        raise ReviewBlocked("this review was already extended once")
    session.execute(text("UPDATE rule_gate_reviews SET status = 'sampling', reason = NULL, closed_at = NULL, "
                         "closed_by = NULL, closed_by_label = NULL WHERE id = CAST(:i AS uuid)"), {"i": review_id})
    _queue("workers.tasks.rule_gate.draw_sample", tenant_id, review_id, "top_up")
    return _fetch(session, tenant_id, review_id)


def close(session, tenant_id: str, review_id: str, actor: Any) -> dict:
    """Turn the verdicts into a status. Refused (``ReviewBlocked``) while rows are open, when more than 20% are unsure,
    or when the closer made the candidate."""
    rv = _fetch(session, tenant_id, review_id, lock=True)
    if rv["status"] != "open":
        raise ReviewBlocked(f"the review is {rv['status']}, not open")
    c = _recount(session, tenant_id, review_id)
    if c["open"]:
        raise ReviewBlocked(f"{c['open']} records still need a verdict")
    if c["sample_size"] and c["unsure"] > MAX_UNSURE * c["sample_size"]:
        raise ReviewBlocked(f"{c['unsure']} of {c['sample_size']} records are unsure; at most 20% may be")
    uid, label = _who(session, tenant_id, actor)
    if rv["source"] in _SEPARATED and ((uid and uid == rv["created_by"])
                                       or (label != "system" and label == rv["created_by_label"])):
        raise ReviewBlocked("the person who wrote the rule cannot close its review")
    return _finish(session, tenant_id, review_id, actor)


def _finish(session, tenant_id: str, review_id: str, actor: Any) -> dict:
    rv = _fetch(session, tenant_id, review_id)
    th = thresholds(session, tenant_id)
    hits = int(rv["hits"] or 0)
    status, reason = decide(rv["correct"], rv["wrong"], rv["unsure"], hits, bool(rv["census"]), th)
    judged = rv["correct"] + rv["wrong"]
    prior = (rv["thresholds"] or {}).get("prior")
    switch = status == "failed" and rv["rule_id"] and prior == "provisional"
    if status == "failed" and prior == "grandfathered":
        reason = (reason or "") + "; the rule keeps running until a reviewer confirms it is switched off"
    uid, label = _who(session, tenant_id, actor)
    session.execute(text(
        "UPDATE rule_gate_reviews SET status = :s, reason = :r, \"precision\" = :p, precision_low = :lo, "
        "thresholds = CAST(:th AS jsonb), closed_by = CAST(:u AS uuid), closed_by_label = :l, closed_at = now() "
        "WHERE id = CAST(:i AS uuid)"),
        {"s": status, "r": reason, "p": round(rv["correct"] / judged, 4) if judged else None,
         "lo": round(wilson_low(rv["correct"], judged), 4) if judged else None,
         "th": json.dumps({**th, **({"prior": prior} if prior else {})}), "u": uid, "l": label, "i": review_id})
    if rv["rule_id"]:
        if status == "passed":
            _lift_suppression(session, tenant_id, rv["rule_id"])
        elif status == "provisional":
            _suppress(session, tenant_id, rv["rule_id"], th["provisional_days"])
        elif switch:
            _switch_off(session, tenant_id, rv, actor)
    _audit(session, tenant_id, actor, "rule_gate.close", review_id,
           {"status": status, "correct": rv["correct"], "wrong": rv["wrong"], "unsure": rv["unsure"],
            "source": rv["source"], "rule_id": rv["rule_id"]})
    return _fetch(session, tenant_id, review_id)


# ---------------------------------------------------------------- suppression and switch-off

def _suppress(session, tenant_id: str, rule_id: str, days: int) -> None:
    """Whole-rule suppression of a provisional rule (renewed while it stays provisional)."""
    session.execute(text("DELETE FROM rule_suppressions WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c "
                         "AND record_key IS NULL AND reason LIKE 'On trial:%'"), {"t": str(tenant_id), "c": rule_id})
    session.execute(text(
        "INSERT INTO rule_suppressions (tenant_id, check_id, record_key, reason, expires_at) "
        "VALUES (CAST(:t AS uuid), :c, NULL, 'On trial: too few failing records to estimate precision', :e)"),
        {"t": str(tenant_id), "c": rule_id, "e": datetime.now(timezone.utc) + timedelta(days=int(days))})


def _lift_suppression(session, tenant_id: str, rule_id: str) -> None:
    session.execute(text("DELETE FROM rule_suppressions WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c "
                         "AND record_key IS NULL AND reason LIKE 'On trial:%'"), {"t": str(tenant_id), "c": rule_id})


def _switch_off(session, tenant_id: str, rv: dict, actor: Any) -> None:
    """Switch a running rule off through the writer's own revert (the same writes as ``rule_promotion.revert``,
    ``rule_versions`` to retired, ``rules.enabled = false``)."""
    p = {"t": str(tenant_id), "r": rv["rule_id"], "m": rv["module"]}
    if rv["source"] in ("learned", "lifecycle", "pack"):
        session.execute(text("UPDATE rule_versions SET state = 'retired', updated_at = now() WHERE rule_id = :r "
                             "AND state = 'active'"), p)
    elif rv["source"] == "promotion":
        session.execute(text("UPDATE rules SET enabled = false, source = 'yaml', updated_at = now() "
                             "WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND source = 'promotion' "
                             "AND split_part(name, ':', 1) = :r"), p)
        session.execute(text("UPDATE tenant_settings SET value = value #- ARRAY['promoted', CAST(:r AS text)] "
                             "WHERE tenant_id = CAST(:t AS uuid) AND key = :k"), {**p, "k": f"rule_promotion.{rv['module']}"})
    elif rv["source"] == "authored":
        session.execute(text("UPDATE rules SET enabled = false, updated_at = now() WHERE tenant_id = CAST(:t AS uuid) "
                             "AND module = :m AND source = 'custom' AND split_part(name, ':', 1) = :r"), p)
    _lift_suppression(session, tenant_id, rv["rule_id"])
    _audit(session, tenant_id, actor, "rule_gate.switched_off", rv["id"], {"rule_id": rv["rule_id"], "source": rv["source"]})


# ---------------------------------------------------------------- enforcement

def require(session, tenant_id: str, cand: Candidate) -> dict | None:
    """The one call an activation path makes. None when the gate is off; the passing review otherwise. Raises
    ``GateRequired`` (carrying the review, opened here when there is none) unless the review passes. In ``advise``
    mode it never raises and returns the review with ``advice: true``."""
    m = mode()
    if m == "off":
        return None
    rv = _find(session, tenant_id, cand)
    if rv is None or rv["status"] in ("revoked", "error"):
        rv = open_review(session, tenant_id, cand, cand.maker)
    if rv["status"] in PASSING:
        return rv
    if m == "advise":
        return {**rv, "advice": True}
    raise GateRequired(rv)


def bind_rule(session, tenant_id: str, review_id: str, rule_id: str) -> None:
    """Record the rule id an activation produced; a provisional review also puts the rule on trial (the
    whole-rule suppression), so it runs but does not move the score."""
    session.execute(text("UPDATE rule_gate_reviews SET rule_id = :r WHERE id = CAST(:i AS uuid) "
                         "AND tenant_id = CAST(:t AS uuid)"), {"r": rule_id, "i": str(review_id), "t": str(tenant_id)})
    rv = _fetch(session, tenant_id, review_id)
    if rv["status"] == "provisional":
        _suppress(session, tenant_id, rule_id, thresholds(session, tenant_id)["provisional_days"])


def switch_off(session, tenant_id: str, review_id: str, actor: Any) -> dict:
    """A reviewer confirms that a rule that ran before the gate, and failed its first sample review, is switched off."""
    rv = _fetch(session, tenant_id, review_id, lock=True)
    if rv["status"] != "failed" or (rv["thresholds"] or {}).get("prior") != "grandfathered" or not rv["rule_id"]:
        raise ReviewBlocked("only the failed review of a rule that was live before the gate can switch it off")
    _switch_off(session, tenant_id, rv, actor)
    return rv


def revoke(session, tenant_id: str, rule_id: str, reason: str) -> int:
    """A rule whose review no longer stands (it was demoted): its passing reviews become ``revoked`` and the next
    activation needs a new one. Returns the reviews revoked."""
    n = session.execute(text(
        "UPDATE rule_gate_reviews SET status = 'revoked', reason = :r WHERE tenant_id = CAST(:t AS uuid) "
        "AND rule_id = :c AND status IN ('passed', 'provisional', 'grandfathered')"),
        {"t": str(tenant_id), "c": rule_id, "r": reason}).rowcount or 0
    if n:
        _lift_suppression(session, tenant_id, rule_id)
        _audit(session, tenant_id, None, "rule_gate.revoked", rule_id, {"reason": reason, "reviews": n})
    return n


def passing_rules(session) -> dict[str, str]:
    """rule id -> gate hash of every rule with a passing review (RLS scopes the read)."""
    return {r[0]: r[1] for r in session.execute(text(
        "SELECT rule_id, rule_hash FROM rule_gate_reviews WHERE rule_id IS NOT NULL "
        "AND status IN ('passed', 'provisional', 'grandfathered') ORDER BY created_at"))}


def evidence(session, tenant_id: str, rule_id: str) -> dict | None:
    """The newest closed sample review of a rule: ``{correct, wrong, precision, precision_low, closed_at}``."""
    r = session.execute(text(
        "SELECT correct, wrong, \"precision\", precision_low, closed_at FROM rule_gate_reviews "
        "WHERE tenant_id = CAST(:t AS uuid) AND rule_id = :c AND status IN ('passed', 'failed', 'provisional') "
        "AND closed_at IS NOT NULL ORDER BY closed_at DESC LIMIT 1"), {"t": str(tenant_id), "c": rule_id}).fetchone()
    if r is None:
        return None
    return {"correct": r[0], "wrong": r[1], "precision": _num(r[2]), "precision_low": _num(r[3]),
            "closed_at": _iso(r[4])}


# ---------------------------------------------------------------- back-fill

def _live_rules(session) -> list[Candidate]:
    """Every induced rule that runs today, by the four writers (RLS scopes the reads)."""
    from checks.lifecycle import load_active_versions, shipped_rules

    out: list[Candidate] = []
    shipped = shipped_rules()
    proposals = {r[0]: str(r[1]) for r in session.execute(text(
        "SELECT rule_id, id FROM learned_rule_proposals WHERE rule_id IS NOT NULL"))}
    for rid, body in load_active_versions(session).items():
        if rid in shipped:
            continue
        if rid in proposals:
            out.append(Candidate("learned", proposals[rid], (body or {}).get("module") or "", rid, body or {}))
        else:
            out.append(Candidate("lifecycle", rid, (body or {}).get("module") or "", rid, body or {}))
    from checks.runner import generated_rule_ids

    gen = generated_rule_ids()
    for name, module, cond, source, sev in session.execute(text(
            "SELECT name, module, conditions, source, severity FROM rules WHERE enabled "
            "AND source IN ('promotion', 'custom')")):
        rid = (name or "").split(":", 1)[0].strip()
        if source == "promotion" and rid in gen:
            body = _generated_body(module, rid)
            out.append(Candidate("promotion", f"{module}:{rid}", module, rid, body))
        elif source == "custom":
            body = {**(_json(cond) or {}), "id": rid, "module": module, "severity": sev}
            out.append(Candidate("authored", f"{module}:{rid}", module, rid, body))
    return out


def _generated_body(module: str, rid: str) -> dict:
    try:
        from api.services import rule_promotion

        rule = next((r for r in rule_promotion.generated_rules(module) if r.get("id") == rid), None)
        return rule_promotion.gate_candidate(module, rule) if rule else {"id": rid, "module": module}
    except Exception:  # noqa: BLE001
        return {"id": rid, "module": module}


def grandfather(session, tenant_id: str) -> int:
    """Give every rule that runs today through one of the four paths and has no review a ``grandfathered`` row, so
    nothing live is held back. Sets the tenant setting ``rule_gate.grandfathered_at``. Returns the rows added."""
    have = {r[0] for r in session.execute(text("SELECT rule_id FROM rule_gate_reviews WHERE rule_id IS NOT NULL"))}
    n = 0
    for c in _live_rules(session):
        if c.rule_id in have:
            continue
        n += session.execute(text(
            "INSERT INTO rule_gate_reviews (tenant_id, source, source_ref, module, rule_id, rule_hash, rule_body, "
            "status, sample_size, created_by_label, thresholds) VALUES (CAST(:t AS uuid), :s, :r, :m, :rid, :h, "
            "CAST(:b AS jsonb), 'grandfathered', 0, 'system', '{}'::jsonb) "
            "ON CONFLICT (tenant_id, source, source_ref, rule_hash) DO NOTHING"),
            {"t": str(tenant_id), "s": c.source, "r": c.source_ref, "m": c.module, "rid": c.rule_id,
             "h": candidate_hash(c.body), "b": json.dumps(c.body, default=str)}).rowcount or 0
        have.add(c.rule_id)
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_at) VALUES (CAST(:t AS uuid), :k, "
        "CAST(:v AS jsonb), now()) ON CONFLICT (tenant_id, key) DO NOTHING"),
        {"t": str(tenant_id), "k": GRANDFATHERED_KEY, "v": json.dumps(datetime.now(timezone.utc).isoformat())})
    return n


def ensure_grandfathered(session, commit: bool = True) -> int:
    """What ``checks.overrides.load_overrides`` calls: grandfather the session's tenant once, on the first run after
    the gate arrives, so the backstop never holds back a rule that was live before it. One query when done."""
    tid = session.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar()
    if not tid:
        return 0
    if session.execute(text("SELECT 1 FROM tenant_settings WHERE key = :k AND tenant_id = CAST(:t AS uuid)"),
                       {"k": GRANDFATHERED_KEY, "t": tid}).scalar():
        return 0  # ponytail: the setting alone decides; a review made before the first run must not skip the back-fill
    n = grandfather(session, tid)
    if commit:
        session.commit()
    return n


# ---------------------------------------------------------------- reading

def get_review(session, tenant_id: str, review_id: str) -> dict:
    """A review with its samples."""
    rv = _fetch(session, tenant_id, review_id)
    rows = session.execute(text(
        "SELECT id::text AS id, ordinal, grain, record_key, field_values, origin, verdict, note, verdict_by_label "
        "FROM rule_gate_samples WHERE review_id = CAST(:i AS uuid) ORDER BY ordinal"), {"i": review_id}).fetchall()
    rv["samples"] = [{k: _json(v) if k == "field_values" else v for k, v in dict(r._mapping).items()} for r in rows]
    return rv


def list_reviews(session, tenant_id: str, *, status=None, module=None, source=None, limit=50, after=None) -> dict:
    """``{items, next, open}``: newest first, keyset-paged by ``after`` (the ``next`` of the previous page)."""
    limit = max(1, min(int(limit), 500))
    p = {"t": str(tenant_id), "s": status, "m": module, "src": source, "n": limit + 1, "ca": None, "ci": None}
    if after:
        ca, _, ci = str(after).partition("|")
        p["ca"], p["ci"] = ca, ci
    rows = session.execute(text(
        f"SELECT {_COLS}, (SELECT count(*) FROM rule_gate_samples s WHERE s.review_id = r.id AND s.verdict IS NULL) "
        "AS open_rows FROM rule_gate_reviews r WHERE tenant_id = CAST(:t AS uuid) "
        "AND (CAST(:s AS text) IS NULL OR status = :s) AND (CAST(:m AS text) IS NULL OR module = :m) "
        "AND (CAST(:src AS text) IS NULL OR source = :src) "
        "AND (CAST(:ca AS text) IS NULL OR (created_at, id) < (CAST(:ca AS timestamptz), CAST(:ci AS uuid))) "
        "ORDER BY r.created_at DESC, r.id DESC LIMIT :n"), p).fetchall()
    items = [_row(r, int(r._mapping["open_rows"])) for r in rows[:limit]]
    for i in items:
        i.pop("open_rows", None)
    nxt = f"{rows[limit - 1]._mapping['created_at'].isoformat()}|{rows[limit - 1]._mapping['id']}" \
        if len(rows) > limit else None
    n_open = session.execute(text("SELECT count(*) FROM rule_gate_reviews WHERE tenant_id = CAST(:t AS uuid) "
                                  "AND status = 'open'"), {"t": str(tenant_id)}).scalar()
    return {"items": items, "next": nxt, "open": int(n_open or 0)}


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    """Null the key, masked values and note of a subject's sample rows."""
    if not record_keys:
        return 0
    return session.execute(text(
        "UPDATE rule_gate_samples SET record_key = NULL, field_values = NULL, note = NULL "
        "WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(:k)"),
        {"t": str(tenant_id), "k": list(record_keys)}).rowcount or 0


def notify_open(session, tenant_id: str, review: dict) -> int:
    """Tell the users who may approve that a review is waiting. Counts and a link only."""
    from api.services.notifications import create_notification_sync
    from api.services.rbac import has_permission

    n = 0
    for u in session.execute(text("SELECT id::text AS id, role FROM users WHERE tenant_id = CAST(:t AS uuid) "
                                  "AND is_active"), {"t": str(tenant_id)}):
        if has_permission(u.role, "approve"):
            create_notification_sync(str(tenant_id), u.id, "rule_gate_review",
                                     f"Sample review waiting for rule {review.get('rule_id') or review['source_ref']}",
                                     f"{review.get('sample_size', 0)} records need a verdict.",
                                     f"/rules?view=sample-review&review={review['id']}", session)
            n += 1
    return n



# ---------------------------------------------------------------- loading a snapshot (worker and replay)

def latest_version(session, tenant_id: str, module: str) -> tuple[str, dict] | None:
    """(version id, metadata) of the newest finished version of ``module`` that stored a dataset."""
    from api.services.version_status import finished_sql

    r = session.execute(text(
        f"SELECT id::text, metadata FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) AND {finished_sql()} "
        "AND metadata->'modules' @> to_jsonb(CAST(:m AS text)) AND metadata->>'dataset_path' IS NOT NULL "
        "ORDER BY run_at DESC LIMIT 1"), {"t": str(tenant_id), "m": module}).fetchone()
    return (r[0], _json(r[1]) or {}) if r else None


def load_frames(session, tenant_id: str, version_id: str, module: str, rule: dict):
    """(frames, dictionary) of a stored version, the columns of ``rule`` only, lazily decoded; None when the version
    or its dataset is gone."""
    from api.services.source_design import dictionary_for
    from checks.runner import rule_columns
    from workers.dataset import load_dataset

    r = session.execute(text("SELECT metadata FROM analysis_versions WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id = CAST(:v AS uuid)"), {"t": str(tenant_id), "v": str(version_id)}).fetchone()
    meta = (_json(r[0]) if r else None) or {}
    if not meta.get("dataset_path"):
        return None
    d = dictionary_for(session, meta.get("system_id"))
    try:
        return load_dataset(meta["dataset_path"], d, [module], set(rule_columns(rule)), lazy=True)[0], d
    except Exception as e:  # noqa: BLE001 - a purged dataset
        logger.warning(f"dataset of version {version_id} not readable: {e}")
        return None
