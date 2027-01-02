"""Give every shipped rule a source: where it comes from, stated so a reviewer can check it.

Each of the rules in ``checks/rules/<category>/*.yaml`` (hand-written packs and the DDIC sidecars) gets one entry in
``checks/rule_sources.generated.json``, keyed by rule id. Three kinds, in this order of precedence:

  sap_citation       the rule already cites SAP: its ``sap_reference`` text, or an SAP Note or KBA number named in its
                     own text (every such number must be in ``checks/sap_citations_reviewed.yaml``). Kept as written.
  dictionary         the rule is proved by the SAP data dictionary shipped in ``sap/dictionaries`` (sap.ddic):
                       check_table          the rule's value list is the field's DDIC check table
                       picklist             the value list is the field's SuccessFactors picklist
                       foreign_key          the rule's target is a DDIC foreign key of the field
                       domain_fixed_values  the permitted values are exactly the domain's fixed values
                       key_field            a presence check on a DDIC key field
                       primary_key          a uniqueness check over exactly the table's DDIC key
                       data_type            a date format check on a DATS field
  meridian_practice  anything else. The basis is the rule's own ``why_it_matters``; regulatory, statutory and ISO
                     rules without a citation are marked ``needs_citation`` and listed by ``--report``.

A rule that is dictionary-proved and also cites SAP keeps both: kind ``sap_citation`` with the dictionary proof beside
it. Nothing here invents a reference: a citation is copied from the rule, and a proof names only dictionary objects
that resolve in the bundle.

Usage::

    python scripts/derive_rule_sources.py            # write checks/rule_sources.generated.json
    python scripts/derive_rule_sources.py --check    # exit 1 if it is stale
    python scripts/derive_rule_sources.py --report   # counts, and the rules that need a citation
"""

from __future__ import annotations

import argparse
import glob
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from checks.rule_sources import SOURCES_FILE, cited_numbers  # noqa: E402
from sap.ddic import Field, get_dictionary  # noqa: E402

_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_CITES_IN = ("message", "why_it_matters", "sap_impact", "simplification_item", "s4_impact")
_NEEDS_CITATION = {"regulatory", "statutory", "iso_standard"}
_CANONICAL = ROOT / "sap" / "dictionaries" / "canonical"


def shipped_rules():
    """``(path, rule)`` for every rule, the same traversal tests/checks/test_claim_hygiene.py counts."""
    for f in sorted(glob.glob(str(ROOT / "checks/rules/*/*.yaml"))):
        if f.endswith("column_map.yaml"):
            continue
        doc = yaml.load(Path(f).read_text(encoding="utf-8"), Loader=_LOADER) or {}  # noqa: S506 safe loader
        for rule in (doc.get("rules") or []) if isinstance(doc, dict) else []:
            if isinstance(rule, dict) and "check_class" in rule:
                yield Path(f), rule


def _unverified_canonical() -> set[str]:
    """Canonical ``TABLE.FIELD`` whose OData property is marked ``verify: true`` (not confirmed against $metadata)."""
    out: set[str] = set()
    for path in sorted(_CANONICAL.glob("*.yaml")):
        doc = yaml.load(path.read_text(encoding="utf-8"), Loader=_LOADER) or {}  # noqa: S506 safe loader
        for table, spec in (doc.get("tables") or {}).items():
            for name, fspec in (spec.get("fields") or {}).items():
                if isinstance(fspec, dict) and fspec.get("verify"):
                    out.add(f"{table}.{name}".upper())
    return out


class Prover:
    def __init__(self) -> None:
        self.s4 = get_dictionary("s4hana")
        self.ecc = get_dictionary("ecc6")
        self.unverified = _unverified_canonical()

    def field(self, ref: object) -> Field | None:
        ref = str(ref or "")
        return self.s4.resolve(ref) or self.ecc.resolve(ref)

    def _proof(self, f: Field, evidence: str, target: str | None = None) -> dict:
        out = {"evidence": evidence, "object": f.qualified}
        if target:
            out["target"] = target
        if f.domain:
            out["domain"] = f.domain
        if f.source:
            out["odata"] = f.source  # canonical field: its SAP OData Entity.property
        out["provenance"] = f.provenance
        if f.qualified.upper() in self.unverified:
            out["unconfirmed"] = True  # property not yet confirmed against a live $metadata document
        return out

    def _reference(self, rule: dict, f: Field) -> dict | None:
        """The value list a referential or domain rule checks against, when the dictionary declares it."""
        explicit = (f"{rule['reference_table']}.{rule['reference_field']}".upper()
                    if rule.get("reference_table") and rule.get("reference_field") else None)
        if explicit:
            if f.check_ref and explicit == f.check_ref.upper():
                return self._proof(f, "check_table", f.check_ref)
            return self._foreign_key(f, *explicit.split(".", 1))
        if f.picklist:
            return self._proof(f, "picklist", f.picklist)
        if f.check_ref:
            return self._proof(f, "check_table", f.check_ref)
        return None

    def _foreign_key(self, f: Field, table: str, field: str) -> dict | None:
        t = self.s4.table(f.table) or self.ecc.table(f.table)
        for fk in (t.foreign_keys if t else ()):
            if (str(fk.get("field", "")).upper() == f.name and str(fk.get("foreign_table", "")).upper() == table.upper()
                    and str(fk.get("foreign_field", "")).upper() == field.upper()):
                return self._proof(f, "foreign_key", f"{table.upper()}.{field.upper()}")
        return None

    def prove(self, rule: dict) -> dict | None:
        cls = rule.get("check_class")
        f = self.field(rule.get("field"))
        if f is None:
            return None
        if f.provenance.startswith("canonical:"):
            # Meridian's canonical views flatten non-ABAP payloads, so their keys and the Ariba, Concur, fleet and
            # integration views are Meridian's declarations, not SAP's. Only a SuccessFactors field's own reference
            # (its Foundation Object or picklist, named by the OData property) counts as SAP ground truth.
            if f.provenance != "canonical:successfactors" or cls not in ("referential_check", "domain_value_check"):
                return None
            ref = self._reference(rule, f) if rule.get("live_reference") is not False else None
            return ref if ref and ref["evidence"] in ("check_table", "picklist") else None
        if cls == "referential_check":
            return self._reference(rule, f)
        if cls == "domain_value_check":
            if rule.get("live_reference") is not False and (ref := self._reference(rule, f)):
                return ref
            fixed = f.allowed_values()
            allowed = rule.get("allowed_values")
            if fixed and not rule.get("format") and (
                    allowed is None or {str(v).strip() for v in allowed} == {str(v).strip() for v in fixed}):
                return self._proof(f, "domain_fixed_values", f.domain)
            if rule.get("format") == "date" and f.type == "DATS":
                return self._proof(f, "data_type", f"DATS {f.length}")
            return None
        if cls == "exists_check" and not rule.get("negate"):
            targets = rule.get("target_fields") or []
            if rule.get("target_table") and len(targets) == 1:
                target = f"{rule['target_table']}.{targets[0]}".upper()
                if f.check_ref and target == f.check_ref.upper():
                    return self._proof(f, "check_table", f.check_ref)
                return self._foreign_key(f, *target.split(".", 1))
            return None
        if cls == "null_check" and f.key:
            return self._proof(f, "key_field", f.table)
        if cls == "uniqueness_check" and not rule.get("group_by") and not rule.get("unique_across"):
            t = self.s4.table(f.table) or self.ecc.table(f.table)
            cols = [str(c) for c in (rule.get("fields") or [rule.get("field")])]
            if t and t.keys and {c.upper() for c in cols} == {f"{t.name}.{k}" for k in t.keys}:
                return self._proof(f, "primary_key", ", ".join(f"{t.name}.{k}" for k in t.keys))
        return None


def _citation(rule: dict) -> dict | None:
    if rule.get("sap_reference"):
        return {"citation": str(rule["sap_reference"]).strip()}
    text = " ".join(str(rule.get(k) or "") for k in _CITES_IN)
    numbers = cited_numbers(text)
    if not numbers:
        return None
    return {"citation": "; ".join(f"{kind} {num}" for kind, num in numbers), "numbers": [n for _, n in numbers]}


def source_for(rule: dict, prover: Prover) -> dict:
    proof = prover.prove(rule)
    cite = _citation(rule)
    if cite:
        return {"kind": "sap_citation", **cite, **({"dictionary": proof} if proof else {})}
    if proof:
        return {"kind": "dictionary", "dictionary": proof}
    out: dict = {"kind": "meridian_practice"}
    if rule.get("rule_authority") in _NEEDS_CITATION:
        out["needs_citation"] = True
    return out


def build() -> tuple[str, dict[str, dict], dict[str, dict]]:
    prover = Prover()
    sources: dict[str, dict] = {}
    rules: dict[str, dict] = {}
    for _path, rule in shipped_rules():
        rid = str(rule["id"])
        if rid in sources:
            raise SystemExit(f"duplicate rule id {rid}: a source is keyed by id, so ids must be unique")
        sources[rid] = source_for(rule, prover)
        rules[rid] = rule
    lines = [f"{json.dumps(rid)}: {json.dumps(sources[rid], sort_keys=True, ensure_ascii=False)}" for rid in sorted(sources)]
    text = "{\n" + ",\n".join(lines) + "\n}\n"
    return text, sources, rules


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the sources file is stale")
    parser.add_argument("--report", action="store_true", help="print counts and the rules needing a citation")
    args = parser.parse_args()
    text, sources, rules = build()
    if args.report:
        kinds = Counter(s["kind"] for s in sources.values())
        evidence = Counter(s["dictionary"]["evidence"] for s in sources.values() if "dictionary" in s)
        for k, n in kinds.most_common():
            print(f"{k:20s} {n:6d}")
        print(f"{'TOTAL':20s} {sum(kinds.values()):6d}")
        print("\ndictionary proofs by evidence (including those beside a citation):")
        for k, n in evidence.most_common():
            print(f"  {k:20s} {n:6d}")
        todo = sorted(r for r, s in sources.items() if s.get("needs_citation"))
        print(f"\nregulatory, statutory or ISO rules with no citation yet: {len(todo)}")
        for rid in todo:
            print(f"  {rid:12s} {rules[rid].get('rule_authority'):14s} {str(rules[rid].get('message'))[:90]}")
        return 0
    current = SOURCES_FILE.read_text(encoding="utf-8") if SOURCES_FILE.exists() else None
    if args.check:
        if current != text:
            print(f"stale: {SOURCES_FILE.relative_to(ROOT)}; run scripts/derive_rule_sources.py")
            return 1
        print(f"rule sources are up to date ({len(sources)} rules)")
        return 0
    if current != text:
        SOURCES_FILE.write_text(text, encoding="utf-8")
    print(f"wrote sources for {len(sources)} rules to {SOURCES_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
