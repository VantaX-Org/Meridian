"""SAP Ariba REST connector: the read side, on the public SAP Ariba APIs only.

Every read below is a documented SAP Ariba API, cited to its public guide on help.sap.com (read 2 Jan 2027):

* [SDP] Supplier Data API with Pagination, version 2611,
  https://help.sap.com/doc/63527aca54584ec19ae53a5b28d4b8f1/cloud/en-US/6e56c0b1fd1c49eb8e87befeae6c4ff2.pdf.
  Headers ``apiKey`` and ``Authorization: Bearer`` (p.6-7); query ``realm``, ``$skip``, ``$top``, ``$count``,
  ``$filter`` (p.7-8); ``POST {{runtime_URL}}/supplierdatapagination/v4/prod/vendorDataRequests``, "Pagination
  limit per page 1000" (p.14); request body ``outputFormat`` JSON (p.15); the JSON response is an array of records
  keyed by the field labels "Supplier Name", "SM Vendor ID", "ERP Vendor ID", ... (field table p.18-20, sample p.23).
* [CWR] Contract Workspace Retrieval API,
  https://help.sap.com/doc/b35e07715fd24d08aa19bc2a6e634063/cloud/en-US/1ff06b2809a74d9f9303f190fa54f789.pdf.
  ``GET /contractWorkspaces`` (p.3); query ``$select``, ``$filter``, ``$top`` (default 500), ``$skip`` ("the number of
  contracts to skip (offset)"), ``$count``, ``realm`` (p.6-8); the attributes ``$select`` may name (p.6 example, p.8).
* [OPR] Operational Reporting API for Procurement,
  https://help.sap.com/doc/053c2365029b4616a47c9c0e1b809f12/cloud/en-US/c402cec669eb455ea9979ad55c91914b.pdf.
  Synchronous ``GET /views/{viewTemplateName}`` (p.5), query ``realm``, ``filters``, ``pageToken`` (p.6, p.25-26);
  "Request filters must specify at least one timespan of 31 or fewer days", at most 10,000 records and one year
  per request (p.3, p.26); system view templates named ``{document_type}_{SAP | PeopleSoft | Generic}_{createdRange |
  updatedRange}`` (p.20); field names ``UniqueName``, ``StatusString``, ``TotalCost``, ``TimeCreated``,
  ``TimeUpdated`` (p.18) and the money structure ``.Amount`` / ``.Currency.UniqueName`` (p.12-13).

What a public page does not give, and how the code handles it:

* **Runtime URL.** Each guide says to take the runtime URL "from the Environment details table on the SAP Ariba
  Developer Portal discovery page for this API". Only [SDP] prints its service segment
  (``supplierdatapagination/v4/prod``, p.8 and p.14); the connector puts it under the base URL plus ``/api``, the
  convention sap/ariba_load.py already uses for the same API. For [CWR] and [OPR] no public page gives the segment,
  so none is guessed: the operator copies it from the Developer Portal into MERIDIAN_ARIBA_RUNTIME_PATHS (a JSON
  object, keys ``contract_workspace_retrieval`` and ``operational_reporting_procurement``, values path prefixes on the
  base URL's host). Without it those reads fail with a sentence that says so.
* **Response envelopes.** [CWR] and the synchronous [OPR] guide do not print their response body, so both readers
  accept a JSON array or an object holding one array of records, and [OPR]'s page token under any key spelled
  ``pageToken`` in any case. The register (sap/interfaces.yaml) marks both APIs ``unverified``: the clean-core
  policy ``released`` refuses them, ``classic`` and ``any`` run them.
* **[SDP] paging.** ``$skip`` is "the pagination token returned in the body of the previous response, which is a
  numeric value", but the sample body is a bare array. The connector sends ``$top=1000`` and ``$skip`` = records read
  so far, stops at a short page, and fails loudly when a page repeats the previous one.
* **Spend.** Spend analysis is reached through the Analytical Reporting API, whose guide names the fact tables only
  through ``/metadata`` at run time (https://help.sap.com/doc/448e76ac3f6145cb9671fff855189399/cloud/en-US/
  4c59e34a203a417490a71398661956fc.pdf, p.15-18): no public page names the spend fact or its fields, so the spend
  read is not wired and says so instead of calling an invented path.
* **Rate limits.** The guides point to the Developer Portal discovery page for the limits ([CWR] p.9: 429 "You have
  exceeded the maximum permitted query rate"). A 429 is waited out (``Retry-After`` seconds, at most 60) and sent
  again, at most three times.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
import pandas as pd

from .base import CloudConnectionParams, CloudSAPConnector, SAPConnectorError
from .egress import pinned_client, require_https

logger = logging.getLogger("meridian.sap.ariba")

# ── The documented reads ───────────────────────────────────────────────────────────────────────────────────────

VENDOR_DATA_REQUESTS = "/api/supplierdatapagination/v4/prod/vendorDataRequests"  # [SDP] p.14
SDP_PAGE = 1000                                                                  # [SDP] p.14
SDP_DATES = ("Record Created Date", "Last Update Date", "Last Review Date", "Last Status Change Date")  # [SDP] p.23

CONTRACT_WORKSPACES = "/contractWorkspaces"                                      # [CWR] p.3
CWR_PAGE = 500                                                                   # [CWR] p.7, the default $top
CWR_SELECT = ("ContractId", "Title", "ContractStatus", "Supplier", "Owner", "EffectiveDate", "ExpirationDate",
              "CreateDate", "Amount")                                            # [CWR] p.6, p.8

# [OPR] p.20: {document_type}_{SAP | PeopleSoft | Generic}_{createdRange | updatedRange}. ERPOrder is the order a
# requisition sends to the ERP (the document type list, p.16); the SAP variant is the one for an SAP back end.
PO_VIEW = "/views/ERPOrder_SAP_updatedRange"
INVOICE_VIEW = "/views/Invoice_SAP_updatedRange"
OPR_WINDOW_DAYS = 31                                                             # [OPR] p.26
OPR_SPAN_DAYS = 365                                                              # [OPR] p.3: one year at most

SPEND = "ariba-analytical-reporting:spend"  # not a path: the read is not wired (module docstring)
NO_SPEND_API = ("SAP Ariba spend is read through the Analytical Reporting API, whose public guide names its fact "
                "tables only through /metadata at run time; no public SAP page names the spend fact or its fields, "
                "so Meridian does not read spend.")

RUNTIME_ENV = "MERIDIAN_ARIBA_RUNTIME_PATHS"
RUNTIME_KEYS = {CONTRACT_WORKSPACES: "contract_workspace_retrieval", "/views/": "operational_reporting_procurement"}
_RUNTIME_PATH = re.compile(r"^(/[A-Za-z0-9._~-]+)+$")
MAX_429 = 3

# Module -> the reads it makes (canonical views in sap/dictionaries/canonical/ariba.yaml name the same paths).
ARIBA_MODULE_ENDPOINTS: dict[str, list[str]] = {
    "ariba_supplier": [VENDOR_DATA_REQUESTS],
    "ariba_contracts": [CONTRACT_WORKSPACES],
    "ariba_procurement": [PO_VIEW, INVOICE_VIEW],
    "ariba_spend": [SPEND],
}

_sleep: Callable[[float], None] = time.sleep  # tests replace it


def runtime_paths() -> dict[str, str]:
    """The runtime path prefixes the operator copied from the Developer Portal (MERIDIAN_ARIBA_RUNTIME_PATHS)."""
    raw = os.environ.get(RUNTIME_ENV, "").strip()
    if not raw:
        return {}
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise SAPConnectorError(f"{RUNTIME_ENV} is not JSON: {exc}") from exc
    out = {}
    for key, value in (doc or {}).items():
        value = str(value).rstrip("/")
        if key not in RUNTIME_KEYS.values() or not _RUNTIME_PATH.match(value):
            raise SAPConnectorError(f"{RUNTIME_ENV}: {key!r} must be one of {sorted(RUNTIME_KEYS.values())} with a "
                                    "path on the base URL's host, such as /api/<service>/<version>/prod")
        out[key] = value
    return out


def _records(body: Any, what: str) -> list[dict[str, Any]]:
    """The records of a response that is a JSON array, or an object holding exactly one array of objects."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        lists = [v for v in body.values() if isinstance(v, list) and all(isinstance(x, dict) for x in v)]
        if len(lists) == 1:
            return lists[0]
        if not lists:
            return []
    raise SAPConnectorError(f"{what}: the response holds no single list of records")


def _flat(rec: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Nested objects as dotted keys (TotalCost.Currency.UniqueName), the way [OPR] p.12-13 names them."""
    out: dict[str, Any] = {}
    for k, v in rec.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(v, key + "."))
        else:
            out[key] = v
    return out


def _epoch_ms(value: Any) -> Any:
    """[SDP] dates are milliseconds since 1970 as strings ("1692776751863", p.23); "0" means none."""
    if value is None or not str(value).strip().isdigit():
        return value
    ms = int(str(value).strip())
    return None if ms == 0 else datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AribaConnector(CloudSAPConnector):
    """SAP Ariba: OAuth 2.0 client credentials plus the ``apiKey`` header of the Ariba API gateway ([SDP] p.6-7)."""

    INTERFACE_SYSTEM = "ariba"  # register entries are matched for this system type

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._params: CloudConnectionParams | None = None
        self._access_token: str = ""
        self._token_expiry: float = 0.0

    # ------------------------------------------------------------------
    # CloudSAPConnector interface
    # ------------------------------------------------------------------

    def connect(self, params: CloudConnectionParams) -> None:
        """Authenticate to SAP Ariba using OAuth 2.0 + API key."""
        self._params = params
        base = params.base_url.rstrip("/")
        require_https(params.base_url, "SAP Ariba")
        if params.token_url:
            require_https(params.token_url, "SAP Ariba", "token URL")

        headers: dict[str, str] = {"Accept": "application/json"}
        if params.api_key:
            headers["apikey"] = params.api_key

        self._client = pinned_client(base, "SAP Ariba", timeout=120.0, headers=headers)

        try:
            self._get_token()
            logger.info("Connected to SAP Ariba at %s (realm %s)", base, params.company_id)
        except Exception as exc:
            msg = str(exc)
            if params.client_secret:
                msg = self._mask_secret(msg, params.client_secret)
            if params.api_key:
                msg = self._mask_secret(msg, params.api_key)
            raise SAPConnectorError(f"Ariba authentication failed: {msg}") from exc

    def read_entity_set(
        self,
        entity_set: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
    ) -> pd.DataFrame:
        """One of the documented reads (ARIBA_MODULE_ENDPOINTS). ``select`` keeps those columns (post-fetch);
        ``top`` caps the rows (0 = all). ``filter_expr`` is not supported: each API filters its own way."""
        if filter_expr:
            raise SAPConnectorError("SAP Ariba reads take no filter expression")
        if entity_set == VENDOR_DATA_REQUESTS:
            rows = self._read_suppliers(top)
        elif entity_set == CONTRACT_WORKSPACES:
            rows = self._read_contracts(top)
        elif entity_set.startswith("/views/"):
            rows = self._read_view(entity_set, top)
        elif entity_set == SPEND:
            raise SAPConnectorError(NO_SPEND_API)
        else:
            raise SAPConnectorError(f"{entity_set} is not one of the documented SAP Ariba reads Meridian makes "
                                    f"({', '.join(p for ps in ARIBA_MODULE_ENDPOINTS.values() for p in ps)})")
        df = pd.DataFrame(rows[:top] if top else rows)
        if select and not df.empty:
            keep = [c for c in select if c in df.columns]
            if keep:
                df = df[keep]
        logger.info("Read %d rows from %s", len(df), entity_set)
        return df

    def read_report(self, report_id: str, params: dict | None = None) -> pd.DataFrame:
        """A documented read by its path (read_entity_set); extra query parameters are not supported."""
        if params:
            raise SAPConnectorError("SAP Ariba reads take no extra query parameters")
        return self.read_entity_set(report_id)

    def ping(self) -> bool:
        """One supplier through the Supplier Data API with Pagination ([SDP] p.14)."""
        try:
            self._request("POST", VENDOR_DATA_REQUESTS, params={"$top": 1}, json_body={"outputFormat": "JSON"})
            return True
        except Exception:
            logger.debug("Ariba ping failed", exc_info=True)
            return False

    def send(self, method: str, path: str, *, headers: dict[str, str] | None = None,
             content: bytes | None = None, params: dict[str, Any] | None = None) -> httpx.Response:
        """One request as it is, its response whatever the status (the loader reads it). Never retried: a write
        that reached the system must not be sent twice. Only a 401 is sent again, once, with a new token: the
        system refused it unprocessed. Raises SAPConnectorError when no response came (a write is then in
        doubt)."""
        if self._client is None or self._params is None:
            raise SAPConnectorError("Ariba: not connected")
        self._ensure_token()
        for attempt in (1, 2):
            try:
                resp = self._client.request(method, path, headers=headers, content=content, params=params or None)
            except httpx.HTTPError as exc:
                msg = str(exc)
                for secret in (self._params.client_secret, self._params.api_key):
                    if secret:
                        msg = self._mask_secret(msg, secret)
                raise SAPConnectorError(f"Ariba request failed: {msg}") from exc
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
        logger.debug("Ariba connector closed")

    def read_module(self, module: str) -> pd.DataFrame:
        """Every read of an Ariba module (ARIBA_MODULE_ENDPOINTS), rows stacked."""
        paths = ARIBA_MODULE_ENDPOINTS.get(module)
        if not paths:
            raise SAPConnectorError(f"Unknown Ariba module '{module}'. Valid modules: {', '.join(ARIBA_MODULE_ENDPOINTS)}")
        frames = [df for df in (self.read_entity_set(p) for p in paths) if not df.empty]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    # ------------------------------------------------------------------
    # The reads
    # ------------------------------------------------------------------

    def _read_suppliers(self, top: int) -> list[dict[str, Any]]:
        """[SDP] vendorDataRequests, JSON, 1000 a page; the documented epoch-millisecond dates as ISO 8601 UTC."""
        out: list[dict[str, Any]] = []
        last: list[dict[str, Any]] | None = None
        while True:
            params = {"$top": SDP_PAGE, **({"$skip": len(out)} if out else {})}
            page = _records(self._request("POST", VENDOR_DATA_REQUESTS, params=params,
                                          json_body={"outputFormat": "JSON", "withQuestionnaire": False}),
                            "Supplier Data API with Pagination")
            if page and page == last:
                raise SAPConnectorError("Supplier Data API with Pagination returned the same page twice; "
                                        "stopped so the read cannot loop")
            for rec in page:
                out.append({k: (_epoch_ms(v) if k in SDP_DATES else v) for k, v in rec.items()})
            if len(page) < SDP_PAGE or (top and len(out) >= top):
                return out
            last = page

    def _read_contracts(self, top: int) -> list[dict[str, Any]]:
        """[CWR] contractWorkspaces, 500 a page, offset by $skip."""
        path = self._runtime(CONTRACT_WORKSPACES) + CONTRACT_WORKSPACES
        out: list[dict[str, Any]] = []
        while True:
            params = {"$top": CWR_PAGE, "$skip": len(out), "$select": ",".join(CWR_SELECT)}
            page = _records(self._request("GET", path, params=params), "Contract Workspace Retrieval API")
            out += [_flat(r) for r in page]
            if len(page) < CWR_PAGE or (top and len(out) >= top):
                return out

    def _read_view(self, view: str, top: int, today: datetime | None = None) -> list[dict[str, Any]]:
        """[OPR] GET /views/{name}: the last year in windows of at most 31 days, each followed by its pageToken."""
        path = self._runtime("/views/") + view
        end = today or datetime.now(timezone.utc)
        start = end - timedelta(days=OPR_SPAN_DAYS)
        out: list[dict[str, Any]] = []
        while start < end:
            stop = min(start + timedelta(days=OPR_WINDOW_DAYS), end)
            filters = json.dumps({"updatedDateFrom": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                  "updatedDateTo": stop.strftime("%Y-%m-%dT%H:%M:%SZ")})
            token: str | None = None
            seen: set[str] = set()
            while True:
                params = {"filters": filters, **({"pageToken": token} if token else {})}
                body = self._request("GET", path, params=params)
                out += [_flat(r) for r in _records(body, "Operational Reporting API for Procurement")]
                if top and len(out) >= top:
                    return out
                token = next((str(v) for k, v in body.items() if k.lower() == "pagetoken" and v),
                             None) if isinstance(body, dict) else None
                if not token:
                    break
                if token in seen:
                    raise SAPConnectorError("Operational Reporting API for Procurement sent the same page token "
                                            "twice; stopped so the read cannot loop")
                seen.add(token)
            start = stop
        return out

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------

    def _runtime(self, endpoint: str) -> str:
        key = RUNTIME_KEYS[endpoint]
        path = runtime_paths().get(key)
        if not path:
            raise SAPConnectorError(f"The runtime URL of this SAP Ariba API is not set: copy it from the Environment "
                                    f"details table of the API's SAP Ariba Developer Portal discovery page into "
                                    f"{RUNTIME_ENV} (key {key!r}, the path part only). No public SAP page names it, "
                                    "so Meridian does not guess it.")
        return path

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 json_body: dict[str, Any] | None = None) -> Any:
        """One read with the realm; a 401 refreshes the token once, a 429 waits Retry-After (at most 60 s, three
        times). Raises SAPConnectorError on any other non-2xx."""
        if self._client is None:
            raise SAPConnectorError("Ariba: not connected")
        query = {**(params or {})}
        if self._params and self._params.company_id:
            query["realm"] = self._params.company_id
        refreshed, waits = False, 0
        while True:
            self._ensure_token()  # long reads outlive the token
            try:
                resp = self._client.request(method, path, params=query, json=json_body)
            except httpx.HTTPError as exc:
                raise SAPConnectorError(f"Ariba read failed: {exc}") from exc
            if resp.status_code == 401 and not refreshed:
                refreshed = True
                self._get_token()
                continue
            if resp.status_code == 429 and waits < MAX_429:
                waits += 1
                retry = resp.headers.get("Retry-After", "")
                _sleep(min(float(retry), 60.0) if retry.replace(".", "", 1).isdigit() else 10.0)
                continue
            if resp.status_code >= 400:
                raise SAPConnectorError(f"Ariba read failed ({resp.status_code}): {path}")
            try:
                return resp.json()
            except ValueError as exc:
                raise SAPConnectorError(f"Ariba read returned no JSON: {path}") from exc

    def _get_token(self) -> None:
        """Obtain an OAuth 2.0 access token via client credentials grant."""
        assert self._params is not None

        token_url = self._params.token_url
        if not token_url:
            raise SAPConnectorError("Ariba OAuth token_url is required but not configured")

        payload = {
            "grant_type": "client_credentials",
            "client_id": self._params.client_id,
            "client_secret": self._params.client_secret,
        }
        if self._params.scope:
            payload["scope"] = self._params.scope

        headers: dict[str, str] = {"Content-Type": "application/x-www-form-urlencoded"}
        if self._params.api_key:
            headers["apikey"] = self._params.api_key

        resp = httpx.post(token_url, data=payload, headers=headers, timeout=30.0)
        resp.raise_for_status()
        body = resp.json()

        self._access_token = body["access_token"]
        expires_in = int(body.get("expires_in", 1800))
        self._token_expiry = time.time() + expires_in - 60  # refresh 60 s before expiry

        assert self._client is not None
        self._client.headers["Authorization"] = f"Bearer {self._access_token}"
        logger.debug("Ariba OAuth token acquired (expires in %d s)", expires_in)

    def _ensure_token(self) -> None:
        """Refresh the access token if it is expired or close to expiry."""
        if time.time() >= self._token_expiry:
            logger.debug("Ariba token expired or missing, refreshing")
            self._get_token()
