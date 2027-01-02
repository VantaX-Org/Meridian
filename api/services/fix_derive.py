"""Executable fixes derived from a rule's type and its SAP source (checks/rule_sources.generated.json), never guessed.

``classify(rule)`` says, from the rule alone, whether Meridian can fix a failing value of it and on what basis:

  explicit          the rule's own ``auto_fix`` (or legacy ``fix_value``)
  snap_value_list   the value list the rule carries (``allowed_values``, ``reference_values``): a case, spacing or
                    leading-zero variant is snapped onto its one allowed code (implicit, checks/auto_fix._domain_snap)
  snap_domain       the domain's fixed values (DD07L), the same snap (implicit)
  snap_check_table  the check table or picklist the rule reads from the destination's configuration as it runs, the
                    same snap (implicit: the rule fails only against a list it was given)
  snap_target_keys  an existence rule on one field: snapped onto the one key the target table holds (ALPHA
                    conversion, case, spaces); drafted as ``snap_source``, never applied before approval
  date_dats         a date rule on a DATS 8 field: a date written in another layout is rewritten as YYYYMMDD; drafted
  conform_pattern   a pattern rule: reshaped (case, spaces, separators, zero padding) to match (implicit)
  copy_equal        a cross-field rule "A != B": the other field's value (implicit)

Every value a fix writes comes from the record itself, the destination's configuration rows, the domain's fixed values
or the target table: no fix here picks a value of its own. A rule with no derivable fix gets a reason code instead
(``NO_FIX``); the interface says it in words.

``candidates(rule)`` turns the same derivation into step lists for the rule as it ran (with its live reference, fixed
values and target keys attached by checks/runner.run_rule); fix_drafter verifies each by re-running the rule on the
corrected records before a steward sees it.
"""
from __future__ import annotations

import re
from typing import Optional

from checks import auto_fix
from checks.rule_sources import source_of

IMPLICIT = ("snap_value_list", "snap_domain", "snap_check_table", "conform_pattern", "copy_equal")
DERIVED = ("snap_target_keys", "date_dats")
KINDS = ("explicit", *IMPLICIT, *DERIVED)

# Why a failing value of a rule class cannot be fixed by a machine; the interface words each code.
NO_FIX = {
    "null_check": "blank_needs_person",
    "uniqueness_check": "duplicate_needs_merge",
    "freshness_check": "stale_needs_owner",
    "cross_field_check": "relation_needs_person",
    "exists_check": "reference_needs_person",
    "domain_value_check": "no_value_list",
    "referential_check": "multi_value",
    "regex_check": "no_pattern",
}
DEFAULT_REASON = "judgement_needed"

DATS = "%Y%m%d"
_DATS_TARGET = re.compile(r"^DATS\b")


def _evidence(rule: dict) -> str:
    src = source_of(rule.get("id")) or {}
    return str((src.get("dictionary") or {}).get("evidence") or src.get("kind") or "")


def _is_dats(rule: dict) -> bool:
    if rule.get("format") == "date":
        return True
    src = source_of(rule.get("id")) or {}
    d = src.get("dictionary") or {}
    return d.get("evidence") == "data_type" and bool(_DATS_TARGET.match(str(d.get("target") or "")))


def classify(rule: dict) -> tuple[Optional[str], Optional[str]]:
    """(fix kind, None) when a failing value of ``rule`` can be fixed, else (None, reason code)."""
    cc = rule.get("check_class")
    if rule.get("auto_fix") or rule.get("fix_value") is not None:
        return "explicit", None
    if cc == "domain_value_check":
        if _is_dats(rule):
            return "date_dats", None
        if rule.get("format"):
            return None, "no_value_list"  # an e-mail address or another free format comes from a person
        if rule.get("allowed_values"):
            return "snap_value_list", None
        ev = _evidence(rule)
        if ev == "domain_fixed_values" or rule.get("_ddic_fixed"):
            return "snap_domain", None
        if ev in ("check_table", "picklist") or rule.get("_live_reference") is not None:
            return "snap_check_table", None
        return None, "no_value_list"
    if cc == "referential_check":
        if rule.get("multi_value") == "chars":
            return None, "multi_value"
        return ("snap_value_list" if rule.get("reference_values") else "snap_check_table"), None
    if cc == "exists_check":
        if rule.get("negate") or len(rule.get("fields") or [rule.get("field")]) != 1 or not rule.get("field"):
            return None, "reference_needs_person"
        return "snap_target_keys", None
    if cc == "regex_check":
        return ("conform_pattern", None) if isinstance(rule.get("pattern"), str) else (None, "no_pattern")
    if cc == "cross_field_check" and auto_fix._equal_copy(rule):
        return "copy_equal", None
    return None, NO_FIX.get(str(cc), DEFAULT_REASON)


def basis(rule: dict, kind: Optional[str]) -> Optional[dict]:
    """Where the values a fix of ``kind`` writes come from: {kind, object, target} for the card and the draft."""
    if kind is None:
        return None
    d = (source_of(rule.get("id")) or {}).get("dictionary") or {}
    target = {
        "snap_value_list": "rule",
        "snap_domain": d.get("target") or d.get("domain"),
        "snap_check_table": rule.get("_reference_key") or d.get("target"),
        "snap_target_keys": f"{rule.get('target_table')}.{'+'.join(rule.get('target_fields') or [])}"
        if rule.get("target_table") else d.get("target"),
        "date_dats": "DATS 8",
        "conform_pattern": "rule",
        "copy_equal": "record",
        "explicit": "rule",
    }.get(kind)
    return {"kind": kind, "object": d.get("object") or rule.get("field"), "target": target}


def candidates(rule: dict) -> list[dict]:
    """Step lists derived from ``rule`` as it ran, each ``{"steps", "kind", "basis"}``; [] when none applies.
    The list a snap reads is resolved when the steps run (``snap_source``), so a draft never stores it."""
    kind, _ = classify(rule)
    out: list[dict] = []
    if kind in ("snap_value_list", "snap_domain", "snap_check_table", "snap_target_keys"):
        if auto_fix.source_values(rule):
            out.append({"steps": [{"op": "snap_source"}], "kind": kind})
    elif kind == "date_dats":
        out.append({"steps": [{"op": "date_format", "to": DATS}], "kind": kind})
    elif kind == "conform_pattern":
        out.append({"steps": [{"op": "conform", "pattern": rule["pattern"]}], "kind": kind})
    elif kind == "copy_equal":
        spec = auto_fix._equal_copy(rule)
        if spec:
            out.append({"steps": spec["steps"], "kind": kind})
    for c in out:
        c["basis"] = basis(rule, c["kind"])
    return out


def coverage(rules: list[dict]) -> dict:
    """Counts over ``rules``: explicit, implicit (the engine derives the fix as the rule runs), derived (a verified
    draft, approved by a second person, makes it executable), executable (the three together), by kind and the
    reasons of the rest."""
    by_kind: dict[str, int] = {}
    reasons: dict[str, int] = {}
    for r in rules:
        kind, why = classify(r)
        if kind:
            by_kind[kind] = by_kind.get(kind, 0) + 1
        else:
            reasons[str(why)] = reasons.get(str(why), 0) + 1
    explicit = by_kind.get("explicit", 0)
    implicit = sum(by_kind.get(k, 0) for k in IMPLICIT)
    derived = sum(by_kind.get(k, 0) for k in DERIVED)
    return {"rules": len(rules), "explicit": explicit, "implicit": implicit, "derived": derived,
            "executable": explicit + implicit + derived, "by_kind": by_kind, "no_fix": reasons}
