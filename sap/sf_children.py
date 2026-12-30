"""Composite MDF children and one-to-many navigation lists of a SuccessFactors tenant, from its own $metadata
(sap/successfactors.catalogue). Nothing here names a tenant's set or property.

A one-to-many navigation (the target end of its association is ``*``, this end is not) links a parent set to its
child records in one of three ways:

- ``composite``: an MDF composite child. SAP keys the child by its parent's key, each parent key property prefixed
  with the parent object's name (``<Parent>_externalCode``, ``<Parent>_effectiveStartDate``), so the child set read
  on its own already carries the parent key.
- ``shared``: the child holds a property named as each of the parent's business keys (a requisition's position
  list carries ``jobReqId``). ``externalCode`` never links this way: every MDF object has one and it is its own code.
- ``expand``: the child carries nothing of the parent; it is read through ``$expand`` on the parent and lands as
  table ``<Parent>__<navigation>`` with the parent key as ``<ParentType>_<key>`` columns, as SAP names a composite
  child's parent key."""

from __future__ import annotations

import functools

from sap.sf_tables import _business_key, _target_set
from sap.successfactors import odata_date

LINK_SEP = "__"  # <Parent>__<navigation>: an entity set name never holds a double underscore on SF
PARENT_KEY = "__parent_key__"  # "k=v|k=v" of the parent's $metadata key, the format of __raw_key__
GENERIC_CODE = "externalCode"


def links(cat: dict) -> list[dict]:
    """Every one-to-many navigation from an entity set, as {parent, parent_type, navigation, child (its entity set,
    None when no single set serves the type), child_type, link (composite | shared | expand), parent_keys (the
    parent's $metadata key), columns ({child property: parent key property}, empty for expand)}."""
    out = []
    for parent, s in sorted(cat["sets"].items()):
        pt = s["type"]
        t = cat["types"].get(pt) or {}
        pk = list(t.get("keys") or [])
        biz = _business_key(pk)
        for nav in t.get("many") or ():
            ct = t["navigations"].get(nav)
            c = cat["types"].get(ct or "") or {}
            ck, cprops = set(c.get("keys") or ()), set(c.get("properties") or ())
            if pk and all(f"{pt}_{k}" in ck for k in pk):
                link, columns = "composite", {f"{pt}_{k}": k for k in pk}
            elif (biz and GENERIC_CODE not in biz and all(k in cprops for k in biz)
                  and set(_business_key(sorted(ck))) != set(biz)):
                link, columns = "shared", {k: k for k in biz}
            else:
                link, columns = "expand", {}
            out.append({"parent": parent, "parent_type": pt, "navigation": nav, "child": _target_set(cat, ct),
                        "child_type": ct, "link": link, "parent_keys": pk, "columns": columns})
    return out


def link_table(parent: str, nav: str) -> str:
    return f"{parent}{LINK_SEP}{nav}"


def parent_key(rec: dict, keys: list[str]) -> str:
    return "|".join(f"{k}={rec.get(k)}" for k in keys)


def child_rows(records: list[dict], link: dict, binary: set[str] | frozenset = frozenset()
               ) -> tuple[list[dict], set[str]]:
    """The child records of ``link``'s navigation on a page of parent ``records`` read with ``nested`` $expand, one
    row each: the parent key as ``<ParentType>_<key>`` (the child's own property of that name wins), the child's
    scalar properties and ``__parent_key__``. A file property (``binary``) keeps only ``<prop>@bytes``, its size: a
    file read through a navigation is never content. Also the child properties left out because they hold structures
    (deferred navigations and nested lists), so the caller can list them."""
    pt, keys, nav = link["parent_type"], link["parent_keys"], link["navigation"]
    rows: list[dict] = []
    dropped: set[str] = set()
    for rec in records:
        rel = rec.get(nav) or {}
        kids = rel.get("results", []) if isinstance(rel, dict) and "results" in rel else \
            [rel] if isinstance(rel, dict) and rel and "__deferred" not in rel else []
        for kid in kids:
            row: dict[str, object] = {}
            for k, v in kid.items():
                if k == "__metadata":
                    continue
                if k in binary:
                    row[k + "@bytes"] = (len(v) * 3 // 4 - v[-2:].count("=") if isinstance(v, str) else len(v)) \
                        if v else None
                    continue
                if isinstance(v, (dict, list)):
                    if not (isinstance(v, dict) and "__deferred" in v):
                        dropped.add(k)
                    continue
                row[k] = odata_date(v) if isinstance(v, str) and v.startswith("/Date(") else v
            for k in keys:
                v = rec.get(k)
                row.setdefault(f"{pt}_{k}", odata_date(v) if isinstance(v, str) and v.startswith("/Date(") else v)
            row[PARENT_KEY] = parent_key(rec, keys)
            rows.append(row)
    return rows, dropped


def by_child(all_links: list[dict]) -> dict[str, list[dict]]:
    """{child set: its composite and shared links}: the children whose own read already carries the parent key."""
    out: dict[str, list[dict]] = {}
    for lk in all_links:
        if lk["link"] != "expand" and lk["child"]:
            out.setdefault(lk["child"], []).append(lk)
    return out



@functools.lru_cache(maxsize=4)
def tenant_links(edmx: str) -> tuple[list[dict], dict[str, list[dict]]]:
    """(links, by_child) of a $metadata document, cached per document like the catalogue: schema only."""
    from sap.successfactors import catalogue
    all_links = links(catalogue(edmx))
    return all_links, by_child(all_links)
