"""Offline deterministic provider: bundled reference data and algorithms only. Never opens a socket."""
from __future__ import annotations

import re
from typing import Optional

from api.services.country_normalisers import (normalise_phone, normalise_postcode, normalise_tax_number,
                                              resolve_land1)
from api.services.standardisers import title_case
from checks.enrichment import Suggestion
from checks.enrichment.reference import ENGLISH_ADDRESS, ISO_COUNTRIES, STREET_ABBR, UOM_ISO
from checks.enrichment.validators import (valid_au_abn, valid_bic, valid_br_cnpj, valid_in_gstin, valid_iso_currency,
                                          valid_iso_uom, valid_postcode, valid_uk_vat, valid_us_ein, valid_za_vat)

_TAX_CHECK = {"GB": valid_uk_vat, "ZA": valid_za_vat, "US": valid_us_ein, "IN": valid_in_gstin, "AU": valid_au_abn,
              "BR": valid_br_cnpj}
_TAX_KIND = {"US": "ein"}


def _iban_check():
    from checks.types.format_check import valid_iban  # late: format_check imports checks.enrichment.validators
    return valid_iban


class OfflineProvider:
    name = "offline"
    online = False

    def _s(self, ctx: dict, kind: str, orig: str, proposed: Optional[str], status: str, conf: str, **detail) -> Suggestion:
        return Suggestion(ctx.get("field", ""), kind, orig, proposed, status, conf, self.name, "offline", detail)

    def enrich(self, kind: str, value: str, ctx: dict) -> Optional[Suggestion]:
        fn = getattr(self, f"_{kind}", None)
        return fn(str(value), ctx) if fn else None

    def _country(self, v: str, ctx: dict) -> Suggestion:
        c = resolve_land1(v)
        if v.strip() in ISO_COUNTRIES:
            return self._s(ctx, "country", v, v, "valid", "high")
        if c and c in ISO_COUNTRIES:
            return self._s(ctx, "country", v, c, "normalised", "medium", rule="name_or_case_to_alpha2")
        return self._s(ctx, "country", v, None, "invalid", "low")

    def _currency(self, v: str, ctx: dict) -> Suggestion:
        u = v.strip().upper()
        if valid_iso_currency(u):
            return self._s(ctx, "currency", v, u, "valid" if u == v else "normalised", "high")
        return self._s(ctx, "currency", v, None, "invalid", "low")

    def _uom(self, v: str, ctx: dict) -> Suggestion:
        u = v.strip().upper()
        iso = UOM_ISO.get(u)
        if iso and iso != u:
            return self._s(ctx, "uom", v, iso, "normalised", "medium", rule="sap_unit_to_rec20")
        return self._s(ctx, "uom", v, u if valid_iso_uom(u) else None, "valid" if valid_iso_uom(u) else "invalid", "high")

    def _phone(self, v: str, ctx: dict) -> Suggestion:
        r = normalise_phone(v, ctx.get("land1"))
        ok = r.status in ("normalised", "unchanged")
        return self._s(ctx, "phone", v, r.value if ok else None, "valid" if r.status == "unchanged" else
                       "normalised" if ok else "invalid", "high" if ok else "low", rule="e164")

    def _postcode(self, v: str, ctx: dict) -> Suggestion:
        r = normalise_postcode(v, ctx.get("land1"))
        if r.status in ("normalised", "unchanged"):
            return self._s(ctx, "postcode", v, r.value, "valid" if r.status == "unchanged" else "normalised", "high")
        ok = valid_postcode(v, ctx.get("land1") or "")
        return self._s(ctx, "postcode", v, v if ok else None, "valid" if ok else "invalid", "high" if ok else "low")

    def _tax_id(self, v: str, ctx: dict) -> Suggestion:
        c = resolve_land1(ctx.get("land1")) or ""
        r = normalise_tax_number(v, c, _TAX_KIND.get(c, "vat"))
        cand = r.value if r.status in ("normalised", "unchanged") else None
        check = _TAX_CHECK.get(c)
        good = check(cand or v) if check else cand is not None
        if not good:
            return self._s(ctx, "tax_id", v, None, "invalid", "low", country=c)
        return self._s(ctx, "tax_id", v, cand or v, "valid" if (cand or v) == v else "normalised", "high", country=c)

    def _iban(self, v: str, ctx: dict) -> Suggestion:
        u = re.sub(r"\s", "", v).upper()
        ok = _iban_check()(u)
        return self._s(ctx, "iban", v, u if ok else None, ("valid" if u == v else "normalised") if ok else "invalid",
                       "high" if ok else "low")

    def _bic(self, v: str, ctx: dict) -> Suggestion:
        u = re.sub(r"\s", "", v).upper()
        ok = valid_bic(u)
        return self._s(ctx, "bic", v, u if ok else None, ("valid" if u == v else "normalised") if ok else "invalid",
                       "high" if ok else "low")

    def _address(self, v: str, ctx: dict) -> Suggestion:
        """Street line: collapse whitespace, title-case, expand English suffixes (English-address countries only)."""
        out = title_case(re.sub(r"\s+", " ", v).strip())
        if resolve_land1(ctx.get("land1")) in ENGLISH_ADDRESS:
            out = " ".join(STREET_ABBR.get(w.lower().rstrip("."), w) if i else w for i, w in enumerate(out.split()))
        return self._s(ctx, "address", v, out, "valid" if out == v else "normalised", "medium", rule="street_standard")
