"""The released read path for S/4HANA on premise and Private Edition (clean-core slice C5).

SAP marks most ECC tables Meridian reads ``notToBeReleased`` and names a released CDS view as the successor (MARA ->
I_PRODUCT, KNA1 -> I_CUSTOMER, ...) in its own release file (objectReleaseInfo_PCELatest.json, SAP/abap-atc-cr-cv-s4hc;
the extract in sap/dictionaries/sap_release_state/release_state.json). This module reads such a table through an OData
service that exposes its successor view and gives the rules the table's own shape back.

* **Mapping** (sap/released_reads.yaml): per table, the successor view, the table's key fields and TABLE field -> view
  element. The loader refuses a view that is not among the table's successors in SAP's file or not released there.
  SAP's files name objects, not elements: every element is UNVERIFIED unless it cites an api.sap.com page the
  interface register cites (none today). An unverified element is never assumed.
* **Service**: the customer's own service that exposes the released views under their own names
  (``MERIDIAN_RELEASED_VIEW_SERVICE``, a Gateway path, V2 or V4). Meridian names no service. The interface register
  entry ``s4op.odata.released_views`` lets through only that path's ``$metadata`` and entity sets named after a
  released view, under every policy (sap/interface_register.py).
* **Confirmation on the system**: at the start of a run the service's ``$metadata`` is read once (a metadata GET);
  a view is available only when an entity set of its name (any case) is there, and an element only when the entity
  type has a property of that name. With ``MERIDIAN_RELEASED_READS_STATIC_ONLY=1`` only statically verified elements
  are read, i.e. nothing until the mapping cites a source.
* **Read**: ``$select`` of the confirmed elements, paged as the S/4HANA connector pages (V2 ``__next``, V4
  ``@odata.nextLink``, else ``$skip``), capped at ``max_rows``. OData cannot take the table reader's ABAP WHERE
  clause, so a windowed or parent-filtered plan is read in full and the coverage says so (``filter_not_applied``).

Path choice per table (``decide``), used by sap/extraction_plan.choose_read_paths:

* policy ``released``: the successor through the service, or not read (the table readers are refused there anyway),
  with the reason;
* policy ``classic``: the successor when it is available on this system, otherwise the table reader with the reason
  the successor is not available (no service configured, not exposed, key elements missing, ECC has none);
* policy ``any``: unchanged (the system's extraction path decides).
"""
from __future__ import annotations

import functools
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import yaml

from .base import SAPConnectorError
from .interface_register import register, release_extract, sap_state

logger = logging.getLogger("meridian.sap.released_reads")

MAPPING_PATH = Path(__file__).resolve().parent / "released_reads.yaml"
SERVICE_ENV = "MERIDIAN_RELEASED_VIEW_SERVICE"
STATIC_ONLY_ENV = "MERIDIAN_RELEASED_READS_STATIC_ONLY"
INTERFACE_ID = "s4op.odata.released_views"
PATH = "released_odata"


class MappingError(ValueError):
    """sap/released_reads.yaml disagrees with SAP's release files or with itself."""


@dataclass(frozen=True)
class Element:
    name: str
    source: str = ""                 # an api.sap.com URL the register cites: statically verified

    @property
    def verified(self) -> bool:
        return bool(self.source)


@dataclass(frozen=True)
class TableMap:
    table: str
    view: str                        # the successor CDS view, as SAP's file names it (upper case)
    keys: tuple[str, ...]
    fields: dict[str, Element]
    note: str = ""


def _register_sources() -> set[str]:
    return {e.source for e in register().entries if e.source.startswith("https://api.sap.com/")}


def _element(table: str, f: str, raw: Any, allowed: set[str]) -> Element:
    if isinstance(raw, str):
        return Element(raw)
    if not isinstance(raw, dict) or not raw.get("element"):
        raise MappingError(f"{table}.{f}: an element is a name or {{element, source}}")
    src = str(raw.get("source") or "")
    if src and src not in allowed:
        raise MappingError(f"{table}.{f}: source {src} is not an api.sap.com page the interface register cites")
    return Element(str(raw["element"]), src)


def load(path: Path = MAPPING_PATH) -> dict[str, TableMap]:
    """Read and check the mapping. Raises MappingError on any inconsistency with SAP's release files."""
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    allowed = _register_sources()
    out: dict[str, TableMap] = {}
    for table, raw in (doc.get("tables") or {}).items():
        view = str(raw.get("view") or "").upper()
        t = sap_state("TABL", table)
        if t is None:
            raise MappingError(f"{table}: not in the release-state extract; run scripts/refresh_release_state.py")
        if view not in t.successors:
            raise MappingError(f"{table}: {view} is not a successor SAP names for it ({', '.join(t.successors) or 'none'})")
        v = sap_state("CDS_STOB", view)
        if v is None or v.state != "released":
            raise MappingError(f"{table}: successor {view} is {v.state if v else 'not in the extract'}, not released")
        fields = {str(f): _element(table, str(f), e, allowed) for f, e in (raw.get("fields") or {}).items()}
        keys = tuple(str(k) for k in raw.get("keys") or ())
        if not keys or any(k not in fields for k in keys):
            raise MappingError(f"{table}: every key field ({', '.join(keys) or 'none given'}) needs an element")
        out[table] = TableMap(table, view, keys, fields, str(raw.get("note") or ""))
    return out


@functools.lru_cache(maxsize=1)
def mappings() -> dict[str, TableMap]:
    return load()


def successor_views(table: str) -> tuple[str, ...]:
    """The released CDS views SAP names for a table (empty: none, or the table is not in SAP's file)."""
    t = sap_state("TABL", table)
    return tuple(s for s in (t.successors if t else ()) if (v := sap_state("CDS_STOB", s)) and v.state == "released")


def service_path() -> str:
    return (os.environ.get(SERVICE_ENV) or "").strip().rstrip("/")


def static_only() -> bool:
    return (os.environ.get(STATIC_ONLY_ENV) or "").strip().lower() in ("1", "true", "yes")


# ── Confirmation against the system's $metadata ─────────────────────────────────────────────────────────────────

@dataclass
class Resolution:
    """How one table reads through its successor on this system."""
    table: str
    view: str = ""
    entity_set: str = ""
    elements: dict[str, str] = field(default_factory=dict)   # FIELD -> property, confirmed and wanted
    not_carried: list[str] = field(default_factory=list)      # wanted fields the path does not deliver
    unverified: list[str] = field(default_factory=list)       # of those: mapped, but the element is not confirmed
    reason: str = ""                                          # set when the path cannot read the table at all

    @property
    def available(self) -> bool:
        return not self.reason


class ReleasedViews:
    """The customer's released-view service on one system: its $metadata, read once, and the reads."""

    def __init__(self, connector: Any, path: Optional[str] = None) -> None:
        self.connector = connector
        self.path = (path if path is not None else service_path()).rstrip("/")
        self._sets: Optional[dict[str, dict[str, Any]]] = None   # upper-case set name -> {name, properties}
        self.error = ""

    def _catalogue(self) -> dict[str, dict[str, Any]]:
        if self._sets is not None:
            return self._sets
        self._sets = {}
        if not self.path:
            self.error = (f"no released-view service is configured ({SERVICE_ENV}); SAP's successor views are "
                          "not readable on this system")
            return self._sets
        from .s4_catalogue import catalogue

        try:
            cat = catalogue(self.connector.service_metadata(self.path))
        except SAPConnectorError as e:
            self.error = f"the released-view service's $metadata could not be read: {str(e)[:200]}"
            return self._sets
        for name, meta in cat["sets"].items():
            props = set((cat["types"].get(meta["type"]) or {}).get("properties") or {})
            self._sets[name.upper()] = {"name": name, "properties": props}
        if not self._sets:
            self.error = "the released-view service's $metadata names no entity set"
        return self._sets

    def resolve(self, table: str, needed: list[str]) -> Resolution:
        """Whether ``table`` reads through its successor on this system, and which ``needed`` fields it carries."""
        res = Resolution(table=table)
        m = mappings().get(table)
        if m is None:
            views = successor_views(table)
            res.reason = (f"SAP names the successor {', '.join(views)} for {table}, but Meridian has no verified "
                          "mapping of its elements" if views else f"SAP names no released CDS successor for {table}")
            res.not_carried = list(needed)
            return res
        res.view = m.view
        sets = self._catalogue()
        if self.error:
            res.reason, res.not_carried = self.error, list(needed)
            return res
        es = sets.get(m.view)
        if es is None:
            res.reason = f"the released-view service does not expose {m.view}"
            res.not_carried = list(needed)
            return res
        res.entity_set = es["name"]
        strict = static_only()
        by_upper = {p.upper(): p for p in es["properties"]}
        for f in dict.fromkeys([*m.keys, *needed]):
            el = m.fields.get(f)
            prop = by_upper.get(el.name.upper()) if el else None
            if el is None:
                res.not_carried.append(f)
            elif prop is None or (strict and not el.verified):
                res.not_carried.append(f)
                res.unverified.append(f)
            else:
                res.elements[f] = prop
        missing_keys = [k for k in m.keys if k not in res.elements]
        if missing_keys:
            res.reason = (f"{m.view} on this system does not confirm the key element(s) of "
                          f"{', '.join(missing_keys)}" + (" (static verification only)" if strict else ""))
        res.not_carried = [f for f in res.not_carried if f in needed]
        return res

    def read(self, res: Resolution, columns: list[str], max_rows: int) -> pd.DataFrame:
        """The table's frame: ``columns`` the successor carries, as SAP's table field names, in that order."""
        wanted = [c for c in columns if c in res.elements]
        props = [res.elements[c] for c in wanted]
        df = self.connector.read_entity_set(res.entity_set, select=props, top=max_rows or 0, service_path=self.path)
        out = pd.DataFrame({c: (df[p].astype(str).str.strip() if p in df.columns else pd.Series(dtype=str))
                            for c, p in zip(wanted, props)})
        return out.fillna("")


def decide(table: str, needed: list[str], policy: str, system_type: str,
           views: Optional[ReleasedViews]) -> Optional[Resolution]:
    """The released path for one table, or None when the policy leaves the choice to the extraction path.

    ``released``: always a Resolution (available or with its reason: the table is then not read). ``classic``: a
    Resolution for every table SAP names a released successor for; the caller falls back to the table reader when it
    is not available and puts the reason in the coverage. ``any``: None."""
    if policy == "any":
        return None
    if policy == "classic" and not successor_views(table):
        return None
    if system_type != "s4hana_onprem":
        res = Resolution(table=table, not_carried=list(needed))
        res.reason = ("SAP's released CDS successors exist on S/4HANA only; this system is "
                      f"{system_type}" if successor_views(table) else f"SAP names no released CDS successor for {table}")
        return res
    if views is None:
        res = Resolution(table=table, not_carried=list(needed))
        res.reason = (f"no released-view service is configured ({SERVICE_ENV}) or the system has no Gateway URL")
        return res
    return views.resolve(table, needed)


def coverage() -> dict[str, Any]:
    """How many of the tables Meridian reads have a released path: SAP names a released successor; Meridian maps it;
    and how many mapped elements are statically verified (the rest need the system's $metadata)."""
    objs = [k[5:] for k in release_extract()["objects"] if k.startswith("TABL:")]
    with_successor = [t for t in objs if successor_views(t)]
    m = mappings()
    elements = [e for tm in m.values() for e in tm.fields.values()]
    return {"tables": len(objs), "with_released_successor": len(with_successor), "mapped": len(m),
            "mapped_statically_verified": sum(1 for tm in m.values() if all(e.verified for e in tm.fields.values())),
            "elements": len(elements), "elements_statically_verified": sum(e.verified for e in elements),
            "successor_not_mapped": sorted(set(with_successor) - set(m))}
