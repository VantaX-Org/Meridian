"""Target rules of an S/4HANA Cloud Public Edition destination: the checks its released OData APIs state for a load,
generated from the destination's own service documents (sap.s4_catalogue.merge of the $metadata stored per
communication scenario). The SuccessFactors analogue is sap/sf_target_rules.py (slice L2) and the ABAP one
sap/ddic_target_rules.py; the rules share their storage (table sf_target_rules, one row per system and entity set),
routes and dry run (sap.sf_target_rules.dry_run). Nothing here names a service, set, property or value: every one
comes from the documents.

Families, the check class each uses and what the constraint comes from (annotation sources: sap/s4_catalogue.py):

============== ==================== ==========================================================================
family         check class          source
============== ==================== ==========================================================================
required       null_check           on insert: a key the service does not compute, InsertRestrictions
                                    RequiredProperties, or a static Common.FieldControl Mandatory
max_length     regex_check          ``MaxLength`` of an Edm.String property
type           regex_check          the Edm type; ``Precision`` and ``Scale`` of Edm.Decimal; V4 Edm.Date,
                                    Edm.TimeOfDay, Edm.Guid, Edm.Duration (V2 Edm.Time)
enum           domain_value_check   a V4 EnumType: its members are the values (read from the document)
value_list     in_force_check       Common.ValueList: the value is a ``ValueListProperty`` of the list's
                                    ``CollectionPath``; runs once those values are read from the destination
read_only      regex_check          a property the load can neither insert nor update (Core.Computed,
                                    FieldControl ReadOnly, sap:creatable and sap:updatable false, or
                                    NonInsertable and NonUpdatable): a value sent does not land
key_unique     uniqueness_check     the entity key: one record per key
============== ==================== ==========================================================================

The SF families that rest on SuccessFactors conventions (picklist, reference, pair, first_record, date_range,
continuity, csf_country, csf_required, self_reference, format, module_route) are not generated here.

OData literal forms: OData Version 4.01 ABNF (https://docs.oasis-open.org/odata/odata/v4.01/os/abnf/
odata-abnf-construction-rules.txt: dateValue, timeOfDayValue, guidValue, durationValue) and, for V2, the OData V2 URI
conventions section 6 (sap.sf_target_rules [C])."""
from __future__ import annotations

from typing import Any

from sap.rule_text import keyed, msg
from sap.s4_catalogue import loadability
from sap.sf_target_rules import _NUMBER, _type_pattern

PREFIX = "S4T"
AUTHORITY = "target_odata"
FAMILIES = {
    "required": ("REQ", "high", "completeness"), "max_length": ("LEN", "high", "validity"),
    "type": ("TYPE", "high", "validity"), "enum": ("ENUM", "high", "validity"),
    "value_list": ("VL", "medium", "validity"), "read_only": ("RO", "medium", "validity"),
    "key_unique": ("UNIQ", "high", "uniqueness")}
_V4 = {
    "Edm.Date": r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\Z",
    "Edm.TimeOfDay": r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d(\.\d{1,12})?)?\Z",
    "Edm.Guid": r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\Z",
    "Edm.Duration": r"^-?P(?=\d|T\d)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+(\.\d+)?S)?)?\Z",
}
_V4["Edm.Time"] = _V4["Edm.Duration"]  # OData V2 Edm.Time is an ISO 8601 duration (PT13H20M)
_NEVER = "(?!)"  # matches no value: any value sent fails
_NOT_LOADED = ("Edm.Binary", "Edm.Stream")


def _pattern(p: dict) -> tuple[str, str] | None:
    """(pattern, facets text) for the property's type, or None."""
    t = p["type"]
    if t in _V4:
        return _V4[t], ""
    if t == "Edm.Decimal" and not isinstance(p.get("scale"), (int, type(None))):
        return _NUMBER, f" Scale={p['scale']}"  # Scale="variable" or "floating": any number
    pat = _type_pattern(p)
    facets = f" Precision={p['precision']} Scale={p.get('scale') or 0}" if t == "Edm.Decimal" and p.get(
        "precision") else ""
    return (pat, facets) if pat else None


def _rule(family: str, s: str, module: str, prop: str, check_class: str, message: str, source: str,
          **body: Any) -> dict:
    part, severity, dimension = FAMILIES[family]
    return {"id": f"{PREFIX}-{part}-{s}-{prop}", "module": module, "set": s, "field": f"{s}.{prop}",
            "check_class": check_class, "severity": severity, "dimension": dimension, "message": message,
            "source": source, "rule_authority": AUTHORITY, "generated": True, "family": family, **keyed(message),
            **body}


def generate(cat: dict) -> dict:
    """{"rules": [...], "gaps": [...]} for every set of the merged catalogue ``cat`` that takes inserts or updates,
    in a stable order. A rule's module is the service the set comes from."""
    rules: list[dict] = []
    gaps: list[str] = [f"set {c}: exposed by two services; the first is used" for c in cat.get("conflicts", [])]
    for s in sorted(cat["sets"]):
        meta = cat["sets"][s]
        if not (meta["creatable"] or meta["updatable"]):
            continue
        t = cat["types"].get(meta["type"]) or {"keys": [], "properties": {}}
        props, keys = t["properties"], t["keys"]
        module = meta.get("service") or ""
        load = loadability(cat, s)
        doc = f"$metadata {meta.get('service') or ''} {s}"

        def add(fam: str, prop: str, cls: str, msg: str, src: str, **body: Any) -> None:
            rules.append(_rule(fam, s, module, prop, cls, msg, src, **body))
        for p, v in props.items():
            if v["type"] in _NOT_LOADED:
                continue
            lo = load[p]
            if lo["required"]:
                why = ("key" if v["key"] else "InsertRestrictions/RequiredProperties"
                       if p in (meta.get("required") or []) else "Common.FieldControl Mandatory")
                add("required", p, "null_check", msg("{field} is required on insert by the destination and blank", field=f"{s}.{p}"),
                    f"{doc}.{p}: {why}")
            if not (lo["creatable"] or lo["updatable"]):
                why = ("Core.Computed" if v["computed"] else "Common.FieldControl ReadOnly"
                       if v["field_control"] == "read_only" else "neither insertable nor updatable")
                add("read_only", p, "regex_check", msg("{field} is set by the destination; a value sent is not loaded", field=f"{s}.{p}"),
                    f"{doc}.{p}: {why}", pattern=_NEVER)
                continue
            if v["field_control"] == "dynamic":
                gaps.append(f"field control {s}.{p}: dynamic (a path); mandatory or read-only per record is judged "
                            f"by the destination only")
            if v["type"] == "Edm.String" and v.get("max_length"):
                add("max_length", p, "regex_check", msg("{field} is longer than {n} characters", field=f"{s}.{p}", n=v["max_length"]),
                    f"{doc}.{p}: MaxLength={v['max_length']}", pattern=rf"^[\s\S]{{0,{v['max_length']}}}\Z")
            if v.get("enum"):
                add("enum", p, "domain_value_check", msg("{field} is not a member of {type}", field=f"{s}.{p}", type=v["type"]),
                    f"{doc}.{p}: EnumType {v['type']}", allowed_values=list(v["enum"]))
            elif pat := _pattern(v):
                add("type", p, "regex_check", msg("{field} is not a valid {type}", field=f"{s}.{p}", type=f"{v['type']}{pat[1]}"),
                    f"{doc}.{p}: Type={v['type']}{pat[1]}", pattern=pat[0])
            vl = v.get("value_list")
            if vl and vl.get("collection") and vl.get("property"):
                ref = f"{vl['collection']}.{vl['property']}"
                add("value_list", p, "in_force_check", msg("{field} is not a value of {ref} in the destination", field=f"{s}.{p}", ref=ref),
                    f"{doc}.{p}: Common.ValueList{'WithFixedValues' if vl['fixed'] else ''} -> {ref}",
                    reference_set=ref)
            elif vl:
                gaps.append(f"value_list {s}.{p}: the document names no value list collection and property for it")
        if keys:
            add("key_unique", keys[0], "uniqueness_check", msg("Two {table} records share the key {keys}", table=s, keys=", ".join(keys)),
                f"{doc} Key: {', '.join(keys)}", fields=[f"{s}.{k}" for k in keys])
    return {"rules": rules, "gaps": sorted(set(gaps))}


def value_lists(rules: list[dict]) -> list[str]:
    """The value-list collections and properties (``Collection.Property``) the rules need read from the destination
    before they run."""
    return sorted({r["reference_set"] for r in rules if r["family"] == "value_list"})


# The system types whose load destination is a set of OData services read from their own $metadata: S/4HANA Cloud
# Public Edition and SAP BTP (the Business Partner API behind a BTP destination, sap/btp.py; the same connector
# family, S4HanaCloudConnector, and the same P2 catalogue, rules, value lists, templates, load and reconcile).
ODATA_TARGETS = ("s4hana_cloud", "btp")


def is_s4_cloud(system_type: str | None) -> bool:
    return system_type in ODATA_TARGETS
