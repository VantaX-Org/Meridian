"""Pluggable data enrichment for Meridian.

PRIVACY: nothing here sends master data out of the deployment unless the tenant switches an online provider on.
The tenant setting ``enrichment`` is ``{"online": {"gleif": bool, "vies": bool}}``; the default (no setting, or any
missing key) is offline only. Suggestions are never applied by this package: they flow into the fix suggestions
(``checks.fix_generator``) with provenance, and a steward approves them. The LLM is never given a Suggestion; it
sees aggregate shapes only (api/services/fix_drafter.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Optional, Protocol

VERSION = "1"


@dataclass(frozen=True)
class Suggestion:
    field: str                       # TABLE.FIELD the suggestion is for
    kind: str                        # country | currency | uom | phone | postcode | tax_id | iban | bic | address | lei | vat_lookup
    original: str
    proposed: Optional[str]          # None: checked, nothing to propose
    status: str                      # valid | normalised | invalid | enriched
    confidence: str                  # high | medium | low
    provider: str                    # offline | gleif | vies
    source: str                      # "offline" (reference data bundled in the image) | "online"
    detail: dict = dc_field(default_factory=dict)

    def provenance(self) -> dict[str, Any]:
        return {"provider": self.provider, "source": self.source, "kind": self.kind, "version": VERSION,
                "status": self.status, "confidence": self.confidence, **self.detail}


class Provider(Protocol):
    name: str
    online: bool

    def enrich(self, kind: str, value: str, ctx: dict) -> Optional[Suggestion]: ...


def enabled_providers(tenant_cfg: Optional[dict] = None, transport: Any = None) -> list[Provider]:
    """Offline provider always; an online provider only when the tenant explicitly set its flag to True."""
    from checks.enrichment.offline import OfflineProvider
    from checks.enrichment.online import ONLINE
    flags = (tenant_cfg or {}).get("online") or {}
    out: list[Provider] = [OfflineProvider()]
    out += [cls(transport=transport) for name, cls in ONLINE.items() if flags.get(name) is True]
    return out


def suggest(kind: str, value: str, ctx: dict, providers: list[Provider], field_name: str = "") -> list[Suggestion]:
    """Every provider's answer for one value; ``field_name`` fills Suggestion.field."""
    out = []
    for p in providers:
        s = p.enrich(kind, value, {**ctx, "field": field_name})
        if s is not None:
            out.append(s)
    return out


# rule ``format`` -> (suggestion kind, default country when the format is country specific)
FORMAT_KIND = {
    "iso_country": ("country", None), "iso_currency": ("currency", None), "iso_uom": ("uom", None),
    "bic": ("bic", None), "iban": ("iban", None), "e164": ("phone", None),
    "uk_vat": ("tax_id", "GB"), "za_vat": ("tax_id", "ZA"), "us_ein": ("tax_id", "US"), "in_gstin": ("tax_id", "IN"),
    "au_abn": ("tax_id", "AU"), "br_cnpj": ("tax_id", "BR"), "eu_vat": ("tax_id", None),
}


def suggestions_for_rule(rule: dict, records: list[dict], providers: list[Provider]) -> dict[str, Suggestion]:
    """record_key -> best Suggestion that proposes a value, for the failing records of one format_check rule."""
    kind, land = FORMAT_KIND.get(str(rule.get("format", "")).lower(), (None, None))
    if kind is None:
        return {}
    col = rule["field"].split(".")[-1]
    out: dict[str, Suggestion] = {}
    for r in records:
        key, val = r.get("record_key"), r.get(col, r.get(rule["field"]))
        if not key or val in (None, ""):
            continue
        ctx = {"land1": land or r.get("LAND1") or r.get("COUNTRY")}
        for s in suggest(kind, str(val), ctx, providers, rule["field"]):
            if s.proposed and s.proposed != s.original:
                out.setdefault(key, s)
    return out
