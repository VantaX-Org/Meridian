"""SAP Concur REST connector: the read side, on SAP Concur's current public APIs.

Sources (developer.concur.com, read 2 Jan 2027; the site's source is github.com/SAP-docs/preview.developer.concur.com):

* **Users: Identity v4.1.** ``GET /profile/identity/v4.1/Users``, ``count`` up to 1000 and ``cursor`` to continue
  (https://developer.concur.com/api-reference/profile/v4.1.identity.html, "Retrieve Users"); the response is a SCIM
  ListResponse with ``Resources`` and, while more pages follow, ``nextCursor``
  (https://developer.concur.com/api-guides/profile/identity-search.html, "Cursor"). Company-level token only; scopes
  identity.user.ids.read, identity.user.core.read, identity.user.enterprise.read. It replaces Users v3.0
  (/api/v3.0/common/users): "Deprecation Date: 11/10/2022, Decommission Date: 1/21/2025"
  (https://developer.concur.com/api-reference/user/index.html; release note "Decommissioned: User v1 and V3 APIs",
  https://developer.concur.com/tools-support/release-notes/api/2025-01-09.html).
* **Travel requests: Request v4.** ``GET /travelrequest/v4/requests`` with ``view``, ``userId``, ``start``, ``limit``
  (at most 100); the response holds ``data`` and ``operations`` whose ``rel: next`` link is the next page
  (https://developer.concur.com/api-reference/request/v4.endpoints.request-resources.html, "Get the list of existing
  Requests"). The Identity API gives "the `userId` - required in most of the endpoints when accessed via a Company
  Token" (v4.get-started.html, "Dependencies"), and
  view ``ALL`` is a traveller's own requests, so the connector reads each Identity v4.1 user's requests in turn. The
  only scope the page documents for GET is ``travelrequest.write`` ("Read and write Requests"). It replaces Request
  v3.0 (/api/v3.0/travelrequest/requests): "the Concur Request APIs v1.0, v3.0, and v3.1 have been decommissioned
  ... no longer accessible as of November 9, 2026"
  (https://developer.concur.com/tools-support/release-notes/api/2026-12-10.html).
* **Expense: Expense Reports v3.0 and Expense Entries v3.0 stay.** GET /api/v3.0/expense/reports and
  /api/v3.0/expense/entries carry no deprecation notice
  (https://developer.concur.com/api-reference/expense/expense-report/v3.reports.html, expense-entry.html); the
  Deprecated API List names only the Expense Entries v3 DELETE and Expense Group Configurations v3, both deprecated on
  26 Jun 2025 (https://developer.concur.com/api-reference/deprecated.html,
  https://developer.concur.com/tools-support/release-notes/api/2025-07-10.html). ``user=ALL`` is documented for
  reports ("reports for all report owners are returned", Web Services Admin role); for entries the page documents a
  login ID only, so the fallback below covers a refusal. Scope EXPRPT.

Derived, not read: a Request v4 item names its owner by ``owner.id``; the connector adds ``owner.userName``, the
owner's Identity v4.1 userName ("The name that can be used to login"), so requests join users and expense reports on
the login ID as they did under v3.0.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
import pandas as pd

from .base import CloudConnectionParams, CloudSAPConnector, SAPConnectorError
from .egress import pinned_client, require_https, same_origin_link

logger = logging.getLogger("meridian.sap.concur")

IDENTITY_USERS = "/profile/identity/v4.1/Users"
IDENTITY_PAGE = 1000                                   # "Maximum count: 1000"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
REQUESTS_V4 = "/travelrequest/v4/requests"
REQUESTS_PAGE = 100                                    # "Maximum limit: 100"
EXPENSE_REPORTS = "/api/v3.0/expense/reports"
EXPENSE_ENTRIES = "/api/v3.0/expense/entries"

CONCUR_MODULE_ENDPOINTS: dict[str, list[str]] = {
    "concur_expense": [EXPENSE_REPORTS, EXPENSE_ENTRIES],
    "concur_travel": [REQUESTS_V4],
    "concur_users": [IDENTITY_USERS],
}

# v3.0 expense endpoints default to the calling user's own reports; ``user=ALL`` asks for every user (needs the
# Web Services Admin role, v3.reports.html "Parameters").
ALL_USERS_PATHS = (EXPENSE_REPORTS, EXPENSE_ENTRIES)


def _flat(rec: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Nested objects as dotted keys (name.givenName, totalPostedAmount.value), as the reference pages name them."""
    out: dict[str, Any] = {}
    for k, v in rec.items():
        if isinstance(v, dict):
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


def _user(rec: dict[str, Any]) -> dict[str, Any]:
    """One Identity v4.1 user, flat; ``emails.value`` is the work address, else the first one."""
    out = _flat({k: v for k, v in rec.items() if k != "emails"})
    emails = [e for e in rec.get("emails") or [] if isinstance(e, dict)]
    pick = next((e for e in emails if e.get("type") == "work"), emails[0] if emails else None)
    out["emails.value"] = pick.get("value") if pick else None
    return out


class ConcurConnector(CloudSAPConnector):
    """SAP Concur REST connector.

    Authenticates via OAuth 2.0 client credentials (company-level token) and reads expense reports and entries
    (Expense v3.0), users (Identity v4.1) and travel requests (Request v4); sources in the module docstring.
    """

    INTERFACE_SYSTEM = "concur"  # register entries are matched for this system type

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._params: CloudConnectionParams | None = None
        self._access_token: str = ""
        self._token_expiry: float = 0.0
        # paths read without ``user=ALL`` because the token was refused company-wide access
        self.own_reports_only: set[str] = set()

    # ------------------------------------------------------------------
    # CloudSAPConnector interface
    # ------------------------------------------------------------------

    def connect(self, params: CloudConnectionParams) -> None:
        """Authenticate to SAP Concur using OAuth 2.0 client credentials."""
        self._params = params
        base = params.base_url.rstrip("/")
        require_https(params.base_url, "SAP Concur")
        if params.token_url:
            require_https(params.token_url, "SAP Concur", "token URL")

        self._client = pinned_client(
            base,
            "SAP Concur",
            timeout=120.0,
            headers={"Accept": "application/json"},
        )

        try:
            self._get_token()
            logger.info(
                "Connected to SAP Concur at %s (company %s)",
                base,
                params.company_id,
            )
        except Exception as exc:
            msg = str(exc)
            if params.client_secret:
                msg = self._mask_secret(msg, params.client_secret)
            raise SAPConnectorError(f"Concur authentication failed: {msg}") from exc

    def read_entity_set(
        self,
        entity_set: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
    ) -> pd.DataFrame:
        """Read a Concur REST endpoint. Returns a DataFrame.

        Args:
            entity_set: API path, e.g. ``/api/v3.0/expense/reports``.
            select:     List of field names to keep (post-fetch filter).
            filter_expr: Query-string filter value (passed as ``filter`` param).
            top:        Maximum rows to return (0 = unlimited).
        """
        if entity_set == IDENTITY_USERS:
            df = pd.DataFrame(self._read_users(top))
        elif entity_set == REQUESTS_V4:
            df = pd.DataFrame(self._read_requests(top))
        else:
            return self._read_endpoint(path=entity_set, select=select, filter_expr=filter_expr, top=top)
        if select and not df.empty:
            keep = [c for c in select if c in df.columns]
            if keep:
                df = df[keep]
        logger.info("Read %d rows from %s", len(df), entity_set)
        return df

    def read_report(self, report_id: str, params: dict | None = None) -> pd.DataFrame:
        """Read a specific expense report by ID.

        Args:
            report_id: The Concur report ID.
            params:    Optional extra query parameters.
        """
        path = f"{EXPENSE_REPORTS}/{report_id}"
        self._ensure_token()
        assert self._client is not None

        try:
            resp = self._client.get(path, params=params or {})
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            raise SAPConnectorError(
                f"Concur report read failed ({exc.response.status_code}): {path}"
            ) from exc
        except Exception as exc:
            raise SAPConnectorError(f"Concur report read failed: {exc}") from exc

        if isinstance(data, dict):
            return pd.DataFrame([data])
        return pd.DataFrame(data)

    def ping(self) -> bool:
        """Test connectivity by fetching one Identity v4.1 user."""
        try:
            self._ensure_token()
            assert self._client is not None
            resp = self._client.get(IDENTITY_USERS, params={"count": 1})
            return resp.status_code == 200
        except Exception:
            logger.debug("Concur ping failed", exc_info=True)
            return False

    def send(self, method: str, path: str, *, headers: dict[str, str] | None = None,
             content: bytes | None = None, params: dict[str, Any] | None = None) -> httpx.Response:
        """One request as it is, its response whatever the status (the loader reads it). Never retried: a write
        that reached the system must not be sent twice. Only a 401 is sent again, once, with a new token: the
        system refused it unprocessed. Raises SAPConnectorError when no response came (a write is then in
        doubt)."""
        if self._client is None or self._params is None:
            raise SAPConnectorError("Concur: not connected")
        self._ensure_token()
        for attempt in (1, 2):
            try:
                resp = self._client.request(method, path, headers=headers, content=content, params=params or None)
            except httpx.HTTPError as exc:
                msg = str(exc)
                for secret in (self._params.client_secret,):
                    if secret:
                        msg = self._mask_secret(msg, secret)
                raise SAPConnectorError(f"Concur request failed: {msg}") from exc
            if resp.status_code == 401 and attempt == 1:
                self._get_token()
                continue
            return resp
        return resp

    def close(self) -> None:
        """Close the HTTP client and clear sensitive state."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

        self._access_token = ""
        self._token_expiry = 0.0
        self._params = None
        logger.debug("Concur connector closed")

    # ------------------------------------------------------------------
    # Module-level helpers
    # ------------------------------------------------------------------

    def read_module(self, module: str) -> pd.DataFrame:
        """Read all endpoints for a Concur module and concatenate results.

        Args:
            module: One of ``concur_expense``, ``concur_travel``, ``concur_users``.

        Returns:
            Combined DataFrame from all endpoints in the module.
        """
        endpoints = CONCUR_MODULE_ENDPOINTS.get(module)
        if not endpoints:
            raise SAPConnectorError(
                f"Unknown Concur module '{module}'. "
                f"Valid modules: {', '.join(CONCUR_MODULE_ENDPOINTS)}"
            )

        frames: list[pd.DataFrame] = []
        for ep in endpoints:
            logger.info("Reading Concur endpoint %s for module %s", ep, module)
            df = self.read_entity_set(ep)
            if not df.empty:
                frames.append(df)

        if not frames:
            return pd.DataFrame()

        return pd.concat(frames, ignore_index=True)

    # ------------------------------------------------------------------
    # Identity v4.1 and Request v4
    # ------------------------------------------------------------------

    def _get_json(self, url: str, params: dict[str, Any] | None) -> Any:
        assert self._client is not None
        self._ensure_token()  # long reads outlive the token
        try:
            resp = self._client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            raise SAPConnectorError(f"Concur read failed ({exc.response.status_code}): {url}") from exc
        except SAPConnectorError:
            raise
        except Exception as exc:
            raise SAPConnectorError(f"Concur read failed: {exc}") from exc

    def _read_users(self, top: int = 0) -> list[dict[str, Any]]:
        """Identity v4.1 Retrieve Users: ``count`` 1000, then ``cursor`` = the last page's ``nextCursor``."""
        out: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            body = self._get_json(IDENTITY_USERS, {"count": IDENTITY_PAGE, **({"cursor": cursor} if cursor else {})})
            out += [_user(r) for r in body.get("Resources") or []]
            cursor = body.get("nextCursor")
            if not cursor or (top and len(out) >= top):
                return out[:top] if top else out
            if cursor in seen:
                raise SAPConnectorError("Concur Identity v4.1 sent the same cursor twice; stopped so the read "
                                        "cannot loop")
            seen.add(cursor)

    def _read_requests(self, top: int = 0) -> list[dict[str, Any]]:
        """Request v4 for every Identity v4.1 user (a company token must name the userId), each followed by its
        ``operations`` rel=next link on the base URL's host. Adds ``owner.userName`` (module docstring)."""
        assert self._client is not None
        out: list[dict[str, Any]] = []
        for user in self._read_users():
            uid, login = user.get("id"), user.get("userName")
            if not uid:
                continue
            url: str | None = REQUESTS_V4
            params: dict[str, Any] | None = {"userId": uid, "view": "ALL", "limit": REQUESTS_PAGE}
            seen: set[str] = set()
            while url:
                body = self._get_json(url, params)
                for rec in body.get("data") or []:
                    row = _flat(rec)
                    if row.get("owner.id", uid) == uid:
                        row["owner.userName"] = login
                    out.append(row)
                if top and len(out) >= top:
                    return out[:top]
                nxt = next((o.get("href") for o in body.get("operations") or []
                            if isinstance(o, dict) and o.get("rel") == "next"), None)
                if not nxt or nxt in seen:
                    break
                seen.add(nxt)
                url = same_origin_link(str(self._client.base_url), nxt, "SAP Concur")
                params = None  # the link carries its own query
        return out

    # ------------------------------------------------------------------
    # Internal methods
    # ------------------------------------------------------------------

    def _get_token(self) -> None:
        """Obtain an OAuth 2.0 access token via client credentials grant."""
        assert self._params is not None

        token_url = self._params.token_url or (
            self._params.base_url.rstrip("/") + "/oauth2/v0/token"
        )

        payload = {
            "grant_type": "client_credentials",
            "client_id": self._params.client_id,
            "client_secret": self._params.client_secret,
        }
        if self._params.scope:
            payload["scope"] = self._params.scope

        # Token request goes directly (may be a different host).
        resp = httpx.post(
            token_url,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30.0,
        )
        resp.raise_for_status()
        body = resp.json()

        self._access_token = body["access_token"]
        expires_in = int(body.get("expires_in", 3600))
        # Refresh 60 s before actual expiry to avoid edge-case failures.
        self._token_expiry = time.time() + expires_in - 60

        # Update client default headers.
        assert self._client is not None
        self._client.headers["Authorization"] = f"Bearer {self._access_token}"

        logger.debug("Concur OAuth token acquired (expires in %d s)", expires_in)

    def _ensure_token(self) -> None:
        """Refresh the access token if it is expired or close to expiry."""
        if time.time() >= self._token_expiry:
            logger.debug("Concur token expired or missing, refreshing")
            self._get_token()

    def _read_endpoint(
        self,
        path: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
    ) -> pd.DataFrame:
        """Paginated GET against a Concur REST endpoint.

        Concur uses ``Items`` + ``NextPage`` for pagination with a default
        page size controlled by the ``limit`` query parameter.
        """
        assert self._client is not None

        all_items: list[dict[str, Any]] = []
        page_size = 100
        collected = 0
        url: str | None = path
        all_users = path in ALL_USERS_PATHS

        params: dict[str, Any] | None = {"limit": page_size}
        if filter_expr:
            params["filter"] = filter_expr
        if all_users:
            params["user"] = "ALL"

        while url is not None:
            self._ensure_token()  # long reads outlive the token

            try:
                resp = self._client.get(url, params=params)
                if all_users and url == path and resp.status_code in (401, 403):
                    # No company-wide grant: fall back to the API user's own reports and say so.
                    logger.warning("Concur refused user=ALL on %s; reading own reports only", path)
                    self.own_reports_only.add(path)
                    all_users = False
                    if params is not None:
                        params.pop("user", None)
                    continue
                resp.raise_for_status()
                body = resp.json()
            except httpx.HTTPStatusError as exc:
                raise SAPConnectorError(
                    f"Concur read failed ({exc.response.status_code}): {url}"
                ) from exc
            except Exception as exc:
                raise SAPConnectorError(f"Concur read failed: {exc}") from exc

            items = body.get("Items", [])
            if not items:
                break

            all_items.extend(items)
            collected += len(items)

            if 0 < top <= collected:
                all_items = all_items[:top]
                break

            url = body.get("NextPage")
            if url:  # followed only on the base URL's origin: the bearer token never goes to another host
                url = same_origin_link(str(self._client.base_url), url, "SAP Concur")
            # NextPage carries its own query (page token); passing params would
            # make httpx replace it and re-read page 1 forever.
            params = None

        if not all_items:
            return pd.DataFrame()

        df = pd.DataFrame(all_items)

        # Post-filter to requested columns (only keep those that exist).
        if select:
            available = [c for c in select if c in df.columns]
            if available:
                df = df[available]

        logger.info("Read %d rows from %s", len(df), path)
        return df
