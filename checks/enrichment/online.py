"""Online provider stubs (GLEIF LEI, EU VIES). OFF by default: ``enabled_providers`` builds one only when the tenant
sets its flag. Each call is cached (TTL) and rate limited, and sends only the public identifier being looked up (a LEI
or a VAT number), never other master data. No transport is bundled for tests: pass ``transport(url) -> dict``.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Optional

from checks.enrichment import Suggestion
from checks.enrichment.validators import valid_lei


class RateLimited(Exception):
    pass


class _Online:
    name = ""
    online = True

    def __init__(self, transport: Optional[Callable[[str], dict]] = None, ttl: float = 86400.0,
                 per_minute: int = 30, clock: Callable[[], float] = time.monotonic):
        self._transport, self._ttl, self._per_min, self._clock = transport or self._http, ttl, per_minute, clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._calls: list[float] = []

    @staticmethod
    def _http(url: str) -> dict:  # only reached when a tenant enabled the provider and passed no transport
        import urllib.request
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=10) as r:  # noqa: S310
            return json.loads(r.read())

    def _get(self, url: str) -> dict:
        now = self._clock()
        hit = self._cache.get(url)
        if hit and now - hit[0] < self._ttl:
            return hit[1]
        self._calls = [t for t in self._calls if now - t < 60]
        if len(self._calls) >= self._per_min:
            raise RateLimited(self.name)
        self._calls.append(now)
        data = self._transport(url)
        self._cache[url] = (now, data)
        return data

    def enrich(self, kind: str, value: str, ctx: dict) -> Optional[Suggestion]:
        raise NotImplementedError

    def _s(self, ctx: dict, kind: str, orig: str, proposed: Optional[str], status: str, **detail) -> Suggestion:
        return Suggestion(ctx.get("field", ""), kind, orig, proposed, status, "high", self.name, "online", detail)


class GleifProvider(_Online):
    name = "gleif"
    URL = "https://api.gleif.org/api/v1/lei-records/{lei}"

    def enrich(self, kind: str, value: str, ctx: dict) -> Optional[Suggestion]:
        lei = value.strip().upper()
        if kind != "lei" or not valid_lei(lei):  # checksum first: no request for a malformed LEI
            return None
        attrs = self._get(self.URL.format(lei=lei)).get("data", {}).get("attributes", {})
        name = (attrs.get("entity", {}).get("legalName") or {}).get("name")
        return self._s(ctx, "lei", value, name, "enriched" if name else "invalid",
                       registration=(attrs.get("registration") or {}).get("status"))


class ViesProvider(_Online):
    name = "vies"
    URL = "https://ec.europa.eu/taxation_customs/vies/rest-api/ms/{cc}/vat/{num}"

    def enrich(self, kind: str, value: str, ctx: dict) -> Optional[Suggestion]:
        v = "".join(ch for ch in value.upper() if ch.isalnum())
        if kind != "tax_id" or len(v) < 4 or not v[:2].isalpha():
            return None
        d = self._get(self.URL.format(cc=v[:2], num=v[2:]))
        ok = bool(d.get("isValid"))
        return self._s(ctx, "vat_lookup", value, (d.get("name") or None) if ok else None,
                       "enriched" if ok else "invalid", registered=ok)


ONLINE = {"gleif": GleifProvider, "vies": ViesProvider}
