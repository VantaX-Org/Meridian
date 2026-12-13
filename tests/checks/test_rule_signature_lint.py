"""Rule hygiene: no two rules in one module may share a signature.

A signature is the check class plus every parameter that changes what the
check evaluates (field, pattern, allowed values, ``fail_when`` expression...).
Metadata (id, message, severity, fix text) is excluded.

Rules load per module (checks.runner), so the same signature in two different
modules (AR vs SD customer master, ecc vs s4_readiness) is deliberate coverage,
not waste: deleting either copy would drop a finding from that module's run.
Those are capped by a ratchet; within a module (hand-written file plus its
``.generated`` sidecar) a duplicate always fails.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import yaml

RULES = Path(__file__).resolve().parents[2] / "checks" / "rules"
META = {
    "id", "enabled", "severity", "dimension", "message", "why_it_matters",
    "rule_authority", "sap_impact", "fix_map", "record_fix_template",
    "auto_fix", "baseline", "s4_area", "s4_impact", "simplification_item",
    "evidence_key", "family_note",
}
# Cross-module duplicates today (measured 2026-12-09). Lower it when a
# duplicate is removed; raising it needs a reason.
CROSS_MODULE_CAP = 88


def _rules():
    for f in sorted(RULES.glob("**/*.yaml")):
        d = yaml.safe_load(f.read_text()) or {}
        rows = d.get("rules", []) if isinstance(d, dict) else d
        module = f.relative_to(RULES).as_posix().replace(".generated", "")
        for r in rows or []:
            if isinstance(r, dict) and "check_class" in r:
                yield module, r


def signature(rule: dict) -> str:
    return json.dumps({k: v for k, v in rule.items() if k not in META},
                      sort_keys=True, default=str)


def _groups():
    g = defaultdict(list)
    for module, r in _rules():
        g[signature(r)].append((module, r["id"]))
    return {k: v for k, v in g.items() if len(v) > 1}


def test_no_duplicate_signature_within_a_module():
    bad = []
    for sig, rows in _groups().items():
        seen = defaultdict(list)
        for module, rid in rows:
            seen[module].append(rid)
        bad += [(m, ids) for m, ids in seen.items() if len(ids) > 1]
    assert not bad, f"identical rules inside one module: {bad[:10]}"


def test_cross_module_duplicates_do_not_grow():
    n = sum(1 for rows in _groups().values() if len({m for m, _ in rows}) > 1)
    assert n <= CROSS_MODULE_CAP, f"{n} cross-module duplicate groups (cap {CROSS_MODULE_CAP})"


def test_signature_ignores_metadata_but_not_expression():
    a = {"id": "A", "check_class": "cross_field_check", "field": "T.F", "fail_when": "x > y", "severity": "low"}
    b = {**a, "id": "B", "severity": "high", "message": "m"}
    c = {**a, "fail_when": "x >= y"}
    assert signature(a) == signature(b)
    assert signature(a) != signature(c)
