"""Where each shipped rule comes from (``checks/rule_sources.generated.json``, written by
``scripts/derive_rule_sources.py``).

``source_of(rule_id)`` returns the stored source; ``describe(source, why)`` turns it into the one line a finding card
and an export show:

  sap_citation       "SAP: <the rule's own citation>"
  dictionary         "SAP dictionary: LFA1.LAND1 check table T005.LAND1"
  meridian_practice  "Meridian practice: <the rule's why_it_matters>"

Tenant custom rules are not in the file; they read as Meridian practice only if they are in it, else as no source.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

SOURCES_FILE = Path(__file__).resolve().parent / "rule_sources.generated.json"
REVIEWED_FILE = Path(__file__).resolve().parent / "sap_citations_reviewed.yaml"

# An SAP Note or KBA number as the repo writes it: "SAP Note 2265093", "KBA 3792944", "note 447805",
# "SAP Notes 2265093 and 2270419". Group 1 is the word, group 2 the first number, group 3 any listed after it.
CITATION = re.compile(r"\b(?:SAP[ -])?(notes?|kbas?)\s*(?:#|no\.?\s*)?(\d{5,8})((?:\s*(?:,|/|and)\s*\d{5,8})*)\b",
                      re.IGNORECASE)

_EVIDENCE = {
    "check_table": "check table",
    "picklist": "picklist",
    "foreign_key": "foreign key to",
    "domain_fixed_values": "fixed values of domain",
    "key_field": "key field of table",
    "primary_key": "primary key",
    "data_type": "data type",
}


def cited_numbers(text: str) -> list[tuple[str, str]]:
    """``[("SAP Note", "2265093"), ("KBA", "3792944"), ...]`` named in ``text``, first mention order, no repeats."""
    out: dict[str, str] = {}
    for m in CITATION.finditer(text or ""):
        kind = "KBA" if m.group(1).lower().startswith("kba") else "SAP Note"
        for num in [m.group(2), *re.findall(r"\d{5,8}", m.group(3) or "")]:
            out.setdefault(num, kind)
    return [(kind, num) for num, kind in out.items()]


@lru_cache(maxsize=1)
def _sources() -> dict[str, dict]:
    try:
        return json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def source_of(rule_id: object) -> Optional[dict]:
    """The stored source of a shipped rule; None for an id the library does not ship."""
    src = _sources().get(str(rule_id or ""))
    return dict(src) if src else None


def _proof_text(proof: dict) -> str:
    target = proof.get("target")
    what = _EVIDENCE.get(proof.get("evidence", ""), proof.get("evidence", ""))
    text = f"{proof['object']}: {what} {target}" if target else f"{proof['object']}: {what}"
    if proof.get("odata"):
        text += f" (OData {proof['odata']})"
    if proof.get("unconfirmed"):
        text += ", property not yet confirmed against a live $metadata"
    return text


def describe(source: Optional[dict], why: Optional[str] = None) -> Optional[str]:
    """The one-line basis for a card or an export column; ``why`` is the rule's why_it_matters."""
    if not source:
        return None
    kind = source.get("kind")
    if kind == "sap_citation":
        text = f"SAP: {source.get('citation')}"
        if source.get("dictionary"):
            text += f". SAP dictionary: {_proof_text(source['dictionary'])}"
        return text
    if kind == "dictionary":
        return f"SAP dictionary: {_proof_text(source['dictionary'])}"
    text = "Meridian practice"
    if why:
        text += f": {str(why).strip()}"
    if source.get("needs_citation"):
        text += " (regulatory citation pending review)"
    return text


def payload(rule_id: object, why: Optional[str] = None) -> Optional[dict]:
    """The source as the API returns it: the stored fields, the rationale for practice rules, and the one-line text."""
    src = source_of(rule_id)
    if not src:
        return None
    if src.get("kind") == "meridian_practice" and why:
        src["basis"] = str(why).strip()
    src["text"] = describe(src, why)
    return src
