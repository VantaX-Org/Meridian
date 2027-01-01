"""Moving plant maintenance, production planning, quality management and project system master data (slice M5):
load order, cutover consistency checks and the read-back.

The mapping itself is data: sap/dictionaries/mapping_packs/canonical_operations.yaml (the model),
sap_operations.yaml (ECC or S/4 on-premise source to the model) and targets/sap_operations.yaml (the model to the
DDIC tables of the objects, which the Migration Cockpit staging load and the Cockpit template pair by field name:
staging_load, cockpit_templates). The target map names the Cockpit object of each entity and cites it ([MO]: SAP,
"Migration Objects for SAP S/4HANA", on-premise 1909,
https://help.sap.com/doc/69dd0f1ef0034261ab6e617e0b2beb21/1909.000/en-US/MigrationObjects_OP_EN.pdf). This module
adds what is not a mapping:

- ``load_order``: work centres, then functional locations before equipment, then measuring points, BOMs, task lists,
  production versions and maintenance plans; inspection methods before characteristics before inspection plans;
  project before WBS (the target map's edges, load_plan.derived_order). With ``external`` the objects of the other
  slices these need: the material's plant data (slice M2, material_move.load_order), cost and profit centres (M3),
  the supplier (M1).
- ``consistency``: the cutover checks SAP states and no single-table rule sees (CHECKS): hierarchies without cycles
  and with their superiors, equipment installed at an existing functional location, BOM components that are
  materials, operations on existing work centres, complete WBS hierarchies, the Cockpit's mandatory structures.
- ``wbs_order``: WBS element rows superior first (by level).
- ``reconcile_masters``: read-back after the Cockpit's Execute, in sap_reconcile's shape (Plan: per-record rows,
  undo plan), by each object's external key. Nothing is undoable: the Cockpit's Execute creates the records, and
  [MO] documents no deletion path for these objects (sap_reconcile.STAGING).

Nothing here writes to or calls a system except the read-back, which reads over the caller's RFC connection.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Optional

import pandas as pd

from api.services.migration import mapping_packs as mp
from api.services.migration.load_plan import _scc, derived_order
from api.services.migration.sap_reconcile import STAGING, Plan, _qty
from sap.bapi_writeback import _norm

TARGET = "sap_operations"
MO = "SAP, Migration Objects for SAP S/4HANA (on-premise 1909) [MO]"
OPEN = "9999-12-31"

# Objects of other slices these need first: {node: (what, [(entity, why)])}
EXTERNAL = {
    "material:MARC": ("the material with its plant data (slice M2, material_move.load_order)", [
        ("MAST", "Material BOM needs the material ([MO] p.27, p.157)"),
        ("EQST", "Equipment BOM needs the material ([MO] p.86)"),
        ("PLKO", "Routing needs the material ([MO] p.206)"),
        ("MKAL", "Production version needs the material with ERP data ([MO] p.189)"),
        ("QINF", "a quality info record is of a material")]),
    "finance:CSKS": ("the cost centre (slice M3)", [
        ("CRHD", "Work center/Resource needs the cost centre ([MO] p.239)"),
        ("IFLOT", "Functional location needs the cost centre ([MO] p.103)"),
        ("EQUI", "Equipment needs the cost centre ([MO] p.90)")]),
    "finance:CEPC": ("the profit centre (slice M3)", [("PROJ", "PS - Project needs the profit centre ([MO] p.193)")]),
    "bp:supplier": ("the supplier (slice M1)", [("QINF", "a quality info record is of a supplier")]),
}

# Written gaps: what Meridian cannot name from a verifiable source, so does not ship.
GAPS = {
    "task_list_object": "EAPL and TAPL (the equipment and functional location of a task list) are not in Meridian's "
                        "DDIC bundle: the object of an E or T task list comes from the project's template.",
    "inspection_method_text": "QMTT is not in Meridian's DDIC bundle: the inspection method short texts the Cockpit "
                              "object requires ([MO] p.119) come from the project's template.",
    "mic_method_assignment": "QPMZ (inspection methods of a master inspection characteristic) is not in Meridian's "
                             "DDIC bundle: not mapped.",
    "wbs_dates": "PRTE (WBS element dates) is not in Meridian's DDIC bundle: the Dates structure of the WBS element "
                 "object ([MO] p.237) comes from the project's template.",
    "project_profile": "TCJ41 (project profiles) is not in Meridian's DDIC bundle: PROJ.PROFL is not checked against "
                       "the destination's configuration.",
    "qm_info_record": "No file or staging Cockpit object for the quality info record in [MO]'s list; only the "
                      "direct transfer object Quality info record (p.13, ECC sources). QINF rows are checked and read "
                      "back, and are loaded by direct transfer or in the target.",
    "functional_location_bom": "TPST (functional location to BOM link) is not in Meridian's DDIC bundle: the PM - "
                               "Functional location BOM object ([MO] p.101) is not mapped.",
    "capacities": "Work centre capacities (KAKO, CRCA) are optional structures of Work center/Resource ([MO] p.239) "
                  "and are not mapped here.",
    "s4hana_cloud": "S/4HANA Cloud: no $metadata of a maintenance, production, quality or project service is stored "
                    "with Meridian and the Cloud object list was not read for this slice, so no Cloud object, entity "
                    "or property is named (targets/s4hana_cloud.yaml).",
}


def load_order(external: bool = False) -> dict:
    """{order, wave, edges, together, deferred, cycles, ...} of the target map's entities; with ``external`` the
    material, cost and profit centre and supplier objects of the other slices before the entities that need them.
    The functional location and equipment name each other as prerequisites ([MO] p.90, p.103): the reverse edge is
    optional and deferred (``deferred``), the functional location first."""
    tmap = mp._target_file(TARGET)
    together: dict[str, str] = dict(tmap.get("together") or {})
    nodes = [e for e in tmap["entities"] if e not in together]
    edges = [{"before": together.get(e["before"], e["before"]), "after": together.get(e["after"], e["after"]),
              "via": e.get("reason", ""), "required": e.get("required", True)} for e in tmap.get("load_order") or []]
    if external:
        for node, (_, needs) in EXTERNAL.items():
            nodes.append(node)
            edges += [{"before": node, "after": together.get(e, e), "via": why, "required": True} for e, why in needs]
    got = derived_order(nodes, edges)
    wave = dict(got["wave"])
    for e, with_ in together.items():
        wave[e] = wave[with_]
    order = [x for e in got["order"] for x in [e, *[t for t, w in together.items() if w == e]]]
    return {**got, "order": order, "wave": wave, "together": together}


# ── consistency ─────────────────────────────────────────────────────────────

CHECKS = {
    "text_without_master": "a text, time segment or assignment row of a master the model does not hold",
    "superior_missing": "the superior functional location, superordinate equipment or superior WBS element is in "
                        "neither the load nor the destination",
    "hierarchy_cycle": "the hierarchy runs in a circle (functional locations, equipment, WBS elements, BOM explosion)",
    "location_missing": "a location and account assignment (ILOAN) the model does not hold",
    "installed_location_missing": "an equipment is installed at a functional location in neither the load nor the "
                                  "destination ([MO] p.90)",
    "installation_not_allowed": "an equipment is installed at a functional location that does not allow it "
                                "(IFLOT.IEQUI)",
    "single_installation_exceeded": "more than one equipment installed at a functional location for single "
                                    "installation (IFLOT.EINZL)",
    "work_centre_missing": "a work centre in neither the load nor the destination ([MO] p.88, p.99, p.105, p.206)",
    "work_centre_cost_centre_missing": "a work centre without its cost centre assignment (mandatory, [MO] p.239)",
    "measuring_point_object_missing": "a measuring point whose equipment or functional location is in neither the "
                                      "load nor the destination ([MO] p.77)",
    "measuring_point_result_missing": "a measuring point with neither a characteristic nor a code group ([MO] p.77)",
    "counter_data_missing": "a counter without counter data (overflow reading or annual estimate; [MO] p.77)",
    "bom_header_missing": "a BOM link or item without its header",
    "bom_without_items": "a BOM header without items (mandatory, [MO] p.27)",
    "bom_alternatives": "more than one alternative per material, plant and usage: the Cockpit takes one ([MO] p.27)",
    "bom_item_category_unsupported": "an item category the Cockpit object does not take (material BOM L, N, D, R, T, "
                                     "[MO] p.27; equipment BOM L, N, T, p.86)",
    "bom_component_not_material": "a BOM component in neither the load's materials nor the destination ([MO] p.27)",
    "task_list_row_without_header": "an operation, sequence, material assignment or characteristic of a task list "
                                    "the model does not hold",
    "task_list_without_operation": "a task list without operations (mandatory, [MO] p.88, p.121, p.206)",
    "task_list_without_material": "a routing or inspection plan without its material assignment (mandatory, "
                                  "[MO] p.121, p.206)",
    "task_list_object_missing": "an equipment or functional location task list without its object (EAPL/TAPL are "
                                "not in the bundle: the template supplies it)",
    "routing_before_bom": "the routing is valid from before the material's BOM, which then cannot be exploded "
                          "([MO] p.206)",
    "inspection_mic_missing": "an inspection characteristic names a master inspection characteristic in neither the "
                              "load nor the destination ([MO] p.121)",
    "inspection_method_missing": "an inspection characteristic names an inspection method in neither the load nor "
                                 "the destination ([MO] p.121)",
    "short_text_missing": "a master inspection characteristic or inspection method without a short text (mandatory, "
                          "[MO] p.119, p.170)",
    "production_version_bom_missing": "the production version's BOM is in neither the load nor the destination "
                                      "([MO] p.189)",
    "production_version_routing_missing": "the production version's routing is in neither the load nor the "
                                          "destination ([MO] p.189)",
    "maintenance_item_without_plan": "a maintenance item of a plan the model does not hold",
    "maintenance_plan_without_item": "a maintenance plan without items (mandatory, [MO] p.139)",
    "maintenance_item_task_list_missing": "the item's task list is in neither the load nor the destination "
                                          "([MO] p.137)",
    "maintenance_item_object_missing": "the item's equipment or functional location is in neither the load nor the "
                                       "destination ([MO] p.137)",
    "multiple_counter_plan": "a multiple counter plan: out of the Cockpit object's scope ([MO] p.139)",
    "performance_counter_missing": "a cycle's measuring point is no counter in the load or the destination "
                                   "([MO] p.139)",
    "wbs_project_missing": "the WBS element's project is in neither the load nor the destination ([MO] p.237)",
    "wbs_level_inconsistent": "the WBS element's level is not its superior's level plus one",
    "wbs_orphan": "a WBS element below level 1 without a superior: the hierarchy is incomplete",
    "info_record_material_missing": "the quality info record's material is in neither the load nor the destination",
}

MATERIAL_BOM_ITEMS = {"L", "N", "D", "R", "T"}  # [MO] p.27
EQUIPMENT_BOM_ITEMS = {"L", "N", "T"}  # [MO] p.86


def _rows(df: Optional[pd.DataFrame]) -> list[dict]:
    return [] if df is None or not len(df) else df.to_dict("records")


def _keys(df: Optional[pd.DataFrame], cols: list[str]) -> set[tuple]:
    if df is None or not len(df):
        return set()
    return set(map(tuple, df[cols].astype(str).values.tolist()))


def _dest(config: dict[str, list[dict]], table: str, *cols: str) -> set:
    """The destination's keys of ``table`` from its rows (one column: plain values)."""
    got = {tuple(str(r.get(c) or "").strip() for c in cols) for r in config.get(table) or []}
    return {k[0] for k in got} if len(cols) == 1 else got


def _finding(check: str, table: str, key: Iterable, level: str = "error") -> dict:
    return {"check": check, "level": level, "table": table, "key": list(key), "message": CHECKS[check]}


def _none(v: Any) -> bool:
    return str(v or "").strip("0 ") == ""


def _in_cycle(edges: Iterable[tuple[str, str]]) -> set[str]:
    """The nodes on a cycle of ``edges`` (a -> b), self-loops included."""
    es = [(a, b) for a, b in edges if a and b]
    succ: dict[str, set[str]] = defaultdict(set)
    for a, b in es:
        succ[a].add(b)
    nodes = list(dict.fromkeys(x for e in es for x in e))
    return {n for comp in _scc(nodes, succ) for n in comp if len(comp) > 1} | {a for a, b in es if a == b}


def consistency(c: mp.Canonical, params: Optional[dict[str, Any]] = None,
                config: Optional[dict[str, list[dict]]] = None) -> list[dict]:
    """Cutover findings over a canonical operations model, keys only (never values beyond them).

    ``params``: ``materials``, the materials of the same move (slice M2's canonical material keys). ``config``: the
    destination's rows by DDIC table, for what already exists there: MARA (MATNR), IFLOT (TPLNR, OBJNR), EQUI
    (EQUNR, OBJNR), CRHD (ARBPL), IMPTT (POINT, INDCT), PLKO (PLNTY, PLNNR, PLNAL), MAST (MATNR, WERKS, STLAN,
    STLAL), QPMK (ZAEHLER, MKMNR), QMTB (WERKS, PMTNR), PROJ (PSPID). A component check needs a known set of
    materials: without ``materials`` and MARA rows it is left out."""
    params, config = params or {}, config or {}
    d = c.data
    out: list[dict] = []
    F = _finding

    # texts and child rows without their master
    for child, parent, cols in (("functional_location_text", "functional_location", ["functional_location"]),
                                ("equipment_text", "equipment", ["equipment"]),
                                ("equipment_time_segment", "equipment", ["equipment"]),
                                ("work_centre_text", "work_centre", ["work_centre_id"]),
                                ("work_centre_cost_centre", "work_centre", ["work_centre_id"]),
                                ("mic_text", "master_inspection_characteristic", ["plant", "mic", "version"])):
        for k in sorted(_keys(d.get(child), cols) - _keys(d.get(parent), cols)):
            out.append(F("text_without_master", child, k))
    for k in sorted(_keys(d.get("work_centre"), ["work_centre_id"])
                    - _keys(d.get("work_centre_cost_centre"), ["work_centre_id"])):
        out.append(F("work_centre_cost_centre_missing", "work_centre", k))
    locations = {k[0] for k in _keys(d.get("location"), ["location_id"])}

    # functional locations: superiors and cycles
    fls = {r["functional_location"]: r for r in _rows(d.get("functional_location"))}
    all_fls = set(fls) | _dest(config, "IFLOT", "TPLNR")
    for fl, r in sorted(fls.items()):
        if r["superior_functional_location"] and r["superior_functional_location"] not in all_fls:
            out.append(F("superior_missing", "functional_location", (fl,)))
        if r["location_id"] and locations and r["location_id"] not in locations:
            out.append(F("location_missing", "functional_location", (fl,)))
    for fl in sorted(_in_cycle((fl, r["superior_functional_location"]) for fl, r in fls.items())):
        out.append(F("hierarchy_cycle", "functional_location", (fl,)))

    # equipment: the current time segment's superior equipment and installation
    current: dict[str, dict] = {}
    for r in _rows(d.get("equipment_time_segment")):
        if r["equipment"] not in current or (r["date_to"] or OPEN) > (current[r["equipment"]]["date_to"] or OPEN):
            current[r["equipment"]] = r
    equipment = {k[0] for k in _keys(d.get("equipment"), ["equipment"])}
    all_equipment = equipment | _dest(config, "EQUI", "EQUNR")
    installed: dict[str, list[str]] = defaultdict(list)
    for eq, r in sorted(current.items()):
        key = (eq, r["date_to"], r["segment"])
        if r["superior_equipment"] and r["superior_equipment"] not in all_equipment:
            out.append(F("superior_missing", "equipment_time_segment", key))
        if r["location_id"] and locations and r["location_id"] not in locations:
            out.append(F("location_missing", "equipment_time_segment", key))
        fl = r["functional_location"]
        if fl and fl not in all_fls:
            out.append(F("installed_location_missing", "equipment_time_segment", key))
        elif fl in fls:
            installed[fl].append(eq)
            if fls[fl]["installation_allowed"] != "true":
                out.append(F("installation_not_allowed", "equipment_time_segment", key))
    for fl, eqs in sorted(installed.items()):
        if len(eqs) > 1 and fls[fl]["single_installation"] == "true":
            out.append(F("single_installation_exceeded", "functional_location", (fl,)))
    for eq in sorted(_in_cycle((eq, r["superior_equipment"]) for eq, r in current.items())):
        out.append(F("hierarchy_cycle", "equipment", (eq,)))

    # work centres named by functional locations, equipment, task lists and items
    centres = {r["work_centre"] for r in _rows(d.get("work_centre"))} | _dest(config, "CRHD", "ARBPL")
    wc_tables = {"functional_location": ["functional_location"], "equipment_time_segment": ["equipment", "date_to", "segment"],
                 "task_list_header": ["task_list_type", "group", "counter"],
                 "task_list_operation": ["task_list_type", "group", "node"], "maintenance_item": ["item"]}
    for t, cols in wc_tables.items():
        for r in _rows(d.get(t)):
            name = r["work_centre"]
            if (name and name not in centres) or (not name and r["work_centre_id"]):
                out.append(F("work_centre_missing", t, tuple(r[x] for x in cols)))

    # measuring points and counters
    objects = _dest(config, "EQUI", "OBJNR") | _dest(config, "IFLOT", "OBJNR")
    points = {r["point"]: r for r in _rows(d.get("measuring_point"))}
    for p, r in sorted(points.items()):
        if not (r["equipment"] or r["functional_location"]) and r["object_number"] not in objects:
            out.append(F("measuring_point_object_missing", "measuring_point", (p,)))
        if not r["characteristic_id"].strip("0") and not r["code_group"]:
            out.append(F("measuring_point_result_missing", "measuring_point", (p,)))
        if r["counter"] == "true" and not _qty(r["counter_overflow"]) and not _qty(r["annual_estimate"]):
            out.append(F("counter_data_missing", "measuring_point", (p,)))

    # BOMs
    headers = _keys(d.get("bom_header"), ["bom_category", "bom_number", "alternative"])
    items = _rows(d.get("bom_item"))
    with_items = {(r["bom_category"], r["bom_number"], r["alternative"]) for r in items}
    for t, cat, cols in (("bom_link", "M", ["material", "plant", "usage", "alternative"]),
                         ("equipment_bom_link", "E", ["equipment", "plant", "usage", "alternative"])):
        per: dict[tuple, int] = defaultdict(int)
        for r in _rows(d.get(t)):
            if (cat, r["bom_number"], r["alternative"]) not in headers:
                out.append(F("bom_header_missing", t, tuple(r[x] for x in cols)))
            per[tuple(r[x] for x in cols[:3])] += 1
        for k, n in sorted(per.items()):
            if n > 1:
                out.append(F("bom_alternatives", t, k))
    for k in sorted(headers - with_items):
        out.append(F("bom_without_items", "bom_header", k))
    header_boms = {k[:2] for k in headers}
    materials = {str(m) for m in params.get("materials") or []} | _dest(config, "MARA", "MATNR")
    for r in items:
        k = (r["bom_category"], r["bom_number"], r["node"])
        if k[:2] not in header_boms:
            out.append(F("bom_header_missing", "bom_item", k))
        allowed = EQUIPMENT_BOM_ITEMS if r["bom_category"] == "E" else MATERIAL_BOM_ITEMS
        if r["category"] not in allowed:
            out.append(F("bom_item_category_unsupported", "bom_item", k))
        if materials and r["component"] and r["component"] not in materials:
            out.append(F("bom_component_not_material", "bom_item", k))
    bom_of: dict[str, set[str]] = defaultdict(set)
    for r in _rows(d.get("bom_link")):
        bom_of[r["bom_number"]].add(r["material"])
    explode = [(m, r["component"]) for r in items if r["bom_category"] == "M" for m in bom_of.get(r["bom_number"], ())]
    for m in sorted(_in_cycle(explode)):
        out.append(F("hierarchy_cycle", "bom_link", (m,)))

    # task lists
    tl = {(r["task_list_type"], r["group"], r["counter"]): r for r in _rows(d.get("task_list_header"))}
    groups: set[tuple] = {k[:2] for k in tl}
    lists_here: set[tuple] = set(tl)
    ops = _keys(d.get("task_list_operation"), ["task_list_type", "group", "node"])
    seqs = _rows(d.get("task_list_sequence"))
    mapl = _rows(d.get("material_task_list"))
    for t, cols, key_len in (("task_list_operation", ["task_list_type", "group", "node"], 2),
                             ("task_list_sequence", ["task_list_type", "group", "counter", "sequence", "node"], 3),
                             ("material_task_list", ["material", "plant", "task_list_type", "group", "counter"], 3),
                             ("inspection_characteristic", ["task_list_type", "group", "node", "char_no"], 2)):
        for r in _rows(d.get(t)):
            hk = (r["task_list_type"], r["group"], r.get("counter", ""))[:key_len]
            if hk not in (groups if key_len == 2 else lists_here):
                out.append(F("task_list_row_without_header", t, tuple(r[x] for x in cols)))
    counters_with_ops = {(r["task_list_type"], r["group"], r["counter"]) for r in seqs
                         if (r["task_list_type"], r["group"], r["node"]) in ops}
    sequenced = {(r["task_list_type"], r["group"]) for r in seqs}
    group_ops = {k[:2] for k in ops}
    with_material = {(r["task_list_type"], r["group"], r["counter"]) for r in mapl}
    objects_of = {(r["task_list_type"], r["group"]) for r in _rows(d.get("task_list_object"))
                  if r["equipment"] or r["functional_location"]}
    for k, r in sorted(tl.items()):
        has_ops = k in counters_with_ops if k[:2] in sequenced else k[:2] in group_ops  # ponytail: no PLAS rows: every operation of the group
        if not has_ops:
            out.append(F("task_list_without_operation", "task_list_header", k))
        if k[0] in ("N", "Q") and k not in with_material:
            out.append(F("task_list_without_material", "task_list_header", k))
        if k[0] in ("E", "T") and k[:2] not in objects_of:
            out.append(F("task_list_object_missing", "task_list_header", k))
    bom_from: dict[tuple, str] = {}
    hdr_from = {(r["bom_number"], r["alternative"]): r["valid_from"] for r in _rows(d.get("bom_header"))
                if r["bom_category"] == "M"}
    for r in _rows(d.get("bom_link")):
        v = hdr_from.get((r["bom_number"], r["alternative"]), "")
        if v:
            k2 = (r["material"], r["plant"])
            bom_from[k2] = min(bom_from.get(k2, v), v)
    for r in mapl:
        h = tl.get((r["task_list_type"], r["group"], r["counter"]))
        bf = bom_from.get((r["material"], r["plant"]), "")
        # ponytail: the same day counts as valid; [MO] p.206 says "earlier"
        if r["task_list_type"] == "N" and h and h["valid_from"] and bf and bf > h["valid_from"]:
            out.append(F("routing_before_bom", "material_task_list",
                         tuple(r[x] for x in ("material", "plant", "task_list_type", "group", "counter"))))
    mics = _keys(d.get("master_inspection_characteristic"), ["plant", "mic"]) | _dest(config, "QPMK", "ZAEHLER", "MKMNR")
    methods = _keys(d.get("inspection_method"), ["plant", "method"]) | _dest(config, "QMTB", "WERKS", "PMTNR")
    for r in _rows(d.get("inspection_characteristic")):
        k = (r["task_list_type"], r["group"], r["node"], r["char_no"])
        if r["mic"] and (r["mic_plant"], r["mic"]) not in mics:
            out.append(F("inspection_mic_missing", "inspection_characteristic", k))
        if r["method"] and (r["method_plant"], r["method"]) not in methods:
            out.append(F("inspection_method_missing", "inspection_characteristic", k))
    for t, text, cols in (("master_inspection_characteristic", "mic_text", ["plant", "mic", "version"]),
                          ("inspection_method", "inspection_method_text", ["plant", "method", "version"])):
        for k in sorted(_keys(d.get(t), cols) - _keys(d.get(text), cols)):
            out.append(F("short_text_missing", t, k))

    # production versions
    boms = _keys(d.get("bom_link"), ["material", "plant", "usage", "alternative"]) | \
        _dest(config, "MAST", "MATNR", "WERKS", "STLAN", "STLAL")
    lists = set(tl) | _dest(config, "PLKO", "PLNTY", "PLNNR", "PLNAL")
    for r in _rows(d.get("production_version")):
        k = (r["material"], r["plant"], r["version"])
        if r["bom_alternative"] and (r["material"], r["plant"], r["bom_usage"], r["bom_alternative"]) not in boms:
            out.append(F("production_version_bom_missing", "production_version", k))
        if r["task_list_group"] and (r["task_list_type"], r["task_list_group"], r["task_list_counter"]) not in lists:
            out.append(F("production_version_routing_missing", "production_version", k))

    # maintenance plans and items
    plans = {r["plan"]: r for r in _rows(d.get("maintenance_plan"))}
    item_rows = _rows(d.get("maintenance_item"))
    planned = {r["plan"] for r in item_rows}
    for p, r in sorted(plans.items()):
        if p not in planned:
            out.append(F("maintenance_plan_without_item", "maintenance_plan", (p,)))
        if r["and_or"]:
            out.append(F("multiple_counter_plan", "maintenance_plan", (p,)))
    for r in item_rows:
        k = (r["item"],)
        if r["plan"] and r["plan"] not in plans:
            out.append(F("maintenance_item_without_plan", "maintenance_item", k))
        if r["task_list_group"] and (r["task_list_type"], r["task_list_group"], r["task_list_counter"]) not in lists:
            out.append(F("maintenance_item_task_list_missing", "maintenance_item", k))
        named = [x for x, pool in ((r["equipment"], all_equipment), (r["functional_location"], all_fls)) if x]
        if not named or any(x not in pool for x, pool in ((r["equipment"], all_equipment),
                                                           (r["functional_location"], all_fls)) if x):
            out.append(F("maintenance_item_object_missing", "maintenance_item", k))
    counters = {p for p, r in points.items() if r["counter"] == "true"} | \
        {p for p, ind in _dest(config, "IMPTT", "POINT", "INDCT") if ind}
    for r in _rows(d.get("maintenance_plan_cycle")):
        if r["point"] and r["point"] not in counters:
            out.append(F("performance_counter_missing", "maintenance_plan_cycle", (r["plan"], r["seq"])))

    # projects and WBS elements
    projects = {k[0] for k in _keys(d.get("project"), ["project"])} | _dest(config, "PROJ", "PSPID")
    wbs = {r["wbs"]: r for r in _rows(d.get("wbs_element"))}
    for w, r in sorted(wbs.items()):
        if r["project"] not in projects:
            out.append(F("wbs_project_missing", "wbs_element", (w,)))
        sup = wbs.get(r["parent_wbs"])
        if not _none(r["parent_number"]) and not r["parent_wbs"]:
            out.append(F("superior_missing", "wbs_element", (w,)))
        elif _none(r["parent_number"]) and _qty(r["level"]) > 1:
            out.append(F("wbs_orphan", "wbs_element", (w,)))
        if sup is not None and _qty(r["level"]) != _qty(sup["level"]) + 1:
            out.append(F("wbs_level_inconsistent", "wbs_element", (w,)))
    for w in sorted(_in_cycle((w, r["parent_wbs"]) for w, r in wbs.items())):
        out.append(F("hierarchy_cycle", "wbs_element", (w,)))

    # quality info records
    for r in _rows(d.get("qm_info_record")):
        if materials and r["material"] not in materials:
            out.append(F("info_record_material_missing", "qm_info_record", (r["material"], r["counter"])))
    return out


def wbs_order(rows: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """The target rows with the WBS elements (PRPS) superior first, by level (STUFE): the order the WBS element
    object builds a hierarchy in. Other entities pass unchanged."""
    if not rows.get("PRPS"):
        return rows
    return {**rows, "PRPS": sorted(rows["PRPS"], key=lambda r: _qty(r.get("STUFE")))}


# ── read-back ───────────────────────────────────────────────────────────────

# The external key each object is found by in the target. The source's internal numbers (work centre OBJID, BOM
# STLNR, WBS and project PSPNR) are the target's own there, so they are neither matched nor compared.
MATCH = {
    "IFLOT": ["TPLNR"], "IFLOTX": ["TPLNR", "SPRAS"], "EQUI": ["EQUNR"], "EQKT": ["EQUNR", "SPRAS"],
    "CRHD": ["ARBPL", "WERKS"], "MAST": ["MATNR", "WERKS", "STLAN", "STLAL"],
    "EQST": ["EQUNR", "WERKS", "STLAN", "STLAL"], "PLKO": ["PLNTY", "PLNNR", "PLNAL"],
    "MAPL": ["MATNR", "WERKS", "PLNTY", "PLNNR", "PLNAL"], "MKAL": ["MATNR", "WERKS", "VERID"],
    "QMTB": ["WERKS", "PMTNR", "VERSION"], "QPMK": ["ZAEHLER", "MKMNR", "VERSION"],
    "QPMT": ["ZAEHLER", "MKMNR", "VERSION", "SPRACHE"], "MPLA": ["WARPL"], "PROJ": ["PSPID"], "PRPS": ["POSID"],
    "QINF": ["MATNR", "LIEFERANT", "WERK"],
}
INTERNAL = {"OBJID", "STLNR", "PSPNR", "PSPHI", "ILOAN", "OBJNR", "LGWID", "ARBID", "GEWRK", "ZAEHL"}
NOT_COMPARED = {
    "IMPTT": "measuring points are numbered by the target only ([MO] p.77): check them on their object (IK03)",
    "MPOS": "maintenance item numbers are generated by the target ([MO] p.137, p.139): check them on their plan (IP03)",
    "MMPT": "cycles are read with their plan (IP03)",
    "STKO": "the target numbers BOMs: the link (MAST, EQST) is read back; headers and items in CS03/IB03",
    "STPO": "as STKO", "STAS": "as STKO",
    "PLPO": "operation nodes are the target's: the header and material assignment are read back; operations in "
            "CA03/IA03/QP03",
    "PLAS": "as PLPO", "PLMK": "as PLPO",
    "EQUZ": "time segments and locations are the target's numbers: check them on the equipment (IE03)",
    "ILOA": "as EQUZ", "CRTX": "the work centre's object id is the target's: check the text in CR03",
    "CRCO": "as CRTX", "PRHI": "the hierarchy pointers are the target's internal numbers: check it in CJ20N",
}
NUMBERING = ("Task list groups (PLKO), maintenance plans (MPLA) and projects are found by the number the rows carry; "
             "with internal numbering in the target they read back as missing: check them by their text.")


def _where(col: str, values: Iterable[str]) -> str:
    vals = sorted({str(v) for v in values if str(v)})
    return f"{col} IN (" + ", ".join("'" + v.replace("'", "''") + "'" for v in vals) + ")"


def reconcile_masters(conn: Any, rows: dict[str, list[dict]], dictionary: Any) -> dict:
    """Per-record read-back of the objects the Cockpit created: each entity's rows (the target map's output) found
    in its DDIC table by its external key (MATCH), the loaded fields of that table compared (the source's internal
    numbers left out). Read by the leading key's values only. Entities numbered by the target are listed with why in
    ``not_compared``. Nothing is undoable (sap_reconcile.STAGING)."""
    plan = Plan()
    unread: dict[str, str] = {}
    skipped = {e: why for e, why in NOT_COMPARED.items() if rows.get(e)}
    for ent, keys in MATCH.items():
        recs = rows.get(ent) or []
        if not recs:
            continue
        have = set(dictionary.table(ent).fields)
        if any(k not in recs[0] for k in keys):
            unread[ent] = "The rows do not carry every key field the object is found by."
            continue
        cols = list(dict.fromkeys([*keys, *[c for r in recs for c in r if c in have and c not in INTERNAL]]))
        try:
            got = conn.read_table_full(ent, cols, keys, where=_where(keys[0], (r[keys[0]] for r in recs)))
        except Exception as e:  # noqa: BLE001 - reported per table, never raised
            unread[ent] = f"The table could not be read over RFC ({type(e).__name__})."
            continue

        def kv(r: dict) -> str:
            return "|".join(f"{k}={_norm(r.get(k))}" for k in keys)

        there = {kv(r): r for r in got.to_dict(orient="records")}
        for r in recs:
            k = kv(r)
            hit = there.get(k)
            plan.rows.append({"record_key": k, "module": ent, "sent_status": "executed", "found": hit is not None,
                              "unreadable_fields": [],
                              "diff_fields": sorted(c for c in cols if hit is not None and c not in keys and c in r
                                                    and _norm(r[c]) != _norm(hit.get(c)))})
            plan.stick(STAGING, f"{ent}#{k}")
    out = plan.out("operations_masters")
    out["summary"]["unreadable_tables"] = unread
    out["summary"]["not_compared"] = skipped
    if rows.get("PLKO") or rows.get("MPLA") or rows.get("PROJ"):
        out["undo"]["notes"] = sorted({*out["undo"]["notes"], NUMBERING})
    return out
