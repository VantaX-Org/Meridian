"""A generated table definition, and generic rules, for every SuccessFactors set that holds data and that the
hand-written dictionary (sap/dictionaries/canonical/successfactors.yaml) does not map, cust_ MDF objects included.

Everything comes from the tenant's own $metadata (sap/successfactors.catalogue) and its pre-flight counts
(sap/sf_preflight.py): keys, typed properties, labels, effective dating, picklists, module tags and the parents a
navigation names. Nothing here is a tenant's set or field name. The definitions are stored per system
(sf_generated_tables, migration 238), never in the repository, so one customer's cust_ objects never reach another.

Merge rule: the dictionary always wins. A set any canonical table reads from (its field sources, family bases such as
``PerGlobalInfo*`` included) or whose name is already a dictionary table gets no generated table; the extract builds
its canonical table and carries its other properties under their own names as before.

The generic rules reuse existing check types, at low or medium severity, and are counted apart from the hand-authored
YAML packs: they live in no rule file, so the README and claim-hygiene counts do not include them."""

from __future__ import annotations

import re

import pandas as pd

from sap.ddic import Dictionary, Field, Table
from sap.successfactors import HISTORY_DATES

PROVENANCE = "generated:successfactors"  # never "canonical:": the extract does not treat these as canonical tables
SOURCE = "generated from tenant $metadata"

# SF Edm type -> the dictionary type the canonical SF schema uses (sap/dictionaries/canonical/successfactors.yaml)
_TYPES = {"Edm.String": "STRING", "Edm.DateTime": "DATE", "Edm.DateTimeOffset": "DATETIME", "Edm.Time": "STRING",
          "Edm.Boolean": "BOOLEAN", "Edm.Decimal": "DECIMAL", "Edm.Double": "DECIMAL", "Edm.Single": "DECIMAL",
          "Edm.Int16": "INTEGER", "Edm.Int32": "INTEGER", "Edm.Int64": "INTEGER", "Edm.Byte": "INTEGER"}
_ENDS = {"effectiveStartDate": "effectiveEndDate", "startDate": "endDate"}

# sap:tagcollection module tags -> Meridian SF modules (sap/extraction_plan._SF). SAP tags a set with its area,
# "<Area name> (<CODE>)", and sub-areas, "<CODE> - <sub-area>" (SAP SF OData API reference, by module). A sub-area
# that is its own Meridian module is named in _SUB_TAGS; otherwise the area code decides. The general areas
# (Employee Central, Platform, Suite) give way to any specific one the same set also carries.
_AREA_CODES = {"EC": "employee_central", "PLT": "employee_central", "STE": "employee_central",
               "RCM": "recruiting_onboarding", "ONB": "recruiting_onboarding",
               "PM/GM": "performance_goals", "PM": "performance_goals", "GM": "performance_goals",
               "MTR": "performance_goals", "SD": "succession_planning", "COMP": "compensation",
               "LMS": "learning_management"}
_SUB_TAGS = {"EC - Time Off": "time_attendance", "EC - Payroll Time Sheets": "time_attendance",
             "EC - Compensation Information": "compensation", "EC - Payment Information": "payroll_integration",
             "EC - Employee Central Payroll": "payroll_integration", "EC - Global Benefits": "benefits"}
DEFAULT_MODULE = "employee_central"
# MDF audit properties the system sets on every write (SAP SF MDF standard fields): who created or last changed a
# record. Their navigation to User is not a load dependency, so it gives no load-order edge.
AUDIT_PROPS = frozenset({"createdBy", "lastModifiedBy"})
# Sets SAP tags as user-interface content, not business data: a normal run does not read them (a history run does).
NON_DATA_TAGS = ("PLT - User Interface Themes", "PLT - Success Store")

# rule families: (id part, severity, dimension)
FAMILIES = {"key_not_null": ("KEY", "medium", "completeness"), "key_unique": ("UNIQ", "medium", "uniqueness"),
            "required": ("REQ", "medium", "completeness"), "picklist": ("PICK", "low", "validity"),
            "date_range": ("DATE", "low", "consistency"), "no_overlap": ("OVLP", "medium", "consistency"),
            "parent_exists": ("FK", "low", "consistency")}


def tag_code(tag: str) -> str | None:
    """The SAP area code of a module tag: "EC" for "Employee Central (EC)" and for "EC - Time Off"; else None
    ("Recommended", "Results List Not Supported" are not module tags)."""
    m = re.fullmatch(r".*\(([A-Z/]+)\)", tag) or re.match(r"([A-Z/]+) - ", tag)
    return m.group(1) if m else None


def module_for(tags: list[str]) -> str:
    """The Meridian SF module of a set from its sap:tagcollection module tags; employee_central when no tag says."""
    for tag in tags:
        if tag in _SUB_TAGS:
            return _SUB_TAGS[tag]
    mods = [_AREA_CODES[c] for t in tags if (c := tag_code(t)) in _AREA_CODES]
    return next((m for m in mods if m != DEFAULT_MODULE), DEFAULT_MODULE)


def non_data(tags: list[str]) -> str | None:
    """The NON_DATA_TAGS tag of a set, else None."""
    return next((t for t in tags if t in NON_DATA_TAGS), None)


def curated_sets(dictionary: Dictionary, cat: dict) -> set[str]:
    """The tenant's sets the hand-written SF dictionary maps: an entity its field sources name, every member of a
    family it names as ``Base*``, and any set whose name is already a dictionary table."""
    named: set[str] = set()
    for t in dictionary.tables.values():
        if t.provenance.startswith("canonical:successfactors"):
            named |= {(f.source or "").partition(".")[0] for f in t.fields.values()}
    out = {n for n in cat["sets"] if n in named or dictionary.table(n) is not None}
    for base in (n[:-1] for n in named if n.endswith("*")):
        out |= {n for n in cat["sets"] if n.startswith(base)}
    return out


def _target_set(cat: dict, typ: str | None) -> str | None:
    """The one entity set of entity type ``typ``: the set named as the type, else the only set of that type."""
    if not typ:
        return None
    if cat["sets"].get(typ, {}).get("type") == typ:
        return typ
    hits = [n for n, s in cat["sets"].items() if s["type"] == typ]
    return hits[0] if len(hits) == 1 else None


def _business_key(keys: list[str]) -> list[str]:
    return [k for k in keys if k not in HISTORY_DATES and k != "seqNumber"]


def generate(cat: dict, with_data: set[str], dictionary: Dictionary) -> dict[str, dict]:
    """{set: definition} for every set in ``with_data`` the dictionary does not map, sorted by set name.

    A definition is JSON: set, label, tags, module, keys, effective_dated (with its start and end property), properties
    ({name: {type, label, picklist, required, max_length}}, files and passwords left out) and parents: a navigation ``<prop>Nav``
    whose ``<prop>`` is a property and whose target is one set with data and a single business key, given as the
    column that set's records land under (``TABLE.FIELD`` of the canonical table for a dictionary set), and the
    parent of a composite MDF child or of a child holding its parent's key names (sap/sf_children.py)."""
    from sap.sf_children import by_child, links
    curated = curated_sets(dictionary, cat)
    children = by_child(links(cat))
    canon: dict[str, str] = {}  # "Entity.property" -> "TABLE.FIELD" the canonical table lands it under
    for t in dictionary.tables.values():
        if t.provenance.startswith("canonical:successfactors"):
            for f in t.fields.values():
                if f.source and "." in f.source:
                    canon.setdefault(f.source.split(" ")[0], f.qualified)
    out: dict[str, dict] = {}
    for name in sorted(with_data):
        s = cat["sets"].get(name)
        if s is None or name in curated:
            continue
        t = cat["types"].get(s["type"], {"properties": {}, "navigations": {}, "keys": []})
        props = {p: {"type": v["type"], "label": v["label"], "picklist": v["picklist"], "required": v["required"],
                     "max_length": v.get("max_length")}
                 for p, v in t["properties"].items() if v["type"] != "Edm.Binary" and "password" not in p.lower()}
        start = next((k for k in s["keys"] if k in _ENDS), None) or (
            "effectiveStartDate" if s["effective_dated"] and "effectiveStartDate" in props else None)
        end = _ENDS.get(start or "")
        parents: list[dict] = []
        # a composite MDF child or a child sharing its parent's key names (sap/sf_children.py) names its parent
        # through its own <Parent>_<key> or <key> property, not through a <prop>Nav navigation
        for lk in children.get(name, ()):
            if lk["parent"] not in with_data:
                continue
            key = _business_key(cat["sets"][lk["parent"]]["keys"])
            prop = next((c for c, k in lk["columns"].items() if k == key[0]), None) if len(key) == 1 else None
            if not prop or prop not in props or any(p["property"] == prop for p in parents):
                continue
            column = canon.get(f"{lk['parent']}.{key[0]}") if lk["parent"] in curated else f"{lk['parent']}.{key[0]}"
            if column:
                parents.append({"property": prop, "navigation": lk["navigation"], "set": lk["parent"], "key": key[0],
                                "column": column, "link": lk["link"]})
        for nav, typ in sorted(t["navigations"].items()):
            prop = nav[:-3] if nav.endswith("Nav") else None
            target = _target_set(cat, typ)
            if not prop or prop not in props or not target or target not in with_data \
                    or any(p["property"] == prop for p in parents):
                continue
            key = _business_key(cat["sets"][target]["keys"])
            if len(key) != 1:
                continue
            column = canon.get(f"{target}.{key[0]}") if target in curated else f"{target}.{key[0]}"
            if column:
                parents.append({"property": prop, "navigation": nav, "set": target, "key": key[0], "column": column})
        out[name] = {"set": name, "label": s["label"], "tags": list(s["tags"]), "module": module_for(s["tags"]),
                     "keys": list(s["keys"]), "effective_dated": bool(s["effective_dated"]), "start": start,
                     "end": end if end in props else None, "properties": props, "parents": parents,
                     "generated": True, "source": SOURCE}
    return out


def references(cat: dict, sets) -> list[dict]:
    """Every reference between ``sets`` the catalogue states, as load-order edges {before, after, via, required}:
    a property ``<prop>`` with a ``<prop>Nav`` navigation to one set (that set loads first), and a composite MDF
    child or a child holding its parent's key names (sap/sf_children.links; an ``expand`` child holds no reference
    and gives no edge; nor do the MDF audit properties, AUDIT_PROPS). ``via`` names the navigation; ``required`` is the property's sap:required, and always true
    for a composite child (its parent's key is part of its own)."""
    from sap.sf_children import links
    have = set(sets)
    out: list[dict] = []
    seen: set[tuple] = set()

    def add(before, after, via, required):
        if before != after and before in have and after in have and (before, after, via) not in seen:
            seen.add((before, after, via))
            out.append({"before": before, "after": after, "via": via, "required": bool(required)})

    for lk in links(cat):
        if lk["link"] != "expand" and lk["child"]:
            props = (cat["types"].get(lk["child_type"] or "") or {}).get("properties") or {}
            add(lk["parent"], lk["child"], lk["navigation"],
                lk["link"] == "composite" or all((props.get(c) or {}).get("required") for c in lk["columns"]))
    for name in sorted(have):
        s = cat["sets"].get(name)
        t = cat["types"].get(s["type"]) if s else None
        for nav, typ in sorted((t or {}).get("navigations", {}).items()):
            prop = nav[:-3] if nav.endswith("Nav") else None
            if t and prop and prop in t["properties"] and prop not in AUDIT_PROPS:
                add(_target_set(cat, typ), name, nav, t["properties"][prop]["required"])
    return out


def tables(definitions: dict[str, dict]) -> list[Table]:
    """Dictionary tables of the definitions. A table keeps the set's own spelling (``cust_ERCase``) and its fields the
    property names, because the extract lands a raw set as ``<set>.<property>``; lookups are by upper case as for
    every dictionary table."""
    out = []
    for d in definitions.values():
        name = d["set"]
        fields: dict[str, Field] = {}
        fk = {p["property"]: p["column"] for p in d.get("parents") or []}
        for p, v in d["properties"].items():
            ct, _, cf = (fk.get(p) or "").partition(".")
            fields.setdefault(p.upper(), Field(
                table=name, name=p, key=p in d["keys"], type=_TYPES.get(v["type"] or "", "STRING"),
                length=v.get("max_length") or 0,  # $metadata MaxLength; 0 on a definition stored before it was kept
                description=v["label"] or "", check_table=ct or None, check_field=cf or None,
                picklist=v["picklist"], lowercase=True, source=f"{name}.{p}", provenance=PROVENANCE))
        out.append(Table(name=name, description=d["label"] or "", fields=fields, keys=tuple(d["keys"]),
                         category="VIEW", note=SOURCE, provenance=PROVENANCE, module=d.get("module")))
    return out


def with_tables(dictionary: Dictionary, definitions: dict[str, dict]) -> Dictionary:
    """``dictionary`` plus the generated tables; a table the dictionary already has is never replaced."""
    if not definitions:
        return dictionary
    added = {t.name.upper(): t for t in tables(definitions) if dictionary.table(t.name) is None}
    return Dictionary(release=dictionary.release, tables={**dictionary.tables, **added})


def _rule(family: str, d: dict, prop: str, message: str, **body) -> dict:
    part, severity, dimension = FAMILIES[family]
    name = d["set"]
    return {"id": f"SFG-{part}-{name}-{prop}", "module": d["module"], "field": f"{name}.{prop}",
            "severity": severity, "dimension": dimension, "message": message,
            "why_it_matters": f"Generic check on {d['label'] or name}, a table generated from the tenant's $metadata.",
            "rule_authority": "tenant_metadata", "generated": True, "family": family, **body}


def rules(definitions: dict[str, dict]) -> list[dict]:
    """The generic rules of the generated tables, in a stable order: key not null and unique, required properties
    not null, picklist value valid for its declared picklist, start not after end and no overlapping periods per
    business key on effective-dated sets, and every parent a navigation names existing."""
    out: list[dict] = []
    for d in definitions.values():
        name, keys, props = d["set"], d["keys"], d["properties"]
        col = f"{name}.{{}}".format
        for k in keys:
            out.append(_rule("key_not_null", d, k, f"{name} key {k} is blank", check_class="null_check"))
        if keys:
            out.append(_rule("key_unique", d, keys[0], f"Two {name} records share the key {', '.join(keys)}",
                             check_class="uniqueness_check", fields=[col(k) for k in keys]))
        for p, v in props.items():
            if v["required"] and p not in keys:
                out.append(_rule("required", d, p, f"{name}.{p} is required in SuccessFactors and blank",
                                 check_class="null_check"))
        for p, v in props.items():
            if v["picklist"]:
                out.append(_rule("picklist", d, p, f"{name}.{p} holds a value that is not in picklist {v['picklist']}",
                                 check_class="domain_value_check", reference_table="PICKLIST",
                                 reference_field=v["picklist"]))
        start, end = d.get("start"), d.get("end")
        if start and end:
            out.append(_rule("date_range", d, start, f"{name} record ends before it starts",
                             check_class="cross_field_check", require_populated=True,
                             fail_when=f"`{col(start)}`.str.slice(0, 10) > `{col(end)}`.str.slice(0, 10)"))
            group = _business_key(keys)
            if group and "seqNumber" not in keys:
                out.append(_rule("no_overlap", d, start, f"{name} periods of one {', '.join(group)} overlap",
                                 check_class="interval_check", group_by=[col(k) for k in group],
                                 start=col(start), end=col(end)))
        for p in d.get("parents") or []:
            table, _, field = p["column"].partition(".")
            out.append(_rule("parent_exists", d, p["property"],
                             f"{name}.{p['property']} names a {p['set']} that is not in the extract",
                             check_class="exists_check", target_table=table, target_fields=[field]))
    return out


def picklist_values(rows) -> dict[str, set[str]]:
    """{"PICKLIST.<id>": every externalCode and optionId of its options} from PickListValueV2 rows (or the extract's
    PICKLIST_OPTION frame records), the reference the generated picklist rules read. An MDF picklist property holds
    the option's externalCode, a legacy one its optionId: both are valid values."""
    out: dict[str, set[str]] = {}
    for r in rows:
        pl = r.get("PickListV2_id") or r.get("picklist")
        if not pl:
            continue
        vals = out.setdefault(f"PICKLIST.{pl}", set())
        for k in ("externalCode", "optionId"):
            v = r.get(k)
            if v is not None and v == v and str(v).strip():
                vals.add(str(int(v)) if isinstance(v, float) else str(v).strip())
    return out


def summary(definitions: dict[str, dict], with_data: set[str], cat: dict, dictionary: Dictionary) -> dict:
    """Counts for a report: sets with data, new (generated) vs in the dictionary, cust_ among them, rules by family."""
    fam: dict[str, int] = {}
    for r in rules(definitions):
        fam[r["family"]] = fam.get(r["family"], 0) + 1
    curated = curated_sets(dictionary, cat) & with_data
    return {"with_data": len(with_data), "generated": len(definitions), "in_dictionary": len(curated),
            "not_in_catalogue": len(with_data - set(cat["sets"])),
            "custom_generated": sum(1 for n in definitions if n.startswith("cust_")),
            "without_keys": sorted(n for n, d in definitions.items() if not d["keys"]),
            "rules": sum(fam.values()), "rules_by_family": fam}


RAW_PREFIX = "SFRAW_"  # api/services/migration/instance_move.RAW_PREFIX: the history-mode raw read's tables


def raw_set(table: str) -> str | None:
    """The entity set of a raw table ``SFRAW_<set>``, else None."""
    return table[len(RAW_PREFIX):] if table.startswith(RAW_PREFIX) else None


def raw_aliases(frames: dict, dictionary: Dictionary) -> dict:
    """{<set>: the SFRAW_<set> frame under the generated table's name and columns} for every raw table whose set
    has a generated table and no frame of its own. A lazy ParquetTable is renamed in its parquet schema, so its
    columns still decode on access; ``__`` columns (``__raw_key__``, ``__parent_key__``) keep their names."""
    out = {}
    for name, f in frames.items():
        ent = raw_set(name)
        t = dictionary.table(ent) if ent else None
        if not ent or ent in frames or t is None or t.provenance != PROVENANCE:
            continue
        def new(c: str, name=name, ent=ent) -> str:
            return ent + c[len(name):] if c.startswith(name + ".") else c
        if isinstance(f, pd.DataFrame):
            out[ent] = f.rename(columns=new)
            continue
        import io
        import pyarrow.parquet as pq
        from checks.frames import ParquetTable
        tbl = pq.read_table(io.BytesIO(f._data))
        buf = io.BytesIO()
        pq.write_table(tbl.rename_columns([new(c) for c in tbl.column_names]).replace_schema_metadata(None), buf)
        out[ent] = ParquetTable(buf.getvalue())
    return out
