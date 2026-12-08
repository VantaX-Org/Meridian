"""Triage the DDIC-derived rules: which may ship enabled, and why the rest stay off.

A derived rule (``<module>.generated.yaml``) is mechanically sound but used to ship disabled
wholesale. This script decides per rule, against what the extraction already reads, and writes
``scripts/ddic_rule_triage.yaml``, which ``scripts/generate_ddic_rules.py`` applies.

A rule is enabled only when enabling it costs nothing to extract and it can be judged:

  * ABAP (ecc, warehouse): every column it reads, and for a check-table rule the check table it
    is judged against, is already in the extraction plan of its module built from the enabled
    rules alone (``plan_modules(include_disabled=False)``). Enabling it therefore never widens a
    read, which matters on MARC/MARA-sized tables (see the WIDE_READ_CELLS history).
  * SuccessFactors, Ariba, Concur: the connector reads every mapped property of a table the
    hand-written pack touches, so the rule's table must be one of those and each column must have
    a source property. A picklist rule is judged against the picklists of read tables.

Everything else stays disabled with a ``disabled_reason`` saying what is missing.

    python scripts/triage_ddic_rules.py           # rewrite the decisions file
    python scripts/triage_ddic_rules.py --report  # counts only
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = Path(__file__).with_name("ddic_rule_triage.yaml")
CANONICAL = {"successfactors", "ariba", "concur"}

REASONS = {
    "field_not_extracted": "A field the rule reads is not in the module's extraction plan; enabling it would widen the SAP read.",
    "table_not_extracted": "The rule reads a table the module does not extract.",
    "check_table_not_extracted": "The check table the value is judged against is not extracted, so the rule could not be evaluated.",
    "no_source_property": "The field has no source property in the connector mapping, so it is never read.",
    "table_not_read": "The connector does not read this table for the module.",
}


def _cols(rule: dict) -> list[str]:
    from checks import auto_fix
    from checks.runner import extract_target_columns, rule_columns

    cols = rule_columns(rule) + extract_target_columns(rule) + auto_fix.columns(rule) + auto_fix.reference_columns(rule)
    return sorted({c for c in cols if "." in c})


def _abap_have(module: str) -> tuple[set[str], set[str], object, object]:
    from sap.ddic import get_dictionary
    from sap.extraction_plan import plan_modules

    ecc, s4 = get_dictionary("ecc6"), get_dictionary("s4hana")
    have, tables = set(), set()
    for d in (ecc, s4):
        for t, p in plan_modules([module], d, include_disabled=False).items():
            tables.add(t)
            have |= {f"{t}.{c}" for c in p.columns()}
    return have, tables, ecc, s4


def _decide_abap(rule: dict, have: set[str], tables: set[str], s4) -> str | None:
    for c in _cols(rule):
        t = c.split(".")[0]
        if s4.table(t) is None:
            continue
        if t not in tables:
            return "table_not_extracted"
        if c not in have:
            return "field_not_extracted"
    if rule.get("check_class") == "referential_check":
        f = s4.resolve(rule["field"])
        ref = f.check_ref if f is not None else None
        if ref and ref not in have:
            return "check_table_not_extracted"
    return None


def _canonical_tables(module: str) -> set[str]:
    from checks.frames import tables_of
    from checks.record_context import SF_CONTEXT_TABLES
    from checks.runner import _find_module_yaml, extract_target_columns, rule_columns

    wanted: set[str] = set()
    for r in yaml.safe_load(_find_module_yaml(module).read_text()).get("rules", []):
        wanted |= set(tables_of(rule_columns(r) + extract_target_columns(r)))
    return wanted | set(SF_CONTEXT_TABLES)


def _decide_canonical(rule: dict, wanted: set[str], d) -> str | None:
    for c in _cols(rule):
        table, field = c.split(".", 1)
        t = d.table(table)
        if t is None:
            continue
        if table not in wanted:
            return "table_not_read"
        f = t.fields.get(field)
        if f is None or (t.provenance.startswith("canonical:") and not f.source):
            return "no_source_property"
    return None


def triage() -> dict:
    from sap.ddic import dictionary_for_system

    enabled: dict[str, list[str]] = {}
    disabled: dict[str, dict[str, str]] = {}
    for path in sorted((ROOT / "checks" / "rules").rglob("*.generated.yaml")):
        category, module = path.parent.name, path.name[: -len(".generated.yaml")]
        rules = yaml.safe_load(path.read_text()).get("rules", [])
        if category in CANONICAL:
            wanted = _canonical_tables(module)
            d = dictionary_for_system(category)
            decide = lambda r: _decide_canonical(r, wanted, d)  # noqa: E731
        else:
            have, tables, _, s4 = _abap_have(module)
            decide = lambda r: _decide_abap(r, have, tables, s4)  # noqa: E731
        for r in rules:
            reason = decide(r)
            if reason is None:
                enabled.setdefault(module, []).append(r["id"])
            else:
                disabled.setdefault(module, {})[r["id"]] = reason
    return {"reasons": REASONS,
            "enabled": {m: sorted(v) for m, v in sorted(enabled.items())},
            "disabled": {m: dict(sorted(v.items())) for m, v in sorted(disabled.items())}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    data = triage()
    on = sum(len(v) for v in data["enabled"].values())
    off = Counter(r for v in data["disabled"].values() for r in v.values())
    print(f"enable {on}; keep disabled {sum(off.values())}: {dict(off.most_common())}")
    for m in sorted(set(data["enabled"]) | set(data["disabled"])):
        print(f"  {m:28s} on {len(data['enabled'].get(m, [])):4d}  off {len(data['disabled'].get(m, {})):4d}")
    if not args.report:
        head = ("# Written by scripts/triage_ddic_rules.py -- do not edit by hand; applied by\n"
                "# scripts/generate_ddic_rules.py. A rule id listed under enabled ships enabled: true;\n"
                "# every other derived rule ships disabled with the reason given here.\n")
        OUT.write_text(head + yaml.safe_dump(data, sort_keys=False, width=118), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
