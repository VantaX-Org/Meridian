"""Rule governance: which YAML checks run, and at what severity.

Sources, in order: HQ's catalogue (licence manifest → rules_hq_cache) sets
enabled + severity; the tenant's own Rules Engine toggle (rules table) can
only switch a check off. Unknown ids are ignored — HQ cannot inject logic.
One exception: a tenant ``rules`` row with ``source='promotion'`` and
``enabled=true`` (Aletheia rule promotion, api/services/rule_promotion.py)
re-enables a rule that ships disabled, but only when the id lives in a
``<module>.generated.yaml`` pack. It never re-enables a hand-written rule that
ships disabled, and an HQ ``rules_hq_cache`` entry for the id still wins.
A tenant's approved (active) rule version (checks/lifecycle.py) is merged onto
the rule as ``body``; tenant-authored rules arrive as extra rules.
Under MERIDIAN_RULE_GATE=enforce a promoted generated rule and an active version of an id that is not shipped are
applied only with a passing sample review (api/services/rule_gate.py); the ids held back come back under the reserved
key ``__gate_blocked__``.
"""

from __future__ import annotations

import json

from sqlalchemy import text

SEVERITIES = {"critical", "high", "medium", "low", "info"}


def generated_rule_ids() -> set[str]:
    """Ids shipped in a ``*.generated.yaml`` sidecar (the DDIC-derived packs)."""
    from checks.runner import generated_rule_ids as _ids
    return set(_ids())


def load_overrides(session, tables: dict[str, list[dict]] | None = None) -> dict[str, dict]:
    """``tables``: rows of T001 and T001W of the run's own extract, a second source for regional and country layers."""
    out: dict[str, dict] = {}
    try:
        for rid, enabled, severity in session.execute(
                text("SELECT id, enabled, severity FROM rules_hq_cache")).fetchall():
            out[rid] = {"enabled": bool(enabled), **({"severity": severity} if severity in SEVERITIES else {})}
    except Exception:  # table absent before migration 050 → no HQ governance yet
        session.rollback()
    promoted: set[str] = set()
    for name, enabled, source in session.execute(text("SELECT name, enabled, source FROM rules")).fetchall():
        rid = (name or "").split(":", 1)[0].strip()
        if rid and not enabled:
            out.setdefault(rid, {})["enabled"] = False
        elif rid and source == "promotion":
            promoted.add(rid)
    passing = _gate_passing(session)  # Phase 2 wave 5 backstop: None when the gate is not enforcing
    blocked: set[str] = set()
    if promoted:
        promoted = {r for r in promoted if "enabled" not in out.get(r, {})} & generated_rule_ids()
        if passing is not None:
            blocked |= promoted - passing.keys()
            promoted &= passing.keys()
        for rid in promoted:
            out.setdefault(rid, {})["enabled"] = True
    try:  # steward-approved Aletheia fix drafts (api/services/fix_drafter.py) become the rule's auto_fix
        for (v,) in session.execute(text("SELECT value FROM tenant_settings WHERE key LIKE 'fix_draft.%'")).fetchall():
            v = json.loads(v) if isinstance(v, str) else v
            if v.get("status") == "approved" and v.get("steps"):
                # the confidence the verification earned (api/services/fix_drafter._confidence), low when none is stored
                conf = v.get("confidence") if v.get("confidence") in ("high", "medium", "low") else "low"
                out.setdefault(v["rule_id"], {})["auto_fix"] = {"steps": v["steps"], "confidence": conf}
    except Exception:  # no tenant_settings table (older schema, unit tests)
        session.rollback()
    from checks.lifecycle import load_active_versions, shipped_rules
    shipped = shipped_rules() if passing is not None else {}
    for rid, body in load_active_versions(session).items():
        if passing is not None and rid not in shipped and rid not in passing:
            blocked.add(rid)  # an induced rule with no passing sample review does not run
            continue
        out.setdefault(rid, {})["body"] = body
    from api.config import settings
    if settings.rule_layers:  # regional and country entries (checks/layers.py); the lists are explicit, so a replay applies the same
        from checks import layers
        by_rule, unresolved = layers.load_for_overrides(session, tables)
        needs = getattr(unresolved, "needs", None)
        for rid, entries in by_rule.items():
            out.setdefault(rid, {})["layers"] = entries
        if unresolved:  # a layer whose countries cannot be mapped is named for the run's metadata, never applied by guesswork
            out[layers.UNRESOLVED_KEY] = {"codes": unresolved, **({"needs": needs} if needs else {})}  # needs: tables to sync
    if blocked:
        out["__gate_blocked__"] = sorted(blocked)  # type: ignore[assignment]  # the caller records it as the run's ``gate_blocked``
    return out


def _gate_passing(session) -> dict[str, str] | None:
    """rule id -> gate hash of every rule with a passing sample review, or None when the precision gate is not
    enforcing (api/services/rule_gate.py). The first run of a tenant grandfathers the rules that are live, so the
    backstop never holds one back. A database without the gate's tables has no backstop."""
    try:
        from api.services import rule_gate
        if rule_gate.mode() != "enforce":
            return None
        tid = session.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar()
        with session.begin_nested():  # a missing table undoes only this read, not the caller's pending work
            rule_gate.ensure_grandfathered(session)  # commits the back-fill, which ends a transaction-local tenant setting
        if tid:
            session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        with session.begin_nested():
            return rule_gate.passing_rules(session)
    except Exception:  # table absent before migration 226 or unit tests without a schema
        return None


def mined_and_custom_rules(session, modules, passing: dict[str, str] | None) -> tuple[list[dict], list[str]]:
    """Tenant rules a run adds: accepted mined dependencies and studio-authored checks. With the precision gate
    enforcing (``passing`` not None) a custom rule without a passing sample review is held back; returns
    ``(rules, held_back_ids)``."""
    rules: list[dict] = []
    held: list[str] = []
    for r in session.execute(text(
            "SELECT name, module, severity, description, conditions, source FROM rules "
            "WHERE source IN ('mined', 'custom') AND enabled AND module = ANY(:m) ORDER BY name"),
            {"m": list(modules)}):
        rid = r.name.split(":", 1)[0]
        if passing is not None and r.source == "custom" and rid not in passing:
            held.append(rid)
            continue
        rules.append({"id": rid, "module": r.module, "severity": r.severity,
                      "dimension": "consistency", "rule_authority": "customer_configured",
                      "message": r.description, **(r.conditions or {})})
    return rules, held


def apply(rules: list[dict], overrides: dict[str, dict] | None) -> list[dict]:
    # Identity fast path: nothing to disable or re-severity. Preserves the input list
    # object (a hot path for the common case) and skips the per-rule copy.
    if not overrides and all(r.get("enabled", True) for r in rules):
        return rules
    kept = []
    for r in rules:
        o = overrides.get(r.get("id", "")) if overrides else None
        # A rule ships enabled unless its YAML says otherwise (DDIC-derived rules are
        # disabled by default). A DB override can re-enable a disabled rule or disable
        # an enabled one; absent any override, the YAML default wins.
        if o is None:
            if r.get("enabled", True):
                kept.append(r)
        elif o.get("enabled", r.get("enabled", True) if set(o) <= {"auto_fix", "layers"} else True):
            kept.append({**r, **o.get("body", {}), **({"auto_fix": o["auto_fix"]} if "auto_fix" in o else {}), "id": r["id"],
                         **({"severity": o["severity"]} if "severity" in o else {}),
                         **({"_layers": o["layers"]} if o.get("layers") else {})})
    return kept
