"""Intent check tests of a plain-language rule (docs/phase2/W5-scale-aletheia-spec.md section 5.5).

An authored draft is read back in words (``rule_authoring.paraphrase``) and tested on real records chosen by the engine
(``rule_authoring.build_tests``, built in the worker, never placed in a prompt). A steward says for each record
whether the rule should fail it, pass it or leave it out; an answer that differs from the engine's outcome is a
``mismatch`` and blocks approval. Approval opens the precision gate review and seeds it with the confirmed failing
records. Sync ``Session`` functions, tenant already set; nothing here commits.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text

from api.services import rule_gate
from api.services.rule_gate import ReviewBlocked, ReviewNotFound, _iso, _json, _who

logger = logging.getLogger("meridian.rule_tests")

_ICOLS = ("id::text AS id, draft_id::text AS draft_id, module, description, paraphrase, paraphrase_complete, "
          "status, version_id::text AS version_id, gate_review_id::text AS gate_review_id, rule_hash, "
          "created_by::text AS created_by, created_by_label, approved_by_label, created_at, approved_at")
_TCOLS = ("id::text AS id, ordinal, kind, grain, record_key, field_values, change_note, actual, expected, "
          "answered_by_label, answered_at")


def _intent(session, tenant_id: str, intent_id: str, lock: bool = False) -> dict:
    try:
        r = session.execute(text(f"SELECT {_ICOLS} FROM rule_intent_checks WHERE tenant_id = CAST(:t AS uuid) "
                                 f"AND id = CAST(:i AS uuid){' FOR UPDATE' if lock else ''}"),
                            {"t": str(tenant_id), "i": str(intent_id)}).fetchone()
    except Exception:  # noqa: BLE001 - not a uuid
        session.rollback()
        r = None
    if r is None:
        raise ReviewNotFound(intent_id)
    d = dict(r._mapping)
    d["created_at"], d["approved_at"] = _iso(d["created_at"]), _iso(d["approved_at"])
    return d


def _tests(session, intent_id: str) -> list[dict]:
    out = []
    for r in session.execute(text(f"SELECT {_TCOLS} FROM rule_tests WHERE intent_id = CAST(:i AS uuid) "
                                  "ORDER BY ordinal"), {"i": intent_id}):
        d = dict(r._mapping)
        d["field_values"], d["answered_at"] = _json(d["field_values"]), _iso(d["answered_at"])
        out.append(d)
    return out


def open_check(session, tenant_id: str, draft_id: str, description: str, actor: Any) -> dict:
    """Create the check for the draft's current rule (idempotent per rule hash) and queue the build. Raises
    ``ReviewNotFound`` when there is no such draft."""
    r = session.execute(text("SELECT domain, proposed_rule FROM ai_proposed_rules WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id = CAST(:d AS uuid) AND status = 'draft' AND domain LIKE 'dq_rule:%'"),
                        {"t": str(tenant_id), "d": str(draft_id)}).fetchone()
    if r is None:
        raise ReviewNotFound(draft_id)
    module, body = r[0].split(":", 1)[1], _json(r[1]) or {}
    h = rule_gate.candidate_hash(body)
    uid, label = _who(session, tenant_id, actor)
    session.execute(text("UPDATE rule_intent_checks SET status = 'stale' WHERE tenant_id = CAST(:t AS uuid) "
                         "AND draft_id = CAST(:d AS uuid) AND rule_hash <> :h AND status IN ('building', 'open')"),
                    {"t": str(tenant_id), "d": str(draft_id), "h": h})
    row = session.execute(text(
        "INSERT INTO rule_intent_checks (tenant_id, draft_id, module, description, rule_body, rule_hash, status, "
        "created_by, created_by_label) VALUES (CAST(:t AS uuid), CAST(:d AS uuid), :m, :ds, CAST(:b AS jsonb), :h, "
        "'building', CAST(:u AS uuid), :l) ON CONFLICT (tenant_id, draft_id, rule_hash) DO UPDATE SET "
        "description = EXCLUDED.description, status = CASE WHEN rule_intent_checks.status IN ('error', 'stale') "
        "THEN 'building' ELSE rule_intent_checks.status END RETURNING id::text, status"),
        {"t": str(tenant_id), "d": str(draft_id), "m": module, "ds": description, "b": json.dumps(body, default=str),
         "h": h, "u": uid, "l": label}).fetchone()
    if row[1] == "building":
        rule_gate._queue("workers.tasks.rule_gate.build_intent", tenant_id, row[0])
    return _intent(session, tenant_id, row[0])


def fill(session, tenant_id: str, intent_id: str, paraphrase: dict, tests: list[dict], version_id: str) -> None:
    """Store the reading and the tests the worker built (``rule_authoring.build_tests``); the check becomes ``open``."""
    from api.services import ledger

    it = _intent(session, tenant_id, intent_id, lock=True)
    key = ledger.tenant_key(session, tenant_id)
    session.execute(text("DELETE FROM rule_tests WHERE intent_id = CAST(:i AS uuid)"), {"i": intent_id})
    for i, t in enumerate(tests):
        ih = ledger.keyed(key, bytes.fromhex(t["input_digest"])) if t.get("input_digest") else None
        session.execute(text(
            "INSERT INTO rule_tests (tenant_id, intent_id, ordinal, kind, grain, record_key, key_hash, field_values, "
            "input_hash, change_note, actual) VALUES (CAST(:t AS uuid), CAST(:i AS uuid), :o, :k, :g, :rk, "
            "ledger_key_hash(CAST(:t AS uuid), :sc, :rk), CAST(:fv AS jsonb), :ih, :n, :a) "
            "ON CONFLICT (intent_id, kind, key_hash) DO NOTHING"),
            {"t": str(tenant_id), "i": intent_id, "o": i, "k": t["kind"], "g": t.get("grain"), "rk": t["record_key"],
             "sc": it["module"], "fv": json.dumps(t.get("field_values") or {}), "ih": ih, "n": t.get("change_note"),
             "a": t["actual"]})
    session.execute(text(
        "UPDATE rule_intent_checks SET paraphrase = :p, paraphrase_complete = :c, version_id = CAST(:v AS uuid), "
        "status = 'open' WHERE id = CAST(:i AS uuid)"),
        {"p": paraphrase["text"], "c": bool(paraphrase["complete"]), "v": version_id, "i": intent_id})


def get(session, tenant_id: str, intent_id: str) -> dict:
    """The check with its tests, and the answers of the previous check of the same draft that disagreed with the
    engine (``previous_mismatches``), so the author sees whether an edit fixed them."""
    it = _intent(session, tenant_id, intent_id)
    it["tests"] = _tests(session, intent_id)
    body = session.execute(text("SELECT rule_body FROM rule_intent_checks WHERE id = CAST(:i AS uuid)"), {"i": intent_id}).scalar()
    try:  # the rule as YAML: what an author reads when a part of it has no plain wording
        import yaml  # type: ignore[import-untyped]
        it["rule_text"] = yaml.safe_dump(_json(body) or {}, sort_keys=False, allow_unicode=True)
    except Exception:  # noqa: BLE001
        it["rule_text"] = None
    prev = session.execute(text(
        "SELECT id::text FROM rule_intent_checks WHERE tenant_id = CAST(:t AS uuid) AND draft_id = CAST(:d AS uuid) "
        "AND id <> CAST(:i AS uuid) AND status IN ('mismatch', 'stale') ORDER BY created_at DESC LIMIT 1"),
        {"t": str(tenant_id), "d": it["draft_id"], "i": intent_id}).scalar()
    it["previous_mismatches"] = [{"kind": t["kind"], "expected": t["expected"], "actual": t["actual"],
                                  "change_note": t["change_note"]} for t in (_tests(session, prev) if prev else [])
                                 if t["expected"] and t["expected"] != t["actual"]]
    return it


def for_draft(session, tenant_id: str, draft_id: str, rule_hash: str) -> dict | None:
    """The check of a draft's rule at ``rule_hash`` (``rule_gate.candidate_hash``), without its tests."""
    r = session.execute(text(f"SELECT {_ICOLS} FROM rule_intent_checks WHERE tenant_id = CAST(:t AS uuid) "
                             "AND draft_id = CAST(:d AS uuid) AND rule_hash = :h"),
                        {"t": str(tenant_id), "d": str(draft_id), "h": rule_hash}).fetchone()
    if r is None:
        return None
    d = dict(r._mapping)
    d["created_at"], d["approved_at"] = _iso(d["created_at"]), _iso(d["approved_at"])
    return d


def answer(session, tenant_id: str, intent_id: str, answers: list[dict], actor: Any) -> dict:
    """``[{test_id, expected}]`` with expected fail, pass or out_of_scope. ``{answered, open, mismatches}``; any answer
    that differs from the engine's outcome sets the check to ``mismatch``."""
    it = _intent(session, tenant_id, intent_id, lock=True)
    if it["status"] not in ("open", "mismatch"):
        raise ReviewBlocked(f"the check is {it['status']}, not open for answers")
    uid, label = _who(session, tenant_id, actor)
    done = 0
    for a in answers:
        if a.get("expected") not in ("fail", "pass", "out_of_scope"):
            raise ValueError("expected must be fail, pass or out_of_scope")
        done += session.execute(text(
            "UPDATE rule_tests SET expected = :e, answered_by = CAST(:u AS uuid), answered_by_label = :l, "
            "answered_at = now() WHERE id = CAST(:i AS uuid) AND intent_id = CAST(:n AS uuid)"),
            {"e": a["expected"], "u": uid, "l": label, "i": str(a["test_id"]), "n": intent_id}).rowcount or 0
    tests = _tests(session, intent_id)
    bad = [t["id"] for t in tests if t["expected"] and t["expected"] != t["actual"]]
    session.execute(text("UPDATE rule_intent_checks SET status = :s WHERE id = CAST(:i AS uuid)"),
                    {"s": "mismatch" if bad else "open", "i": intent_id})
    return {"answered": done, "open": sum(1 for t in tests if not t["expected"]), "mismatches": bad}


def approve(session, tenant_id: str, intent_id: str, actor: Any, read_rule_text: bool = False) -> dict:
    """Approve the check and open the precision gate review of the draft's rule (source ``authored``), seeded with the
    confirmed real failing records as correct verdicts; derived tests are not copied. Raises ``ReviewBlocked`` (409)
    for a mismatch or an unanswered test, and ``ValueError`` (422) when the reading is incomplete and the rule text
    was not confirmed read."""
    it = _intent(session, tenant_id, intent_id, lock=True)
    if it["status"] == "mismatch":
        raise ReviewBlocked("a test was answered differently from what the rule does; edit the rule or the description")
    if it["status"] != "open":
        raise ReviewBlocked(f"the check is {it['status']}, not open for approval")
    tests = _tests(session, intent_id)
    if n := sum(1 for t in tests if not t["expected"]):
        raise ReviewBlocked(f"{n} tests are not answered yet")
    if not it["paraphrase_complete"] and not read_rule_text:
        raise ValueError("part of this rule has no plain reading: confirm that you read the rule text")
    body = _json(session.execute(text("SELECT rule_body FROM rule_intent_checks WHERE id = CAST(:i AS uuid)"),
                                 {"i": intent_id}).scalar()) or {}
    cand = rule_gate.Candidate("authored", it["draft_id"], it["module"], None, body)
    review = rule_gate.open_review(session, tenant_id, cand, {"user_id": it["created_by"], "label": it["created_by_label"]},
                                   intent_id)
    uid, label = _who(session, tenant_id, actor)
    if review["status"] in ("sampling", "open"):
        for t in session.execute(text(
                "SELECT grain, record_key, key_hash, field_values FROM rule_tests WHERE intent_id = CAST(:i AS uuid) "
                "AND kind = 'real_fail' AND expected = 'fail'"), {"i": intent_id}):
            session.execute(text(
                "INSERT INTO rule_gate_samples (tenant_id, review_id, ordinal, grain, record_key, key_hash, "
                "field_values, origin, verdict, verdict_by, verdict_by_label, verdict_at) VALUES (CAST(:t AS uuid), "
                "CAST(:r AS uuid), (SELECT count(*) FROM rule_gate_samples WHERE review_id = CAST(:r AS uuid)), :g, "
                ":k, :h, CAST(:v AS jsonb), 'intent_test', 'correct', CAST(:u AS uuid), :l, now()) "
                "ON CONFLICT (review_id, key_hash) DO NOTHING"),
                {"t": str(tenant_id), "r": review["id"], "g": t.grain, "k": t.record_key, "h": t.key_hash,
                 "v": json.dumps(_json(t.field_values) or {}), "u": uid, "l": label})
        rule_gate._recount(session, tenant_id, review["id"])
        review = rule_gate._fetch(session, tenant_id, review["id"])
    session.execute(text(
        "UPDATE rule_intent_checks SET status = 'approved', gate_review_id = CAST(:r AS uuid), "
        "approved_by = CAST(:u AS uuid), approved_by_label = :l, approved_at = now() WHERE id = CAST(:i AS uuid)"),
        {"r": review["id"], "u": uid, "l": label, "i": intent_id})
    rule_gate._audit(session, tenant_id, actor, "rule_intent.approved", intent_id,
                     {"draft_id": it["draft_id"], "tests": len(tests), "gate_review": review["id"]})
    return {"intent": get(session, tenant_id, intent_id), "review": review}


def bind_rule(session, tenant_id: str, intent_id: str, rule_id: str) -> None:
    """Attach the published rule id to the tests, so a later version of the rule is replayed on them."""
    session.execute(text("UPDATE rule_tests SET rule_id = :r WHERE tenant_id = CAST(:t AS uuid) "
                         "AND intent_id = CAST(:i AS uuid)"), {"r": rule_id, "t": str(tenant_id), "i": intent_id})


def list_for_rule(session, tenant_id: str, rule_id: str) -> dict:
    """``{items, last_replay}`` of the tests bound to a rule."""
    items = []
    for r in session.execute(text(f"SELECT {_TCOLS} FROM rule_tests WHERE tenant_id = CAST(:t AS uuid) "
                                  "AND rule_id = :r ORDER BY intent_id, ordinal"), {"t": str(tenant_id), "r": rule_id}):
        d = dict(r._mapping)
        d["field_values"], d["answered_at"] = _json(d["field_values"]), _iso(d["answered_at"])
        items.append(d)
    last = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                           {"t": str(tenant_id), "k": f"rule_tests.last_replay.{rule_id}"}).scalar()
    return {"items": items, "last_replay": _json(last) if last else None}


def reanswer(session, tenant_id: str, rule_id: str, test_id: str, expected: str, actor: Any) -> dict:
    """The author re-answers a bound test whose outcome changed with a new version; recorded in the audit log."""
    if expected not in ("fail", "pass", "out_of_scope"):
        raise ValueError("expected must be fail, pass or out_of_scope")
    uid, label = _who(session, tenant_id, actor)
    old = session.execute(text("SELECT expected FROM rule_tests WHERE id = CAST(:i AS uuid) AND rule_id = :r "
                               "AND tenant_id = CAST(:t AS uuid) FOR UPDATE"),
                          {"i": str(test_id), "r": rule_id, "t": str(tenant_id)}).fetchone()
    if old is None:
        raise ReviewNotFound(test_id)
    session.execute(text("UPDATE rule_tests SET expected = :e, actual = :e, answered_by = CAST(:u AS uuid), "
                         "answered_by_label = :l, answered_at = now() WHERE id = CAST(:i AS uuid)"),
                    {"e": expected, "u": uid, "l": label, "i": str(test_id)})
    rule_gate._audit(session, tenant_id, actor, "rule_test.reanswered", str(test_id),
                     {"rule_id": rule_id, "from": old[0], "to": expected})
    return {"id": str(test_id), "expected": expected}


def replay(session, tenant_id: str, rule_id: str, body: dict) -> dict:
    """Run the stored tests of ``rule_id`` against a new version ``body`` on each test's own snapshot:
    ``{ok, results, stale, changed}``. A test whose snapshot is purged, whose record is gone or whose judged values
    changed is ``stale`` (reported, not failed); a test whose outcome flipped is in ``changed``. A rule with no
    bound tests, or a database without the tables, replays nothing and is ok."""
    from api.services import ledger
    from api.services.rule_authoring import replay_tests
    from checks.lifecycle import effective

    empty = {"ok": True, "results": [], "stale": [], "changed": []}
    try:
        rows = session.execute(text(
            "SELECT t.id::text AS id, t.kind, t.record_key, t.expected, t.actual, t.input_hash, c.version_id::text AS v, "
            "c.module FROM rule_tests t JOIN rule_intent_checks c ON c.id = t.intent_id WHERE "
            "t.tenant_id = CAST(:t AS uuid) AND t.rule_id = :r AND t.expected IS NOT NULL"),
            {"t": str(tenant_id), "r": rule_id}).fetchall()
    except Exception:  # noqa: BLE001 - before migration 227
        session.rollback()
        return empty
    if not rows:
        return empty
    rule = {**effective(rule_id, body), "module": body.get("module") or rows[0].module}
    key = ledger.tenant_key(session, tenant_id)
    results, stale, changed = [], [], []
    by_version: dict[str | None, list] = {}
    for r in rows:
        by_version.setdefault(r.v, []).append(r)
    for v, group in by_version.items():
        loaded = rule_gate.load_frames(session, tenant_id, v, group[0].module, rule) if v else None
        if loaded is None:
            stale += [{"test_id": r.id, "reason": "snapshot is no longer stored"} for r in group]
            continue
        got = replay_tests(rule, loaded[0], [dict(id=r.id, kind=r.kind, record_key=r.record_key, expected=r.expected)
                                             for r in group])
        for r, g in zip(group, got):
            if g["stale"]:
                stale.append({"test_id": r.id, "reason": "record not found in the snapshot"})
            elif (g["ok"] and g.get("digest") and r.input_hash is not None and r.kind != "derived_fail"
                  and ledger.keyed(key, bytes.fromhex(g["digest"])) != bytes(r.input_hash)):
                # (a flipped outcome is always a change: the digest covers the rule's own columns, so an edit that
                # moves the rule to another field changes it too, and must not hide the flip)
                stale.append({"test_id": r.id, "reason": "the record's judged values changed"})
            elif not g["ok"]:
                changed.append({"test_id": r.id, "kind": r.kind, "expected": r.expected, "actual": g["actual"]})
            results.append({**g, "test_id": r.id})
    out = {"ok": not changed, "results": results, "stale": stale, "changed": changed}
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_at) VALUES (CAST(:t AS uuid), :k, "
        "CAST(:v AS jsonb), now()) ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"),
        {"t": str(tenant_id), "k": f"rule_tests.last_replay.{rule_id}",
         "v": json.dumps({"at": _iso(session.execute(text("SELECT now()")).scalar()), "ok": out["ok"],
                          "tests": len(rows), "changed": len(changed), "stale": len(stale)})})
    return out


def erase_subject(session, tenant_id: str, record_keys: list[str]) -> int:
    """Null the key, masked values and change note of a subject's test rows."""
    if not record_keys:
        return 0
    return session.execute(text(
        "UPDATE rule_tests SET record_key = NULL, field_values = NULL, change_note = NULL "
        "WHERE tenant_id = CAST(:t AS uuid) AND record_key = ANY(:k)"),
        {"t": str(tenant_id), "k": list(record_keys)}).rowcount or 0
