"""ODP through OData: the replacement for ODP over RFC (clean-core slice C6).

SAP Note 3255746 ("Unpermitted usage of ODP Data Replication APIs") prohibits customers and third-party applications
from calling the RFC modules of the ODP Data Replication API (RODPS_REPL_*, sap/odp.py). SAP's guidance for
data-integration partners names ODP exposed through OData (an SEGW service generated from the ODP provider) as the
permitted route (register entry ``odp.odata``, sources there). This module reads such services.

* **Configuration.** The services are the customer's (SEGW, "Redirect to ODP"); Meridian names none.
  ``MERIDIAN_ODP_ODATA_SERVICES`` maps each ODP provider to its service path and entity set:
  ``0MATERIAL_ATTR=/sap/opu/odata/sap/ZODP_MATERIAL_SRV#<EntitySet>,...``. The provider names are those of
  sap/odp_mappings.yaml, whose field mapping turns the provider's rows into the SAP table's frame as on the RFC path.
  Only the configured paths pass the interface guard (``paths_from_env``); any other Gateway path is refused under
  ``released`` and ``classic``.
* **Full read.** GET of the entity set with ``$select`` of the provider fields Meridian needs, paged by the service's
  next links (V2 ``__next``, V4 ``@odata.nextLink``). The request asks the service to track changes
  (``Prefer: odata.track-changes``, OData 4.01 Protocol 8.2.8.7, https://docs.oasis-open.org/odata/odata/v4.01/
  odata-v4.01-part1-protocol.html), and the delta link the last page carries (V2 ``__delta``, V4
  ``@odata.deltaLink``) is returned for the next read.
* **Delta read.** GET of a delta link a previous full read returned; only changed records come back.

That SAP's ODP OData services answer the track-changes preference with a delta link in this form is what SAP's ODP
OData documentation describes as far as the partner guidance shows; the SAP page itself was not read (unverified in
the register). Nothing here is sent when no service is configured: the caller reports the provider as unavailable.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd

from .base import SAPConnectorError
from .egress import same_origin_link

logger = logging.getLogger("meridian.sap.odp_odata")

SERVICES_ENV = "MERIDIAN_ODP_ODATA_SERVICES"
PATH = "odp_odata"
INTERFACE_ID = "odp.odata"
_PAGE = 5000


def configured() -> dict[str, tuple[str, str]]:
    """{ODP provider: (service path, entity set)} from MERIDIAN_ODP_ODATA_SERVICES; items without both are skipped."""
    out: dict[str, tuple[str, str]] = {}
    for item in (os.environ.get(SERVICES_ENV) or "").split(","):
        name, _, rest = item.partition("=")
        path, _, entity_set = rest.partition("#")
        name, path, entity_set = name.strip(), path.strip().rstrip("/"), entity_set.strip()
        if name and path.startswith("/") and entity_set:
            out[name] = (path, entity_set)
    return out


@dataclass
class ODPODataResult:
    frame: pd.DataFrame
    pages: int
    delta_link: Optional[str]


class ODPODataReader:
    """Reads ODP providers through their OData services on one Gateway (an S4OnPremODataConnector)."""

    def __init__(self, connector: Any, services: Optional[dict[str, tuple[str, str]]] = None) -> None:
        self.connector = connector
        self.services = configured() if services is None else services

    def available(self, odp: str) -> bool:
        return odp in self.services

    def _relative(self, link: str) -> str:
        if link.startswith(("http://", "https://", "//")):
            base = self.connector._params.base_url.rstrip("/")
            return same_origin_link(base, link, "ODP OData").replace(base, "", 1)
        return link

    def read(self, odp: str, wanted: list[str], max_rows: int = 0,
             delta_link: Optional[str] = None) -> ODPODataResult:
        """A full read of ``odp`` (or the changes since ``delta_link``), ``wanted`` provider fields only."""
        if odp not in self.services:
            raise SAPConnectorError(f"No ODP OData service is configured for {odp} ({SERVICES_ENV}).")
        path, entity_set = self.services[odp]
        if delta_link:
            url: Optional[str] = self._relative(delta_link)
            params: Optional[dict[str, str]] = None
        else:
            url = f"{path}/{entity_set}"
            params = {"$top": str(min(max_rows, _PAGE) if max_rows else _PAGE)}
            if wanted:
                params["$select"] = ",".join(wanted)
        headers = {"Prefer": "odata.track-changes"}
        rows: list[dict[str, Any]] = []
        pages, delta, skip, first = 0, None, 0, None
        while url and (not max_rows or len(rows) < max_rows):
            body = self.connector._request_with_retry("GET", url, params=params, headers=headers).json()
            pages += 1
            v2 = body.get("d") if isinstance(body.get("d"), dict) else {}
            page = body.get("value") or v2.get("results") or []
            delta = body.get("@odata.deltaLink") or v2.get("__delta") or delta
            if not page or (skip and rows and page[0] == first):
                break  # empty page, or a service that ignores $skip
            first = page[0]
            rows.extend(r for r in page if isinstance(r, dict))
            nxt = body.get("@odata.nextLink") or v2.get("__next")
            if nxt:
                url, params = self._relative(nxt), None
            elif params is not None and "$top" in params and len(page) >= int(params["$top"]):
                skip += len(page)  # a full page without a next link: page on with $skip
                params = {**params, "$skip": str(skip)}
            else:
                url = None
        if max_rows:
            rows = rows[:max_rows]
        frame = pd.DataFrame([{k: v for k, v in r.items() if not k.startswith(("__", "@"))} for r in rows])
        logger.info("ODP OData %s: %d rows in %d pages%s", odp, len(frame), pages, ", delta link kept" if delta else "")
        return ODPODataResult(frame=frame.astype(str) if not frame.empty else frame, pages=pages,
                              delta_link=delta)
