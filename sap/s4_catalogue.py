"""The load catalogue of an S/4HANA Cloud Public Edition destination, parsed from the $metadata of its released OData
APIs (V2 and V4), in the shape sap.successfactors.catalogue gives for SuccessFactors, so loadability per entity set
and property is known before a load. Names, types and annotations only, never data. A destination exposes one
service document per communication scenario (API_BUSINESS_PARTNER under SAP_COM_0008, docs/load/gaps.md [R10], KBA 2859009);
``merge`` joins the documents stored with the system into one catalogue.

What each annotation means here, and where it is defined:

==================================== =============================================================================
annotation                           read as
==================================== =============================================================================
``Key``, ``Nullable``, ``MaxLength``  key, nullable, max_length, precision, scale; ``DefaultValue`` as default [CSDL]
``Precision``, ``Scale``, Edm types
``EnumType`` members (V4)            enum: the only values the property takes [CSDL]
Core.Computed                        computed: the service sets it on insert and update; not loadable [CORE]
Core.Immutable                       immutable: loadable on insert only [CORE]
Capabilities.InsertRestrictions      set: Insertable; property: NonInsertableProperties, RequiredProperties [CAP]
Capabilities.UpdateRestrictions      set: Updatable; property: NonUpdatableProperties [CAP]
Capabilities.DeleteRestrictions      set: Deletable [CAP]
Common.FieldControl                  a static Mandatory (7) is required, ReadOnly (1) not loadable; a path is
                                     dynamic and judged by the service only [COMMON]
Common.ValueList                     value_list: CollectionPath and the ValueListProperty of the parameter whose
                                     LocalDataProperty is the property (InOut or Out) [COMMON]
Common.ValueListWithFixedValues      value_list fixed [COMMON]
sap:creatable, sap:updatable,        V2 set and property flags, default true; sap:field-control is a path (dynamic);
sap:deletable, sap:field-control,    sap:value-list standard or fixed-values; sap:label, sap:display-format [V2]
sap:value-list, sap:label
==================================== =============================================================================

[CSDL] OData Version 4.01 CSDL XML, 7.2 Type Facets (Nullable, MaxLength, Precision, Scale, DefaultValue) and 10 Enumeration
       Type: https://docs.oasis-open.org/odata/odata-csdl-xml/v4.01/odata-csdl-xml-v4.01.html; OData V2 CSDL:
       https://www.odata.org/documentation/odata-version-2-0/overview/ section 6.
[CORE] OASIS Org.OData.Core.V1: Computed "A value for this property is generated on both insert and update",
       Immutable "can be provided by the client on insert and remains unchanged on update":
       https://github.com/oasis-tcs/odata-vocabularies/blob/main/vocabularies/Org.OData.Core.V1.md
[CAP]  OASIS Org.OData.Capabilities.V1, InsertRestrictionsType (Insertable, NonInsertableProperties,
       RequiredProperties "must be specified on insert"), UpdateRestrictionsType (Updatable, NonUpdatableProperties),
       DeleteRestrictionsType (Deletable):
       https://github.com/oasis-tcs/odata-vocabularies/blob/main/vocabularies/Org.OData.Capabilities.V1.md
[COMMON] SAP com.sap.vocabularies.Common.v1: FieldControl and FieldControlType (Mandatory 7, Optional 3, ReadOnly 1,
       Inapplicable 0), ValueList (CollectionPath, Parameters: ValueListParameterIn, InOut, Out with
       LocalDataProperty and ValueListProperty), ValueListWithFixedValues:
       https://github.com/SAP/odata-vocabularies/blob/main/vocabularies/Common.md
[V2]   SAP Annotations for OData Version 2.0, elements edm:EntitySet and edm:Property:
       https://github.com/SAP/odata-vocabularies/blob/main/docs/v2-annotations.md

``Nullable="false"`` alone is not read as required: ABAP-based services declare it on most properties and take the
initial value (an empty string) for them, so only a key, RequiredProperties or a static Mandatory field control make
a property required."""
from __future__ import annotations

import functools
import xml.etree.ElementTree as ET
from typing import Any

from defusedxml import ElementTree as SafeXml
from defusedxml.common import DefusedXmlException

from sap.successfactors import _local

_MANDATORY, _READ_ONLY = "7", "1"
_FC_MEMBERS = {"Mandatory": _MANDATORY, "Optional": "3", "ReadOnly": _READ_ONLY, "Inapplicable": "0", "Hidden": "0"}


def _sap(el: ET.Element, attr: str) -> str | None:
    """A V2 sap: attribute (any namespace but none), or None."""
    return next((v for k, v in el.attrib.items() if k.startswith("{") and _local(k) == attr), None)


def _flag(el: ET.Element, attr: str) -> bool:
    return (_sap(el, attr) or "true").lower() != "false"


def _int(v: str | None) -> int | None:
    return int(v) if v and v.isdigit() else None


class _Names:
    """Alias and namespace resolution of one document: terms as ``Vocabulary.Term`` (Core.Computed, Common.ValueList,
    Capabilities.InsertRestrictions), targets as (kind, owner, member) with the schema prefix dropped."""

    def __init__(self, root: ET.Element) -> None:
        self.alias = {el.get("Alias", ""): el.get("Namespace", "") for el in root.iter()
                      if _local(el.tag) in ("Include", "Schema") and el.get("Alias")}
        self.schemas = {el.get("Namespace", "") for el in root.iter() if _local(el.tag) == "Schema"}
        self.schemas |= {a for a, ns in self.alias.items() if ns in self.schemas}
        self.containers = {el.get("Name", "") for el in root.iter() if _local(el.tag) == "EntityContainer"}

    def term(self, name: str) -> str:
        ns, _, t = name.rpartition(".")
        ns = self.alias.get(ns, ns)
        parts = ns.split(".")
        # Org.OData.Core.V1 -> Core; com.sap.vocabularies.Common.v1 -> Common; an unresolved alias stays itself
        return f"{parts[-2] if len(parts) > 1 else ns}.{t}"

    def local(self, qualified: str) -> str:
        for s in sorted(self.schemas, key=len, reverse=True):
            if qualified.startswith(s + "."):
                return qualified[len(s) + 1:]
        return qualified.rsplit(".", 1)[-1]

    def target(self, t: str) -> tuple[str, str, str]:
        owner, _, member = t.partition("/")
        owner = self.local(owner)
        if owner in self.containers:
            return ("set", member, "")
        return ("property", owner, member) if member else ("type", owner, "")


def _value(a: ET.Element) -> Any:
    """An annotation's value: a constant attribute, an inline constant or Record/Collection, or True for a Tag."""
    for k in ("Bool", "String", "EnumMember", "Int", "Path", "PropertyPath"):
        if (v := a.get(k)) is not None:
            return {"Path": v} if k in ("Path", "PropertyPath") and _local(a.tag) == "Annotation" else (
                v.lower() == "true" if k == "Bool" else v)
    kids = [c for c in a if _local(c.tag) != "Annotation"]
    if not kids:
        return True
    c = kids[0]
    return [_value_of(x) for x in c] if _local(c.tag) == "Collection" else _value_of(c)


def _value_of(x: ET.Element) -> Any:
    tag = _local(x.tag)
    if tag == "Record":
        return {p.get("Property", ""): _value(p) for p in x if _local(p.tag) == "PropertyValue"}
    if tag == "Bool":
        return (x.text or "").strip().lower() == "true"
    return (x.text or "").strip()


def _annotations(root: ET.Element, names: _Names) -> dict[tuple[str, str, str], dict[str, Any]]:
    """{target: {term: value}} of every annotation, external (``<Annotations Target>``) or inline. An annotation with
    a Qualifier is kept only when its target has no unqualified one."""
    out: dict[tuple[str, str, str], dict[str, Any]] = {}

    def put(target: tuple[str, str, str], a: ET.Element) -> None:
        got = out.setdefault(target, {})
        term = names.term(a.get("Term", ""))
        if term not in got or not a.get("Qualifier"):
            got[term] = _value(a)
    for block in root.iter():
        if _local(block.tag) == "Annotations":
            t = names.target(block.get("Target", ""))
            for a in block:
                if _local(a.tag) == "Annotation":
                    put(t, a)
    for owner in root.iter():
        tag = _local(owner.tag)
        if tag in ("EntityType", "EntitySet", "ComplexType"):
            kids = [(("set", owner.get("Name", ""), "") if tag == "EntitySet" else ("type", owner.get("Name", ""), ""),
                     owner)]
            if tag != "EntitySet":
                kids += [(("property", owner.get("Name", ""), p.get("Name", "")), p) for p in owner
                         if _local(p.tag) in ("Property", "NavigationProperty")]
            for t, el in kids:
                for a in el:
                    if _local(a.tag) == "Annotation":
                        put(t, a)
    return out


def _paths(v: Any) -> set[str]:
    """Property names in a collection of PropertyPath values (NonInsertableProperties and its kin)."""
    if not isinstance(v, list):
        return set()
    return {(x.get("Path") if isinstance(x, dict) else str(x)) or "" for x in v} - {""}


def _restriction(ann: dict[str, Any], term: str, flag: str) -> tuple[bool, dict[str, Any]]:
    r = ann.get(term)
    if not isinstance(r, dict):
        return True, {}
    return r.get(flag, True) is not False, r


def _field_control(v: Any) -> str | None:
    """mandatory, read_only, dynamic or None from a Common.FieldControl value."""
    if v is None:
        return None
    if isinstance(v, dict):
        return "dynamic"
    code = _FC_MEMBERS.get(str(v).rsplit("/", 1)[-1], str(v))
    return {_MANDATORY: "mandatory", _READ_ONLY: "read_only"}.get(code)


def _value_list(prop: str, ann: dict[str, Any], v2_kind: str | None) -> dict | None:
    """{collection, property, fixed} of the property's value list, or None. ``property`` is None when the list names
    no parameter that fills this property."""
    vl = ann.get("Common.ValueList")
    fixed = ann.get("Common.ValueListWithFixedValues") is True or v2_kind == "fixed-values"
    if not isinstance(vl, dict):
        return {"collection": None, "property": None, "fixed": fixed} if (fixed or v2_kind) else None
    params: Any = vl.get("Parameters")
    hit = next((p.get("ValueListProperty") for p in (params if isinstance(params, list) else [])
                if isinstance(p, dict) and p.get("LocalDataProperty") == prop and p.get("ValueListProperty")), None)
    return {"collection": vl.get("CollectionPath"), "property": hit, "fixed": fixed}


@functools.lru_cache(maxsize=16)
def catalogue(edmx: str) -> dict:
    """The catalogue of one $metadata document (OData V2 or V4), cached per document.

    ``version``: "2.0" or "4.0". ``types``: {entity type: {keys, properties: {name: {type, label, picklist (always
    None: S/4 has no SF picklists), required, nullable, key, max_length, precision, scale, display_format, default,
    enum, computed, immutable, creatable, updatable, upsertable (always False: no upsert in these APIs), visible,
    sortable, filterable, field_control, value_list}}, navigations: {name: target type}, many}}. ``sets``: {entity
    set: {type, label, tags, keys, binary, picklists, effective_dated, results_list, last_modified, family (the
    keys sap.sf_target_rules.dry_run and the SF catalogue share), creatable, updatable, deletable, upsertable,
    required (RequiredProperties of its InsertRestrictions)}}. ``families`` and ``functions`` are empty. A property
    is ``creatable`` when the set takes inserts and the property is not Computed, sap:creatable="false",
    NonInsertable or static ReadOnly; ``updatable`` likewise, with Immutable and NonUpdatable."""
    out: dict = {"version": None, "types": {}, "sets": {}, "families": {}, "functions": {}, "enums": {}}
    try:  # an uploaded document is untrusted: no DTD entities (defusedxml)
        root = SafeXml.fromstring(edmx) if edmx else None
    except (ET.ParseError, DefusedXmlException):
        return out
    if root is None:
        return out
    # edmx Version 4.0 is OData V4; a V2 document is edmx 1.0 with m:DataServiceVersion 2.0
    out["version"] = "4.0" if (root.get("Version") or "").startswith("4") else "2.0"
    names = _Names(root)
    ann = _annotations(root, names)
    for el in root.iter():
        if _local(el.tag) == "EnumType":
            out["enums"][el.get("Name", "")] = [m.get("Name", "") for m in el if _local(m.tag) == "Member"]
    ends = {el.get("Name", ""): {e.get("Role"): (names.local(e.get("Type", "")), e.get("Multiplicity"))
                                 for e in el if _local(e.tag) == "End"}
            for el in root.iter() if _local(el.tag) == "Association"}

    def nav_target(n: ET.Element) -> tuple[str | None, bool]:
        if n.get("Type"):  # V4
            t = n.get("Type", "")
            many = t.startswith("Collection(")
            return names.local(t[11:-1] if many else t), many
        rel = ends.get(names.local(n.get("Relationship", "")), {})
        typ, mult = rel.get(n.get("ToRole"), (None, None))
        return typ, mult == "*"
    for el in root.iter():
        if _local(el.tag) != "EntityType":
            continue
        tname = el.get("Name", "")
        keys = [r.get("Name", "") for k in el if _local(k.tag) == "Key" for r in k if _local(r.tag) == "PropertyRef"]
        props = {}
        for p in el:
            if _local(p.tag) != "Property":
                continue
            n = p.get("Name", "")
            a = ann.get(("property", tname, n), {})
            typ = p.get("Type", "")
            props[n] = {
                "type": typ, "label": _sap(p, "label") or (a.get("Common.Label") if isinstance(
                    a.get("Common.Label"), str) else None), "picklist": None, "key": n in keys,
                "nullable": p.get("Nullable") != "false", "max_length": _int(p.get("MaxLength")),
                # Scale is a number, or "variable" / "floating" (V4): kept as the text then
                "precision": _int(p.get("Precision")),
                "scale": _int(p.get("Scale")) if (p.get("Scale") or "0").isdigit() else p.get("Scale"),
                "display_format": _sap(p, "display-format"), "default": p.get("DefaultValue"),
                "enum": out["enums"].get(names.local(typ)),
                "computed": a.get("Core.Computed") is True, "immutable": a.get("Core.Immutable") is True,
                "field_control": _field_control(a.get("Common.FieldControl"))
                or ("dynamic" if _sap(p, "field-control") else None),
                "value_list": _value_list(n, a, _sap(p, "value-list")),
                "sap_creatable": _flag(p, "creatable"), "sap_updatable": _flag(p, "updatable"),
                "visible": _flag(p, "visible"), "sortable": _flag(p, "sortable"), "filterable": _flag(p, "filterable"),
                "upsertable": False}
        navs = {n.get("Name", ""): nav_target(n) for n in el if _local(n.tag) == "NavigationProperty"}
        out["types"][tname] = {"keys": keys, "properties": props,
                               "navigations": {k: v[0] for k, v in navs.items()},
                               "many": sorted(k for k, v in navs.items() if v[1])}
    for el in root.iter():
        if _local(el.tag) != "EntitySet":
            continue
        s = el.get("Name", "")
        typ = names.local(el.get("EntityType", ""))
        t = out["types"].get(typ, {"keys": [], "properties": {}})
        a = ann.get(("set", s, ""), {})
        ins, ir = _restriction(a, "Capabilities.InsertRestrictions", "Insertable")
        upd, ur = _restriction(a, "Capabilities.UpdateRestrictions", "Updatable")
        dele, _ = _restriction(a, "Capabilities.DeleteRestrictions", "Deletable")
        creatable, updatable = ins and _flag(el, "creatable"), upd and _flag(el, "updatable")
        no_ins, no_upd = _paths(ir.get("NonInsertableProperties")), _paths(ur.get("NonUpdatableProperties"))
        out["sets"][s] = {
            "type": typ, "label": _sap(el, "label"), "tags": [], "keys": t["keys"],
            "binary": sorted(n for n, p in t["properties"].items() if p["type"] == "Edm.Binary"),
            "picklists": {}, "effective_dated": False, "results_list": True, "last_modified": None, "family": None,
            "creatable": creatable, "updatable": updatable, "deletable": dele and _flag(el, "deletable"),
            "upsertable": False, "required": sorted(_paths(ir.get("RequiredProperties"))),
            "not_insertable": sorted(no_ins), "not_updatable": sorted(no_upd)}
    return out


def loadability(cat: dict, s: str) -> dict[str, dict[str, bool]]:
    """{property: {creatable, updatable, required}} of one entity set: what a load may send on insert and update,
    and what it must send on insert."""
    meta = cat["sets"][s]
    props = (cat["types"].get(meta["type"]) or {}).get("properties", {})
    req = set(meta.get("required") or [])
    out = {}
    for n, p in props.items():
        ro = p["computed"] or p["field_control"] == "read_only"
        c = meta["creatable"] and not ro and p["sap_creatable"] and n not in meta.get("not_insertable", [])
        u = (meta["updatable"] and not ro and not p["immutable"] and not p["key"] and p["sap_updatable"]
             and n not in meta.get("not_updatable", []))
        # a key the service does not compute is sent on insert (external numbering); RequiredProperties and a
        # static Mandatory field control must be sent.
        # ponytail: a key drawn from an internal number range but not annotated Computed counts as required; the
        # project can drop that rule's finding until the document says otherwise
        r = c and (p["key"] or n in req or p["field_control"] == "mandatory")
        out[n] = {"creatable": bool(c), "updatable": bool(u), "required": bool(r)}
    return out


def merge(documents: list[dict]) -> dict:
    """One catalogue from the destination's service documents ([{service, scenario, edmx}]), in service order.
    Types are keyed ``<service>:<type>`` so two services' types of one name stay apart; each set names its
    ``service`` and ``scenario``. A set two services expose is kept from the first and listed in ``conflicts``."""
    out: dict = {"types": {}, "sets": {}, "families": {}, "functions": {}, "conflicts": [], "services": {}}
    for d in sorted(documents, key=lambda d: d["service"]):
        cat = catalogue(d.get("edmx") or "")
        out["services"][d["service"]] = {"scenario": d.get("scenario"), "version": cat["version"],
                                         "sets": len(cat["sets"])}
        for tname, t in cat["types"].items():
            out["types"][f"{d['service']}:{tname}"] = t
        for s, meta in cat["sets"].items():
            if s in out["sets"]:
                out["conflicts"].append(f"{s}: in {out['sets'][s]['service']} and {d['service']}")
                continue
            out["sets"][s] = {**meta, "type": f"{d['service']}:{meta['type']}", "service": d["service"],
                              "scenario": d.get("scenario")}
    return out
