"""Server-side request forgery guard for URLs a tenant administrator enters (webhooks, alert channels, the
OpenLineage endpoint).

``check`` refuses a URL unless it is https (http only with MERIDIAN_OUTBOUND_ALLOW_HTTP=1) and every address its
host resolves to is public: no private, loopback, link-local (cloud metadata 169.254.169.254 included), multicast,
reserved, unspecified or carrier-grade NAT address, and no IPv4 hidden in an IPv6 address. Hosts named in
MERIDIAN_OUTBOUND_ALLOWED_HOSTS (comma separated, exact names, off by default) skip the address check: that is how
an on-prem install lets a webhook reach an internal receiver.

``post`` checks at send time and never follows a redirect (a 3xx is an answer, so it counts as a failed delivery),
so a public host cannot bounce the request inward. Save time calls ``check(url, strict=False)``: the host is
resolved when it can be, and a name that does not resolve yet is accepted then and checked again at every send.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from typing import Any
from urllib.parse import urlsplit

ALLOW_HTTP_ENV = "MERIDIAN_OUTBOUND_ALLOW_HTTP"
ALLOWED_HOSTS_ENV = "MERIDIAN_OUTBOUND_ALLOWED_HOSTS"
TIMEOUT_SECONDS = 10
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


class UnsafeUrl(ValueError):
    """The URL may never be called (scheme, credentials, or a blocked address): final, retrying cannot help."""


class HostNotResolved(ConnectionError):
    """The host has no DNS answer right now: a transient failure, retried like any connection error."""


def _allowed_hosts() -> set[str]:
    return {h.strip().lower().rstrip(".") for h in os.getenv(ALLOWED_HOSTS_ENV, "").split(",") if h.strip()}


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is not None:
            return _blocked(inner)
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
            or ip.is_unspecified or ip in _CGNAT or not ip.is_global)


def _resolve(host: str, port: int) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]


def check(url: str, *, strict: bool = True) -> str:
    """``url`` stripped, or UnsafeUrl naming why it may not be called. ``strict=False`` (save time) accepts a host
    that does not resolve; every other rule still applies."""
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise UnsafeUrl("The URL is not valid.") from e
    allow_http = os.getenv(ALLOW_HTTP_ENV, "").strip().lower() in ("1", "true", "yes")
    if parts.scheme != "https" and not (parts.scheme == "http" and allow_http):
        raise UnsafeUrl("The URL must start with https://." if not allow_http else "The URL must be http:// or https://.")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeUrl("The URL has no host.")
    if parts.username or parts.password:
        raise UnsafeUrl("The URL may not carry a user name or password.")
    if host in _allowed_hosts():
        return url
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addrs = [host]
    elif host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrl(f"{host} is an internal host. An administrator can allow it with {ALLOWED_HOSTS_ENV}.")
    else:
        try:
            addrs = _resolve(host, port or (443 if parts.scheme == "https" else 80))
        except (socket.gaierror, UnicodeError) as e:
            if not strict:
                return url
            raise HostNotResolved(f"{host} has no DNS answer right now.") from e
    for a in addrs:
        if _blocked(ipaddress.ip_address(a.split("%")[0])):
            raise UnsafeUrl(f"{host} points to a private, loopback, link-local or reserved address. "
                            f"An administrator can allow an internal host with {ALLOWED_HOSTS_ENV}.")
    return url


def post(url: str, **kwargs: Any) -> Any:
    """requests.post after ``check``, never following a redirect, with a timeout. Raises UnsafeUrl (final) or
    HostNotResolved (retryable)."""
    import requests  # type: ignore[import-untyped]

    # ponytail: the name is resolved again by requests after the check (DNS rebinding window of one lookup);
    # pin the checked address with a custom adapter if a receiver is ever found racing it.
    check(url)
    kwargs.setdefault("timeout", TIMEOUT_SECONDS)
    kwargs["allow_redirects"] = False
    return requests.post(url, **kwargs)
