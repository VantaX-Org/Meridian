"""Mapping packs: any HR source to the canonical HR model, the canonical model to any destination. Data, not code.

    source tables --pack.maps--> canonical tables --target map--> destination entity rows

- **The canonical model** is sap/dictionaries/mapping_packs/canonical_hr.yaml: interval tables keyed by person (or by
  org object) with ``valid_from``/``valid_to``. It names no target, so the S/4, ECC and other SAP targets reuse it.
  A pack names another model with ``canonical: <name>`` (canonical_<name>.yaml): ``material`` is the material master
  (slice M2, sap_material.yaml into targets/sap_material.yaml; api/services/migration/material_move.py).
  ``business_partner`` is business partner, customer and supplier (slice M1: ecc_customer_vendor.yaml before CVI,
  sap_business_partner.yaml after it; targets sap_master_data (the ECC/S/4 DDIC tables the Migration Cockpit and the
  BAPIs take), ariba_supplier (the Ariba supplier imports), api_business_partner (a written gap: no offline
  $metadata)). ``documents`` is open purchasing and sales documents with their info records, source lists,
  conditions and customer-material info (slice M4: sap_documents.yaml into targets/sap_documents.yaml); to_canonical
  keeps open documents only (api/services/migration/documents_move.py). A model's ``consistency`` rules (CVI links, number assignment, roles) run on its canonical tables
  (consistency); a target map's ``load_order`` gives the order of its entities (entity_order); offline_catalogue
  checks a DDIC or Ariba target map without a system.
- **A pack** (sap/dictionaries/mapping_packs/<pack>.yaml, or a tenant's edited version in ``mapping_packs``,
  migration 244) maps one source shape into the canonical model:

  - ``source``: type ``sap`` (names checked against a Meridian DDIC release), ``sf`` (checked against the source
    tenant's $metadata) or ``file`` (checked against the file's own columns: its profile);
  - ``maps``: one canonical table from one source table, with a ``where`` filter, ``repeat`` for wide tables
    (``LGA{i}``/``BET{i}``), ``latest: <source column>`` (the last row per key in that order), ``distinct`` and ``merge`` (fill blanks of the rows
    already there, as of their date, instead of adding rows). A field is a source column, ``{expr: ...}``
    (df.eval), ``{concat: [column, "'literal'", ...]}`` or ``{value: ...}``;
  - ``value_maps``: ``{table.field: {source value: value}}`` (the shape ``workbook.fill`` and ``post_load`` use),
    or ``Entity.property`` for the target side; ``"@iso_alpha3"`` is ISO 3166 alpha-2 to alpha-3;
  - ``defaults``: blanks only; ``derive``: ordered rules, each a list of sources tried in turn (``lookup`` of
    another canonical field on ``match`` pairs, as of the row's ``valid_from``, or ``expr``), blanks only;
  - ``history`` (history_split: intervals or change rows to effective-dated rows) and ``merge_policy`` (how template values meet source values);
  - ``target`` names a shared target map (targets/<target>.yaml); ``targets`` overrides its entities. An SAP HCM
    target map (targets/sap_hcm.yaml, slice P1.4) also has ``entity``, ``values``, ``lookup`` and ``slots`` per
    entity, SAP effective dating (``time_constraint``, history_split.sap_intervals), ``prepare`` (the infotype-shaped
    canonical tables an SF-shaped source leaves empty) and target value maps from the pack's inverted forward maps and
    the destination's configuration rows (to_target, target_value_maps).

- **Validation** reports, never drops: a source field the source dictionary or profile lacks, a canonical name the
  model lacks, a target entity or property the destination catalogue (sap.successfactors.catalogue, read per
  tenant at run time) lacks are errors; a property the destination marks not upsertable, a navigation and a
  required property nothing maps are warnings.
- **Provenance.** Every canonical and target value carries where it came from: ``source:TABLE.FIELD``,
  ``default``, ``derived:<rule>`` or ``template[:<upload id>]``. How a template value meets the move's own is the
  pack's ``merge_policy`` (MERGE_POLICIES): ``template`` for every field, ``fields`` ({Entity.property: policy})
  per field. ``fill_blanks`` (the default): it fills a blank or replaces a default; ``template_wins``: it replaces a
  source value too; ``source_wins``: it fills a blank only. The apply report counts them.

Filters and expressions are the ``df.eval`` subset (engine python), as cross_field_check uses; pack parameters are
``@name``.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[3] / "sap" / "dictionaries" / "mapping_packs"
OPEN_END = "9999-12-31"
VALID = ("valid_from", "valid_to")
SOURCE, DEFAULT, DERIVED, TEMPLATE = "source", "default", "derived", "template"
MERGE_POLICIES = ("fill_blanks", "template_wins", "source_wins")
_NAME = re.compile(r"(?<![@\w.])([A-Za-z_][A-Za-z0-9_]*)")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
_EXPR_WORDS = {"and", "or", "not", "in", "is", "True", "False", "None", "str", "len"}
_TRUE = {"x", "true", "1", "yes", "y", "t"}


class PackError(ValueError):
    """A pack that cannot be read at all (bad YAML, no maps)."""


# ── loading ──────────────────────────────────────────────────────────────────


@functools.lru_cache(maxsize=4)
def canonical(name: str = "hr") -> dict:
    """A canonical model, canonical_<name>.yaml: {tables: {name: {keys, interval, fields: {name: {type,
    description}}}}}. The HR model by default; a pack names another with ``canonical`` (``material``)."""
    return yaml.safe_load((ROOT / f"canonical_{name}.yaml").read_text())


HOOK_PACKAGE = "api.services.migration"


def hook(ref: str) -> Any:
    """A hook a canonical model declares (``hooks``: module:function of api/services/migration); nothing outside that
    package is importable this way."""
    import importlib

    mod, _, fn = ref.partition(":")
    if not re.fullmatch(r"[a-z_]+", mod) or not re.fullmatch(r"[a-z_]+", fn):
        raise PackError(f"not a hook of {HOOK_PACKAGE}: {ref}")
    return getattr(importlib.import_module(f"{HOOK_PACKAGE}.{mod}"), fn)


def model_of(pack: dict) -> str:
    """The canonical model a pack maps into (``canonical``, default ``hr``)."""
    return str(pack.get("canonical") or "hr")


@functools.lru_cache(maxsize=8)
def _target_file(name: str) -> dict:
    return yaml.safe_load((ROOT / "targets" / f"{name}.yaml").read_text())


def shipped() -> dict[str, dict]:
    """{pack id: pack} of the packs shipped with Meridian."""
    out = {}
    for p in sorted(ROOT.glob("*.yaml")):
        body = yaml.safe_load(p.read_text())
        if isinstance(body, dict) and body.get("pack"):
            out[body["pack"]] = body
    return out


def parse(text: str) -> dict:
    """A pack from YAML or JSON text (what the editor sends), checked for shape only: against
    mapping_packs/schema/pack.schema.json."""
    try:
        body = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise PackError(f"not YAML or JSON: {e}") from None
    if not isinstance(body, dict) or not body.get("pack") or not isinstance(body.get("maps"), list):
        raise PackError("a pack needs a 'pack' id and a list of 'maps'")
    from api.services.json_schema import errors

    bad = errors(body, "pack")  # mapping_packs/schema/pack.schema.json
    if bad:
        raise PackError("the pack does not fit its schema: " + "; ".join(bad[:10]))
    return body


def sha256_of(pack: dict) -> str:
    return hashlib.sha256(json.dumps(pack, sort_keys=True, default=str).encode()).hexdigest()


def target_map(pack: dict) -> dict:
    """The pack's effective target map: the shared targets/<target>.yaml with the pack's ``targets`` over it."""
    base = copy.deepcopy(_target_file(pack.get("target", "successfactors")))
    for ent, spec in (pack.get("targets") or {}).items():
        if spec is None:
            base["entities"].pop(ent, None)
        else:
            base["entities"][ent] = spec
    return base


def expand(pack: dict) -> list[dict]:
    """The pack's maps with every ``repeat`` unrolled (``{i}`` replaced by 01..40 and so on)."""
    out = []
    for m in pack.get("maps") or []:
        rep = m.get("repeat")
        if not rep:
            out.append(m)
            continue
        for i in range(int(rep.get("from", 1)), int(rep["to"]) + 1):
            tag = str(i).zfill(int(rep.get("width", 1)))
            out.append(json.loads(json.dumps({k: v for k, v in m.items() if k != "repeat"}).replace("{i}", tag)))
    return out


_END_OF = {"startDate": "endDate", "effectiveStartDate": "effectiveEndDate"}
# readable on an SF source, not mapped to the SF target (SF sets them itself): carried into the canonical model
_SF_READ_ONLY = {"EmpJob": {"event": "event", "employment_status": "emplStatus"}}
# navigations the target map writes as links; a source extract reads them through $expand, not as a column
_SF_LINKS = {"Position": {"parentPosition"}}


def sf_to_sf_pack(target: str = "successfactors") -> dict:
    """The SF-to-SF pack, generated as the inverse of the target map: each target entity set read back into the
    canonical table it is written from. A target filter ``field == 'value'`` becomes the constant it implies; a
    second entity into the same canonical table fills the first one's rows (merge); an interval's end date is
    read from the start date's partner (startDate/endDate, effectiveStartDate/effectiveEndDate)."""
    tmap = _target_file(target)
    model = canonical()["tables"]
    maps, seen = [], set()
    for ent, spec in tmap["entities"].items():
        if spec.get("inverse") is False:  # written only (a module route, a country member): not read back
            continue
        frm, src = spec["from"], ent.replace("*", "1")
        fields: dict[str, Any] = {c: p for p, c in spec["fields"].items() if p not in _SF_LINKS.get(ent, ())}
        if model[frm].get("interval") and fields.get("valid_from") in _END_OF:
            fields["valid_to"] = _END_OF[fields["valid_from"]]
        fields.update(_SF_READ_ONLY.get(ent, {}))
        const = dict(re.findall(r"(\w+) == '([^']*)'", spec.get("where", "")))
        if ent == "EmpGlobalAssignment":
            const["assignment_type"] = "global"
        fields.update({k: {"value": v} for k, v in const.items()})
        m: dict[str, Any] = {"to": frm, "from": src}
        if frm in seen and not const:
            m["merge"] = True
        seen.add(frm)
        maps.append({**m, "fields": fields})
    return {"pack": "sf_to_sf", "version": 1, "title": "SuccessFactors to the canonical HR model (another tenant)",
            "source": {"type": "sf", "modules": []}, "target": target,
            "parameters": {"family": {"Goal_": None}}, "maps": maps, "value_maps": {}, "defaults": {},
            "derive": [], "history": {"mode": "effective_dated"}, "merge_policy": {"template": "fill_blanks"}}


def names_in(expr: str) -> set[str]:
    """Column names an eval expression reads (quoted text, @parameters and keywords left out)."""
    return {n for n in _NAME.findall(_QUOTED.sub("", expr or "")) if n not in _EXPR_WORDS}


def _source_refs(m: dict) -> set[str]:
    refs = names_in(m.get("where", ""))
    for spec in (m.get("fields") or {}).values():
        if isinstance(spec, str):
            refs.add(spec)
        elif isinstance(spec, dict) and "expr" in spec:
            refs |= names_in(spec["expr"])
        elif isinstance(spec, dict) and "concat" in spec:
            refs |= {p for p in spec["concat"] if not _QUOTED.fullmatch(p)}
    return refs


def offline_catalogue(pack: dict, release: str = "ecc6") -> Optional[dict]:
    """The destination catalogue a target map with ``catalogue`` is checked against without a system, in the shape
    validate and to_target read (sap.successfactors.catalogue): ``ddic``, the target tables of the DDIC bundle of
    ``release`` (every field loadable, the key fields but the client as keys); ``ariba``, the import layouts of
    sap/ariba_load.LAYOUTS (a column SAP marks required as required). None for any other target map."""
    tmap = target_map(pack)
    kind = tmap.get("catalogue")
    tables: dict[str, tuple[list[str], set[str], list[str]]] = {}  # {set: (properties, required, keys)}
    if kind == "ddic":
        from sap.ddic import get_dictionary

        try:
            d = get_dictionary(release)
        except ValueError:  # a destination that is no ABAP system has no DDIC to check against
            return None
        for name, spec in tmap["entities"].items():
            t = d.table(spec.get("entity", name))
            if t is not None:
                f = list(t.fields)
                for extra in spec.get("ddic") or ():  # a property named from a second table (a work centre by its
                    x = d.table(extra)                  # name, CRHD.ARBPL): the target resolves it to its own id
                    f += [c for c in (x.fields if x is not None else ()) if c not in f]
                prev = tables.get(t.name)
                tables[t.name] = ((prev[0] + [c for c in f if c not in prev[0]]) if prev else f, set(), list(t.keys))
    elif kind == "ariba":
        from sap.ariba_load import LAYOUTS

        tables = {o: ([c["name"] for c in lay["columns"]], {c["name"] for c in lay["columns"] if c["required"] is True},
                      list(lay.get("keys") or [])) for o, lay in LAYOUTS.items()}
    else:
        return None
    return {"sets": {n: {"type": n, "upsertable": True, "keys": k} for n, (_, _, k) in tables.items()},
            "types": {n: {"keys": k, "navigations": {}, "properties": {
                p: {"upsertable": True, "required": p in req} for p in props}} for n, (props, req, k) in tables.items()},
            "families": {}}


def load_order_edges(load_order: Any) -> list[dict]:
    """A target map's ``load_order`` as {before, after, reason} edges: a list of edges as written, or stages
    ({stages: [...]}, targets/successfactors.yaml) whose ``{entity, after, why}`` items name what they load after."""
    if not isinstance(load_order, dict):
        return list(load_order or [])
    return [{"before": d, "after": e["entity"], "reason": e.get("why", "")}
            for s in load_order.get("stages") or [] for e in s["entities"] if isinstance(e, dict)
            for d in e.get("after") or []]


def move_stages(target: str) -> tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]:
    """(label, modules, entity sets in load order) of each stage of targets/<target>.yaml ``load_order``."""
    return tuple((s["label"], tuple(s["modules"]), tuple(e if isinstance(e, str) else e["entity"] for e in s["entities"]))
                 for s in _target_file(target)["load_order"]["stages"])


def entity_order(pack: dict, entities: Optional[Iterable[str]] = None) -> dict:
    """The load order of the target map's entities (or ``entities``): its ``load_order`` edges and the pack's, as
    load_plan.derived_order gives it ({order, wave, ...})."""
    from api.services.migration.load_plan import derived_order

    tmap = target_map(pack)
    nodes = list(entities) if entities is not None else list(dict.fromkeys(
        s.get("entity", n) for n, s in tmap["entities"].items()))
    edges = [{"before": e["before"], "after": e["after"], "via": e.get("reason") or "load_order", "required": True}
             for e in [*load_order_edges(tmap.get("load_order")), *(pack.get("load_order") or [])]]
    return derived_order(nodes, edges)


# ── validation ───────────────────────────────────────────────────────────────


def source_fields_sap(dictionary, tables: Iterable[str]) -> dict[str, set[str]]:
    """{table: fields} from a Meridian DDIC (sap.ddic.get_dictionary); a table it lacks is left out."""
    out = {}
    for t in tables:
        tb = dictionary.table(t)
        if tb is not None:
            out[t] = set(tb.fields)
    return out


def source_fields_sf(cat: dict) -> dict[str, set[str]]:
    """{entity set: properties} of a source SF tenant's catalogue."""
    out = {}
    for name, s in cat["sets"].items():
        t = cat["types"].get(s["type"]) or {}
        out[name] = set(t.get("properties") or {})
    return out


def file_sources(files: dict[str, bytes]) -> dict[str, pd.DataFrame]:
    """{sheet: frame} from uploaded files (workbook_formats.read_source): a delimited file is one sheet named by
    its file stem, a workbook gives its sheets by name; the first row is the header. The columns are the
    file's profile (source_fields_file)."""
    from api.services.migration.workbook_formats import leaves, read_source

    out = {}
    for fname, data in files.items():
        for leaf in leaves(read_source(data, fname)):
            for sheet, rows in leaf.sheets:
                if not rows:
                    continue
                name = Path(fname).stem if leaf.format == "delimited" else sheet
                header = [str(h).strip() for h in rows[0]]
                out[name] = pd.DataFrame([list(r) + [""] * (len(header) - len(r)) for r in rows[1:]],
                                         columns=header, dtype=object)
    return out


def source_fields_file(sources: dict[str, pd.DataFrame]) -> dict[str, set[str]]:
    """The profile of file sources: {sheet: its headers}."""
    return {name: set(df.columns) for name, df in sources.items()}


def source_tables(pack: dict) -> list[str]:
    return sorted({m["from"] for m in expand(pack)})


def resolve_entity(name: str, cat: Optional[dict], params: Optional[dict] = None) -> Optional[str]:
    """The entity set a target map name stands for: itself, or for ``Goal_*`` the member the pack parameter
    ``family.Goal_`` names, else the lowest plan the destination has. None when the destination has none."""
    if not name.endswith("*"):
        return name if cat is None or name in cat["sets"] else None
    base = name[:-1]
    want = ((params or {}).get("family") or {}).get(base)
    if cat is None:
        return f"{base}{want or 1}"
    members = cat["families"].get(base) or {}
    if want is not None:
        return members.get(str(want))
    return next(iter(members.values()), None)


def family_members(name: str, cat: Optional[dict]) -> dict[str, str]:
    """{value of the spec's ``family_member`` field: entity set} for a country family (``PaymentInformationDetailV3*``
    with ``family_member: job_country``): each canonical row goes to the member of its own country, among the members
    the destination has ({} without a catalogue: to_target then names ``<base><value>``)."""
    return dict(((cat or {}).get("families") or {}).get(name[:-1]) or {})


def _issue(level: str, where: str, name: str, message: str) -> dict:
    return {"level": level, "where": where, "name": name, "message": message}


def validate(pack: dict, source_fields: Optional[dict[str, set[str]]] = None, cat: Optional[dict] = None) -> dict:
    """{errors, warnings, counts}. ``source_fields`` is the source dictionary or profile ({table: fields});
    ``cat`` the destination catalogue. Either may be None: that side is then not checked (and says so)."""
    model = canonical(model_of(pack))["tables"]
    tmap = target_map(pack)
    issues: list[dict] = []
    params = pack.get("parameters") or {}
    maps = expand(pack)
    if not maps:
        issues.append(_issue("error", "maps", pack.get("pack", ""), "the pack maps nothing"))
    fed: set[str] = set()
    # a flat export pack (generic_hr_csv) names more columns than any one export has: an absent one is blank
    absent_blank = (pack.get("source") or {}).get("absent_columns") == "blank"
    for m in maps:
        to, src = m.get("to", ""), m.get("from", "")
        where = f"maps {src} to {to}"
        if to not in model:
            issues.append(_issue("error", where, to, "not a table of the canonical model"))
            continue
        fed.add(to)
        for f in m.get("fields") or {}:
            if f not in model[to]["fields"]:
                issues.append(_issue("error", where, f"{to}.{f}", "not a field of the canonical model"))
        if source_fields is not None:
            have = source_fields.get(src)
            if have is None:
                issues.append(_issue("error", where, src, "the source dictionary or profile has no such table"))
            else:
                for ref in sorted(_source_refs(m) - have):
                    if absent_blank:
                        issues.append(_issue("warning", where, f"{src}.{ref}", "the source profile has no such "
                                             "column: the field stays blank (source.absent_columns: blank)"))
                    else:
                        issues.append(_issue("error", where, f"{src}.{ref}",
                                             "the source dictionary or profile has no such field"))
    for key in list((pack.get("value_maps") or {})) + list((pack.get("defaults") or {})):
        _check_name(key, model, tmap, issues, "value_maps/defaults")
    for rule in pack.get("derive") or []:
        _check_name(rule.get("set", ""), model, tmap, issues, "derive")
        for s in rule.get("from") or []:
            if "lookup" in s:
                _check_name(s["lookup"], model, tmap, issues, f"derive {rule.get('set')}")
                if not s.get("match"):
                    issues.append(_issue("error", f"derive {rule.get('set')}", s["lookup"],
                                         "a lookup needs match: {this field: looked-up field}"))
            elif "config" in s:
                if not s.get("match") or not s.get("take"):
                    issues.append(_issue("error", f"derive {rule.get('set')}", s["config"],
                                         "a config lookup needs match: {this field: config column} and take"))
                for f in (s.get("match") or {}):
                    _check_name(f"{rule.get('set', '').partition('.')[0]}.{f}", model, tmap, issues,
                                f"derive {rule.get('set')}")
            elif "expr" not in s:
                issues.append(_issue("error", f"derive {rule.get('set')}", str(s), "neither lookup, config nor expr"))
    entities: dict[str, dict] = {}
    for name, spec in tmap["entities"].items():
        frm = spec.get("from")
        if frm not in model:
            issues.append(_issue("error", f"target {name}", str(frm), "not a table of the canonical model"))
            continue
        for p, f in (spec.get("fields") or {}).items():
            if f not in model[frm]["fields"]:
                issues.append(_issue("error", f"target {name}.{p}", f"{frm}.{f}", "not a field of the canonical model"))
        if cat is not None and spec.get("family_member"):
            members = family_members(name, cat)
            if not members:
                issues.append(_issue("warning", "target", name, "the destination has no members of this country "
                                                                "family: its rows are not loaded"))
                continue
            for member_set in members.values():  # a property only some countries have is checked where it exists
                entities[member_set] = _check_entity(member_set, spec, cat, issues, fed, members=list(members.values()))
            continue
        ent = resolve_entity(spec.get("entity", name), cat, params)
        if cat is None:
            entities[name] = {"checked": False}
            continue
        if ent is None:
            issues.append(_issue("error", "target", name, "the destination has no such entity set"))
            continue
        entities[ent] = _check_entity(ent, spec, cat, issues, fed)
    _check_load_order(pack.get("load_order"), cat, issues)
    mpol = pack.get("merge_policy") or {}
    for where, pol in [("merge_policy.template", mpol.get("template", "fill_blanks")),
                       *((f"merge_policy.fields {f}", v) for f, v in (mpol.get("fields") or {}).items())]:
        if pol not in MERGE_POLICIES:
            issues.append(_issue("error", where, str(pol), f"not a merge policy ({', '.join(MERGE_POLICIES)})"))
    for f in (mpol.get("fields") or {}):
        ent, _, prop = f.partition(".")
        t = (cat["types"].get(cat["sets"].get(ent, {}).get("type", "")) or {}) if cat is not None else None
        if t is not None and prop not in (t.get("properties") or {}):
            issues.append(_issue("error", "merge_policy.fields", f, "the destination has no such property"))
    errors = [i for i in issues if i["level"] == "error"]
    return {"valid": not errors, "errors": errors, "warnings": [i for i in issues if i["level"] == "warning"],
            "checked": {"source": source_fields is not None, "target": cat is not None},
            "canonical_fed": sorted(fed), "canonical_unfed": sorted(set(model) - fed),
            "counts": {"errors": len(errors), "warnings": len(issues) - len(errors),
                       "unknown_target": sum(1 for i in errors if i["where"].startswith("target")
                                             and "destination" in i["message"]),
                       "target_entities": len(entities),
                       "target_properties": sum(len(e.get("mapped", [])) for e in entities.values())},
            "entities": entities}


def _check_load_order(edges: Any, cat: Optional[dict], issues: list) -> None:
    """``load_order``: [{before, after, reason}] edges the move adds to the destination's own order
    (move_order.place). An edge needs both ends and two different sets; with the destination's catalogue, a set it
    does not have is an error (place would drop the edge without a word)."""
    if edges is None:
        return
    if not isinstance(edges, list):
        issues.append(_issue("error", "load_order", "", "a list of {before, after, reason} edges"))
        return
    for i, e in enumerate(edges):
        where = f"load_order {i + 1}"
        if not isinstance(e, dict) or not e.get("before") or not e.get("after"):
            issues.append(_issue("error", where, str(e), "an edge needs before and after"))
            continue
        if e["before"] == e["after"]:
            issues.append(_issue("error", where, e["before"], "an edge from a set to itself orders nothing"))
        for end in ("before", "after"):
            if cat is not None and e[end] not in cat["sets"]:
                issues.append(_issue("error", where, e[end], "the destination has no such entity set"))


def _check_name(key: str, model: dict, tmap: dict, issues: list, where: str) -> None:
    head, _, leaf = key.partition(".")
    if head in model:
        if leaf not in model[head]["fields"]:
            issues.append(_issue("error", where, key, "not a field of the canonical model"))
    elif head not in tmap["entities"] or leaf not in (tmap["entities"][head].get("fields") or {}):
        issues.append(_issue("error", where, key, "neither a canonical field nor a mapped target property"))


def _check_entity(ent: str, spec: dict, cat: dict, issues: list, fed: set[str],
                  members: Optional[list[str]] = None) -> dict:
    """``members``: the country family ``ent`` belongs to; a mapped property no member has is an error, one that
    only other members have is left out for ``ent``."""
    s = cat["sets"][ent]
    t = cat["types"].get(s["type"]) or {"properties": {}, "navigations": {}}
    props, navs = t["properties"], t.get("navigations") or {}
    if members:
        anywhere = {p for m in members for p in ((cat["types"].get(cat["sets"][m]["type"]) or {}).get("properties")
                                                 or {})}
        spec = {**spec, "fields": {p: f for p, f in (spec.get("fields") or {}).items()
                                   if p in props or p not in anywhere}}
    where = f"target {ent}"
    writable, must = _load_flags(cat, ent)
    if not (s["upsertable"] or writable):
        issues.append(_issue("warning", where, ent, "the destination marks this entity set not upsertable: "
                                                    "it loads by another route (import, module API) or not at all"))
    mapped = []
    # a property a lookup or a constant fills is mapped too (targets/sap_master_data.yaml PARTNER, ariba sourceSystem)
    for p in {**(spec.get("fields") or {}), **(spec.get("lookup") or {}), **(spec.get("values") or {})}:
        if p in props:
            mapped.append(p)
            if p not in writable:
                issues.append(_issue("warning", where, f"{ent}.{p}", "the destination marks this property "
                                                                     "not upsertable"))
        elif p in navs:
            mapped.append(p)
            issues.append(_issue("warning", where, f"{ent}.{p}", "a navigation: the load sends it as a link"))
        else:
            issues.append(_issue("error", where, f"{ent}.{p}", "the destination has no such property"))
    required = sorted(p for p in must if p in writable and p not in mapped)
    if required and spec.get("from") in fed:
        issues.append(_issue("warning", where, ", ".join(required), "required by the destination, mapped by "
                                                                    "nothing: collected by template"))
    return {"mapped": mapped, "required_unmapped": required, "unmapped": len(writable - set(mapped)),
            "upsertable": s["upsertable"]}


def _load_flags(cat: dict, ent: str) -> tuple[set[str], set[str]]:
    """(properties a load may send to ``ent``, properties it must send): SF's sap:upsertable and required, or for
    an S/4HANA Cloud set (one the merged catalogue names a ``service`` for) what sap.s4_catalogue.loadability lets
    a create or an update send and requires on create."""
    t = cat["types"].get(cat["sets"][ent]["type"]) or {}
    if cat["sets"][ent].get("service") is None:
        props = t.get("properties") or {}
        return {p for p, v in props.items() if v["upsertable"]}, {p for p, v in props.items() if v["required"]}
    from sap.s4_catalogue import loadability
    load = loadability(cat, ent)
    return {p for p, v in load.items() if v["creatable"] or v["updatable"]}, {p for p, v in load.items() if v["required"]}


# ── apply: source to canonical ───────────────────────────────────────────────


def _date(v: str, fmt: Optional[str] = None) -> str:
    """An ISO date from SAP DATS (yyyymmdd), ISO, SF /Date(ms)/ or ``fmt``; blank and 00000000 are blank."""
    v = str(v).strip()
    if not v or v.strip("0") == "":
        return ""
    if re.fullmatch(r"\d{8}", v):
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    if m := re.fullmatch(r"/Date\((-?\d+)[^)]*\)/", v):
        return pd.Timestamp(int(m[1]), unit="ms").strftime("%Y-%m-%d")
    if re.match(r"\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    try:
        return pd.to_datetime(v, format=fmt, dayfirst=not fmt).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return v


def _normal(v: Any, typ: str, fmt: Optional[str]) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA:
        return ""
    s = str(v).strip()
    if not s:
        return ""
    if typ == "date":
        return _date(s, fmt)
    if typ == "boolean":
        return "true" if s.lower() in _TRUE else "false"
    if typ == "integer":
        try:
            return str(int(float(s)))
        except ValueError:
            return s
    return s


def _strings(df: pd.DataFrame) -> pd.DataFrame:
    return df.astype(object).where(df.notna(), "").map(lambda v: str(v).strip())


def _concat(df: pd.DataFrame, parts: list[str]) -> pd.Series:
    """Columns and quoted literals joined as text (``[PERNR, "'-'", SUBTY]``); blank when every column is blank."""
    cols = [p for p in parts if not _QUOTED.fullmatch(p)]
    out = pd.Series("", index=df.index, dtype=object)
    if not len(df):  # a where that keeps no row: nothing to join (an empty arrow-string column refuses the add)
        return out
    for p in parts:
        out = out + (p[1:-1] if _QUOTED.fullmatch(p) else df[p].astype(str) if p in df.columns else "")
    blank = (df[[c for c in cols if c in df.columns]] == "").all(axis=1) if cols else False
    return out.where(~blank, "").str.strip()


def _eval(df: pd.DataFrame, expr: str, params: dict) -> pd.Series:
    return df.eval(expr, engine="python", local_dict=params)


class Canonical:
    """Canonical tables (strings, blank is "") with a same-shaped provenance frame each."""

    def __init__(self, model: str = "hr") -> None:
        self.name = model
        self.model = canonical(model)["tables"]
        self.data: dict[str, pd.DataFrame] = {}
        self.prov: dict[str, pd.DataFrame] = {}
        self.unmapped_values: dict[str, list[str]] = {}

    def frame(self, table: str) -> pd.DataFrame:
        if table not in self.data:
            cols = list(self.model[table]["fields"])
            self.data[table] = pd.DataFrame(columns=cols, dtype=object)
            self.prov[table] = pd.DataFrame(columns=cols, dtype=object)
        return self.data[table]

    def append(self, table: str, data: pd.DataFrame, prov: pd.DataFrame) -> None:
        cur = self.frame(table)
        cols = list(cur.columns)
        data, prov = data.reindex(columns=cols, fill_value=""), prov.reindex(columns=cols, fill_value="")
        self.data[table] = pd.concat([cur, data], ignore_index=True) if len(cur) else data.reset_index(drop=True)
        self.prov[table] = (pd.concat([self.prov[table], prov], ignore_index=True) if len(cur)
                            else prov.reset_index(drop=True))

    def fill(self, table: str, col: str, values: pd.Series, tag: str, overwrite: bool = False,
             over_defaults: bool = False) -> int:
        """Set ``col`` where it is blank (or where it holds a default, with ``over_defaults``; or everywhere values
        has one, with ``overwrite``); the count set."""
        df, pv = self.data[table], self.prov[table]
        values = values.reindex(df.index).fillna("").astype(str)
        mask = (values != "") & ((df[col] == "") | overwrite | (over_defaults & (pv[col] == DEFAULT)))
        df.loc[mask, col] = values[mask]
        pv.loc[mask, col] = tag
        return int(mask.sum())


def _from_map(m: dict, src: pd.DataFrame, model: dict, params: dict, fmt: Optional[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The canonical rows and provenance one map gives."""
    table = model[m["to"]]
    # a column the extract did not carry reads as blank (validate judges names against the dictionary)
    src = src.assign(**{c: "" for c in _source_refs(m) - set(src.columns)})
    if m.get("where"):
        src = src[_eval(src, m["where"], params).astype(bool)]
    if isinstance(m.get("latest"), str) and m["latest"] in src.columns:  # latest: the source column to order by
        src = src.iloc[src[m["latest"]].argsort(kind="stable")]
    data, prov = {}, {}
    for f, spec in (m.get("fields") or {}).items():
        typ = table["fields"][f]["type"]
        if isinstance(spec, str):
            col = src[spec] if spec in src.columns else pd.Series("", index=src.index)
            tag = f"{SOURCE}:{m['from']}.{spec}"
        elif "concat" in spec:
            col, tag = _concat(src, spec["concat"]), f"{SOURCE}:{m['from']}:{'+'.join(spec['concat'])}"
        elif "expr" in spec:
            col, tag = _eval(src, spec["expr"], params), f"{SOURCE}:{m['from']}:{spec['expr']}"
        else:
            col, tag = pd.Series(spec.get("value"), index=src.index), DEFAULT
        col = col.map(lambda v, t=typ: _normal(v, t, fmt))
        data[f], prov[f] = col, col.map(lambda v, t=tag: t if v != "" else "")
    d, p = pd.DataFrame(data, index=src.index), pd.DataFrame(prov, index=src.index)
    keys = [k for k in table["keys"] if k in d.columns]
    if m.get("distinct") and len(d):
        keep = ~d.duplicated()
        d, p = d[keep], p[keep]
    if m.get("latest") and keys and len(d):
        keep = ~d.duplicated(keys, keep="last")
        d, p = d[keep], p[keep]
    # a map that keys nothing (every key field blank) yields no row; nor does one whose values are all blank
    if keys and len(d):
        keep = (d[keys] != "").any(axis=1)
        d, p = d[keep], p[keep]
    payload = [f for f, spec in (m.get("fields") or {}).items()
               if f not in keys and f not in VALID and not (isinstance(spec, dict) and "value" in spec)]
    if payload and len(d) and not m.get("merge"):
        keep = (d[payload] != "").any(axis=1)
        d, p = d[keep], p[keep]
    return d.reset_index(drop=True), p.reset_index(drop=True)


def _lookup(left: pd.DataFrame, right: pd.DataFrame, on: dict[str, str], field: str, where: Optional[str] = None,
            agg: Optional[str] = None, shift_days: int = 0, params: Optional[dict] = None,
            same_day: bool = False) -> pd.Series:
    """For each left row, ``right.field`` where left[k] == right[v] for every on-pair: the right row in force at
    the left row's ``valid_from`` when both sides are intervals, else ``agg`` (min, max, first, last) over the
    matches, else the first match. With ``same_day`` only a right row starting on the left row's ``valid_from``
    counts, the n-th of that day for a left row with ``seq`` n (history_split). "" when nothing matches."""
    out = pd.Series("", index=left.index, dtype=object)
    if right is None or not len(right) or not len(left) or field not in right.columns:
        return out
    if where:
        right = right[_eval(right, where, params or {}).astype(bool)]
    if not same_day:  # same_day counts every record of the day, blank or not, to find the n-th
        right = right[right[field] != ""]
    lk, rk = list(on), [on[k] for k in on]
    if not lk or any(k not in left.columns for k in lk) or any(k not in right.columns for k in rk):
        return out
    r = pd.DataFrame({**{f"__k{i}": right[b] for i, b in enumerate(rk)}, "__v__": right[field],
                      **{f"__r_{c}": right[c] for c in VALID if c in right.columns}, "__ro__": range(len(right))})
    lcols = left[lk].rename(columns={a: f"__k{i}" for i, a in enumerate(lk)}).assign(__i__=left.index)
    asof = agg is None and "valid_from" in left.columns and "__r_valid_from" in r.columns
    if asof:
        lcols["__at__"] = left["valid_from"]
    if same_day:
        lcols["__seq__"] = pd.to_numeric(left["seq"], errors="coerce").fillna(1) if "seq" in left.columns else 1
    lcols = lcols[(lcols[[f"__k{i}" for i in range(len(lk))]] != "").all(axis=1)]
    j = lcols.merge(r, on=[f"__k{i}" for i in range(len(lk))], how="inner")
    if asof and same_day:
        j = j[j["__r_valid_from"] == j["__at__"]].sort_values(["__i__", "__ro__"], kind="stable")
        j = j[j.groupby("__i__").cumcount() + 1 == j["__seq__"]]
        got = j[j["__v__"] != ""].set_index("__i__")["__v__"]
    elif asof:
        to = j.get("__r_valid_to", pd.Series("", index=j.index)).replace("", OPEN_END)
        j = j[(j["__r_valid_from"] <= j["__at__"]) & (j["__at__"] <= to)]
        j = j.sort_values("__r_valid_from", kind="stable").drop_duplicates("__i__", keep="last")
        got = j.set_index("__i__")["__v__"]
    elif agg in ("min", "max"):
        got = j.groupby("__i__")["__v__"].agg(agg)
    elif agg == "last":
        got = j.groupby("__i__")["__v__"].last()
    else:
        got = j.groupby("__i__")["__v__"].first()
    if shift_days:
        got = got.map(lambda d: (pd.Timestamp(d) + pd.Timedelta(days=shift_days)).strftime("%Y-%m-%d") if d else "")
    out.loc[got.index] = got.astype(str)
    return out


def _merge_map(c: Canonical, m: dict, d: pd.DataFrame, p: pd.DataFrame, split: bool = False) -> int:
    """Fill blanks of the rows already in ``m['to']`` from a merge map's rows, matched on the table keys. With
    ``split`` (history mode intervals) and intervals on both sides, the rows are first cut at each merge row's
    start and end, and every piece takes the merge row in force (an org object at its relation changes);
    otherwise the latest merge row by ``valid_from`` wins."""
    from api.services.migration import history_split

    table = m["to"]
    cur = c.frame(table)
    keys = [k for k in c.model[table]["keys"] if k in d.columns and k not in VALID]
    if "valid_from" in d.columns:
        d = d.iloc[d["valid_from"].argsort(kind="stable")]
    asof = split and bool(c.model[table].get("interval")) and "valid_from" in d.columns and len(cur) > 0
    if asof:
        c.data[table], c.prov[table] = history_split.cut(cur, c.prov[table], keys, d)
        cur = c.data[table]
    n = 0
    for f in d.columns:
        if f in keys or f in VALID:
            continue
        tag = next((t for t in p[f] if t), f"{SOURCE}:{m['from']}")
        n += c.fill(table, f, _lookup(cur, d, {k: k for k in keys}, f, agg=None if asof else "last"), tag)
    return n


def _value_maps(c: Canonical, maps: dict) -> None:
    from checks.types.cross_field_check import ISO_ALPHA2_TO_3

    for key, vm in maps.items():
        table, _, f = key.partition(".")
        if table not in c.data or f not in c.data[table].columns:
            continue
        vm = ISO_ALPHA2_TO_3 if vm == "@iso_alpha3" else {str(k): str(v) for k, v in (vm or {}).items()}
        col = c.data[table][f]
        hit = col.isin(list(vm))
        missed = sorted(set(col[(col != "") & ~hit]))
        if missed and vm:
            c.unmapped_values[key] = missed[:20]
        c.data[table].loc[hit, f] = col[hit].map(vm)


def _merge_templates(c: Canonical, templates: dict[str, pd.DataFrame], policy: str) -> int:
    """Rows from data-collection templates (slice L6/L7 uploads): a row whose key is already there fills its
    blanks (``fill_blanks``, the default) or overwrites (``template_wins``); a new key is added. Provenance
    ``template``."""
    n = 0
    for table, tdf in templates.items():
        if table not in c.model:
            continue
        cols = [f for f in c.model[table]["fields"] if f in tdf.columns]
        tdf = _strings(tdf[cols])
        for f in cols:
            if c.model[table]["fields"][f]["type"] == "date":
                tdf[f] = tdf[f].map(_date)
        keys = [k for k in c.model[table]["keys"] + (["valid_from"] if c.model[table].get("interval") else [])
                if k in cols]
        cur = c.frame(table)
        if keys and len(cur):
            for f in cols:
                if f not in keys:
                    n += c.fill(table, f, _lookup(cur, tdf, {k: k for k in keys}, f), TEMPLATE,
                                overwrite=policy == "template_wins", over_defaults=policy != "source_wins")
            known = set(map(tuple, cur[keys].values.tolist()))
            tdf = tdf[[tuple(r) not in known for r in tdf[keys].values.tolist()]]
        if len(tdf):
            c.append(table, tdf, tdf.map(lambda v: TEMPLATE if v != "" else ""))
            n += int((tdf != "").values.sum())
    return n


def _config_frame(config: Optional[dict[str, list[dict]]], s: dict, params: dict) -> Optional[pd.DataFrame]:
    """The destination's configuration rows of ``s['config']`` (``where`` applied), without the match keys that give
    ``take`` two different values: an ambiguous setting derives nothing."""
    rows = (config or {}).get(s["config"])
    if not rows:
        return None
    df = _strings(pd.DataFrame(rows))
    if s.get("where"):
        df = df[_eval(df, s["where"], params).astype(bool)]
    cols = list((s.get("match") or {}).values())
    if any(k not in df.columns for k in [*cols, s["take"]]):
        return None
    df = df[df[s["take"]] != ""]
    return df[df.groupby(cols)[s["take"]].transform("nunique") == 1] if cols else df


def _derive(c: Canonical, rules: list[dict], params: dict, config: Optional[dict[str, list[dict]]] = None
            ) -> dict[str, int]:
    """``from`` sources: ``lookup`` (another canonical table), ``config`` (the destination's configuration rows:
    {config: TABLE, match: {field: COLUMN}, take: COLUMN, where}, for codes the customer configures, such as the BP
    grouping of an account group) or ``expr``. Blanks only; the first source that gives a value wins."""
    counts: dict[str, int] = {}
    for rule in rules:
        table, _, f = rule["set"].partition(".")
        if table not in c.data or not len(c.data[table]):
            continue
        for s in rule.get("from") or []:
            left = c.data[table]
            if "lookup" in s:
                rt, _, rf = s["lookup"].partition(".")
                vals = _lookup(left, c.data.get(rt), s.get("match") or {}, rf, s.get("where"), s.get("agg"),
                               int(s.get("shift_days", 0)), params, bool(s.get("same_day")))
                tag = f"{DERIVED}:{s['lookup']}"
            elif "config" in s:
                vals = _lookup(left, _config_frame(config, s, params), s.get("match") or {}, s["take"], agg="first")
                tag = f"{DERIVED}:config:{s['config']}.{s['take']}"
            else:
                vals = _eval(left, s["expr"], params).astype(str).str.strip()
                tag = f"{DERIVED}:{s['expr']}"
            counts[rule["set"]] = counts.get(rule["set"], 0) + c.fill(table, f, vals, tag)
    return counts


def _defaults(c: Canonical, defaults: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, v in defaults.items():
        table, _, f = key.partition(".")
        if table in c.data and f in c.data[table].columns and len(c.data[table]):
            counts[key] = c.fill(table, f, pd.Series(str(v), index=c.data[table].index), DEFAULT)
    return counts


def to_canonical(pack: dict, sources: dict[str, pd.DataFrame], templates: Optional[dict[str, pd.DataFrame]] = None,
                 target_defaults: Optional[dict] = None, config: Optional[dict[str, list[dict]]] = None
                 ) -> tuple[Canonical, dict]:
    """The canonical tables from ``sources`` ({source table: frame with bare column names}) and ``templates``.
    Order: maps, value maps, derive, defaults (the pack's over the target map's), templates, derive again.
    ``config``: the destination's configuration rows, for ``config`` derive sources."""
    from api.services.migration import history_split

    c = Canonical(model_of(pack))
    params = pack.get("parameters") or {}
    fmt = (pack.get("source") or {}).get("date_format")
    report: dict = {"maps": [], "missing_sources": []}
    split = (pack.get("history") or {}).get("mode") == "intervals"
    for m in expand(pack):
        src = sources.get(m["from"])
        if src is None:
            if m["from"] not in report["missing_sources"]:
                report["missing_sources"].append(m["from"])
            continue
        d, p = _from_map(m, _strings(src), c.model, params, fmt)
        if m.get("merge"):
            n = _merge_map(c, m, d, p, split)
            report["maps"].append({"from": m["from"], "to": m["to"], "merged_cells": n})
        else:
            c.append(m["to"], d, p)
            report["maps"].append({"from": m["from"], "to": m["to"], "rows": len(d)})
    _value_maps(c, pack.get("value_maps") or {})
    report["history"] = {"split": history_split.split(c, pack)}  # before derive: each slice derives as of its date
    rules = pack.get("derive") or []
    report["derived"] = _derive(c, rules, params, config)
    report["defaulted"] = _defaults(c, {**(target_defaults or {}), **(pack.get("defaults") or {})})
    # after derive and defaults, so a template row meets the keys they complete; a collected value beats a default
    report["template_cells"] = _merge_templates(c, templates or {}, (pack.get("merge_policy") or {}).get(
        "template", "fill_blanks"))
    if templates:  # a template's new rows take the defaults, and what it brought can feed a derive
        for k, n in _derive(c, rules, params, config).items():
            report["derived"][k] = report["derived"].get(k, 0) + n
        for k, n in _defaults(c, {**(target_defaults or {}), **(pack.get("defaults") or {})}).items():
            report["defaulted"][k] = report["defaulted"].get(k, 0) + n
    report["history"].update(history_split.finish(c, pack))
    post = (canonical(c.name).get("hooks") or {}).get("post_canonical")
    if post:  # a model's own derivation over several tables (documents: open documents only, slice M4)
        report[post["report"]] = hook(post["call"])(c, params)
    report["unmapped_values"] = c.unmapped_values
    report["rows"] = {t: len(df) for t, df in c.data.items()}
    return c, report


# ── apply: canonical to target ───────────────────────────────────────────────


def _kind(tag: str) -> str:
    return tag.split(":", 1)[0] if tag else ""


def _vm(vm: Any) -> dict[str, str]:
    """A value map as {from: to}: ``@iso_alpha3`` is ISO 3166 alpha-2 to alpha-3, ``@iso_alpha2`` the other way."""
    from checks.types.cross_field_check import ISO_ALPHA2_TO_3

    if vm == "@iso_alpha3":
        return ISO_ALPHA2_TO_3
    if vm == "@iso_alpha2":
        return {b: a for a, b in ISO_ALPHA2_TO_3.items()}
    return {str(a): str(b) for a, b in (vm or {}).items()}


def _spec_sources(spec: dict) -> dict[str, tuple[str, str]]:
    """{target property (a slot's prefix): (canonical table, field)} one target spec reads."""
    out = {p: (spec["from"], f) for p, f in (spec.get("fields") or {}).items()}
    for p, lk in (spec.get("lookup") or {}).items():
        out.setdefault(p, tuple(lk["lookup"].split(".", 1)))  # type: ignore[arg-type]
    sl = spec.get("slots") or {}
    out.update({pre: (sl["from"], f) for pre, f in (sl.get("fields") or {}).items()})
    return out


def target_value_maps(pack: dict, tmap: dict, config: Optional[dict[str, list[dict]]] = None) -> dict:
    """{Entity.property: value map} for the target side, first match wins: the pack's own ``Entity.property`` map;
    the inverse of the pack's forward map of the canonical field the property is written from (a project's action,
    reason and date type maps then work both ways), when the pack's source type is the target map's
    ``invert_source_maps``; the target map's ``value_maps``; for a ``config_codes`` field,
    the codes of the destination's configuration rows (and the texts of a text table the entry names: ``text:
    {table, column, code}``). A forward map whose values repeat cannot be inverted and is left out."""
    pmaps = pack.get("value_maps") or {}
    out = dict(tmap.get("value_maps") or {})
    # a forward map is read back only into the kind of system it maps from (an SAP source pack into an SAP target)
    invert = bool(tmap.get("invert_source_maps")) and (pack.get("source") or {}).get("type") == \
        tmap.get("invert_source_maps")
    for name, spec in tmap["entities"].items() if invert else ():
        ent = spec.get("entity", name)
        for p, (table, f) in _spec_sources(spec).items():
            fwd = pmaps.get(f"{table}.{f}")
            if fwd in ("@iso_alpha3", "@iso_alpha2"):
                out[f"{ent}.{p}"] = "@iso_alpha2" if fwd == "@iso_alpha3" else "@iso_alpha3"
            elif isinstance(fwd, dict) and fwd and len(set(map(str, fwd.values()))) == len(fwd):
                out[f"{ent}.{p}"] = {str(b): str(a) for a, b in fwd.items()}
    for key, cc in (tmap.get("config_codes") or {}).items():
        rows = (config or {}).get(cc["table"])
        if out.get(key) or rows is None:  # a map wins; configuration not read leaves the values as they are
            continue
        m = {str(r[cc["column"]]).strip(): str(r[cc["column"]]).strip() for r in rows if r.get(cc["column"])}
        txt = cc.get("text")
        if txt and (trows := (config or {}).get(txt["table"])):
            by: dict[str, set[str]] = {}
            for r in trows:
                if r.get(txt["column"]) and str(r.get(txt["code"], "")).strip() in m:
                    by.setdefault(str(r[txt["column"]]).strip(), set()).add(str(r[txt["code"]]).strip())
            m.update({t: next(iter(cs)) for t, cs in by.items() if len(cs) == 1})  # an ambiguous text maps nothing
        out[key] = m
    out.update({k: v for k, v in pmaps.items() if k.split(".", 1)[0] in
                {s.get("entity", n) for n, s in tmap["entities"].items()} | set(tmap["entities"])})
    return out


def target_parameters(pack: dict, tmap: dict, config: Optional[dict[str, list[dict]]] = None) -> dict:
    """The target map's ``parameters``, then any ``parameters_from_config`` read from the destination's
    configuration rows, then the pack's own."""
    params = dict(tmap.get("parameters") or {})
    for name, spec in (tmap.get("parameters_from_config") or {}).items():
        rows = (config or {}).get(spec["table"])
        if rows:
            df = _strings(pd.DataFrame(rows))
            if spec.get("where"):
                df = df[_eval(df, spec["where"], params).astype(bool)]
            if spec["column"] in df.columns:
                params[name] = sorted(set(df[spec["column"]]) - {""})
    return {**params, **(pack.get("parameters") or {})}


def _prepared(c: Canonical, tmap: dict, params: dict) -> tuple[Canonical, dict[str, int]]:
    """``c`` with the target map's ``prepare`` maps run into the canonical tables that have no rows (a copy; ``c``
    is not changed)."""
    empty = {m["to"] for m in tmap.get("prepare") or [] if not len(c.data.get(m["to"], ()))}
    if not empty:
        return c, {}
    out = copy.copy(c)
    out.data, out.prov = dict(c.data), dict(c.prov)
    counts: dict[str, int] = {}
    for m in tmap.get("prepare") or []:
        src = c.data.get(m["from"])
        if m["to"] in empty and src is not None and len(src):
            d, p = _from_map(m, src, c.model, params, None)
            out.append(m["to"], d, p)
            counts[m["to"]] = counts.get(m["to"], 0) + len(d)
    return out, counts


def _slots(df: pd.DataFrame, pv: pd.DataFrame, right: Optional[pd.DataFrame], s: dict, params: dict
           ) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, str]]:
    """Repeated pairs (LGA01/BET01 ...) on each row from ``right``'s rows matching it (in force at its start when
    both are intervals), in their order, at most ``count``. With ``cut`` the rows are first cut at the right rows'
    starts and ends. ({property: column}, the frames with the slot columns)."""
    from api.services.migration import history_split

    match = s.get("match") or {}
    if right is None or not len(right) or not len(df):
        return df, pv, {}
    if s.get("where"):
        right = right[_eval(right, s["where"], params).astype(bool)]
    same = [a for a, b in match.items() if a == b]
    if s.get("cut") and same and "valid_from" in df.columns and "valid_from" in right.columns:
        df, pv = history_split.cut(df.reset_index(drop=True), pv.reset_index(drop=True), same, right)
    groups: dict[tuple, list[dict]] = {}
    for r in right.to_dict("records"):
        groups.setdefault(tuple(r[b] for b in match.values()), []).append(r)
    asof = "valid_from" in df.columns and "valid_from" in right.columns
    width, count, fields = int(s.get("width", 2)), int(s.get("count", 1)), s.get("fields") or {}
    cols: dict[str, list[str]] = {}
    props: dict[str, str] = {}
    for i in range(1, count + 1):
        for pre in fields:
            prop = f"{pre}{str(i).zfill(width)}"
            props[prop] = f"__slot_{prop}"
            cols[props[prop]] = []
    for _, row in df.iterrows():
        got = groups.get(tuple(row[a] for a in match), [])
        if asof:
            at = row["valid_from"]
            got = [r for r in got if r["valid_from"] <= at <= (r.get("valid_to") or OPEN_END)]
        for i in range(1, count + 1):
            r = got[i - 1] if i <= len(got) else {}
            for pre, f in fields.items():
                cols[props[f"{pre}{str(i).zfill(width)}"]].append(str(r.get(f, "")))
    df, pv = df.assign(**cols), pv.copy()
    for prop, col in props.items():
        pv[col] = df[col].map(lambda v: f"{SOURCE}:{s['from']}" if v else "")
    return df, pv, props


def to_target(pack: dict, c: Canonical, cat: Optional[dict] = None,
              config: Optional[dict[str, list[dict]]] = None) -> tuple[dict[str, list], dict]:
    """{entity: [(record key, payload, provenance)]} and the field and cell counts. Blank values are left out;
    a property the destination catalogue lacks is left out and counted as rejected (validate names it).
    ``config``: the destination's configuration rows ({table: rows}), for ``config_codes`` and
    ``parameters_from_config`` (an SAP target)."""
    from api.services.migration import history_split

    tmap = target_map(pack)
    params = target_parameters(pack, tmap, config)
    vmaps = target_value_maps(pack, tmap, config)
    c, prepared = _prepared(c, tmap, params)
    dats = tmap.get("date_format") == "dats"
    rows: dict[str, list] = {}
    fields = {"mapped": 0, "unmapped": 0, "defaulted": 0, "derived": 0, "template": 0, "rejected": 0}
    cells = {SOURCE: 0, DEFAULT: 0, DERIVED: 0, TEMPLATE: 0}
    per: dict[str, dict] = {}
    unmapped: dict[str, set[str]] = {}
    dating: dict[str, tuple[int, list[str]]] = {}
    date_props: dict[str, set[str]] = {}
    parts: list[tuple[str, str, dict, pd.DataFrame, pd.DataFrame]] = []
    for name, spec in tmap["entities"].items():
        df, pv = c.data.get(spec["from"]), c.prov.get(spec["from"])
        if df is None or pv is None or not len(df):
            continue
        if spec.get("where"):
            keep = _eval(df, spec["where"], params).astype(bool)
            df, pv = df[keep], pv[keep]
        if spec.get("family_member"):  # a country family: each row to the member of its own country
            col = df[spec["family_member"]].astype(str).str.strip().str.upper() if spec["family_member"] in df \
                else pd.Series("", index=df.index)
            members = family_members(name, cat)
            for value in sorted(v for v in col.unique() if v):
                member: Optional[str] = members.get(value) if cat is not None else f"{name[:-1]}{value}"
                if member:
                    parts.append((name, member, spec, df[col == value], pv[col == value]))
            continue
        ent = resolve_entity(spec.get("entity", name), cat, params)
        if ent is not None:
            parts.append((name, ent, spec, df, pv))
    for name, ent, spec, df, pv in parts:
        if not len(df):
            continue
        t = (cat["types"].get(cat["sets"][ent]["type"]) or {}) if cat else {}
        known = set(t.get("properties") or {}) | set(t.get("navigations") or {}) if cat else None
        props = {p: f for p, f in (spec.get("fields") or {}).items() if known is None or p in known}
        as_text = _boolean_text(tmap, model_fields(spec["from"], c.name), props, t)
        if not spec.get("family_member"):  # a country property other members hold is not a rejection
            fields["rejected"] += len(spec.get("fields") or {}) - len(props)
        df, pv = df.copy(), pv.copy()
        alias: dict[str, str] = {}
        if spec.get("slots"):
            sl = spec["slots"]
            df, pv, sprops = _slots(df, pv, c.data.get(sl["from"]), sl, params)
            for prop, col in sprops.items():
                props[prop], alias[prop] = col, prop.rstrip("0123456789")
        for p, lk in (spec.get("lookup") or {}).items():
            rt, _, rf = lk["lookup"].partition(".")
            vals = _lookup(df, c.data.get(rt), lk.get("match") or {}, rf, lk.get("where"), lk.get("agg"),
                           params=params)
            tag = f"{DERIVED}:{lk['lookup']}"
            col = props.get(p) or f"__lookup_{p}"
            if col not in df.columns:
                df[col], pv[col] = "", ""
            fill = (df[col] == "") & (vals != "")
            df.loc[fill, col], pv.loc[fill, col] = vals[fill], tag
            props[p] = col
        for p, v in (spec.get("values") or {}).items():
            props[p] = f"__value_{p}"
            df[props[p]], pv[props[p]] = str(v), DEFAULT
        srcs = _spec_sources(spec)
        dp = date_props.setdefault(ent, set())
        for p in props:
            tb, fl = srcs.get(alias.get(p, p), ("", ""))
            if (model_fields(tb, c.name).get(fl) or {}).get("type") == "date":
                dp.add(p)
        if spec.get("time_constraint"):
            dating[ent] = (int(spec["time_constraint"]), list(spec.get("key") or []))
            dp |= {"BEGDA", "ENDDA"}
        keys = [k for k in (t.get("keys") or []) if k in props] or list(props)[:1]
        out, seen = [], set()
        kinds: dict[str, set[str]] = {}
        for (_, r), (_, pr) in zip(df.iterrows(), pv.iterrows()):
            rec, prov = {}, {}
            for p, f in props.items():
                v = r.get(f, "")
                if v == "":
                    continue
                vm = vmaps.get(f"{ent}.{alias.get(p, p)}") or vmaps.get(f"{name}.{p}")
                if vm:
                    m = _vm(vm)
                    if v not in m:
                        unmapped.setdefault(f"{ent}.{alias.get(p, p)}", set()).add(v)
                    v = m.get(v, v)
                elif p in as_text:
                    v = as_text[p].get(v, v)
                rec[p], prov[p] = v, pr.get(f, "") or SOURCE
                k = _kind(prov[p])
                cells[k] = cells.get(k, 0) + 1
                kinds.setdefault(k, set()).add(p)
            if not rec:
                continue
            # ``record_key``: canonical fields that name the record (a partner the destination numbers has no key
            # of its own yet: its rows are tied by bp_id)
            key = "|".join(f"{k}={r.get(k, '')}" for k in spec["record_key"]) if spec.get("record_key") else \
                "|".join(f"{k}={rec.get(k, '')}" for k in keys)
            if spec.get("distinct"):
                if key in seen:
                    continue
                seen.add(key)
            out.append((key, rec, prov))
        if not out:
            continue
        rows.setdefault(ent, []).extend(out)
        writable = _load_flags(cat, ent)[0] if cat else set(props)
        got = {"rows": len(out), "mapped": len(props), "unmapped": len(writable - set(props)),
               "defaulted": len(kinds.get(DEFAULT, ())), "derived": len(kinds.get(DERIVED, ())),
               "template": len(kinds.get(TEMPLATE, ()))}
        per[ent] = {k: per.get(ent, {}).get(k, 0) + v for k, v in got.items()}
        for k in ("mapped", "unmapped", "defaulted", "derived", "template"):
            fields[k] += got[k]
    dated = {}
    for ent, (tc, by) in dating.items():
        if ent in rows:
            rows[ent], dated[ent] = history_split.sap_intervals(rows[ent], by, tc)
            per[ent]["rows"] = len(rows[ent])
    if dats:
        for ent, recs in rows.items():
            for _, rec, _ in recs:
                for p in date_props.get(ent, ()):
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", rec.get(p, "")):
                        rec[p] = rec[p].replace("-", "")
    report = {"fields": fields, "cells": cells, "entities": per}
    if prepared or dated or unmapped:
        report.update({"prepared": prepared, "dating": dated,
                       "unmapped_target_values": {k: sorted(v)[:20] for k, v in sorted(unmapped.items())}})
    return rows, report


def model_fields(table: str, model: str = "hr") -> dict:
    return (canonical(model)["tables"].get(table) or {}).get("fields") or {}


def _boolean_text(tmap: dict, fields: dict, props: dict[str, str], t: dict) -> dict[str, dict[str, str]]:
    """{property: {"true": text, "false": text}} for each boolean canonical field the destination types as a string
    (Edm.String, not Edm.Boolean) whose MaxLength holds the target map's ``boolean_text``; read from the catalogue
    per tenant, so a tenant whose property is Edm.Boolean still gets true/false."""
    text = {str(k): str(v) for k, v in (tmap.get("boolean_text") or {}).items()}
    out = {}
    for p, f in props.items():
        d = (t.get("properties") or {}).get(p) or {}
        if text and (fields.get(f) or {}).get("type") == "boolean" and d.get("type") == "Edm.String" \
                and all(len(x) <= (d.get("max_length") or len(x)) for x in text.values()):
            out[p] = text
    return out


def apply(pack: dict, sources: dict[str, pd.DataFrame], cat: Optional[dict] = None,
          templates: Optional[dict[str, pd.DataFrame]] = None, config: Optional[dict[str, list[dict]]] = None) -> dict:
    """Source frames to destination rows in one call: {rows, canonical (row counts), report}. ``config``: an SAP
    destination's configuration rows (to_target)."""
    c, report = to_canonical(pack, sources, templates, target_map(pack).get("defaults"), config)
    rows, counts = to_target(pack, c, cat, config)
    model = canonical(model_of(pack))["tables"]
    return {"rows": rows, "canonical": c, "report": {**report, **counts, "canonical_without_source": sorted(
        t for t in model if not report["rows"].get(t))}}


def _joined(left: pd.DataFrame, right: Optional[pd.DataFrame], on: dict[str, str], prefix: str,
            where: Optional[str] = None, inner: bool = False) -> pd.DataFrame:
    """``left`` with the first matching row of ``right`` on ``on`` ({left field: right field}), its columns as
    <prefix><column> (blank when none matches; with ``inner`` only the rows that match)."""
    cols = [c for c in (right.columns if right is not None else [])]
    if right is None or any(b not in right.columns for b in on.values()):
        right = pd.DataFrame(columns=list(dict.fromkeys([*on.values(), *cols])), dtype=object)
    if where and len(right):
        right = right[_eval(right, where, {}).astype(bool)]
    r = right.drop_duplicates(list(on.values())).rename(columns=lambda c: prefix + c)
    r = r.assign(**{f"__j_{a}": r[prefix + b] for a, b in on.items()})
    out = left.merge(r, how="inner" if inner else "left", left_on=list(on), right_on=[f"__j_{a}" for a in on])
    return out.astype(object).where(out.notna(), "")


def consistency(c: Canonical, config: Optional[dict[str, list[dict]]] = None,
                rules: Optional[list[dict]] = None) -> list[dict]:
    """The canonical model's ``consistency`` rules (canonical_business_partner.yaml: CVI links, the partner number the
    destination's number assignment gives, roles, names) on the canonical tables: [{id, table, message, checked,
    failed, keys}], ``keys`` every failing record key, no other value. A ``config`` rule whose configuration
    rows are not given is not run (``checked`` 0, ``not_run``)."""
    out = []
    for r in rules if rules is not None else canonical(c.name).get("consistency") or []:
        df = c.data.get(r["table"])
        res: dict[str, Any] = {"id": r["id"], "table": r["table"], "message": r["message"], "checked": 0, "failed": 0,
                               "keys": []}
        out.append(res)
        if df is None or not len(df):
            continue
        keys = [k for k in c.model[r["table"]]["keys"] if k in df.columns]
        if j := r.get("join"):
            df = _joined(df, c.data.get(j["table"]), j["match"], "other_", j.get("where"))
        if cf := r.get("config"):
            rows = (config or {}).get(cf["table"])
            if rows is None:
                res["not_run"] = f"the destination's {cf['table']} rows are not read"
                continue
            df = _joined(df, _strings(pd.DataFrame(rows)), cf["match"], "cfg_", cf.get("where"), inner=True)
        bad = df[_eval(df, r["fail_when"], {}).astype(bool)] if len(df) else df
        res.update(checked=len(df), failed=len(bad),
                   keys=["|".join(str(v) for v in row) for row in bad[keys].drop_duplicates().values.tolist()])
    return out


def move_consistency(c: Canonical, params: Optional[dict] = None,
                     config: Optional[dict[str, list[dict]]] = None) -> list[dict]:
    """The business partner model's consistency hook (canonical_business_partner.yaml ``hooks``), in the one hook
    signature (canonical, params, config): its ``consistency`` rules; the model takes no parameters."""
    return consistency(c, config)


def _match_key(rec: dict, keys: list[str], dates: list[str]) -> tuple:
    return tuple(_date(str(rec.get(k) or "")) if k in dates else str(rec.get(k) or "").strip() for k in keys)


def merge_uploads(rows: dict[str, list], uploads: list[dict], pack: dict) -> dict:
    """Data-collection template uploads (slice L7, sf_template_uploads) merged in place into the destination rows
    ``rows`` ({entity: [(key, payload, provenance)]}, to_target's shape), oldest upload first, so a later file's
    cell replaces an earlier file's. ``uploads``: [{id, sha256, file_name, uploaded_by, uploaded_at, records:
    {entity: {keys, dates, rows: [[key, payload]]}}}], its cells already checked against the target rules.

    A row is matched on the entity's catalogue keys (dates compared as ISO days). A new key is added as a new
    record. On a known key each cell follows the pack's merge policy for ``Entity.property`` (MERGE_POLICIES); a
    cell where the move already holds a source or derived value that differs is a conflict, listed for a steward
    with the side kept, never the values. Template cells are tagged ``template:<upload id>``: the upload row names
    who sent the file, when, and its SHA-256."""
    mpol = pack.get("merge_policy") or {}
    base, per = mpol.get("template", "fill_blanks"), mpol.get("fields") or {}
    out: dict = {"uploads": [], "inserted": 0, "filled": 0, "replaced": 0, "unchanged": 0, "kept": 0,
                 "entities": {}, "conflicts": []}
    for up in uploads:
        tag = f"{TEMPLATE}:{up['id']}"
        out["uploads"].append({k: str(up[k]) if up.get(k) is not None else None
                               for k in ("id", "sha256", "file_name", "uploaded_by", "uploaded_at")})
        for ent, got in (up.get("records") or {}).items():
            keys, dates = list(got.get("keys") or []), list(got.get("dates") or [])
            have = rows.setdefault(ent, [])
            index = {_match_key(r, keys, dates): i for i, (_, r, _) in enumerate(have)}
            n = out["entities"].setdefault(ent, {"inserted": 0, "matched": 0})
            for key, payload in got.get("rows") or []:
                mk = _match_key(payload, keys, dates)
                if mk not in index:
                    index[mk] = len(have)
                    have.append((key, dict(payload), {p: tag for p in payload}))
                    out["inserted"] += 1
                    n["inserted"] += 1
                    continue
                _, rec, prov = have[index[mk]]
                n["matched"] += 1
                for p, v in payload.items():
                    cur = rec.get(p)
                    if p in keys or str(cur if cur is not None else "") == v:
                        out["unchanged"] += p not in keys
                        continue
                    pol, kind = per.get(f"{ent}.{p}", base), _kind(prov.get(p, ""))
                    blank = cur is None or cur == ""
                    if blank or kind == TEMPLATE or (kind == DEFAULT and pol != "source_wins") or pol == "template_wins":
                        out["filled" if blank else "replaced"] += 1
                        rec[p], prov[p] = v, tag
                    else:
                        out["kept"] += 1
                    if not blank and kind in (SOURCE, DERIVED) or (kind == DEFAULT and pol == "source_wins"):
                        out["conflicts"].append({"entity": ent, "key": key, "property": p, "policy": pol,
                                                 "kept": "template" if rec[p] == v else kind, "upload": str(up["id"])})
    out["conflicts_total"] = len(out["conflicts"])
    out["conflicts"] = out["conflicts"][:200]
    return out


# ── tenant versions (migration 244) ──────────────────────────────────────────

VERSIONS_SQL = ("SELECT version, sha256, note, saved_by, saved_at FROM mapping_packs WHERE tenant_id = :t "
                "AND pack_id = :p ORDER BY version DESC")
BODY_SQL = ("SELECT version, body FROM mapping_packs WHERE tenant_id = :t AND pack_id = :p "
            "AND (CAST(:v AS integer) IS NULL OR version = CAST(:v AS integer)) ORDER BY version DESC LIMIT 1")
LATEST_SQL = ("SELECT pack_id, MAX(version) AS version FROM mapping_packs WHERE tenant_id = :t GROUP BY pack_id")
SAVE_SQL = ("INSERT INTO mapping_packs (tenant_id, pack_id, version, body, sha256, note, saved_by) "
            "VALUES (:t, :p, :v, :b, :h, :n, :u)")


def pick(row, pack_id: str) -> tuple[dict, Optional[int]]:
    """(pack, saved version or None for the shipped one) from a BODY_SQL row; PackError when neither exists."""
    if row:
        return json.loads(row[1]), int(row[0])
    if pack_id in shipped():
        return shipped()[pack_id], None
    raise PackError(f"no mapping pack {pack_id}")


def load_for_plan(session, tenant_id: str, ref: Optional[str]) -> tuple[Optional[dict], Optional[int]]:
    """The pack a move plan names (move_plans.mapping_pack, JSON {"pack", "version"}), read with a sync session."""
    from sqlalchemy import text

    if not ref:
        return None, None
    want = json.loads(ref) if isinstance(ref, str) else ref
    row = session.execute(text(BODY_SQL), {"t": str(tenant_id), "p": want["pack"],
                                           "v": want.get("version")}).first()
    return pick(row, want["pack"])


# ── wiring into the move ─────────────────────────────────────────────────────


def download_modules(pack: Optional[dict], modules: list[str]) -> list[str]:
    """The source modules a move downloads: the pack's ``source.modules`` (hcm for an SAP HCM source), else the
    plan's own (an SF source is downloaded by the SF modules it moves)."""
    return list((pack or {}).get("source", {}).get("modules") or modules)


def map_frames(pack: dict, frames, cat: Optional[dict] = None, uploads: Optional[list[dict]] = None) -> dict:
    """The move's mapping stage: the pack applied to the run's (cleansed) source frames, the plan's accepted
    template uploads merged in (merge_uploads), its rows written where the move's steps read them (into_frames).
    The report keeps counts, names and provenance classes, no values."""
    res = apply(pack, sources_from_frames(pack, frames), cat)
    v = validate(pack, None, cat)
    report = {k: x for k, x in res["report"].items()}
    if uploads:
        report["templates"] = merge_uploads(res["rows"], uploads, pack)
    report["validation"] = {"valid": v["valid"], "counts": v["counts"], "errors": v["errors"][:50],
                            "checked": v["checked"]}
    report["frames"] = into_frames(frames, res["rows"])
    report["pack"] = {"id": pack.get("pack"), "version": pack.get("version"), "sha256": sha256_of(pack)}
    return report


def sources_from_frames(pack: dict, frames) -> dict[str, pd.DataFrame]:
    """The pack's source tables from a run's TableFrames, with bare column names: SAP tables by name
    (``frames.plain``), SF entity sets from their raw extract (SFRAW_<set>), file sheets by name."""
    from api.services.migration.instance_move import RAW_PREFIX

    out = {}
    for t in source_tables(pack):
        df = frames.frames.get(RAW_PREFIX + t) if (pack.get("source") or {}).get("type") == "sf" else None
        if df is not None and len(df):  # the extract names raw columns SFRAW_<set>.<property>
            pres = (RAW_PREFIX + t + ".", t + ".")
            out[t] = df.rename(columns=lambda col: next((col[len(p):] for p in pres if col.startswith(p)), col))
            continue
        plain = frames.plain(t) if t in frames.frames else None
        if plain is not None:
            out[t] = plain
    return out


def into_frames(frames, rows: dict[str, list]) -> dict:
    """Put destination rows where the move's steps read them: an entity the SF dictionary models is written
    to its dictionary table (TABLE.FIELD columns, so the SF rule packs clean it and step_records loads it);
    any other entity to SFRAW_<entity> (Entity.property columns, loaded by raw_records). A property the
    dictionary table has no field for is listed under ``unhoused``, never dropped silently."""
    from api.services.migration import instance_move as im

    d = frames.dictionary
    homes: dict[str, list] = {}
    for name, tb in d.tables.items():
        if im._is_sf(tb):
            ent, _ = im.table_entity(tb)
            if ent:
                homes.setdefault(ent, []).append(tb)
    report: dict = {"tables": {}, "unhoused": {}}
    for ent, recs in rows.items():
        props = sorted({p for _, r, _ in recs for p in r})
        tables = homes.get(ent) or []
        tb = max(tables, key=lambda x: len(set(im.entity_fields(x, ent)) & set(props)), default=None)
        if tb is not None:
            fmap = im.entity_fields(tb, ent)
            df = pd.DataFrame([{f"{tb.name}.{fmap[p].name}": v for p, v in r.items() if p in fmap}
                               for _, r, _ in recs])
            frames.frames[tb.name] = df
            report["tables"][ent] = tb.name
            if missing := [p for p in props if p not in fmap]:
                report["unhoused"][ent] = missing
        else:
            # SFRAW_<set>.<property>, as the extract writes a raw set (raw_records strips that prefix)
            df = pd.DataFrame([{**{f"{im.RAW_PREFIX}{ent}.{p}": v for p, v in r.items()}, "__raw_key__": k}
                               for k, r, _ in recs])
            frames.frames[im.RAW_PREFIX + ent] = df
            report["tables"][ent] = im.RAW_PREFIX + ent
    frames.reset_caches()
    return report
