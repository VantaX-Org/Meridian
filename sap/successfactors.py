"""SuccessFactors OData V2 connector.

Implements CloudSAPConnector for SAP SuccessFactors Employee Central and
related modules. All 10 SF modules are mapped to their OData entity sets.

Usage:
    from sap.successfactors import SuccessFactorsConnector
    from sap.base import CloudConnectionParams

    params = CloudConnectionParams(
        base_url="https://api12.successfactors.eu",
        company_id="acmeCorp",
        auth_type="basic",
        username="admin",
        password="secret",
    )
    with SuccessFactorsConnector() as sf:
        sf.connect(params)
        df = sf.read_entity_set("PerPersonal", select=["personIdExternal", "firstName"])
"""

from __future__ import annotations

import base64
import functools
import json
import logging
import os
import random
import re
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Optional

import httpx
import pandas as pd

from .base import CloudConnectionParams, CloudSAPConnector, SAPConnectorError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate-limit and pagination defaults
# ---------------------------------------------------------------------------

_RATE_LIMIT_BACKOFF_SECONDS = 2.0
# Retries of one request on 429, 5xx and transport errors (timeouts, resets): exponential backoff with jitter, or the
# server's Retry-After, bounded by a count and a time budget. A refused sign-in is never retried (lockout guard).
_MAX_RETRIES = int(os.getenv("MERIDIAN_SF_MAX_RETRIES", "8"))
_RETRY_BUDGET_S = float(os.getenv("MERIDIAN_SF_RETRY_BUDGET_S", "600"))
_BACKOFF_CAP_S = 60.0
_RETRY_STATUS = (429, 500, 502, 503, 504)

# API call budget per tenant. SAP KBA 3792944 "API Rate Limits for SAP SuccessFactors FAQ": per-minute quotas that
# every integration on a tenant shares (no per-integration quota; every page of a read counts), announced from
# release 2608 in the RateLimit-Policy and RateLimit response headers, and enforced as hard limits (HTTP 429 with
# Retry-After) for all APIs of tenants provisioned from 1 January 2027. The KBA also lists /sfapi/v1/soap at 75 per
# minute; this connector sends no SOAP call.
SF_QUOTA_WINDOW_S = 60
SF_TENANT_QUOTA = 600  # every API call to the tenant
SF_UPSERT_QUOTA = 25  # /odata/v2/upsert
SF_METADATA_QUOTA = 25  # $metadata (the service's or one entity's)
SF_BATCH_QUOTA = 25  # $batch
# The share of each quota Meridian takes, leaving the rest to the tenant's other integrations (same KBA: they all
# draw on one budget). A RateLimit-Policy the tenant sends can lower a quota, never raise it above SAP's published one.
_BUDGET_SHARE = float(os.getenv("MERIDIAN_SF_RATE_SHARE", "0.7"))
_PUBLISHED = {"tenant": SF_TENANT_QUOTA, "upsert": SF_UPSERT_QUOTA, "metadata": SF_METADATA_QUOTA,
              "batch": SF_BATCH_QUOTA}
# Rows per server page (SF's customPageSize, at most 1000). 0 sends neither paging=snapshot nor customPageSize.
PAGE_SIZE = int(os.getenv("MERIDIAN_SF_PAGE_SIZE", "1000"))
UPSERT_CHUNK = 200
# SAP SuccessFactors API Reference Guide (OData V2), 2H 2026: at most 1,000 records in one upsert payload (Access
# Limits, p.263-264); purgeType values incremental (the default), full and record (MDF and User only) (p.161).
UPSERT_MAX = 1000
PURGE_TYPES = ("incremental", "full", "record")
# LGN0014 account locked, LGN0015 wrong username or password, LGN0016 password expired, LGN0022 user inactive.
_LOCKOUT_CODES = re.compile(r"LGN00(?:14|15|16|22)")


# Sign-in methods. SuccessFactors issues OAuth tokens only for the SAML 2.0 bearer grant: the assertion is signed
# here with the OAuth client's X.509 private key ("oauth2_saml"), or SF's own /oauth/idp signs it ("oauth2_saml_idp",
# which sends the private key to SF; SAP recommends it for testing). Basic auth is being retired by SAP on the SF APIs.
OAUTH_AUTH_TYPES = ("oauth2_client_credentials", "oauth2_saml", "oauth2_saml_idp")
SAML_AUTH_TYPES = ("oauth2_saml", "oauth2_saml_idp")
_SAML_GRANT = "urn:ietf:params:oauth:grant-type:saml2-bearer"
_TOKEN_REFRESH_MARGIN_S = 120  # a token is renewed this long before SF says it expires
# The API host of a SuccessFactors data centre (SAP's list of API servers): api<n>[preview|sales].successfactors.com|eu
# or api<n>.sapsf.com|eu|cn, plus the customer-specific hosts SAP gives under the same domains.
_SF_HOST = re.compile(r"^(?:[a-z0-9-]+\.)+(?:successfactors|sapsf)\.(?:com|eu|cn)$")


def rate_kinds(url: str) -> tuple[str, ...]:
    """The budgets a request to ``url`` draws on: the tenant's, plus upsert, $metadata or $batch's own."""
    path = url.split("?", 1)[0].rstrip("/")
    if path.endswith("/upsert"):
        return ("tenant", "upsert")
    if path.endswith("/$metadata"):
        return ("tenant", "metadata")
    if path.endswith("/$batch"):
        return ("tenant", "batch")
    return ("tenant",)


def parse_rate_header(value: str | None) -> list[dict[str, Any]]:
    """The members of a ``RateLimit-Policy`` (q quota, w window seconds, m soft/hard) or ``RateLimit`` (r remaining,
    t seconds to reset) header, KBA 3792944, as dicts: ``"name";q=600;w=60, ...`` with the name optional. Numbers
    become ints; an unreadable member is skipped."""
    out: list[dict[str, Any]] = []
    for member in (value or "").split(","):
        item: dict[str, Any] = {}
        for i, part in enumerate(p.strip() for p in member.split(";")):
            if "=" in part:
                k, v = (s.strip().strip('"') for s in part.split("=", 1))
                item[k.lower()] = int(v) if v.lstrip("-").isdigit() else v
            elif i == 0 and part:
                item["name"] = part.strip('"')
        if any(k != "name" for k in item):
            out.append(item)
    return out


class _Bucket:
    """One budget: at most ``limit`` calls in any ``window`` seconds (the times of the last ``limit`` calls are
    kept), no call before ``blocked_until`` (a 429's Retry-After), and none while the tenant's last RateLimit said
    r=0 until its reset."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit, self.window = limit, window
        self.calls: deque[float] = deque(maxlen=limit)
        self.blocked_until = 0.0
        self.server_left: int | None = None  # RateLimit r, counted down per call until server_reset
        self.server_reset = 0.0
        self.mode: str | None = None  # RateLimit-Policy m: soft or hard

    def wait(self, now: float) -> float:
        w = self.blocked_until - now
        if self.server_left is not None and self.server_left <= 0 and now < self.server_reset:
            w = max(w, self.server_reset - now)
        if len(self.calls) >= self.limit:
            w = max(w, self.calls[0] + self.window - now)
        return w

    def take(self, now: float) -> None:
        self.calls.append(now)
        if self.server_left is not None and now < self.server_reset:
            self.server_left -= 1


class RateGuard:
    """Every SuccessFactors call of one tenant, from every thread and every connector in the process, passes
    ``acquire`` first: it waits until each budget the call draws on (``rate_kinds``) has room. ``observe`` feeds
    back the tenant's RateLimit-Policy and RateLimit headers; ``block`` pauses a budget after a 429."""

    def __init__(self, share: float = _BUDGET_SHARE, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.share, self.clock, self.sleep = share, clock, sleep
        self._lock = threading.Lock()
        self._buckets: dict[str, _Bucket] = {}

    def _bucket(self, kind: str) -> _Bucket:
        b = self._buckets.get(kind)
        if b is None:
            b = self._buckets[kind] = _Bucket(max(1, int(_PUBLISHED[kind] * self.share)), SF_QUOTA_WINDOW_S)
        return b

    def acquire(self, kinds: tuple[str, ...]) -> float:
        """Wait for room in every budget of ``kinds``, then count the call in each. Returns the seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = self.clock()
                buckets = [self._bucket(k) for k in kinds]
                wait = max(b.wait(now) for b in buckets)
                if wait <= 0:
                    for b in buckets:
                        b.take(now)
                    return waited
            self.sleep(wait)
            waited += wait

    def block(self, kinds: tuple[str, ...], seconds: float) -> None:
        """No call on ``kinds`` for ``seconds`` (a 429's Retry-After), from any thread."""
        with self._lock:
            until = self.clock() + seconds
            for k in kinds:
                b = self._bucket(k)
                b.blocked_until = max(b.blocked_until, until)

    def observe(self, kinds: tuple[str, ...], headers: httpx.Headers) -> None:
        """Apply the answer's rate headers to the most specific budget the call drew on. A policy lowers the quota
        when it is stricter than SAP's published one; RateLimit r=0 (the KBA's "limit breach") pauses until t."""
        policy = parse_rate_header(headers.get("RateLimit-Policy"))
        state = [m for m in parse_rate_header(headers.get("RateLimit")) if isinstance(m.get("r"), int)]
        if not policy and not state:
            return
        with self._lock:
            kind = kinds[-1]
            b, now = self._bucket(kind), self.clock()
            rated = [m for m in policy if isinstance(m.get("q"), int) and isinstance(m.get("w"), int) and m["w"] > 0]
            if rated:
                p = min(rated, key=lambda m: m["q"] / m["w"])
                b.mode = str(p["m"]) if "m" in p else b.mode
                if p["q"] / p["w"] < _PUBLISHED[kind] / SF_QUOTA_WINDOW_S:
                    limit = max(1, int(p["q"] * self.share))
                    if (limit, p["w"]) != (b.limit, b.window):
                        b.limit, b.window, b.calls = limit, float(p["w"]), deque(b.calls, maxlen=limit)
            if state:
                s = min(state, key=lambda m: m["r"])
                t = s.get("t")
                reset = t if isinstance(t, int) else SF_QUOTA_WINDOW_S
                b.server_left, b.server_reset = s["r"], now + max(0, reset)

    def usage(self) -> dict[str, dict[str, Any]]:
        """Each budget's limit, window, calls in the current window and last policy mode seen."""
        with self._lock:
            now = self.clock()
            return {k: {"limit": b.limit, "window_s": b.window, "in_window": sum(t > now - b.window for t in b.calls),
                        "mode": b.mode} for k, b in self._buckets.items()}


# ponytail: one guard per tenant per process; API and worker processes each keep their own, and the tenant's own
# RateLimit/429 answers cover the gap. A shared store (Redis) if several processes call one tenant at full rate.
_GUARDS: dict[tuple[str, str], RateGuard] = {}
_GUARDS_LOCK = threading.Lock()


def rate_guard(host: str, company_id: str) -> RateGuard:
    """The process-wide guard of the tenant at ``host`` with ``company_id``."""
    key = (host.lower(), company_id or "")
    with _GUARDS_LOCK:
        g = _GUARDS.get(key)
        if g is None:
            g = _GUARDS[key] = RateGuard()
        return g


def sf_host_error(host: str) -> str | None:
    """Why ``host`` is not a SuccessFactors API host, or None."""
    if not _SF_HOST.match((host or "").lower()):
        return (f"{host or 'The host'} is not a SuccessFactors API host: use the data centre's API server, "
                "for example https://api2.successfactors.eu or https://api17.sapsf.com.")
    return None


def normalise_base_url(url: str) -> str:
    """The tenant's API root, ``https://<host>``: any path (``/odata/v2``, ``/odata/v2/$metadata``, a trailing slash),
    query or fragment is dropped, since the connector adds ``/odata/v2`` itself.

    Raises:
        ValueError: not https, credentials in the URL, or not a SuccessFactors API host.
    """
    from urllib.parse import urlsplit

    raw = (url or "").strip()
    parts = urlsplit(raw if "://" in raw else f"https://{raw}")
    if parts.scheme.lower() != "https":
        raise ValueError("The SuccessFactors base URL must use https.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ValueError("Leave the user and password out of the base URL: they go in their own fields.")
    host = (parts.hostname or "").lower()
    if msg := sf_host_error(host):
        raise ValueError(msg)
    return f"https://{host}" + (f":{parts.port}" if parts.port and parts.port != 443 else "")


def default_token_url(base_url: str) -> str:
    return normalise_base_url(base_url) + "/oauth/token"


def _pem_body(key: str) -> str:
    """The base64 body of the first private key in ``key`` (a PEM file, which may also hold the certificate, or the
    bare base64 body), without armour or line breaks: the form /oauth/idp wants."""
    m = re.search(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----(.*?)-----END \1-----", key or "", re.S)
    return re.sub(r"\s", "", m.group(2) if m else (key or ""))


def _load_private_key(key: str):
    from cryptography.hazmat.primitives.serialization import load_der_private_key, load_pem_private_key

    m = re.search(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?-----END \1-----", key or "", re.S)
    try:
        if m:
            return load_pem_private_key(m.group(0).encode(), password=None)
        return load_der_private_key(base64.b64decode(_pem_body(key)), password=None)
    except Exception as exc:  # the key text itself is never put in the message
        raise SAPConnectorError("The private key could not be read: paste the unencrypted PEM key of the OAuth "
                                "client's X.509 certificate.") from exc


def saml_assertion(client_id: str, user_id: str, token_url: str, private_key: str,
                   now: datetime | None = None, ttl_s: int = 600) -> str:
    """A SAML 2.0 assertion for SF's OAuth token endpoint, signed with the OAuth client's private key (enveloped
    RSA-SHA256 XML signature, exclusive c14n), base64-encoded. Same elements as the one SF's /oauth/idp issues:
    NameID = the API user id, Recipient = the token URL, audience www.successfactors.com, attribute api_key =
    the OAuth client id."""
    from xml.sax.saxutils import escape, quoteattr

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from lxml import etree

    key = _load_private_key(private_key)
    now = now or datetime.now(timezone.utc)

    def ts(d: datetime) -> str:
        return d.strftime("%Y-%m-%dT%H:%M:%SZ")

    aid, issued, nb, until = f"_{uuid.uuid4().hex}", ts(now), ts(now - timedelta(minutes=5)), ts(now + timedelta(seconds=ttl_s))
    xml = (
        '<saml2:Assertion xmlns:saml2="urn:oasis:names:tc:SAML:2.0:assertion" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'ID="{aid}" IssueInstant="{issued}" Version="2.0">'
        '<saml2:Issuer>www.successfactors.com</saml2:Issuer>'
        '<saml2:Subject><saml2:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified">'
        f'{escape(user_id)}</saml2:NameID>'
        '<saml2:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml2:SubjectConfirmationData NotOnOrAfter="{until}" Recipient={quoteattr(token_url)}/>'
        '</saml2:SubjectConfirmation></saml2:Subject>'
        f'<saml2:Conditions NotBefore="{nb}" NotOnOrAfter="{until}"><saml2:AudienceRestriction>'
        '<saml2:Audience>www.successfactors.com</saml2:Audience></saml2:AudienceRestriction></saml2:Conditions>'
        f'<saml2:AuthnStatement AuthnInstant="{issued}" SessionIndex="{aid}"><saml2:AuthnContext>'
        '<saml2:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport'
        '</saml2:AuthnContextClassRef></saml2:AuthnContext></saml2:AuthnStatement>'
        '<saml2:AttributeStatement><saml2:Attribute Name="api_key">'
        f'<saml2:AttributeValue xsi:type="xs:string">{escape(client_id)}</saml2:AttributeValue>'
        '</saml2:Attribute></saml2:AttributeStatement></saml2:Assertion>'
    )
    root = etree.fromstring(xml.encode())

    def c14n(el) -> bytes:
        return etree.tostring(el, method="c14n", exclusive=True, with_comments=False)

    digest = hashes.Hash(hashes.SHA256())
    digest.update(c14n(root))  # before the signature goes in: the enveloped-signature transform removes it
    ds = "http://www.w3.org/2000/09/xmldsig#"
    sig = etree.fromstring(
        f'<ds:Signature xmlns:ds="{ds}"><ds:SignedInfo>'
        '<ds:CanonicalizationMethod Algorithm="http://www.w3.org/2001/10/xml-exc-c14n#"/>'
        '<ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"/>'
        f'<ds:Reference URI="#{aid}"><ds:Transforms>'
        '<ds:Transform Algorithm="http://www.w3.org/2000/09/xmldsig#enveloped-signature"/>'
        '<ds:Transform Algorithm="http://www.w3.org/2001/10/xml-exc-c14n#"/></ds:Transforms>'
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f'<ds:DigestValue>{base64.b64encode(digest.finalize()).decode()}</ds:DigestValue>'
        '</ds:Reference></ds:SignedInfo><ds:SignatureValue/></ds:Signature>'.encode()
    )
    root.insert(1, sig)  # after Issuer, as the SAML schema orders it
    signed_info = sig[0]
    sig[1].text = base64.b64encode(key.sign(c14n(signed_info), padding.PKCS1v15(), hashes.SHA256())).decode()
    return base64.b64encode(etree.tostring(root)).decode()


_ODATA_DATE = re.compile(r"^/Date\((-?\d+)([+-]\d{4})?\)/$")


def odata_date(v: str) -> str:
    """``/Date(1704067200000)/`` → ``2024-01-01``; with a time of day → ISO timestamp (UTC)."""
    m = _ODATA_DATE.match(v)
    if not m:
        return v
    ts = datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc)
    return ts.strftime("%Y-%m-%d") if ts.hour == ts.minute == ts.second == 0 else ts.strftime("%Y-%m-%dT%H:%M:%S")


class SuccessFactorsConnector(CloudSAPConnector):
    """SAP SuccessFactors OData V2 connector.

    Supports OAuth 2.0 SAML bearer (assertion signed locally or by SF's /oauth/idp), basic auth
    (username@companyId, being retired by SAP) and OAuth 2.0 client credentials.
    Handles server-driven pagination (__next, only on the connection's own host) and SAP's API rate limits (the
    tenant's call budget, RateLimit-Policy and RateLimit headers, 429 Retry-After; KBA 3792944).
    """

    INTERFACE_SYSTEM = "successfactors"  # register entries are matched for this system type

    # ponytail: one lock for every connector in the process; per-instance if many tenants read at once
    _token_lock = threading.Lock()

    page_size: int | None = None  # SF customPageSize (the system's override); None keeps the MERIDIAN_SF_PAGE_SIZE default
    metadata_etag: str | None = None  # ETag of the last $metadata answer

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._params: CloudConnectionParams | None = None
        self._access_token: str | None = None
        self._auth_failed: str | None = None  # set on the first refused sign-in; no request is sent after it
        self._token_expires_at = 0.0  # time.monotonic() after which the OAuth token is renewed
        # this connector's share of the tenant budget: calls per budget, seconds waited for room, 429s answered
        self.rate_usage: dict[str, Any] = {"calls": {}, "waited_s": 0.0, "throttled": 0}
        self._usage_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self, params: CloudConnectionParams) -> None:
        """Authenticate and establish an HTTP session.

        Args:
            params: CloudConnectionParams with auth_type 'oauth2_saml' (assertion signed here with
                    ``private_key`` for ``username``, the API user id), 'oauth2_saml_idp' (SF's /oauth/idp signs
                    it), 'basic' (being retired by SAP) or 'oauth2_client_credentials'.

        Raises:
            SAPConnectorError: on a bad base URL or authentication failure.
        """
        try:
            base_url = normalise_base_url(params.base_url)
        except ValueError as exc:
            raise SAPConnectorError(str(exc)) from exc
        self._params = params

        headers: dict[str, str] = {
            "Accept": "application/json",
        }

        try:
            if params.auth_type == "basic":
                # SF basic auth uses username@companyId
                auth_user = f"{params.username}@{params.company_id}"
                self._client = httpx.Client(
                    base_url=base_url,
                    auth=(auth_user, params.password),
                    headers=headers,
                    timeout=120.0,
                )
                logger.info(
                    "SuccessFactors: connected via basic auth to %s (company %s)",
                    base_url,
                    params.company_id,
                )

            elif params.auth_type in OAUTH_AUTH_TYPES:
                self._access_token = self._get_oauth_token(params)
                headers["Authorization"] = f"Bearer {self._access_token}"
                self._client = httpx.Client(
                    base_url=base_url,
                    headers=headers,
                    timeout=120.0,
                )
                logger.info(
                    "SuccessFactors: connected via OAuth (%s) to %s (company %s)",
                    params.auth_type,
                    base_url,
                    params.company_id,
                )

            else:
                raise SAPConnectorError(
                    f"Unsupported auth_type '{params.auth_type}'. "
                    "Use 'oauth2_saml', 'oauth2_saml_idp' or 'basic'."
                )

        except httpx.HTTPError as exc:
            safe_msg = self._mask(str(exc))
            raise SAPConnectorError(
                f"SuccessFactors connection failed: {safe_msg}"
            ) from exc

    def _token_url(self, params: CloudConnectionParams) -> str:
        """The OAuth token endpoint: the stored one, or the data centre host's /oauth/token. A SAML token URL must be
        an https SuccessFactors host, since the assertion (and with /oauth/idp the private key) is sent to it."""
        if params.auth_type not in SAML_AUTH_TYPES:
            return params.token_url
        try:
            if not params.token_url:
                return default_token_url(params.base_url)
            host = normalise_base_url(params.token_url)  # the same host and scheme rules
        except ValueError as exc:
            raise SAPConnectorError(f"Token URL: {exc}") from exc
        return host + "/oauth/token"

    def _get_oauth_token(self, params: CloudConnectionParams) -> str:
        """Get a bearer token; it is kept until ``_TOKEN_REFRESH_MARGIN_S`` before it expires.

        SAML bearer (SAP's SF OAuth flow): POST /oauth/token with client_id, company_id, grant_type
        urn:ietf:params:oauth:grant-type:saml2-bearer and the base64 assertion, which is signed here with the client's
        private key, or (oauth2_saml_idp) issued by POST /oauth/idp with client_id, user_id, token_url and
        private_key. oauth2_client_credentials posts the client id and secret (for gateways in front of SF).

        Raises:
            SAPConnectorError: missing fields or a refused token request (secrets masked).
        """
        token_url = self._token_url(params)
        if not token_url:
            raise SAPConnectorError(
                "SuccessFactors OAuth requires token_url in connection params."
            )

        try:
            if params.auth_type in SAML_AUTH_TYPES:
                missing = [n for n, v in (("company ID", params.company_id), ("client ID (API key)", params.client_id),
                                          ("API user ID", params.username), ("private key", params.private_key)) if not v]
                if missing:
                    raise SAPConnectorError("SuccessFactors SAML sign-in needs the " + ", ".join(missing) + ".")
                if params.auth_type == "oauth2_saml_idp":
                    idp = httpx.post(token_url.rsplit("/oauth/token", 1)[0] + "/oauth/idp", timeout=30.0, data={
                        "client_id": params.client_id, "user_id": params.username, "token_url": token_url,
                        "private_key": _pem_body(params.private_key)})
                    idp.raise_for_status()
                    assertion = idp.text.strip()
                else:
                    assertion = saml_assertion(params.client_id, params.username, token_url, params.private_key)
                payload = {"client_id": params.client_id, "company_id": params.company_id,
                           "grant_type": _SAML_GRANT, "assertion": assertion}
            else:
                payload = {
                    "grant_type": "client_credentials",
                    "client_id": params.client_id,
                    "client_secret": params.client_secret,
                    "company_id": params.company_id,
                }
                if params.scope:
                    payload["scope"] = params.scope

            resp = httpx.post(token_url, data=payload, timeout=30.0)
            resp.raise_for_status()
            token_data = resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise SAPConnectorError(
                    "SuccessFactors OAuth response missing 'access_token'."
                )
            try:
                expires_in = int(token_data.get("expires_in") or 3600)
            except (TypeError, ValueError):
                expires_in = 3600
            self._token_expires_at = time.monotonic() + max(expires_in - _TOKEN_REFRESH_MARGIN_S, 30)
            logger.debug("SuccessFactors: OAuth token obtained, expires_in=%s", expires_in)
            return access_token

        except httpx.HTTPStatusError as exc:
            body = error_body(exc.response, self._mask)
            raise SAPConnectorError(
                f"SuccessFactors OAuth token request failed (HTTP {exc.response.status_code}): "
                f"{self._mask(body) if body else self._mask(str(exc))}"
            ) from exc
        except httpx.HTTPError as exc:
            safe_msg = self._mask(str(exc))
            raise SAPConnectorError(
                f"SuccessFactors OAuth token request failed: {safe_msg}"
            ) from exc

    def _refresh_token(self) -> None:
        assert self._client is not None and self._params is not None
        self._access_token = self._get_oauth_token(self._params)
        self._client.headers["Authorization"] = f"Bearer {self._access_token}"

    # ------------------------------------------------------------------
    # Entity set reading (OData V2)
    # ------------------------------------------------------------------

    def read_entity_set(
        self,
        entity_set: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
        from_date: str | None = None,
        expand: list[str] | None = None,
        to_date: str | None = None,
        on_page: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> pd.DataFrame:
        """Read an OData V2 entity set with pagination and rate-limit handling.

        Args:
            entity_set: OData entity set name (e.g. 'PerPersonal').
            select:     List of fields for $select. None = all fields.
            filter_expr: OData $filter expression string.
            top:        Maximum rows to return. 0 = no limit (all pages).
            from_date:  OData fromDate for effective-dated entities. None = as of today
                        (current record only); "1900-01-01" = full history.
            to_date:    OData toDate; with from_date "1900-01-01" and "9999-12-31" every past,
                        current and future-dated record is returned.
            expand:     Navigation properties for $expand. Their selected properties
                        ("nav/prop" in ``select``) come back as "nav/prop" columns: from the
                        related record in the row's defaultLanguage when both that and
                        "nav/locale" are selected, else the first non-blank one.
            on_page:    Called with each server page's records, in place, before they are kept: a
                        caller can move a large property (Attachment fileContent) out to storage so
                        only one page of it is ever held in memory.

        Returns:
            pd.DataFrame with the entity set data.

        Raises:
            SAPConnectorError: on HTTP or parsing errors.
        """
        all_records: list[dict[str, Any]] = []
        for page in self.iter_entity_set(entity_set, select, filter_expr, top, from_date, expand, to_date, on_page):
            all_records.extend(page)
        logger.info(
            "SuccessFactors: read %d records from %s", len(all_records), entity_set,
        )
        return pd.DataFrame(all_records) if all_records else pd.DataFrame()

    def iter_entity_set(
        self,
        entity_set: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
        from_date: str | None = None,
        expand: list[str] | None = None,
        to_date: str | None = None,
        on_page: Callable[[list[dict[str, Any]]], None] | None = None,
        nested: bool = False,
    ) -> Iterator[list[dict[str, Any]]]:
        """``read_entity_set`` one server page at a time (same arguments): each page's records are
        yielded as they arrive, so a caller writing them out holds one page, not the whole set.
        ``nested``: each expanded navigation stays on its record as SF returned it ({"results": [...]} for a
        to-many one), for a caller that keeps every related record rather than one value per row."""
        self._ensure_connected()
        assert self._client is not None  # for type checker

        params: dict[str, str] = {"$format": "json"}
        if select:
            params["$select"] = ",".join(select)
        if expand:
            params["$expand"] = ",".join(expand)
        filter_expr = entity_filter(entity_set, filter_expr)
        if filter_expr:
            params["$filter"] = filter_expr
        if from_date:
            params["fromDate"] = from_date
        # SAP does not document toDate's default; an open-ended end keeps future-dated rows in
        to_date = to_date or ("9999-12-31" if from_date else None)
        if to_date:
            params["toDate"] = to_date
        if top > 0:
            params["$top"] = str(top)
        elif self.page_size:  # the system's page size override: SF's customPageSize, 1-1000
            params["customPageSize"] = str(self.page_size)
        # no $top otherwise: SF reads $top as a client limit and then returns no __next,
        # so an unlimited read relies on server-driven pages, never on $skip
        snapshot = top <= 0 and PAGE_SIZE > 0
        if snapshot:
            # SAP's snapshot-based paging: the result is fixed when the first page is read and __next carries a
            # $skiptoken, so rows that change mid-read are neither skipped nor read twice
            # the system's page size override wins over the MERIDIAN_SF_PAGE_SIZE default
            params["paging"] = "snapshot"
            params.setdefault("customPageSize", str(min(PAGE_SIZE, 1000)))

        url = f"/odata/v2/{entity_set}"
        remaining = top if top > 0 else float("inf")
        first = True

        while url and remaining > 0:
            try:
                resp = self._request_with_retry("GET", url, params=params)
            except SAPConnectorError as e:
                cause = e.__cause__
                if not (first and snapshot and isinstance(cause, httpx.HTTPStatusError)
                        and cause.response.status_code == 400):
                    raise
                # a set without snapshot paging: SF's own server-side (cursor) paging
                # (the system's page size override still applies there; the env default does not)
                params = {k: v for k, v in (params or {}).items() if k not in ("paging", "customPageSize")}
                if self.page_size:
                    params["customPageSize"] = str(self.page_size)
                snapshot = False
                continue
            if first:
                # X-SF-Paging: what SF actually did (it falls back from snapshot on some sets)
                # ``paging``: {entity set: the paging SF used for its last read}
                vars(self).setdefault("paging", {})[entity_set] = resp.headers.get("X-SF-Paging") or ("snapshot" if snapshot else "server")
            first = False
            body = resp.json()

            # OData V2 wraps results in d.results
            d = body.get("d", body)
            results = d.get("results", [])
            if not results:
                break

            # Strip OData metadata; OData V2 dates arrive as /Date(ms)/ — make them ISO
            for rec in results:
                rec.pop("__metadata", None)
                for nav in () if nested else expand or ():
                    rel = rec.pop(nav, None) or {}
                    rel = rel.get("results", [rel]) if isinstance(rel, dict) else []
                    # ponytail: a to-many navigation (one locale per language) gives one value per row: the
                    # record's defaultLanguage locale first, else the first non-blank; rows per locale if needed
                    lang = rec.get("defaultLanguage")
                    if lang:
                        rel = sorted(rel, key=lambda r: r.get("locale") != lang)
                    for s in select or ():
                        if s.startswith(f"{nav}/"):
                            k = s.split("/", 1)[1]
                            rec[s] = next((r[k] for r in rel if r.get(k) is not None and str(r[k]).strip()), None)
                for k, v in rec.items():
                    if isinstance(v, str) and v.startswith("/Date("):
                        rec[k] = odata_date(v)

            if on_page is not None:
                on_page(results)
            rows_to_take = len(results) if top <= 0 else min(len(results), remaining)
            yield results[:rows_to_take]
            remaining -= rows_to_take

            # Server-driven pagination via __next
            next_url = d.get("__next")
            if next_url and remaining > 0:
                url = self._next_path(next_url)
                params = None  # pagination URL includes all params; {} would make httpx drop its query
            else:
                url = None  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # Module-level reading
    # ------------------------------------------------------------------

    def count(self, entity_set: str) -> int:
        """``$count`` of an entity set (the records in force today on an effective-dated set); -1 when SF
        cannot count it. A refusal raises SAPConnectorError carrying SF's COE code in its message."""
        self._ensure_connected()
        # the same request T2 answered with a plain number ("42"): JSON format, the client's JSON Accept
        text = self._request_with_retry("GET", f"/odata/v2/{entity_set}/$count", params={"$format": "json"}).text.strip()
        return int(text) if text.lstrip("-").isdigit() else -1

    def metadata(self, entity: str | None = None, etag: str | None = None) -> str | None:
        """OData $metadata document (whole service, or one entity to keep it small). With ``etag``: None when SF
        answers 304 (the document is unchanged). The answer's ETag is kept as ``metadata_etag``."""
        self._ensure_connected()
        path = f"/odata/v2/{entity}/$metadata" if entity else "/odata/v2/$metadata"
        # the client's default Accept is JSON; $metadata is XML-only and answers 406 to it
        headers = {"Accept": "application/xml", **({"If-None-Match": etag} if etag else {})}
        try:
            resp = self._request_with_retry("GET", path, params={}, headers=headers)
        except SAPConnectorError as e:
            if etag and isinstance(e.__cause__, httpx.HTTPStatusError) and e.__cause__.response.status_code == 304:
                return None
            raise
        self.metadata_etag = resp.headers.get("ETag")
        return resp.text

    def upsert(self, entity: str, records: list[dict], purge_type: str = "incremental",
               chunk_size: int = UPSERT_CHUNK, strict_isolate: bool | None = None) -> list[dict]:
        """Write ``records`` to ``entity`` through /odata/v2/upsert, ``chunk_size`` records per call.

        Every call sends an explicit ``purgeType`` (API guide p.161): with none, the EC upsert falls back to a full
        purge on an entity that does not support incremental (p.663). ``full`` deletes every time slice of each
        key and keeps only those in the call, so a full-purge write is never split: it raises when ``records``
        does not fit one call. ``strict_isolate`` sends ``strictTransactionIsolate`` (p.163): true keeps one
        record's failure from failing the rest of the call; None leaves SAP's default (false).

        Each record gets ``__metadata.uri`` set to the entity name when absent. Returns one status per record in
        the order sent: {index, key, status: "ok"|"failed", http_code, message}. A chunk whose call fails outright
        marks all its records failed with the masked error; transient errors are retried by ``_request_with_retry``."""
        if purge_type not in PURGE_TYPES:
            raise ValueError(f"purgeType must be one of {PURGE_TYPES}, not {purge_type!r}")
        if purge_type == "full" and len(records) > chunk_size:
            raise ValueError("A full-purge upsert must go in one call: a second call would delete what the first "
                             "wrote. Batch whole keys (instance_move.person_batches).")
        self._ensure_connected()
        params = {"$format": "json", "purgeType": purge_type}
        if strict_isolate is not None:
            params["strictTransactionIsolate"] = "true" if strict_isolate else "false"
        out: list[dict] = []
        for start in range(0, len(records), max(1, chunk_size)):
            chunk = [r if "__metadata" in r else {"__metadata": {"uri": entity}, **r}
                     for r in records[start:start + chunk_size]]
            try:
                resp = self._request_with_retry("POST", "/odata/v2/upsert", params=params, json_body=chunk,
                                                headers={"Content-Type": "application/json"})
                rows = parse_upsert(resp.json())
            except (SAPConnectorError, ValueError) as exc:
                msg = self._mask(str(exc))[:500]
                rows = [{"key": None, "status": "failed", "http_code": None, "message": msg}] * len(chunk)
            missing = {"key": None, "status": "failed", "http_code": None,
                       "message": "No status returned for this record."}
            rows = rows[:len(chunk)] + [missing] * (len(chunk) - len(rows))
            for i, row in enumerate(rows):
                out.append({"index": start + i, **row, "message": self._mask(row.get("message") or "")[:500]})
        return out

    def delete(self, path: str) -> dict:
        """DELETE one record at ``path`` (``Set(key='v',...)``, api.services.migration.reconcile.key_path): only on a
        set $metadata marks sap:deletable, and only from an undo run behind the live guards. Returns
        {status: "ok"|"failed", http_code, message}; a refusal never raises."""
        self._ensure_connected()
        try:
            resp = self._request_with_retry("DELETE", f"/odata/v2/{path}")
            return {"status": "ok", "http_code": resp.status_code, "message": ""}
        except SAPConnectorError as exc:
            cause = exc.__cause__
            code = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else None
            return {"status": "failed", "http_code": code, "message": self._mask(str(exc))[:500]}

    def call_function(self, name: str, payload: dict) -> dict:
        """POST ``payload`` to the function import ``name`` (/odata/v2/<name>), which takes its parameters as the JSON
        body (sap:support-payload; SAP SuccessFactors API Reference Guide (OData V2), 2H 2026, initiateOnboardingForUser
        p.2527-2528: "HTTP Method: POST ... Support Payload: true", sample payload on p.2528). One call per record; a
        transient error is retried by ``_request_with_retry``. Returns {status: "ok"|"failed", value, http_code,
        message}: ``value`` is the string the function returns (p.2528-2529: the new onboarding processId)."""
        self._ensure_connected()
        try:
            resp = self._request_with_retry("POST", f"/odata/v2/{name}", params={"$format": "json"},
                                            json_body=payload, headers={"Content-Type": "application/json"})
        except SAPConnectorError as exc:
            return {"status": "failed", "value": None, "http_code": None, "message": self._mask(str(exc))[:500]}
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        d = body.get("d", body) if isinstance(body, dict) else body
        value = d.get(name, next(iter(d.values()), None)) if isinstance(d, dict) else d
        return {"status": "ok", "value": None if value is None else str(value).strip(), "http_code": resp.status_code,
                "message": ""}

    def insert(self, entity: str, payload: dict) -> dict:
        """POST one record to ``entity`` (OData Insert, /odata/v2/<entity>): for a set whose key SF numbers itself
        (SAP SuccessFactors API Reference Guide (OData V2), 2H 2026, Goal_<plan> "Use Case 2: Create a goal"
        p.2739-2740, GoalMilestone_<plan> p.2743-2744). Only from a live move behind its guards. Returns {status:
        "ok"|"failed", value (the new record's id), http_code, message}; a refusal never raises."""
        self._ensure_connected()
        try:
            resp = self._request_with_retry("POST", f"/odata/v2/{entity}", params={"$format": "json"},
                                            json_body=payload, headers={"Content-Type": "application/json"})
        except SAPConnectorError as exc:
            cause = exc.__cause__
            code = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else None
            return {"status": "failed", "value": None, "http_code": code, "message": self._mask(str(exc))[:500]}
        try:
            d = resp.json().get("d") or {}
        except (ValueError, AttributeError):
            d = {}
        new = d.get("id") if isinstance(d, dict) else None
        return {"status": "ok", "value": None if new is None else str(new), "http_code": resp.status_code,
                "message": ""}

    def call_action(self, service: str, name: str, payload: dict) -> dict:
        """POST ``payload`` to the unbound OData V4 action ``name`` of ``service`` (a path under the API host, such as
        /odatav4/talent/succession/NominationService.svc/v1; SAP SuccessFactors API Reference Guide, 2H 2026, OData V4,
        upsertNomination p.3137-3138: "HTTP Method POST", bearer token). The action's parameters are the JSON body. One
        call per record; a transient error is retried by ``_request_with_retry``. Returns {status: "ok"|"failed",
        action, value, http_code, message}: ``action`` and ``value`` as the service answers them ({"action": "add",
        "value": true}, p.3138)."""
        self._ensure_connected()
        try:
            resp = self._request_with_retry("POST", f"{service.rstrip('/')}/{name}", json_body=payload,
                                            headers={"Content-Type": "application/json", "Accept": "application/json"})
        except SAPConnectorError as exc:
            return {"status": "failed", "action": None, "value": None, "http_code": None,
                    "message": self._mask(str(exc))[:500]}
        try:
            body = resp.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        return {"status": "ok", "action": body.get("action"), "value": body.get("value"),
                "http_code": resp.status_code, "message": ""}

    # ------------------------------------------------------------------
    # Report reading
    # ------------------------------------------------------------------

    def read_report(
        self,
        report_id: str,
        params: dict | None = None,
    ) -> pd.DataFrame:
        """Read a SuccessFactors report or generic OData endpoint.

        Args:
            report_id: OData path segment (e.g. 'PerPersonal' or a report name).
            params:    Additional OData query parameters.

        Returns:
            pd.DataFrame with the report data.
        """
        self._ensure_connected()
        assert self._client is not None

        query: dict[str, str] = {"$format": "json"}
        if params:
            query.update({k: str(v) for k, v in params.items()})

        url = f"/odata/v2/{report_id}"
        resp = self._request_with_retry("GET", url, params=query)
        body = resp.json()

        d = body.get("d", body)
        results = d.get("results", [])

        for rec in results:
            rec.pop("__metadata", None)

        return pd.DataFrame(results) if results else pd.DataFrame()

    # ------------------------------------------------------------------
    # Ping
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """Test connectivity by fetching the OData metadata document.

        Returns:
            True if the service responds.

        Raises:
            SAPConnectorError: when SF refuses the credentials, so callers record auth_failed and stop.
        """
        if not self._client:
            return False
        try:
            resp = self._request_with_retry(
                "GET", "/odata/v2/$metadata", headers={"Accept": "application/xml"}, retries=1,
            )
            return resp.status_code == 200
        except SAPConnectorError:
            if self._auth_failed:
                raise
            logger.debug("SuccessFactors ping failed", exc_info=True)
            return False
        except Exception:
            logger.debug("SuccessFactors ping failed", exc_info=True)
            return False

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the HTTP client and clear secrets. Safe to call multiple times."""
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        self._access_token = None
        self._params = None
        logger.debug("SuccessFactors: connection closed")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _mask(self, text: str) -> str:
        """Mask every secret this connector holds (password, client secret, bearer token) in ``text``."""
        prm = self._params
        key = prm.private_key if prm else ""
        key_parts = [key, _pem_body(key)] + [ln.strip() for ln in key.splitlines() if len(ln.strip()) >= 16] if key else []
        for secret in (prm.password if prm else "", prm.client_secret if prm else "", self._access_token or "",
                       *key_parts):
            text = self._mask_secret(self._mask_secret(text, secret), json.dumps(secret)[1:-1] if secret else "")
        return re.sub(r"(?i)(bearer\s+)[\w.~+/=-]+", r"\1****", text)

    def _ensure_connected(self) -> None:
        """Raise if connect() has not been called."""
        if not self._client:
            raise SAPConnectorError(
                "SuccessFactors: not connected. Call connect() first."
            )

    def _next_path(self, next_url: str) -> str:
        """The path and query of a server's next-page link. The bearer token goes with every request, so a link to
        any other scheme or host than the connection's own https host is refused, not followed."""
        from urllib.parse import urlsplit, urlunsplit

        parts = urlsplit(next_url)
        if not (parts.scheme or parts.netloc):
            return next_url
        assert self._client is not None
        base = self._client.base_url
        try:
            port = parts.port or 443
        except ValueError:  # an unreadable port
            port = -1
        if parts.scheme.lower() != "https" or base.scheme != "https" or (parts.hostname or "") != base.host \
                or port != (base.port or 443) or parts.username or parts.password:
            raise SAPConnectorError(
                f"SuccessFactors sent a next-page link to {parts.scheme}://{parts.hostname or ''} instead of "
                f"https://{base.host}; the read stops there so the sign-in is not sent to another host.")
        return urlunsplit(("", "", parts.path, parts.query, ""))

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, str]] = None,
        headers: Optional[dict[str, str]] = None,
        retries: int = _MAX_RETRIES,
        json_body: Any = None,
    ) -> httpx.Response:
        """Execute an HTTP request with rate-limit handling and retries.

        Every attempt first waits for room in the tenant's call budget (``RateGuard``, shared by every thread and
        connector of this process); each answer's RateLimit-Policy and RateLimit headers tune it, and a 429 pauses
        it for every caller for the Retry-After seconds.

        Raises:
            SAPConnectorError: after exhausting retries.
        """
        assert self._client is not None
        if self._auth_failed:
            # SF locks the account after a few refused sign-ins: never send another request on refused credentials.
            raise SAPConnectorError(self._auth_failed)
        oauth = bool(self._params and self._params.auth_type in OAUTH_AUTH_TYPES)
        if oauth and self._access_token and time.monotonic() >= self._token_expires_at:
            with self._token_lock:  # reading threads share one token: the first one renews it
                if time.monotonic() >= self._token_expires_at:
                    logger.info("SuccessFactors: OAuth token about to expire, renewing")
                    self._refresh_token()

        refreshed = False
        attempt = 0
        deadline = time.monotonic() + _RETRY_BUDGET_S

        def may_wait(wait: float) -> bool:
            return attempt < retries and time.monotonic() + wait <= deadline

        kinds = rate_kinds(url)
        guard = rate_guard(self._client.base_url.host, self._params.company_id if self._params else "")

        while True:
            attempt += 1
            waited = guard.acquire(kinds)
            with self._usage_lock:
                calls = self.rate_usage["calls"]
                for k in kinds:
                    calls[k] = calls.get(k, 0) + 1
                self.rate_usage["waited_s"] += waited
            try:
                resp = self._client.request(method, url, params=params, headers=headers, json=json_body)
            except httpx.HTTPError as exc:  # timeout, reset, DNS: no answer at all
                wait = backoff(attempt)
                if may_wait(wait):
                    logger.warning("SuccessFactors: %s on %s, retry %d/%d after %.1fs",
                                   type(exc).__name__, url, attempt, retries, wait)
                    time.sleep(wait)
                    continue
                raise SAPConnectorError(f"SuccessFactors request failed after {attempt} attempts: "
                                        f"{self._mask(str(exc))}") from exc

            guard.observe(kinds, resp.headers)

            # Bearer token expired mid-extraction: fetch a new one once and retry.
            if resp.status_code == 401 and oauth and not refreshed:
                logger.info("SuccessFactors: 401, refreshing OAuth token once")
                with self._token_lock:
                    self._refresh_token()
                refreshed, attempt = True, attempt - 1  # the retry with the new token is not a used attempt
                continue

            code = _LOCKOUT_CODES.search(resp.text[:2000]) if resp.status_code >= 400 else None
            if resp.status_code == 401 or code:
                self._auth_failed = (
                    f"SuccessFactors refused the sign-in (HTTP {resp.status_code}"
                    + (f", {code.group(0)}" if code else "")
                    + "). No further requests are sent with these credentials, to avoid locking the account; "
                    "correct the sign-in details and test again."
                )
                raise SAPConnectorError(self._auth_failed)

            if resp.status_code in _RETRY_STATUS:
                wait = retry_after(resp) or backoff(attempt)
                if resp.status_code == 429:  # the tenant's budget is spent: every caller pauses, not just this one
                    guard.block(kinds, wait)
                    with self._usage_lock:
                        self.rate_usage["throttled"] += 1
                if may_wait(wait):
                    logger.warning("SuccessFactors: HTTP %d on %s, retry %d/%d after %.1fs",
                                   resp.status_code, url, attempt, retries, wait)
                    time.sleep(wait)
                    continue

            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                safe_msg = self._mask(str(exc))
                body = error_body(exc.response, self._mask)
                if body:
                    safe_msg = f"{self._mask(body)} :: {safe_msg}"
                if resp.status_code in _RETRY_STATUS and attempt > 1:
                    safe_msg += f" (after {attempt} attempts)"
                raise SAPConnectorError(f"SuccessFactors request failed: {safe_msg}") from exc
            return resp


def backoff(attempt: int) -> float:
    """Seconds before retry ``attempt`` + 1: 2, 4, 8 ... capped at a minute, each with jitter (half to all of it),
    so parallel readers throttled together do not come back together."""
    return min(_BACKOFF_CAP_S, _RATE_LIMIT_BACKOFF_SECONDS * 2 ** (attempt - 1)) * random.uniform(0.5, 1.0)


def retry_after(resp: httpx.Response) -> float | None:
    """Seconds a 429/503 asks the client to wait (``Retry-After`` in seconds or as an HTTP date), capped at two
    minutes."""
    from email.utils import parsedate_to_datetime

    v = resp.headers.get("Retry-After", "").strip()
    if v.isdigit():
        return min(float(v), 120.0)
    try:
        when = parsedate_to_datetime(v)
    except (TypeError, ValueError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return min(max((when - datetime.now(timezone.utc)).total_seconds(), 0.0), 120.0)


def parse_upsert(body: Any) -> list[dict]:
    """Per-record rows of an SF upsert response: {key, status: "ok"|"failed", http_code, message}.
    SF answers {"d": [{"key", "status": "OK"|"ERROR", "editStatus", "message", "httpCode"}]}."""
    items = body.get("d", body) if isinstance(body, dict) else body
    items = items.get("results", items) if isinstance(items, dict) else items
    rows = []
    for it in items or []:
        ok = str(it.get("status", "")).upper() == "OK"
        rows.append({"key": it.get("key"), "status": "ok" if ok else "failed",
                     "http_code": it.get("httpCode"), "message": it.get("message") or ""})
    return rows


def error_body(resp: httpx.Response, mask: Callable[[str], str] = str, limit: int = 300) -> str:
    """The SF error message of a failed response ('[COE0003]Bad property expression: ...'), truncated.
    A body that is not SF's JSON/XML error (an HTML or proxy page) gives its content-type and a short snippet."""
    text = resp.text or ""
    try:
        err = json.loads(text).get("error", {})
        msg = err.get("message")
        msg = msg.get("value") if isinstance(msg, dict) else msg
        if isinstance(msg, str) and msg.strip():
            return mask(msg.strip())[:limit]
    except (ValueError, AttributeError):
        pass
    m = re.search(r"<message[^>]*>([^<]+)", text)
    if m:
        return mask(m.group(1).strip())[:limit]
    snippet = mask(re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", text)).strip())[:100]
    return f"[{resp.headers.get('content-type', 'unknown content-type')}] {snippet}" if snippet else ""


def entity_model(edmx: str, entity: str) -> tuple[set[str], dict[str, set[str] | None]] | None:
    """(property names, {navigation property: its target type's property names}) of ``entity``
    in an OData V2 $metadata document; a target is None when the document does not describe it.
    None if the document does not describe ``entity``."""
    cat = catalogue(edmx)
    t = _entity_type(cat, entity)
    if t is None:
        return None
    types = cat["types"]
    return set(t["properties"]), {n: set(types[tt]["properties"]) if tt in types else None
                                  for n, tt in t["navigations"].items()}


# Key properties that make an entity effective dated: one record per key per validity start.
HISTORY_DATES = ("effectiveStartDate", "startDate")
FULL_HISTORY = {"from_date": "1900-01-01", "to_date": "9999-12-31"}

# SF returns only active users unless the status is filtered: t/f active/inactive, T/F their
# password-protected forms, e/d active/inactive external users.
USER_STATUS_FILTER = "status in 't','f','T','F','e','d'"


def entity_filter(entity_set: str, filter_expr: str | None) -> str | None:
    """The $filter to send: a User read always carries every status, combined with the caller's filter."""
    if entity_set != "User" or (filter_expr and "status" in filter_expr):
        return filter_expr
    return f"({filter_expr}) and {USER_STATUS_FILTER}" if filter_expr else USER_STATUS_FILTER


def entity_keys(edmx: str, entity: str) -> list[str] | None:
    """The key property names of ``entity`` (entity set or type) in an OData V2 $metadata
    document, in document order; None if the document does not describe it."""
    t = _entity_type(catalogue(edmx), entity)
    return None if t is None else list(t["keys"])


def history_props(keys: list[str] | None, props: set[str]) -> list[str]:
    """The properties that tell one effective-dated record from another: the start date that is
    part of the $metadata key (plus seqNumber when keyed). Without a key list, the first
    HISTORY_DATES name the entity has. Empty for an entity that is not effective dated."""
    if keys is not None:
        date = next((k for k in keys if k in HISTORY_DATES), None)
        return [date] + [k for k in keys if k == "seqNumber"] if date else []
    date = next((d for d in HISTORY_DATES if d in props), None)
    return [date] + (["seqNumber"] if "seqNumber" in props else []) if date else []


_SYNONYMS = {"effectivestartdate": "startdate", "effectiveenddate": "enddate", "effectivestatus": "status"}


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def resolve_property(wanted: str, props: set[str], navs: dict[str, set[str] | None],
                     entity: str = "") -> str | None:
    """The tenant's own spelling of ``wanted`` on an entity, from its $metadata, or None.

    Workbooks and dictionaries spell properties loosely: kebab case, a localised ``name.en_US``,
    ``effectiveStartDate`` for ``startDate``, the object's name before ``name``, a ``cust_`` prefix
    the tenant added, or a navigation where the code is wanted. Only a name the schema holds is
    returned, as ``prop`` or ``nav.prop``, so a column is resolved and never invented."""
    if wanted in props:
        return wanted
    by_key = {_key(p): p for p in props}
    nav, _, sub = wanted.partition(".")
    if sub and nav in navs:
        target = navs[nav]
        if target is None:
            return wanted
        hit = next((t for t in target if _key(t) == _key(sub)), None)
        return f"{nav}.{hit}" if hit else None
    label = _key(re.sub(r"^(FO|Emp|Per)", "", entity)).replace("centre", "center")
    k = _key(wanted.replace(".", "_")).replace("centre", "center")
    tries = [k, _key(wanted.split(".")[0]), _SYNONYMS.get(k, ""), "cust" + k,
             k + "localized", k + "defaultvalue"]
    if label and k.startswith(label) and len(k) > len(label):
        tries.append(k[len(label):])
    for t in tries:
        if t and t in by_key:
            return by_key[t]
    # a navigation named where its code is wanted (company for the company object)
    for n, target in navs.items():
        if _key(n) == k and target:
            code = next((c for c in ("externalCode", "code") if c in target), None)
            if code:
                return f"{n}.{code}"
    return None


def entity_sets(edmx: str, prefix: str) -> list[str]:
    """Entity set names in a $metadata document that start with ``prefix``."""
    return sorted(n for n in catalogue(edmx)["sets"] if n.startswith(prefix))


def family(edmx: str, base: str) -> list[str]:
    """The entity sets of one family named by its ``base`` (``PerGlobalInfo`` for one set per country,
    ``Goal_`` for one set per goal plan), from the catalogue; a base that is no family in this tenant
    falls back to every set starting with it."""
    members = catalogue(edmx)["families"].get(base)
    return list(members.values()) if members else entity_sets(edmx, base)


def binary_properties(edmx: str) -> dict[str, set[str]]:
    """{entity set: its Edm.Binary property names} from a $metadata document.
    Binary properties (Attachment.fileContent, Photo.photo) are files, not migration fields."""
    return {n: set(s["binary"]) for n, s in catalogue(edmx)["sets"].items()}


# ── tenant catalogue ─────────────────────────────────────────────────────────

RESULTS_LIST_NOT_SUPPORTED = "Results List Not Supported"  # an sap:tag: the set answers by key only
# the last-change stamp a delta filters by, in order of preference, as SF's $metadata names it (slice 8)
LAST_MODIFIED = ("lastModifiedDateTime", "lastModifiedOn", "lastModifiedDate", "lastModified")
_STAMP_TYPES = ("Edm.DateTimeOffset", "Edm.DateTime")
_COUNTRY_MEMBER = re.compile(r"^(.*[a-z0-9])([A-Z]{3})$")  # PerGlobalInfo + three-letter country
_PLAN_MEMBER = re.compile(r"^(.*_)(\d+)$")  # Goal_ + goal plan id


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _flag(el: ET.Element, attr: str) -> bool:
    """An sap: boolean annotation, true when absent (SF states only the false ones it means)."""
    return next((v for k, v in el.attrib.items() if _local(k) == attr), "true").lower() != "false"


def _annotation(el: ET.Element, attr: str) -> str | None:
    return next((v for k, v in el.attrib.items() if _local(k) == attr and k != attr), None)


def _entity_type(cat: dict, entity: str) -> dict | None:
    return cat["types"].get(cat["sets"].get(entity, {}).get("type", entity))


_PROPERTY_FLAGS = ("creatable", "updatable", "upsertable", "visible", "sortable", "filterable")


def _int(v: str | None) -> int | None:
    return int(v) if v and v.isdigit() else None


def _property(el: ET.Element, key: bool) -> dict:
    """One <Property> as the catalogue keeps it. SAP SuccessFactors API Reference Guide (OData V2), 6.2.4 "OData
    Annotations for Properties" (p.93-94, https://help.sap.com/doc/a7c08a422cc14e1eaaffee83610a981d/2611/en-US/
    SF_HCM_OData_API_DEV.pdf): ``Nullable`` (default true) says a value may be empty; ``sap:required`` (default
    false) says a value is required; the sap: write flags default to true. So ``required`` is sap:required alone,
    never Nullable="false" (EmpJob.seqNumber, User.assignmentUUID are Nullable="false" sap:required="false"); a key
    property the document annotates with no sap:required at all counts as required. MaxLength, Precision and Scale
    are the OData CSDL facets, kept as numbers."""
    req = _annotation(el, "required")
    return {"type": el.get("Type"), "label": _annotation(el, "label"), "picklist": _annotation(el, "picklist"),
            "required": req.lower() == "true" if req is not None else key, "nullable": el.get("Nullable") != "false",
            "key": key, "max_length": _int(el.get("MaxLength")), "precision": _int(el.get("Precision")),
            "scale": _int(el.get("Scale")), "display_format": _annotation(el, "display-format"),
            **{a: _flag(el, a) for a in _PROPERTY_FLAGS}}


@functools.lru_cache(maxsize=8)
def catalogue(edmx: str) -> dict:
    """The tenant's API surface from one parse of a $metadata document, cached per document: names,
    types and annotations only, never data.

    ``types``: {entity type: {keys, properties: {name: {type, label, picklist, required, nullable, key, max_length,
    precision, scale, display_format, creatable, updatable, upsertable, visible, sortable, filterable}} (see
    ``_property``), navigations:
    {name: target type}, many (its one-to-many navigations), upsertable, creatable, updatable}}.
    ``sets``: {entity set: {type, label, tags (sap:tagcollection module tags), keys, binary (Edm.Binary
    properties), picklists ({property: sap:picklist}), effective_dated, results_list, upsertable, creatable,
    updatable, deletable, last_modified: [property, Edm type] of the filterable last-change stamp, or None,
    family: [base, member] when the set is a member of a family below, else None}}.
    ``functions``: {function import: {method (m:HttpMethod), payload (sap:support-payload: its parameters go in the
    JSON body)}}.
    ``families``: {base: {member suffix: entity set}}: a base with at least two three-letter country members
    (``PaymentInformationDetailV3`` → ZAF, USA, ...) or any number of numbered plan members (``Goal_`` → 1, 2).
    A document that does not parse keeps its entity set names only (``<EntitySet Name=...>``), nothing more."""
    out: dict = {"types": {}, "sets": {}, "families": {}, "functions": {}}
    try:
        root = ET.fromstring(edmx) if edmx else None
    except ET.ParseError:
        root = ET.fromstring("<x>" + "".join(f'<EntitySet Name="{n}"/>' for n in
                                             re.findall(r'<EntitySet\b[^>]*\bName="([^"]+)"', edmx)) + "</x>")
    if root is None:
        return out

    def qual(name: str) -> str:
        return name.rsplit(".", 1)[-1]

    ends = {el.get("Name", ""): {e.get("Role"): (qual(e.get("Type", "")), e.get("Multiplicity"))
                                 for e in el if _local(e.tag) == "End"}
            for el in root.iter() if _local(el.tag) == "Association"}

    def end(nav: ET.Element, role: str) -> tuple[str | None, str | None]:
        return ends.get(qual(nav.get("Relationship", "")), {}).get(nav.get(role), (None, None))
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "EntityType":
            keys = [r.get("Name", "") for k in el if _local(k.tag) == "Key" for r in k if _local(r.tag) == "PropertyRef"]
            props = {c.get("Name", ""): _property(c, c.get("Name", "") in keys) for c in el
                     if _local(c.tag) == "Property"}
            out["types"][el.get("Name", "")] = {
                "keys": keys,
                "properties": props,
                "navigations": {c.get("Name", ""): end(c, "ToRole")[0]
                                for c in el if _local(c.tag) == "NavigationProperty"},
                # one-to-many: the target end is "*" and this end is not (a composite MDF child, a requisition's
                # position list); many-to-many reference lists (codeNav) are lookups, not children
                "many": sorted(c.get("Name", "") for c in el if _local(c.tag) == "NavigationProperty"
                               and end(c, "ToRole")[1] == "*" and end(c, "FromRole")[1] != "*"),
                "last_modified": next(([c.get("Name"), c.get("Type")] for n in LAST_MODIFIED for c in el
                                       if _local(c.tag) == "Property" and c.get("Name") == n
                                       and c.get("Type") in _STAMP_TYPES and _flag(c, "filterable")), None),
                **{a: _flag(el, a) for a in ("upsertable", "creatable", "updatable")}}
    for el in root.iter():
        if _local(el.tag) != "EntitySet":
            continue
        typ = qual(el.get("EntityType", ""))
        t = out["types"].get(typ, {"keys": [], "properties": {}})
        props, keys = t["properties"], t["keys"]
        tags = [x.text or "" for x in el.iter() if _local(x.tag) == "tag"]
        out["sets"][el.get("Name", "")] = {
            "type": typ, "label": _annotation(el, "label"), "tags": tags, "keys": keys,
            "binary": sorted(n for n, p in props.items() if p["type"] == "Edm.Binary"),
            "picklists": {n: p["picklist"] for n, p in props.items() if p["picklist"]},
            "effective_dated": any(k in HISTORY_DATES for k in keys)
            or {"effectiveStartDate", "effectiveEndDate"} <= set(props),
            "results_list": RESULTS_LIST_NOT_SUPPORTED not in tags, "last_modified": t.get("last_modified"),
            "family": None, **{a: _flag(el, a) for a in ("upsertable", "creatable", "updatable", "deletable")}}
    out["functions"] = {el.get("Name", ""): {"method": _annotation(el, "HttpMethod"),
                                             "payload": _annotation(el, "support-payload") == "true"}
                        for el in root.iter() if _local(el.tag) == "FunctionImport"}
    countries: dict[str, dict[str, str]] = {}
    for name in sorted(out["sets"]):
        if m := _PLAN_MEMBER.match(name):
            out["families"].setdefault(m[1], {})[m[2]] = name
        elif m := _COUNTRY_MEMBER.match(name):
            countries.setdefault(m[1], {})[m[2]] = name
    for base in out["families"]:
        out["families"][base] = dict(sorted(out["families"][base].items(), key=lambda kv: int(kv[0])))
    out["families"].update({b: m for b, m in countries.items() if len(m) > 1})
    for base, members in out["families"].items():
        for member, name in members.items():
            out["sets"][name]["family"] = [base, member]
    return out


def org_context_tables(dictionary, wanted: set[str]) -> set[str]:
    """``wanted`` plus every SF canonical table a wanted field's check_table names, followed transitively
    (EMPEMPLOYMENT.COMPANY to FOCOMPANY, FOLOCATION.LEGAL_ENTITY to FOCOMPANY, ...), so an org code always
    arrives with its FO object: name, description, country, currency and parent links. The SF form of
    sap/extraction_plan.ORG_CONTEXT. Check tables are entity names; the table is their upper case."""
    out, todo = set(wanted), list(wanted)
    while todo:
        t = dictionary.table(todo.pop())
        for f in (t.fields.values() if t else ()):
            ct = dictionary.table(f.check_table) if f.check_table else None
            if ct is not None and ct.name not in out and ct.provenance.startswith("canonical:successfactors"):
                out.add(ct.name)
                todo.append(ct.name)
    return out


# ── picklists and locales ────────────────────────────────────────────────────

_LOCALE = re.compile(r"_([a-z]{2,3}_[A-Z]{2})$")  # label_en_GB, name_pt_PT: the tenant's locales
DEFAULT = "defaultValue"  # label_defaultValue / name_defaultValue: the text in the tenant's default language
FALLBACK = (DEFAULT, "en_US")  # after the requested locale, in this order


def picklist_of(cat: dict, entity: str, prop: str) -> str | None:
    """The picklist the tenant's $metadata declares (sap:picklist) on ``entity.prop``; "nav.prop" follows the
    navigation to its target type. None when the tenant declares none."""
    typ = _entity_type(cat, entity)
    nav, _, leaf = prop.rpartition(".")
    if nav and typ:
        typ = cat["types"].get(typ["navigations"].get(nav) or "")
    return ((typ or {}).get("properties", {}).get(leaf) or {}).get("picklist")


def locales(cat: dict) -> list[str]:
    """Every locale the tenant's $metadata names in a localised property (label_<locale>, name_<locale>)."""
    return sorted({m[1] for t in cat["types"].values() for p in t["properties"] if (m := _LOCALE.search(p))})


def _option_id(oid) -> str:
    """An option id as text: "" when absent (MDF picklists); pandas may have made it a float."""
    return "" if oid is None or oid != oid or oid == "" else str(int(oid)) if isinstance(oid, float) else str(oid)


def pick_label(labels: dict[str, str], locale: str | None = None) -> tuple[str | None, str | None]:
    """(label, the locale it came from): the requested locale, then defaultValue, then en_US, then any."""
    for loc in (locale, *FALLBACK, *sorted(labels)):
        if loc and labels.get(loc):
            return labels[loc], loc
    return None, None


def picklist_option(rec: dict) -> dict:
    """A PickListValueV2 record as stored in PICKLIST_OPTION: its optionId, every locale's label_<locale> text
    (label_defaultValue as "defaultValue"; label_localized is the API user's view, not a locale) and one label
    picked by ``pick_label``."""
    labels = {(DEFAULT if k == f"label_{DEFAULT}" else k[6:]): v.strip() for k, v in rec.items()
              if k.startswith("label_") and k != "label_localized" and isinstance(v, str) and v.strip()}
    return {"picklist": rec["PickListV2_id"], "optionId": _option_id(rec.get("optionId")),
            "externalCode": rec["externalCode"], "label": pick_label(labels)[0], "labels": labels, "source": "mdf"}


def legacy_picklist_options(options: list[dict], labels: list[dict]) -> list[dict]:
    """Legacy picklists as PICKLIST_OPTION records: PicklistOption rows (id, externalCode and the picklist's
    picklistId through its ``picklist`` navigation) with the PicklistLabel rows (optionId, locale, label) of
    each option."""
    by: dict[str, dict[str, str]] = {}
    for r in labels:
        if isinstance(r.get("label"), str) and r["label"].strip() and r.get("locale"):
            by.setdefault(_option_id(r.get("optionId")), {})[r["locale"]] = r["label"].strip()
    out = []
    for o in options:
        oid, pl = _option_id(o.get("id")), o.get("picklist/picklistId")
        if pl and o.get("externalCode") is not None:
            lab = by.get(oid, {})
            out.append({"picklist": pl, "optionId": oid, "externalCode": o["externalCode"],
                        "label": pick_label(lab)[0], "labels": lab, "source": "legacy", "status": o.get("status")})
    return out


def merge_options(mdf: list[dict], legacy: list[dict]) -> list[dict]:
    """One record per (picklist, external code): the MDF record, its missing locales filled from the legacy
    picklist's labels; a legacy option MDF does not mirror is kept as it is."""
    out = {(o["picklist"], str(o["externalCode"])): o for o in mdf}
    for o in legacy:
        mine = out.setdefault((o["picklist"], str(o["externalCode"])), o)
        if mine is not o:
            mine["labels"] = {**o["labels"], **mine["labels"]}
            mine["optionId"] = mine["optionId"] or o["optionId"]
    return list(out.values())


def option_labels(records: list[dict]) -> dict[str, dict[str, dict[str, str]]]:
    """{picklist: {external code: {locale: label}}} from PICKLIST_OPTION records, keyed by picklist so a code
    two picklists share keeps both labels. A record stored before locales were kept counts its one label as
    the default language's."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for o in records:
        lab = o.get("labels") or ({DEFAULT: o["label"]} if o.get("label") else {})
        if lab:
            out.setdefault(o["picklist"], {})[str(o["externalCode"])] = lab
    return out


def default_locale(labels: dict[str, dict[str, dict[str, str]]]) -> str | None:
    """The tenant's default language: the locale whose label most often equals label_defaultValue."""
    hits: dict[str, int] = {}
    for codes in labels.values():
        for lab in codes.values():
            for loc, text in lab.items():
                if loc != DEFAULT and text == lab.get(DEFAULT):
                    hits[loc] = hits.get(loc, 0) + 1
    return max(sorted(hits), key=hits.__getitem__) if hits else None


def label_rows(labels: dict[str, dict[str, dict[str, str]]], locs: list[str]) -> list[dict]:
    """One row per picklist option and tenant locale: the label shown in that locale and, when the locale has
    none of its own, the locale the text came from (``fallback``), so a gap is visible, not filled silently."""
    rows = []
    for pl in sorted(labels):
        for code, lab in sorted(labels[pl].items()):
            for loc in locs:
                text, used = pick_label(lab, loc)
                rows.append({"picklist": pl, "externalCode": code, "locale": loc, "label": text,
                             "fallback": used if used != loc else None})
    return rows


def locale_coverage(labels: dict[str, dict[str, dict[str, str]]], frames: dict[str, pd.DataFrame],
                    locs: list[str], rules: dict[str, str] | None = None) -> list[dict]:
    """The share of labels filled per locale: per picklist (options with a label of their own in the locale)
    and per label-bearing table (each <field>_<locale> column of an extracted frame, the Job Profile Builder
    names among them). ``rules``: {TABLE.FIELD in upper case: rule id}; a cell a row-level rule checks names
    that rule."""
    rules, rows = rules or {}, []
    for pl in sorted(labels):
        total = len(labels[pl])
        for loc in [*locs, DEFAULT]:
            filled = sum(1 for lab in labels[pl].values() if lab.get(loc))
            rows.append({"kind": "picklist", "object": pl, "field": "label", "locale": loc,
                         "filled": filled, "total": total, "pct": round(100 * filled / total, 1) if total else None,
                         "rule": None})
    suffix = {s.upper(): s for s in [*locs, DEFAULT, "DEFAULT"]}
    for name in sorted(frames):
        df = frames[name]
        cells: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for col in df.columns:
            table, _, field = str(col).rpartition(".")
            hit = next(((field[: -len(k) - 1], v) for k, v in suffix.items()
                        if field.upper().endswith("_" + k) and len(field) > len(k) + 1), None)
            if hit and not name.startswith("PICKLIST"):
                cells.setdefault((table or name, hit[0]), []).append((col, DEFAULT if hit[1] == "DEFAULT" else hit[1]))
        for (table, base), cols in cells.items():
            if all(loc == DEFAULT for _, loc in cols):  # IS_DEFAULT and the like: no locale beside it
                continue
            for col, loc in cols:
                filled = int(df[col].map(lambda v: isinstance(v, str) and bool(v.strip())).sum())
                rows.append({"kind": "table", "object": table, "field": base, "locale": loc, "filled": filled,
                             "total": len(df), "pct": round(100 * filled / len(df), 1) if len(df) else None,
                             "rule": rules.get(str(col).upper())})
    return rows
