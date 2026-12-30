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

import functools
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Optional

import httpx
import pandas as pd

from .base import CloudConnectionParams, CloudSAPConnector, SAPConnectorError

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate-limit and pagination defaults
# ---------------------------------------------------------------------------

_RATE_LIMIT_BACKOFF_SECONDS = 2.0
_MAX_RETRIES = 3
UPSERT_CHUNK = 200
# LGN0014 account locked, LGN0015 wrong username or password, LGN0016 password expired, LGN0022 user inactive.
_LOCKOUT_CODES = re.compile(r"LGN00(?:14|15|16|22)")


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

    Supports basic auth (username@companyId) and OAuth 2.0 client credentials.
    Handles server-driven pagination (__next) and X-RateLimit-Remaining headers.
    """

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._params: CloudConnectionParams | None = None
        self._access_token: str | None = None
        self._auth_failed: str | None = None  # set on the first refused sign-in; no request is sent after it

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self, params: CloudConnectionParams) -> None:
        """Authenticate and establish an HTTP session.

        Args:
            params: CloudConnectionParams with auth_type 'basic' or
                    'oauth2_client_credentials'.

        Raises:
            SAPConnectorError: on authentication failure.
        """
        self._params = params
        base_url = params.base_url.rstrip("/")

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

            elif params.auth_type in ("oauth2_client_credentials", "oauth2_saml"):
                self._access_token = self._get_oauth_token(params)
                headers["Authorization"] = f"Bearer {self._access_token}"
                self._client = httpx.Client(
                    base_url=base_url,
                    headers=headers,
                    timeout=120.0,
                )
                logger.info(
                    "SuccessFactors: connected via OAuth to %s (company %s)",
                    base_url,
                    params.company_id,
                )

            else:
                raise SAPConnectorError(
                    f"Unsupported auth_type '{params.auth_type}'. "
                    "Use 'basic' or 'oauth2_client_credentials'."
                )

        except httpx.HTTPError as exc:
            safe_msg = self._mask(str(exc))
            raise SAPConnectorError(
                f"SuccessFactors connection failed: {safe_msg}"
            ) from exc

    def _get_oauth_token(self, params: CloudConnectionParams) -> str:
        """Exchange client credentials for a bearer token.

        Args:
            params: must include token_url, client_id, client_secret, and
                    optionally company_id / scope.

        Returns:
            The access_token string.

        Raises:
            SAPConnectorError: on token request failure.
        """
        if not params.token_url:
            raise SAPConnectorError(
                "SuccessFactors OAuth requires token_url in connection params."
            )

        payload = {
            "grant_type": "client_credentials",
            "client_id": params.client_id,
            "client_secret": params.client_secret,
            "company_id": params.company_id,
        }
        if params.scope:
            payload["scope"] = params.scope

        try:
            resp = httpx.post(
                params.token_url,
                data=payload,
                timeout=30.0,
            )
            resp.raise_for_status()
            token_data = resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise SAPConnectorError(
                    "SuccessFactors OAuth response missing 'access_token'."
                )
            logger.debug("SuccessFactors: OAuth token obtained, expires_in=%s",
                         token_data.get("expires_in"))
            return access_token

        except httpx.HTTPError as exc:
            safe_msg = self._mask(str(exc))
            raise SAPConnectorError(
                f"SuccessFactors OAuth token request failed: {safe_msg}"
            ) from exc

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
    ) -> Iterator[list[dict[str, Any]]]:
        """``read_entity_set`` one server page at a time (same arguments): each page's records are
        yielded as they arrive, so a caller writing them out holds one page, not the whole set."""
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
        # no $top otherwise: SF reads $top as a client limit and then returns no __next,
        # so an unlimited read relies on server-driven pages (1000 rows each)

        url = f"/odata/v2/{entity_set}"
        remaining = top if top > 0 else float("inf")

        while url and remaining > 0:
            resp = self._request_with_retry("GET", url, params=params)
            body = resp.json()

            # OData V2 wraps results in d.results
            d = body.get("d", body)
            results = d.get("results", [])
            if not results:
                break

            # Strip OData metadata; OData V2 dates arrive as /Date(ms)/ — make them ISO
            for rec in results:
                rec.pop("__metadata", None)
                for nav in expand or ():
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
                # __next is an absolute URL; make it relative
                if next_url.startswith(("http://", "https://")):
                    base = self._params.base_url.rstrip("/") if self._params else ""
                    next_url = next_url.replace(base, "", 1)
                url = next_url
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

    def metadata(self, entity: str | None = None) -> str:
        """OData $metadata document (whole service, or one entity to keep it small)."""
        self._ensure_connected()
        path = f"/odata/v2/{entity}/$metadata" if entity else "/odata/v2/$metadata"
        # the client's default Accept is JSON; $metadata is XML-only and answers 406 to it
        return self._request_with_retry("GET", path, params={}, headers={"Accept": "application/xml"}).text

    def upsert(self, entity: str, records: list[dict], purge_type: str | None = None,
               chunk_size: int = UPSERT_CHUNK) -> list[dict]:
        """Write ``records`` to ``entity`` through /odata/v2/upsert, ``chunk_size`` records per call.

        Each record gets ``__metadata.uri`` set to the entity name when absent. ``purge_type="full"`` replaces
        every effective-dated row of the person with the rows sent. Returns one status per record in the order
        sent: {index, key, status: "ok"|"failed", http_code, message}. A chunk whose call fails outright marks
        all its records failed with the masked error; transient errors are retried by ``_request_with_retry``."""
        self._ensure_connected()
        params = {"$format": "json"}
        if purge_type:
            params["purgeType"] = purge_type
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
        for secret in (prm.password if prm else "", prm.client_secret if prm else "", self._access_token or ""):
            text = self._mask_secret(self._mask_secret(text, secret), json.dumps(secret)[1:-1] if secret else "")
        return re.sub(r"(?i)(bearer\s+)[\w.~+/=-]+", r"\1****", text)

    def _ensure_connected(self) -> None:
        """Raise if connect() has not been called."""
        if not self._client:
            raise SAPConnectorError(
                "SuccessFactors: not connected. Call connect() first."
            )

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

        Inspects X-RateLimit-Remaining header and backs off when near zero.

        Raises:
            SAPConnectorError: after exhausting retries.
        """
        assert self._client is not None
        if self._auth_failed:
            # SF locks the account after a few refused sign-ins: never send another request on refused credentials.
            raise SAPConnectorError(self._auth_failed)
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                resp = self._client.request(method, url, params=params, headers=headers, json=json_body)

                # Check rate limit headers
                remaining = resp.headers.get("X-RateLimit-Remaining")
                if remaining is not None:
                    try:
                        remaining_int = int(remaining)
                        if remaining_int <= 1:
                            wait = _RATE_LIMIT_BACKOFF_SECONDS * attempt
                            logger.warning(
                                "SuccessFactors: rate limit near zero (%s remaining), "
                                "backing off %.1fs",
                                remaining,
                                wait,
                            )
                            time.sleep(wait)
                    except ValueError:
                        pass

                if resp.status_code == 429:
                    wait = retry_after(resp) or _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        "SuccessFactors: 429 rate limited, retry %d/%d after %.1fs",
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue

                # Bearer token expired mid-extraction: fetch a new one once and retry.
                if (resp.status_code == 401 and attempt == 1 and self._params
                        and self._params.auth_type in ("oauth2_client_credentials", "oauth2_saml")):
                    logger.info("SuccessFactors: 401, refreshing OAuth token")
                    self._access_token = self._get_oauth_token(self._params)
                    self._client.headers["Authorization"] = f"Bearer {self._access_token}"
                    continue

                code = _LOCKOUT_CODES.search(resp.text[:2000]) if resp.status_code >= 400 else None
                if resp.status_code == 401 or code:
                    self._auth_failed = (
                        f"SuccessFactors refused the sign-in (HTTP {resp.status_code}"
                        + (f", {code.group(0)}" if code else "")
                        + "). No further requests are sent with these credentials, to avoid locking the account; "
                        "correct the username or password and test again."
                    )
                    raise SAPConnectorError(self._auth_failed)

                resp.raise_for_status()
                return resp

            except httpx.HTTPStatusError as exc:
                last_exc = exc
                safe_msg = self._mask(str(exc))
                if exc.response.status_code in (500, 502, 503, 504) and attempt < retries:
                    wait = retry_after(exc.response) or _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        "SuccessFactors: server error %d on %s, retry %d/%d after %.1fs",
                        exc.response.status_code,
                        url,
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                body = error_body(exc.response, self._mask)
                if body:
                    safe_msg = f"{self._mask(body)} :: {safe_msg}"
                raise SAPConnectorError(
                    f"SuccessFactors request failed: {safe_msg}"
                ) from exc

            except httpx.HTTPError as exc:
                last_exc = exc
                safe_msg = self._mask(str(exc))
                if attempt < retries:
                    wait = _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        "SuccessFactors: request error on %s, retry %d/%d after %.1fs",
                        url,
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                raise SAPConnectorError(
                    f"SuccessFactors request failed: {safe_msg}"
                ) from exc

        raise SAPConnectorError(
            f"SuccessFactors request failed after {retries} retries"
        ) from last_exc


def retry_after(resp: httpx.Response) -> float | None:
    """Seconds a 429/503 asks the client to wait (``Retry-After`` in seconds), capped at two minutes."""
    # ponytail: the HTTP-date form is ignored (backoff applies); slice 4 owns the full throttling
    v = resp.headers.get("Retry-After", "")
    return min(float(v), 120.0) if v.strip().isdigit() else None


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


@functools.lru_cache(maxsize=8)
def catalogue(edmx: str) -> dict:
    """The tenant's API surface from one parse of a $metadata document, cached per document: names,
    types and annotations only, never data.

    ``types``: {entity type: {keys, properties: {name: {type, label, picklist, required}}, navigations:
    {name: target type}, upsertable, creatable, updatable}}.
    ``sets``: {entity set: {type, label, tags (sap:tagcollection module tags), keys, binary (Edm.Binary
    properties), picklists ({property: sap:picklist}), effective_dated, results_list, upsertable, creatable,
    updatable, deletable}}.
    ``families``: {base: {member suffix: entity set}}: a base with at least two three-letter country members
    (``PaymentInformationDetailV3`` → ZAF, USA, ...) or any number of numbered plan members (``Goal_`` → 1, 2).
    A document that does not parse keeps its entity set names only (``<EntitySet Name=...>``), nothing more."""
    out: dict = {"types": {}, "sets": {}, "families": {}}
    try:
        root = ET.fromstring(edmx) if edmx else None
    except ET.ParseError:
        root = ET.fromstring("<x>" + "".join(f'<EntitySet Name="{n}"/>' for n in
                                             re.findall(r'<EntitySet\b[^>]*\bName="([^"]+)"', edmx)) + "</x>")
    if root is None:
        return out

    def qual(name: str) -> str:
        return name.rsplit(".", 1)[-1]

    ends = {el.get("Name", ""): {e.get("Role"): qual(e.get("Type", "")) for e in el if _local(e.tag) == "End"}
            for el in root.iter() if _local(el.tag) == "Association"}
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "EntityType":
            props = {}
            for c in el:
                if _local(c.tag) == "Property":
                    props[c.get("Name", "")] = {
                        "type": c.get("Type"), "label": _annotation(c, "label"), "picklist": _annotation(c, "picklist"),
                        "required": (_annotation(c, "required") or "").lower() == "true" or c.get("Nullable") == "false"}
            out["types"][el.get("Name", "")] = {
                "keys": [r.get("Name", "") for k in el if _local(k.tag) == "Key" for r in k
                         if _local(r.tag) == "PropertyRef"],
                "properties": props,
                "navigations": {c.get("Name", ""): ends.get(qual(c.get("Relationship", "")), {}).get(c.get("ToRole"))
                                for c in el if _local(c.tag) == "NavigationProperty"},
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
            "results_list": RESULTS_LIST_NOT_SUPPORTED not in tags,
            **{a: _flag(el, a) for a in ("upsertable", "creatable", "updatable", "deletable")}}
    countries: dict[str, dict[str, str]] = {}
    for name in sorted(out["sets"]):
        if m := _PLAN_MEMBER.match(name):
            out["families"].setdefault(m[1], {})[m[2]] = name
        elif m := _COUNTRY_MEMBER.match(name):
            countries.setdefault(m[1], {})[m[2]] = name
    for base in out["families"]:
        out["families"][base] = dict(sorted(out["families"][base].items(), key=lambda kv: int(kv[0])))
    out["families"].update({b: m for b, m in countries.items() if len(m) > 1})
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


def picklist_option(rec: dict) -> dict:
    """A PickListValueV2 record as stored in PICKLIST_OPTION: its optionId ("" on MDF picklists; pandas may
    have made it a float) and its label text, en_US first, else the first non-blank label_* property."""
    oid = rec.get("optionId")
    oid = "" if oid is None or oid != oid or oid == "" else str(int(oid)) if isinstance(oid, float) else str(oid)
    label = next((str(rec[k]).strip() for k in ("label_en_US", *rec) if k.startswith("label_")
                  and isinstance(rec.get(k), str) and rec[k].strip()), None)
    return {"picklist": rec["PickListV2_id"], "optionId": oid, "externalCode": rec["externalCode"], "label": label}
