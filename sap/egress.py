"""Where a cloud connector may send its credentials (security review finding M3; OWASP ASVS V9.2.1, V12.6.1).

The S/4HANA Cloud, BTP, Ariba, Concur and Fieldglass connectors talk to their base URL and token URL over https
only. Every request their HTTP client sends carries the bearer token, the Basic credentials or the API key, so the
client is pinned to the base URL's origin (scheme, host, port): a next-page link or a request URL that points at
any other origin is refused before a byte is sent. A spoofed or compromised endpoint therefore cannot move the
credential to a host of its choosing. Redirects are not followed (httpx's default, kept).

The on-premise Gateway connector (sap/s4hana_onprem.py) uses the same pinned client but may use http: an internal
Gateway often has no public certificate. SuccessFactors keeps its own host rules (sap/successfactors.py).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

from .base import SAPConnectorError

# The cloud system types whose base URL and token URL must be https (successfactors: api/routes/systems._sf_urls).
HTTPS_ONLY_TYPES = ("s4hana_cloud", "btp", "ariba", "concur", "fieldglass")

_DEFAULT_PORTS = {"https": 443, "http": 80}


def origin(url: str) -> tuple[str, str, int | None]:
    """(scheme, host, port) of an absolute URL, lower-cased, default port filled in; ValueError if malformed."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower().rstrip("."), parts.port or _DEFAULT_PORTS.get(scheme)


def url_refusal(url: str, what: str = "base URL") -> str | None:
    """Why ``url`` may not carry a cloud credential, or None: https, a host, and no user name or password in it."""
    try:
        parts = urlsplit((url or "").strip())
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return f"The {what} is not a valid URL."
    if parts.scheme.lower() != "https":
        return f"The {what} must start with https://: credentials are never sent in cleartext."
    if not parts.hostname:
        return f"The {what} has no host."
    if parts.username or parts.password:
        return f"The {what} may not carry a user name or password."
    return None


def require_https(url: str, label: str, what: str = "base URL") -> str:
    """``url`` stripped, or SAPConnectorError when it is not an https URL with a host and no user info."""
    if msg := url_refusal(url, what):
        raise SAPConnectorError(f"{label}: {msg}")
    return url.strip()


def same_origin_link(base_url: str, link: str, label: str) -> str:
    """A server-supplied next-page link, when it stays on the base URL's origin; SAPConnectorError otherwise.
    A relative link is returned as it is (the client resolves it against its base URL)."""
    parts = urlsplit(link)
    if not parts.scheme and not parts.netloc:
        return link
    try:
        same = origin(link) == origin(base_url)
    except ValueError:
        same = False
    if not same:
        raise SAPConnectorError(f"{label}: the server's next-page link points to another host ({parts.hostname}); "
                                "not followed, so the credential stays with the configured system.")
    return link


def pinned_client(base_url: str, label: str, **kwargs: Any) -> httpx.Client:
    """httpx.Client for ``base_url`` whose every request must go to that origin (SAPConnectorError otherwise)."""
    home = origin(base_url)

    def _stay_home(request: httpx.Request) -> None:
        if origin(str(request.url)) != home:
            raise SAPConnectorError(f"{label}: refused a request to {request.url.host}, which is not the "
                                    "configured host; the credential is never sent elsewhere.")

    hooks = dict(kwargs.pop("event_hooks", None) or {})
    hooks["request"] = [_stay_home, *hooks.get("request", [])]
    kwargs.pop("follow_redirects", None)  # never follow: a redirect could carry the header to another host
    return httpx.Client(base_url=base_url, event_hooks=hooks, **kwargs)
