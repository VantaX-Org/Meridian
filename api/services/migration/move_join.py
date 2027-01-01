"""The join-up of the SAP move slices M1-M5 for the Cockpit load screen: one registry of the Migration Cockpit objects
per target map, and per pack its consistency checks, its cross-object load order and its read-back.

The slices ship their mapping as data (sap/dictionaries/mapping_packs: canonical_<model>.yaml, the source packs and
targets/<target>.yaml) and what is not a mapping in their own modules (material_move, finance_move, documents_move,
operations_move; the business partner's rules are the canonical model's, mapping_packs.consistency). This module
only routes to them:

- ``OBJECTS``: {target map: {object key: {name, entities, category?}}}. The names are the Cockpit object names the
  target maps' headers cite (targets/sap_master_data.yaml, sap_material.yaml, sap_finance.yaml and sap_operations.yaml
  with [MO]: SAP, "Migration Objects for SAP S/4HANA", on-premise 1909; documents_move.OBJECTS for the documents).
  The entities are the target map's entities the object's staging tables pair with. Which entities belong to an
  object is read from those headers; the object ids and staging structures are the destination's
  (staging_load.discover), never named here. A ``category`` keeps only the rows of that document or task list type
  (a purchase order and a contract share EKKO): rows holding the field are kept by its value, rows of another entity
  of the object by the header's key. Business-partner-level rows (BUT000 and the rest) go with both the Customer and
  the Supplier object, as the Cockpit's objects carry them.
- ``restrict``: the prefill rows of one object only, so the template's pairing never puts one object's table on
  another object's staging table.
- ``findings``: the pack's consistency checks on its canonical model, in one shape next to the DDIC target rules.
- ``object_order``: the slice's load order (its ``load_order``, with the other slices' prerequisites) lifted from
  entities to objects, and the prerequisites an object is missing given the objects already loaded.
- ``reconcile``: the slice's read-back after the Cockpit's Execute (totals for finance and documents, per-record
  masters otherwise), in one shape.

Nothing here calls a system except ``reconcile``, which reads over the caller's RFC connection.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from api.services.migration import mapping_packs as mp

MO = "[MO] SAP, Migration Objects for SAP S/4HANA (on-premise 1909)"
_BP = ["BUT000", "BUT100", "BUT020", "ADRC", "BUT021_FS", "ADR2", "ADR3", "ADR6", "BUT0ID", "DFKKBPTAXNUM", "BUT0BK"]
_TASK_LIST = ["PLKO", "PLAS", "PLPO", "MAPL", "PLMK"]
_OPS = "sap_operations:"


def _cat(field: str, value: str, header: str, key: str) -> dict:
    return {"field": field, "value": value, "header": header, "key": key}


def _documents() -> dict[str, dict]:
    from api.services.migration.documents_move import OBJECTS as DOCS

    head = {"K": ("BSTYP", "EKKO", "EBELN"), "L": ("BSTYP", "EKKO", "EBELN"), "F": ("BSTYP", "EKKO", "EBELN"),
            "C": ("VBTYP", "VBAK", "VBELN"), "G": ("VBTYP", "VBAK", "VBELN")}
    out = {}
    for k, o in DOCS.items():
        spec: dict[str, Any] = {"name": o["name"], "entities": list(o["entities"])}
        if o.get("category"):
            f, h, key = head[o["category"]]
            spec["category"] = _cat(f, o["category"], h, key)
        out[k] = spec
    return out


OBJECTS: dict[str, dict[str, dict]] = {
    # targets/sap_master_data.yaml's header: Customer, Supplier, their extend variants, Contact person
    "sap_master_data": {
        "customer": {"name": "Customer", "entities": [*_BP, "KNA1", "KNB1", "KNVV", "KNVP"]},
        "supplier": {"name": "Supplier", "entities": [*_BP, "LFA1", "LFB1", "LFM1", "WYT3"]},
        "customer_extend": {"name": "Customer - extend existing record by new org levels",
                            "entities": ["KNB1", "KNVV", "KNVP"]},
        "supplier_extend": {"name": "Supplier - extend existing record by new org levels",
                            "entities": ["LFB1", "LFM1", "WYT3"]},
        "contact_person": {"name": "Contact person", "entities": ["KNVK"]},
    },
    # targets/sap_material.yaml's header: the Product object; classification travels with it
    "sap_material": {
        "product": {"name": "Product", "entities": ["MARA", "MAKT", "MARM", "MEAN", "MARC", "MARD", "MVKE", "MBEW",
                                                    "MLAN", "MLGN", "KSSK", "AUSP"]},
    },
    # targets/sap_finance.yaml's header, [MO] pages there; T012/T012K have no file or staging object (GAPS)
    "sap_finance": {
        "gl_account": {"name": "G/L account", "entities": ["SKA1", "SKAT", "SKB1", "CSKB"]},
        "cost_center": {"name": "Cost center", "entities": ["CSKS", "CSKT"]},
        "profit_center": {"name": "Profit center", "entities": ["CEPC"]},
        "fixed_asset": {"name": "Fixed asset (incl. balances and transactions)",
                        "entities": ["ANLA", "ANLZ", "ANLB", "ANLC"]},
        "bank": {"name": "Bank", "entities": ["BNKA"]},
        "gl_open_item": {"name": "FI - G/L account balance and open/line item", "entities": ["BSIS"]},
        "ar_open_item": {"name": "FI - Accounts receivable open item", "entities": ["BSID"]},
        "ap_open_item": {"name": "FI - Accounts payable open item", "entities": ["BSIK"]},
    },
    "sap_documents": _documents(),
    # targets/sap_operations.yaml's header, [MO] pages there; QINF has no file or staging object (GAPS)
    "sap_operations": {
        "functional_location": {"name": "PM - Functional location", "entities": ["IFLOT", "IFLOTX", "ILOA"]},
        "equipment": {"name": "PM - Equipment", "entities": ["EQUI", "EQKT", "EQUZ"]},
        "measuring_point": {"name": "PM - Measuring point", "entities": ["IMPTT"]},
        "material_bom": {"name": "Material BOM", "entities": ["MAST", "STKO", "STPO", "STAS"],
                         "category": _cat("STLTY", "M", "STKO", "STLNR")},
        "equipment_bom": {"name": "PM - Equipment BOM", "entities": ["EQST", "STKO", "STPO"],
                          "category": _cat("STLTY", "E", "STKO", "STLNR")},
        "work_center": {"name": "Work center/Resource", "entities": ["CRHD", "CRTX", "CRCO"]},
        # the task list types share their tables: ``needs`` keeps the prerequisites [MO] names for each type
        "routing": {"name": "Routing", "entities": _TASK_LIST, "category": _cat("PLNTY", "N", "PLKO", "PLNNR"),
                    "needs": [_OPS + "work_center", _OPS + "material_bom", "sap_material:product"]},  # p.206
        "inspection_plan": {"name": "QM - Inspection plan", "entities": _TASK_LIST,
                            "category": _cat("PLNTY", "Q", "PLKO", "PLNNR"),  # p.120-121
                            "needs": [_OPS + "inspection_method", _OPS + "master_inspection_characteristic",
                                      "sap_material:product"]},
        "equipment_task_list": {"name": "PM - Equipment task list", "entities": _TASK_LIST,
                                "category": _cat("PLNTY", "E", "PLKO", "PLNNR"),  # p.88
                                "needs": [_OPS + "work_center", _OPS + "equipment"]},
        "functional_location_task_list": {"name": "PM - Functional location task list", "entities": _TASK_LIST,
                                          "category": _cat("PLNTY", "T", "PLKO", "PLNNR"),  # p.99
                                          "needs": [_OPS + "work_center", _OPS + "functional_location"]},
        "general_task_list": {"name": "PM - General maintenance task list", "entities": _TASK_LIST,
                              "category": _cat("PLNTY", "A", "PLKO", "PLNNR"),  # p.105
                              "needs": [_OPS + "work_center"]},
        "production_version": {"name": "Production version", "entities": ["MKAL"]},
        "maintenance_plan": {"name": "PM - Maintenance plan", "entities": ["MPLA", "MMPT", "MPOS"]},
        "maintenance_item": {"name": "PM - Maintenance item", "entities": ["MPOS"]},
        "inspection_method": {"name": "QM - Inspection method", "entities": ["QMTB"]},
        "master_inspection_characteristic": {"name": "QM - Master inspection characteristic",
                                             "entities": ["QPMK", "QPMT"]},
        "project": {"name": "PS - Project", "entities": ["PROJ"]},
        "wbs_element": {"name": "PS - WBS element", "entities": ["PRPS", "PRHI"]},
    },
}
SLICE = {"sap_master_data": "M1", "sap_material": "M2", "sap_finance": "M3", "sap_documents": "M4",
         "sap_operations": "M5"}
# the other slices' nodes the slice load orders name ({slice}:{node}): the object that carries each
EXTERNAL = {"bp:customer": ("sap_master_data", "customer"), "bp:supplier": ("sap_master_data", "supplier"),
            "material:MARC": ("sap_material", "product"), "finance:CSKS": ("sap_finance", "cost_center"),
            "finance:CEPC": ("sap_finance", "profit_center")}

GAPS_BP = {
    "api_business_partner": "S/4HANA Cloud and BTP (API_BUSINESS_PARTNER): no $metadata of the service is stored with "
                            "Meridian, so no entity is mapped (targets/api_business_partner.yaml). A project pack over "
                            "the destination's stored service document closes it.",
}


def target_of(pack: dict) -> str:
    return str(pack.get("target") or "successfactors")


def objects(target: str) -> dict[str, dict]:
    return OBJECTS.get(target, {})


def gaps(pack: dict) -> dict[str, str]:
    """The slice's written gaps (its module's GAPS) for the pack's target map; {} for any other."""
    from api.services.migration import documents_move, finance_move, material_move, operations_move

    return {"sap_master_data": GAPS_BP, "sap_material": material_move.GAPS, "sap_finance": finance_move.GAPS,
            "sap_documents": documents_move.GAPS, "sap_operations": operations_move.GAPS}.get(target_of(pack), {})


class JoinError(ValueError):
    """An object that is not one of the pack's target map."""


def restrict(rows: dict[str, list[dict]], target: str, key: str) -> dict[str, list[dict]]:
    """{entity: records} of the object ``key`` only: its entities, and with a category the rows of that type."""
    obj = objects(target).get(key)
    if obj is None:
        raise JoinError(f"{key} is not a migration object of the {target} target map")
    out = {e: list(rows[e]) for e in obj["entities"] if e in rows}
    cat = obj.get("category")
    if cat:
        f, v = cat["field"], cat["value"]
        heads = {str(r.get(cat["key"], "")) for r in out.get(cat["header"], []) if str(r.get(f, "")) == v}

        def keep(r: dict) -> bool:
            if f in r:
                return str(r[f]) == v
            return str(r[cat["key"]]) in heads if cat["key"] in r else True

        out = {e: [r for r in recs if keep(r)] for e, recs in out.items()}
    return {e: recs for e, recs in out.items() if recs}


# ── consistency ─────────────────────────────────────────────────────────────


def _consistency(model: str) -> Optional[Callable[[mp.Canonical, dict, dict], list[dict]]]:
    from api.services.migration import documents_move, finance_move, material_move, operations_move

    return {
        "business_partner": lambda c, params, config: mp.consistency(c, config),
        "material": lambda c, params, config: material_move.consistency(c, params),
        "finance": lambda c, params, config: finance_move.consistency(c, params, config),
        "documents": lambda c, params, config: documents_move.consistency(c, None, config, params),
        "operations": lambda c, params, config: operations_move.consistency(c, params, config),
    }.get(model)


def findings(pack: dict, c: mp.Canonical, config: Optional[dict[str, list[dict]]] = None) -> Optional[dict]:
    """The pack's consistency checks on its canonical model, one shape for every slice: {checks (rules run, for the
    rule-shaped slices; null for the per-key ones), errors, warnings, not_run, findings: [{id, table, level, message,
    failed, keys}]}, keys only. None for a model with none."""
    run = _consistency(mp.model_of(pack))
    if run is None:
        return None
    got = run(c, dict(pack.get("parameters") or {}), config or {})
    rows: dict[tuple, dict] = {}
    not_run: list[dict] = []
    checks = 0
    for f in got:
        if "check" in f:  # material, finance, operations: one finding per key
            k = (f["check"], f["table"], f["level"])
            r = rows.setdefault(k, {"id": f["check"], "table": f["table"], "level": f["level"],
                                    "message": f["message"], "failed": 0, "keys": []})
            r["failed"] += 1
            if len(r["keys"]) < 20:
                r["keys"].append("|".join(map(str, f["key"])))
            continue
        checks += 1  # business partner and documents: one result per rule
        if f.get("not_run"):
            not_run.append({"id": f["id"], "table": f["table"], "reason": f["not_run"]})
        elif f["failed"]:
            rows[(f["id"], f["table"], "error")] = {"id": f["id"], "table": f["table"], "level": "error",
                                                    "message": f["message"], "failed": f["failed"],
                                                    "keys": list(f["keys"])[:20]}
    out = list(rows.values())
    return {"checks": checks or None, "errors": sum(r["failed"] for r in out if r["level"] == "error"),
            "warnings": sum(r["failed"] for r in out if r["level"] != "error"), "not_run": not_run,
            "findings": sorted(out, key=lambda r: (r["level"] != "error", r["table"], r["id"]))}


# ── load order ──────────────────────────────────────────────────────────────


def _entity_order(pack: dict) -> Optional[dict]:
    from api.services.migration import documents_move, finance_move, material_move, operations_move

    t = target_of(pack)
    if t == "sap_master_data":
        return mp.entity_order(pack)
    orders: dict[str, Callable[[], dict]] = {
        "sap_material": material_move.load_order, "sap_finance": lambda: finance_move.load_order(partners=True),
        "sap_documents": lambda: documents_move.load_order(prerequisites=True),
        "sap_operations": lambda: operations_move.load_order(external=True)}
    return orders[t]() if t in orders else None


def _owners() -> dict[str, list[tuple[str, str]]]:
    """{entity or external node: [(target, object key)]} over every target map of the registry."""
    out: dict[str, list[tuple[str, str]]] = {}
    for tgt, objs in OBJECTS.items():
        for k, o in objs.items():
            for e in o["entities"]:
                out.setdefault(e, []).append((tgt, k))
    for node, owner in EXTERNAL.items():
        out.setdefault(node, []).append(owner)
    return out


def object_order(pack: dict, loaded: Optional[set[str]] = None) -> Optional[dict]:
    """The pack's load order lifted to objects: {objects: [{target, key, name, slice, wave, prerequisites: [{objects:
    [target:key], entity, via}], missing}], entities: the entity order}. An object's wave is its earliest entity's;
    a prerequisite is met when any object carrying its entity is in ``loaded`` ("target:key"). None when the pack's
    target map has no registry."""
    got = _entity_order(pack)
    if got is None:
        return None
    loaded = loaded or set()
    owners = _owners()
    together = got.get("together") or {}
    wave = got["wave"]
    seen: dict[str, dict] = {}
    for node in got["order"]:
        for tgt, k in owners.get(node, []):
            ref = f"{tgt}:{k}"
            if ref not in seen:
                seen[ref] = {"ref": ref, "target": tgt, "key": k, "name": OBJECTS[tgt][k]["name"],
                             "slice": SLICE[tgt], "wave": wave.get(node, wave.get(together.get(node, ""), 0)),
                             "prerequisites": []}

    def owned(node: str) -> set[tuple[str, str]]:  # a node and the entities that load together with it
        return {o for n in [node, *[t for t, w in together.items() if w == node]] for o in owners.get(n, [])}

    for e in got["edges"]:
        if not e.get("required", True):
            continue
        before = {f"{t}:{k}" for t, k in owned(e["before"])}
        for tgt, k in sorted(owned(e["after"])):
            ref = f"{tgt}:{k}"
            needs = OBJECTS[tgt][k].get("needs")
            if not before or ref in before or ref not in seen or (needs and not before & set(needs)):
                continue
            pre = seen[ref]["prerequisites"]
            group = sorted(before)
            if all(p["objects"] != group for p in pre):
                pre.append({"objects": group, "names": [OBJECTS[g.split(":")[0]][g.split(":")[1]]["name"] for g in group],
                            "entity": e["before"], "via": e.get("via", "")})
    objs = sorted(seen.values(), key=lambda o: (o["wave"], o["slice"], o["key"]))
    for o in objs:
        o["missing"] = [p for p in o["prerequisites"] if not set(p["objects"]) & loaded]
    return {"target": target_of(pack), "objects": objs, "entities": got["order"], "loaded": sorted(loaded)}


# ── reconciliation ──────────────────────────────────────────────────────────

ROWS_SHOWN = 100


def _plan_part(name: str, kind: str, out: dict) -> dict:
    s = out["summary"]
    rows = [{"entity": r["module"], "key": r["record_key"], "found": r["found"], "diff": list(r["diff_fields"])}
            for r in out["records"] if r["found"] is False or r["diff_fields"]]
    return {"name": name, "kind": kind, "records": s["records"], "found": s["found"], "missing": s["missing"],
            "differ": s["records_with_diffs"], "unreadable": dict(s.get("unreadable_tables") or {}),
            "rows": rows[:ROWS_SHOWN], "notes": list(out["undo"]["notes"])}


def reconcile(pack: dict, conn: Any, rows: dict[str, list], release: str = "ecc6") -> Optional[dict]:
    """The slice's read-back of what the Cockpit's Execute created from ``rows`` (to_target's {entity: [(key,
    record, provenance)]}): {target, parts: [{name, kind, records, found, missing, differ, unreadable, rows, notes}],
    ok}. Finance: masters per record and the posting totals; documents: totals per type, organisation and
    currency; the other targets: masters per record. None for a target map with no registry."""
    from api.services.migration import documents_move, finance_move, operations_move
    from sap.ddic import get_dictionary

    t = target_of(pack)
    if t not in OBJECTS:
        return None
    d = get_dictionary(release)
    recs = {e: [r for _, r, _ in v] for e, v in rows.items()}
    parts: list[dict] = []
    if t == "sap_documents":
        got = documents_move.reconcile(rows, documents_move.read_back(conn, rows, release))
        lines = [{"entity": g["entity"], "key": g["group"], "found": bool(g["found"]), "diff": sorted(g["diff"])}
                 for g in got["groups"] if g["diff"] or not g["found"]]
        sent = sum(int(g["sent"].get("documents", 0)) for g in got["groups"])
        parts.append({"name": "documents_totals", "kind": "totals", "records": sent,
                      "found": sent - sum(got["missing"].values()), "missing": sum(got["missing"].values()),
                      "differ": len([g for g in got["groups"] if g["diff"]]), "unreadable": {},
                      "rows": lines[:ROWS_SHOWN], "notes": list(got["undo"]["notes"])})
    elif t == "sap_finance":
        parts.append(_plan_part("finance_masters", "masters", finance_move.reconcile_masters(conn, recs, d)))
        parts.append(_plan_part("finance_totals", "totals", finance_move.reconcile_totals(conn, recs)))
    elif t == "sap_operations":
        parts.append(_plan_part("operations_masters", "masters", operations_move.reconcile_masters(conn, recs, d)))
    else:
        ents = list(dict.fromkeys(e for o in OBJECTS[t].values() for e in o["entities"]))
        parts.append(_plan_part(f"{t}_masters", "masters",
                                finance_move.reconcile_masters(conn, recs, d, entities=ents, name=f"{t}_masters")))
    return {"target": t, "parts": parts,
            "ok": all(not p["missing"] and not p["differ"] and not p["unreadable"] for p in parts)}
