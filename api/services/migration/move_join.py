"""The join-up of the SAP move slices M1-M5 for the Cockpit load screen: one registry of the Migration Cockpit objects
per target map, and per pack its consistency checks, its cross-object load order and its read-back.

The slices ship their mapping as data (sap/dictionaries/mapping_packs: canonical_<model>.yaml, the source packs and
targets/<target>.yaml) and what is not a mapping in their own modules (material_move, finance_move, documents_move,
operations_move; the business partner's rules are the canonical model's, mapping_packs.consistency). This module
only routes to them:

- ``OBJECTS``: {target map: {object key: {name, entities, category?}}}, read from each target map's ``objects``
  (targets/sap_master_data.yaml, sap_material.yaml, sap_finance.yaml, sap_documents.yaml, sap_operations.yaml; each
  object cites [MO]: SAP, "Migration Objects for SAP S/4HANA", on-premise 1909, where its page was read).
  The entities are the target map's entities the object's staging tables pair with. Which entities belong to an
  object is read from those headers; the object ids and staging structures are the destination's
  (staging_load.discover), never named here. A ``category`` keeps only the rows of that document or task list type
  (a purchase order and a contract share EKKO): rows holding the field are kept by its value, rows of another entity
  of the object by the header's key. Business-partner-level rows (BUT000 and the rest) go with both the Customer and
  the Supplier object, as the Cockpit's objects carry them.
- ``restrict``: the prefill rows of one object only, so the template's pairing never puts one object's table on
  another object's staging table.
- ``findings``: the pack's consistency checks (the canonical model's ``hooks.consistency``) in the one finding
  contract of sap/dictionaries/migration/move_checks.yaml, next to the DDIC target rules.
- ``object_order``: the slice's load order (its ``load_order``, with the other slices' prerequisites) lifted from
  entities to objects, and the prerequisites an object is missing given the objects already loaded.
- ``reconcile``: the slice's read-back after the Cockpit's Execute (totals for finance and documents, per-record
  masters otherwise), in one shape.

Nothing here calls a system except ``reconcile``, which reads over the caller's RFC connection.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from api.services.migration import mapping_packs as mp

TARGETS = ("sap_master_data", "sap_material", "sap_finance", "sap_documents", "sap_operations")


def _registry() -> tuple[dict[str, dict[str, dict]], dict[str, str], dict[str, tuple[str, str]]]:
    """(OBJECTS, SLICE, EXTERNAL) from the target maps' ``slice`` and ``objects`` (targets/<target>.yaml)."""
    objs: dict[str, dict[str, dict]] = {}
    slices: dict[str, str] = {}
    external: dict[str, tuple[str, str]] = {}
    for t in TARGETS:
        tmap = mp._target_file(t)
        slices[t] = str(tmap["slice"])
        objs[t] = {k: {f: v for f, v in o.items() if f not in ("carries", "source")} for k, o in tmap["objects"].items()}
        for k, o in tmap["objects"].items():
            external.update({node: (t, k) for node in o.get("carries") or []})
    return objs, slices, external


OBJECTS, SLICE, EXTERNAL = _registry()
# OBJECTS: {target map: {object key: {name, entities, category?, needs?}}}
# SLICE: {target map: its move slice}; EXTERNAL: {another slice's load order node: (target, object key) carrying it}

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
    """The model's consistency hook (canonical_<model>.yaml ``hooks.consistency``): (canonical, params, config)."""
    try:
        ref = (mp.canonical(model).get("hooks") or {}).get("consistency")
    except OSError:  # a tenant pack naming a model Meridian does not ship
        return None
    return mp.hook(ref) if ref else None


def findings(pack: dict, c: mp.Canonical, config: Optional[dict[str, list[dict]]] = None) -> Optional[dict]:
    """The pack's consistency checks on its canonical model in the one finding contract (move_checks.shape): every
    finding with its severity, DAMA dimension, why it matters, fix, rule authority, source, all its failing keys and
    its pass rate over the rows checked. None for a model with no consistency hook."""
    from api.services.migration import move_checks

    model = mp.model_of(pack)
    run = _consistency(model)
    if run is None:
        return None
    params = dict(pack.get("parameters") or {})
    return move_checks.shape(model, c, run(c, params, config or {}), params, config or {})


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


def via_id(pack: dict, edge: dict) -> str:
    """The stable id the interface translates a load order edge's ``via`` by (frontend/lib/v2/i18n/move):
    ``via.<target map>.<after>.<before>``."""
    return f"via.{target_of(pack)}.{edge['after']}.{edge['before']}"


def object_order(pack: dict, loaded: Optional[set[str]] = None) -> Optional[dict]:
    """The pack's load order lifted to objects: {objects: [{target, key, name, slice, wave, prerequisites: [{objects:
    [target:key], entity, via, via_id}], missing}], entities: the entity order}. An object's wave is its earliest entity's;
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
                            "entity": e["before"], "via": e.get("via", ""), "via_id": via_id(pack, e)})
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
