"""S/4HANA Cloud OData V4 connector.

Implements CloudSAPConnector for SAP S/4HANA Cloud public edition via
OData V4 APIs, authenticated through SAP BTP OAuth 2.0 client credentials.

Usage:
    from sap.s4hana_cloud import S4HanaCloudConnector
    from sap.base import CloudConnectionParams

    params = CloudConnectionParams(
        base_url="https://my000000.s4hana.cloud.sap",
        company_id="",
        auth_type="oauth2_client_credentials",
        client_id="<btp-client-id>",
        client_secret="<btp-client-secret>",
        token_url="https://<subdomain>.authentication.eu10.hana.ondemand.com/oauth/token",
        scope="API_BUSINESS_PARTNER_0001",
    )
    with S4HanaCloudConnector() as s4:
        s4.connect(params)
        df = s4.read_entity_set("A_BusinessPartner", select=["BusinessPartner", "BusinessPartnerName"])
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx
import pandas as pd

from .base import CloudConnectionParams, CloudSAPConnector, SAPConnectorError
from .egress import pinned_client, require_https, same_origin_link

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module -> OData V4 entity sets + default fields
# ---------------------------------------------------------------------------

S4HC_MODULE_ENTITIES: dict[str, list[dict[str, Any]]] = {
    "business_partner": [
        {
            "entity_set": "A_BusinessPartner",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": [
                "BusinessPartner", "BusinessPartnerName", "BusinessPartnerCategory",
                "BusinessPartnerGrouping", "FirstName", "LastName",
                "SearchTerm1", "CreationDate", "LastChangeDate",
                "IsNaturalPerson", "Language",
            ],
        },
        {
            "entity_set": "A_BusinessPartnerAddress",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": [
                "BusinessPartner", "AddressID", "Country", "Region",
                "CityName", "PostalCode", "StreetName", "HouseNumber",
            ],
        },
    ],
    "material_master": [
        {
            "entity_set": "A_Product",
            "service_path": "/sap/opu/odata4/sap/api_product/srvd_a2x/sap/a_product/0001",
            "fields": [
                "Product", "ProductType", "ProductGroup",
                "BaseUnit", "GrossWeight", "WeightUnit",
                "CreationDate", "LastChangeDate", "IsMarkedForDeletion",
            ],
        },
        {
            "entity_set": "A_ProductPlant",
            "service_path": "/sap/opu/odata4/sap/api_product/srvd_a2x/sap/a_product/0001",
            "fields": [
                "Product", "Plant", "PurchasingGroup",
                "MRPType", "MRPController", "LotSizeKey",
                "ABCIndicator", "AvailabilityCheckType",
            ],
        },
        {
            "entity_set": "A_ProductValuation",
            "service_path": "/sap/opu/odata4/sap/api_product/srvd_a2x/sap/a_product/0001",
            "fields": [
                "Product", "ValuationArea", "ValuationClass",
                "PriceControl", "StandardPrice", "MovingAveragePrice",
            ],
        },
    ],
    "accounts_payable": [
        {
            "entity_set": "A_Supplier",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": [
                "Supplier", "SupplierName", "Country", "PostalCode",
                "CityName", "TaxNumber1", "TaxNumber2",
                "CreationDate", "IsBlocked",
            ],
        },
        {
            "entity_set": "A_SupplierCompany",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": [
                "Supplier", "CompanyCode", "ReconciliationAccount",
                "PaymentTerms", "PaymentMethodsList",
                "APARToleranceGroup",
            ],
        },
    ],
    "fi_gl": [
        {
            "entity_set": "A_GLAccountInChartOfAccounts",
            "service_path": "/sap/opu/odata4/sap/api_glaccountinchartofaccounts/srvd_a2x/sap/a_glaccountinchartofaccounts/0001",
            "fields": [
                "ChartOfAccounts", "GLAccount", "GLAccountType",
                "GLAccountGroup", "GLAccountName",
                "IsBalanceSheetAccount", "IsProfitLossAccount",
                "CreationDate", "IsMarkedForDeletion",
            ],
        },
    ],
    "accounts_receivable": [
        {
            "entity_set": "A_Customer",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": [
                "Customer", "CustomerName", "CustomerAccountGroup", "CreationDate",
                "DeletionIndicator", "PostingIsBlocked", "Supplier", "TaxNumber1",
                "VATRegistration",
            ],
        },
        {
            "entity_set": "A_CustomerCompany",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": ["Customer", "CompanyCode", "ReconciliationAccount", "PaymentTerms"],
        },
    ],
    "s4hc_master_data": [
        {
            "entity_set": "A_BusinessPartnerRole",
            "service_path": "/sap/opu/odata4/sap/api_business_partner/srvd_a2x/sap/a_businesspartner/0001",
            "fields": ["BusinessPartner", "BusinessPartnerRole"],
        },
    ],
}

# ---------------------------------------------------------------------------
# OData entity -> SAP table, so the ECC rule packs evaluate S/4HANA Cloud data
# ---------------------------------------------------------------------------
# {TABLE: (entity_set, {FIELD: OData property}, required FIELD or None)}.
# One entity can feed several tables (the CVI links are the Supplier /
# Customer number on A_BusinessPartner); rows without the required field are
# dropped (a BP with no supplier number has no CVI_VEND_LINK row).
S4HC_TABLE_MAP: dict[str, tuple[str, dict[str, str], Optional[str]]] = {
    "BUT000": ("A_BusinessPartner", {
        "PARTNER": "BusinessPartner", "TYPE": "BusinessPartnerCategory", "BU_GROUP": "BusinessPartnerGrouping",
        "NAME_FIRST": "FirstName", "NAME_LAST": "LastName", "NAME_ORG1": "OrganizationBPName1",
        "BU_SORT1": "SearchTerm1", "CRDAT": "CreationDate", "NATPERS": "IsNaturalPerson",
        "LANGU_CORR": "CorrespondenceLanguage", "XBLCK": "BusinessPartnerIsBlocked",
        "XDELE": "IsMarkedForArchiving", "PARTNER_GUID": "BusinessPartnerUUID", "BIRTHDT": "BirthDate",
    }, None),
    "CVI_VEND_LINK": ("A_BusinessPartner", {"PARTNER_GUID": "BusinessPartnerUUID", "VENDOR": "Supplier"}, "VENDOR"),
    "CVI_CUST_LINK": ("A_BusinessPartner", {"PARTNER_GUID": "BusinessPartnerUUID", "CUSTOMER": "Customer"},
                      "CUSTOMER"),
    "BUT100": ("A_BusinessPartnerRole", {"PARTNER": "BusinessPartner", "RLTYP": "BusinessPartnerRole"}, None),
    "BUT020": ("A_BusinessPartnerAddress", {"PARTNER": "BusinessPartner", "ADDRNUMBER": "AddressID"}, None),
    "ADRC": ("A_BusinessPartnerAddress", {
        "ADDRNUMBER": "AddressID", "COUNTRY": "Country", "REGION": "Region", "CITY1": "CityName",
        "POST_CODE1": "PostalCode", "STREET": "StreetName", "HOUSE_NUM1": "HouseNumber",
    }, None),
    "MARA": ("A_Product", {
        "MATNR": "Product", "MTART": "ProductType", "MATKL": "ProductGroup", "MEINS": "BaseUnit",
        "BRGEW": "GrossWeight", "GEWEI": "WeightUnit", "ERSDA": "CreationDate", "LVORM": "IsMarkedForDeletion",
    }, None),
    "MARC": ("A_ProductPlant", {
        "MATNR": "Product", "WERKS": "Plant", "EKGRP": "PurchasingGroup", "DISMM": "MRPType",
        "DISPO": "MRPController", "DISLS": "LotSizeKey", "MAABC": "ABCIndicator", "MTVFP": "AvailabilityCheckType",
    }, None),
    "MBEW": ("A_ProductValuation", {
        "MATNR": "Product", "BWKEY": "ValuationArea", "BWTAR": "ValuationType", "BKLAS": "ValuationClass",
        "VPRSV": "PriceControl", "STPRS": "StandardPrice", "VERPR": "MovingAveragePrice", "PEINH": "PriceUnitQty",
    }, None),
    "LFA1": ("A_Supplier", {
        "LIFNR": "Supplier", "NAME1": "SupplierName", "ERDAT": "CreationDate", "STCD1": "TaxNumber1",
        "STCD2": "TaxNumber2", "STCEG": "VATRegistration", "KTOKK": "SupplierAccountGroup", "KUNNR": "Customer",
        "LOEVM": "DeletionIndicator", "SPERR": "PostingIsBlocked",
    }, None),
    "LFB1": ("A_SupplierCompany", {
        "LIFNR": "Supplier", "BUKRS": "CompanyCode", "AKONT": "ReconciliationAccount", "ZTERM": "PaymentTerms",
        "ZWELS": "PaymentMethodsList", "TOGRU": "APARToleranceGroup",
    }, None),
    "KNA1": ("A_Customer", {
        "KUNNR": "Customer", "NAME1": "CustomerName", "KTOKD": "CustomerAccountGroup", "ERDAT": "CreationDate",
        "LOEVM": "DeletionIndicator", "SPERR": "PostingIsBlocked", "LIFNR": "Supplier", "STCD1": "TaxNumber1",
        "STCEG": "VATRegistration",
    }, None),
    "KNB1": ("A_CustomerCompany", {
        "KUNNR": "Customer", "BUKRS": "CompanyCode", "AKONT": "ReconciliationAccount", "ZTERM": "PaymentTerms",
    }, None),
    "SKA1": ("A_GLAccountInChartOfAccounts", {
        "KTOPL": "ChartOfAccounts", "SAKNR": "GLAccount", "KTOKS": "GLAccountGroup",
        "XBILK": "IsBalanceSheetAccount", "XLOEV": "IsMarkedForDeletion",
    }, None),
}

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

_DEFAULT_PAGE_SIZE = 5000
_RATE_LIMIT_BACKOFF_SECONDS = 2.0
_MAX_RETRIES = 3


class S4HanaCloudConnector(CloudSAPConnector):
    """SAP S/4HANA Cloud OData V4 connector.

    Authenticates via SAP BTP OAuth 2.0 client credentials flow.
    Handles OData V4 server-driven pagination (@odata.nextLink), OData V2
    response bodies (d.results / __next), and client-side $skip paging when the
    server returns a full page without a next link.
    """

    INTERFACE_SYSTEM = "s4hana_cloud"  # register entries are matched for this system type

    _LABEL = "S/4HANA Cloud"
    MODULE_ENTITIES: dict[str, list[dict[str, Any]]] = S4HC_MODULE_ENTITIES
    _PING_PATH = "/sap/opu/odata4/sap/"
    _REQUIRE_HTTPS = True  # base and token URL https only (sap/egress.py); the on-premise Gateway subclass may use http

    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._params: CloudConnectionParams | None = None
        self._access_token: str | None = None

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self, params: CloudConnectionParams) -> None:
        """Authenticate via SAP BTP OAuth 2.0 and establish HTTP session.

        Args:
            params: CloudConnectionParams with auth_type 'oauth2_client_credentials'.
                    Requires token_url, client_id, and client_secret.

        Raises:
            SAPConnectorError: on authentication failure.
        """
        self._params = params
        base_url = params.base_url.rstrip("/")

        if params.auth_type != "oauth2_client_credentials":
            raise SAPConnectorError(
                f"{self._LABEL} requires auth_type 'oauth2_client_credentials', "
                f"got '{params.auth_type}'."
            )
        self._check_urls(params)

        try:
            self._access_token = self._get_oauth_token(params)
            headers: dict[str, str] = {
                "Accept": "application/json",
                "Authorization": f"Bearer {self._access_token}",
            }
            self._client = pinned_client(base_url, self._LABEL, headers=headers, timeout=120.0)
            logger.info(f"{self._LABEL}: connected via OAuth to %s", base_url)

        except httpx.HTTPError as exc:
            safe_msg = self._mask_secret(str(exc), params.client_secret)
            safe_msg = self._mask_secret(safe_msg, params.password)
            raise SAPConnectorError(
                f"{self._LABEL} connection failed: {safe_msg}"
            ) from exc

    def _check_urls(self, params: CloudConnectionParams) -> None:
        """SAPConnectorError before any secret is sent when the base or token URL is not https (sap/egress.py)."""
        if self._REQUIRE_HTTPS:
            require_https(params.base_url, self._LABEL)
            if params.token_url:
                require_https(params.token_url, self._LABEL, "token URL")

    def _get_oauth_token(self, params: CloudConnectionParams) -> str:
        """Exchange SAP BTP client credentials for a bearer token.

        Args:
            params: must include token_url, client_id, client_secret.

        Returns:
            The access_token string.

        Raises:
            SAPConnectorError: on token request failure.
        """
        if not params.token_url:
            raise SAPConnectorError(
                f"{self._LABEL} OAuth requires token_url in connection params."
            )

        payload: dict[str, str] = {
            "grant_type": "client_credentials",
            "client_id": params.client_id,
            "client_secret": params.client_secret,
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
                    f"{self._LABEL} OAuth response missing 'access_token'."
                )
            logger.debug(
                f"{self._LABEL}: OAuth token obtained, expires_in=%s",
                token_data.get("expires_in"),
            )
            return access_token

        except httpx.HTTPError as exc:
            safe_msg = self._mask_secret(str(exc), params.client_secret)
            safe_msg = self._mask_secret(safe_msg, params.password)
            raise SAPConnectorError(
                f"{self._LABEL} OAuth token request failed: {safe_msg}"
            ) from exc

    # ------------------------------------------------------------------
    # Entity set reading (OData V4)
    # ------------------------------------------------------------------

    def read_entity_set(
        self,
        entity_set: str,
        select: list[str] | None = None,
        filter_expr: str | None = None,
        top: int = 0,
        service_path: str | None = None,
    ) -> pd.DataFrame:
        """Read an OData V4 entity set with pagination.

        Args:
            entity_set: OData entity set name (e.g. 'A_BusinessPartner').
            select:     List of fields for $select. None = all fields.
            filter_expr: OData $filter expression string.
            top:        Maximum rows to return. 0 = no limit (all pages).
            service_path: the released service the set belongs to (a stored service document's path); None looks
                        it up in the module map.

        Returns:
            pd.DataFrame with the entity set data.

        Raises:
            SAPConnectorError: on HTTP or parsing errors.
        """
        self._ensure_connected()
        assert self._client is not None

        # Resolve service path from module entities if available
        service_path = (service_path or self._resolve_service_path(entity_set)).rstrip("/")

        params: dict[str, str] = {}
        if select:
            params["$select"] = ",".join(select)
        if filter_expr:
            params["$filter"] = filter_expr
        if top > 0:
            params["$top"] = str(top)
        else:
            params["$top"] = str(_DEFAULT_PAGE_SIZE)

        url = f"{service_path}/{entity_set}"
        all_records: list[dict[str, Any]] = []
        remaining = top if top > 0 else float("inf")
        page_size = int(params["$top"])
        skip = 0
        first_of_page: Any = None

        while url and remaining > 0:
            resp = self._request_with_retry("GET", url, params=params)
            body = resp.json()

            # OData V4 returns results in "value"; V2 in "d.results"
            v2 = body.get("d") if isinstance(body.get("d"), dict) else {}
            results = body.get("value") or v2.get("results") or []
            if not results or (skip and results[0] == first_of_page):
                break  # empty page, or a server that ignores $skip
            first_of_page = results[0]

            rows_to_take = int(min(len(results), remaining))  # int(inf) raised on every unlimited read
            all_records.extend(results[:rows_to_take])
            remaining -= rows_to_take

            # Server-driven pagination via @odata.nextLink (V4) / __next (V2)
            next_link = body.get("@odata.nextLink") or v2.get("__next")
            if not next_link and params and len(results) >= page_size and remaining > 0:
                # full page, no next link: the server honoured $top, so page with $skip
                skip += len(results)
                params = {**params, "$skip": str(skip)}
                continue
            if next_link and remaining > 0:
                # nextLink may be absolute or relative; an absolute one is followed only on the base URL's origin
                if next_link.startswith(("http://", "https://", "//")):
                    base = self._params.base_url.rstrip("/") if self._params else str(self._client.base_url)
                    next_link = same_origin_link(base, next_link, self._LABEL).replace(base, "", 1)
                url = next_link
                params = {}  # pagination URL includes all params
            else:
                url = None  # type: ignore[assignment]

        logger.info(
            f"{self._LABEL}: read %d records from %s",
            len(all_records),
            entity_set,
        )
        return pd.DataFrame(all_records) if all_records else pd.DataFrame()

    # ------------------------------------------------------------------
    # Single entity read / update (golden-record write-back)
    # ------------------------------------------------------------------

    def _entity_url(self, entity_set: str, key: str) -> str:
        """``<service>/<EntitySet>('<key>')`` for a single-string-key entity (OData V2 and V4)."""
        return f"{self._resolve_service_path(entity_set)}/{entity_set}('{str(key).replace(chr(39), chr(39) * 2)}')"

    def read_entity(self, entity_set: str, key: str, select: list[str]) -> tuple[dict[str, Any], dict[str, str]]:
        """Read one entity by key. Returns (properties, write headers).

        The GET also fetches the CSRF token (``x-csrf-token: Fetch``) and the entity's ETag, which the
        SAP Gateway requires on a modifying request; they come back as the headers ``update_entity`` sends.
        """
        self._ensure_connected()
        resp = self._request_with_retry(
            "GET", self._entity_url(entity_set, key),
            params={"$select": ",".join(select)} if select else None,
            headers={"x-csrf-token": "Fetch"},
        )
        body = resp.json()
        row = body.get("d") if isinstance(body.get("d"), dict) else body  # V2 wraps the entity in "d"
        etag = resp.headers.get("etag") or row.get("@odata.etag") or (row.get("__metadata") or {}).get("etag")
        write_headers = {"If-Match": etag or "*"}
        if token := resp.headers.get("x-csrf-token"):
            write_headers["x-csrf-token"] = token
        return {k: v for k, v in row.items() if not k.startswith(("@", "__"))}, write_headers

    def update_entity(self, entity_set: str, key: str, changes: dict[str, Any]) -> None:
        """PATCH the given properties of one entity (fresh CSRF token and ETag first).

        Used only by the approved golden-record write-back (workers/tasks/run_golden_writeback.py).
        Raises SAPConnectorError when the system refuses the change.
        """
        self._ensure_connected()
        _, write_headers = self.read_entity(entity_set, key, list(changes))
        self._request_with_retry(
            "PATCH", self._entity_url(entity_set, key),
            headers={**write_headers, "Content-Type": "application/json"}, json=changes,
        )

    # ------------------------------------------------------------------
    # Module-level reading
    # ------------------------------------------------------------------

    def read_module(self, module: str) -> pd.DataFrame:
        """Read all entity sets for a module and merge into one DataFrame.

        Args:
            module: One of the keys in self.MODULE_ENTITIES.

        Returns:
            Merged DataFrame with entity set prefix on columns.

        Raises:
            SAPConnectorError: if module is unknown.
        """
        entities = self.MODULE_ENTITIES.get(module)
        if not entities:
            raise SAPConnectorError(
                f"Unknown S/4HANA Cloud module '{module}'. "
                f"Valid: {', '.join(self.MODULE_ENTITIES.keys())}"
            )

        frames: list[pd.DataFrame] = []
        for entity_spec in entities:
            entity_set = entity_spec["entity_set"]
            fields = entity_spec.get("fields")
            try:
                df = self.read_entity_set(entity_set, select=fields)
                if not df.empty:
                    df.columns = [f"{entity_set}.{c}" for c in df.columns]
                    frames.append(df)
            except SAPConnectorError:
                logger.warning(
                    f"{self._LABEL}: failed to read entity set %s for module %s, skipping",
                    entity_set,
                    module,
                    exc_info=True,
                )

        if not frames:
            return pd.DataFrame()

        return pd.concat(frames, axis=1)

    # ------------------------------------------------------------------
    # Report reading
    # ------------------------------------------------------------------

    def read_report(
        self,
        report_id: str,
        params: dict | None = None,
    ) -> pd.DataFrame:
        """Read a generic S/4HANA Cloud OData V4 endpoint.

        Args:
            report_id: OData path segment or custom CDS view name.
            params:    Additional OData query parameters.

        Returns:
            pd.DataFrame with the response data.
        """
        self._ensure_connected()
        assert self._client is not None

        query: dict[str, str] = {}
        if params:
            query.update({k: str(v) for k, v in params.items()})

        url = f"/sap/opu/odata4/sap/{report_id}"
        resp = self._request_with_retry("GET", url, params=query)
        body = resp.json()

        results = body.get("value", [])
        return pd.DataFrame(results) if results else pd.DataFrame()

    # ------------------------------------------------------------------
    # Ping
    # ------------------------------------------------------------------

    def ping(self) -> bool:
        """Test connectivity by fetching the OData V4 service metadata.

        Returns:
            True if the service responds. Never raises.
        """
        if not self._client:
            return False
        try:
            resp = self._client.get(
                self._PING_PATH,
                headers={"Accept": "application/json"},
            )
            return resp.status_code == 200
        except Exception:
            logger.debug(f"{self._LABEL} ping failed", exc_info=True)
            return False

    def service_metadata(self, service_path: str) -> str:
        """The $metadata document of one released OData service (V2 or V4), its path relative to the base URL
        (``/sap/opu/odata4/sap/<service>/srvd_a2x/sap/<entity>/0001``). A GET only; the client's default Accept is
        JSON, which $metadata refuses, so XML is asked for."""
        self._ensure_connected()
        resp = self._request_with_retry("GET", f"{service_path.rstrip('/')}/$metadata",
                                        headers={"Accept": "application/xml"})
        return resp.text

    def send(self, method: str, path: str, *, headers: Optional[dict[str, str]] = None,
             content: Optional[bytes] = None, params: Optional[dict[str, str]] = None) -> httpx.Response:
        """One request as it is, its response whatever the status (sap/s4_load.py reads it). Never retried: a
        $batch that reached the system must not be sent twice. Only a 401 is sent again, once, with a new token:
        the system refused it unprocessed. Raises SAPConnectorError when no response came (a write is then in
        doubt)."""
        self._ensure_connected()
        assert self._client is not None
        for attempt in (1, 2):
            try:
                resp = self._client.request(method, path, headers=headers, content=content, params=params or None)
            except httpx.HTTPError as exc:
                secret = self._params.client_secret if self._params else ""
                raise SAPConnectorError(f"{self._LABEL} request failed: {self._mask_secret(str(exc), secret)}") from exc
            if resp.status_code == 401 and attempt == 1 and self._params and self._params.token_url:
                self._access_token = self._get_oauth_token(self._params)
                self._client.headers["Authorization"] = f"Bearer {self._access_token}"
                continue
            return resp
        return resp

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
        logger.debug(f"{self._LABEL}: connection closed")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _ensure_connected(self) -> None:
        """Raise if connect() has not been called."""
        if not self._client:
            raise SAPConnectorError(
                f"{self._LABEL}: not connected. Call connect() first."
            )

    def _resolve_service_path(self, entity_set: str) -> str:
        """Look up the service path for a given entity set from the module map.

        Falls back to a generic path if the entity set is not in the map.
        """
        for module_entities in self.MODULE_ENTITIES.values():
            for spec in module_entities:
                if spec["entity_set"] == entity_set:
                    return spec.get("service_path", "/sap/opu/odata4/sap")
        return "/sap/opu/odata4/sap"

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, str]] = None,
        retries: int = _MAX_RETRIES,
        headers: Optional[dict[str, str]] = None,
        json: Optional[dict[str, Any]] = None,
    ) -> httpx.Response:
        """Execute an HTTP request with retries on transient errors.

        Raises:
            SAPConnectorError: after exhausting retries.
        """
        assert self._client is not None
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                # params={} makes httpx drop the query of a nextLink (endless paging); None keeps it
                resp = self._client.request(method, url, params=params or None, headers=headers, json=json)

                if resp.status_code == 429:
                    wait = _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        f"{self._LABEL}: 429 rate limited, retry %d/%d after %.1fs",
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue

                # Bearer token expired mid-extraction: fetch a new one once and retry.
                if resp.status_code == 401 and attempt == 1 and self._params and self._params.token_url:
                    logger.info(f"{self._LABEL}: 401, refreshing OAuth token")
                    self._access_token = self._get_oauth_token(self._params)
                    self._client.headers["Authorization"] = f"Bearer {self._access_token}"
                    continue

                resp.raise_for_status()
                return resp

            except httpx.HTTPStatusError as exc:
                last_exc = exc
                safe_msg = self._mask_secret(
                    str(exc), self._params.client_secret if self._params else ""
                )
                safe_msg = self._mask_secret(
                    safe_msg, self._params.password if self._params else ""
                )
                if exc.response.status_code in (500, 502, 503, 504) and attempt < retries:
                    wait = _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        f"{self._LABEL}: server error %d on %s, retry %d/%d after %.1fs",
                        exc.response.status_code,
                        url,
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                raise SAPConnectorError(
                    f"{self._LABEL} request failed: {safe_msg}"
                ) from exc

            except httpx.HTTPError as exc:
                last_exc = exc
                safe_msg = self._mask_secret(
                    str(exc), self._params.client_secret if self._params else ""
                )
                safe_msg = self._mask_secret(
                    safe_msg, self._params.password if self._params else ""
                )
                if attempt < retries:
                    wait = _RATE_LIMIT_BACKOFF_SECONDS * attempt
                    logger.warning(
                        f"{self._LABEL}: request error on %s, retry %d/%d after %.1fs",
                        url,
                        attempt,
                        retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue
                raise SAPConnectorError(
                    f"{self._LABEL} request failed: {safe_msg}"
                ) from exc

        raise SAPConnectorError(
            f"{self._LABEL} request failed after {retries} retries"
        ) from last_exc
