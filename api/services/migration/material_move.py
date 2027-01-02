"""Moving the material master (slice M2): load order and cross-view checks over the canonical material model.

The mapping itself is data: sap/dictionaries/mapping_packs/canonical_material.yaml (the model), sap_material.yaml
(ECC or S/4 on-premise source to the model) and targets/sap_material.yaml (the model to the material master's DDIC
tables, which the Migration Cockpit staging load, the Cockpit template and BAPI_MATERIAL_SAVEDATA take:
staging_load, cockpit_templates, sap.bapi_create.material_calls). This module adds what is not a mapping:

- ``load_order``: the order of the target entities from the target map's ``load_order`` edges
  (load_plan.derived_order), the ``together`` entities in the wave of the one they load with (descriptions and units
  with the basic data), and on request the EWM Warehouse product after the plant data (ewm_load OBJECTS, [MG] 6.5:
  the material is its prerequisite).
- ``consistency``: the cross-view checks a load needs and no single-table rule sees: a view row without its
  material, a storage location or valuation area without its plant, a delivering plant the material is not in, a
  unit set without the base unit at 1/1, an EAN of a unit the material lacks, a characteristic value without a
  class assignment of its class type, a material without a description or without the header fields a create
  needs. Run on the canonical model before the target rows are made; findings name keys, never values beyond them.

S/4HANA Cloud (API_PRODUCT_SRV): no target map is shipped. No $metadata of the service is stored with Meridian and
SAP's published API reference could not be read for this slice, so no entity or property name of it is written here
(a documented gap). A project pack with ``target: s4hana_cloud`` and its own ``targets`` over these canonical tables
is validated against the destination's stored service documents (mapping_packs.validate, sap.s4_catalogue).
"""
from __future__ import annotations

from typing import Any, Optional

import pandas as pd

from api.services.migration import mapping_packs as mp
from api.services.migration.load_plan import derived_order

TARGET = "sap_material"
EWM_PRODUCT = "ewm:warehouse_product"
# Written gaps: what Meridian cannot name from a verifiable source, so does not ship (this module's docstring).
GAPS = {
    "s4hana_cloud": "S/4HANA Cloud (API_PRODUCT_SRV): no $metadata of the service is stored with Meridian, so no "
                    "entity or property is named. A project pack with target s4hana_cloud over the destination's "
                    "stored service documents closes it.",
    "ewm_warehouse_product": "The EWM Warehouse product's fields are not in Meridian's DDIC bundle: its layout comes "
                             "from the project's Cockpit template (ewm_load).",
}
_CHILDREN = ("material_description", "material_uom", "material_ean", "material_text", "material_plant",
             "material_storage", "material_warehouse", "material_sales", "material_tax", "material_valuation",
             "material_class", "material_characteristic")


def load_order(ewm: bool = False) -> dict:
    """{order, wave, edges, together, ...} of the target map's entities; with ``ewm`` the EWM Warehouse product too."""
    tmap = mp._target_file(TARGET)
    together: dict[str, str] = dict(tmap.get("together") or {})
    nodes = [e for e in tmap["entities"] if e not in together]
    edges = [{"before": together.get(e["before"], e["before"]), "after": together.get(e["after"], e["after"]),
              "via": e.get("reason", ""), "required": e.get("required", True)} for e in tmap.get("load_order") or []]
    if ewm:
        from api.services.migration.ewm_load import OBJECTS

        nodes.append(EWM_PRODUCT)
        edges.append({"before": "MARC", "after": EWM_PRODUCT, "required": True,
                      "via": f"{OBJECTS['warehouse_product']['name']} needs the Material "
                             f"({OBJECTS['warehouse_product']['source']})"})
    got = derived_order(nodes, edges)
    wave = dict(got["wave"])
    for e, with_ in together.items():
        wave[e] = wave[with_]
    order = [x for e in got["order"] for x in [e, *[t for t, w in together.items() if w == e]]]
    return {**got, "order": order, "wave": wave, "together": together}


def _keys(df: Optional[pd.DataFrame], cols: list[str]) -> set[tuple]:
    if df is None or not len(df):
        return set()
    return set(map(tuple, df[cols].astype(str).values.tolist()))


def _finding(check: str, table: str, key: tuple, message: str, level: str = "error",
             vars: Optional[dict[str, str]] = None) -> dict:
    """One failing key; ``vars`` are the values a message built from them holds (its placeholders in the catalogue)."""
    return {"check": check, "level": level, "table": table, "key": list(key), "message": message,
            **({"vars": vars} if vars else {})}


def consistency(c: mp.Canonical, params: Optional[dict[str, Any]] = None,
                config: Optional[dict[str, list[dict]]] = None) -> list[dict]:
    """Cross-view findings over a canonical material model (see the module docstring). ``params``:
    ``valuation_level`` "plant" when the destination values at plant level (T001K: valuation area = plant), so a
    valuation area must be a plant of the material; otherwise that check is left out. ``config`` is not read: it
    keeps the one hook signature (canonical, params, config) of every model's consistency."""
    params = params or {}
    d = c.data
    out: list[dict] = []
    mats = _keys(d.get("material"), ["material"])
    for t in _CHILDREN:
        df = d.get(t)
        if df is None or not len(df):
            continue
        for k in sorted(_keys(df, ["material"]) - mats):
            out.append(_finding("view_without_material", t, k, "a row of a material the basic data does not hold"))
    plants = _keys(d.get("material_plant"), ["material", "plant"])
    for k in sorted(_keys(d.get("material_storage"), ["material", "plant"]) - plants):
        out.append(_finding("storage_without_plant", "material_storage", k,
                            "a storage location of a plant the material is not in"))
    if str(params.get("valuation_level", "")) == "plant":
        for k in sorted(_keys(d.get("material_valuation"), ["material", "valuation_area"]) - plants):
            out.append(_finding("valuation_without_plant", "material_valuation", k,
                                "valuation at plant level: the valuation area is not a plant of the material"))
    sales = d.get("material_sales")
    if sales is not None and len(sales):
        dw = sales[sales["delivering_plant"] != ""]
        for k in sorted(_keys(dw, ["material", "delivering_plant"]) - plants):
            out.append(_finding("delivering_plant_not_extended", "material_sales", k,
                                "the delivering plant is not a plant of the material"))
    mat = d.get("material")
    uom = d.get("material_uom")
    units = _keys(uom, ["material", "unit"])
    if mat is not None and len(mat):
        base = {(r["material"], r["base_unit"]) for _, r in mat.iterrows() if r["base_unit"]}
        with_units = {m for m, _ in units}
        for k in sorted(b for b in base if b[0] in with_units and b not in units):
            out.append(_finding("base_unit_missing", "material_uom", k,
                                "the units of measure do not include the base unit"))
        if uom is not None and len(uom):
            for _, r in uom.iterrows():
                n, dn = _num(r["numerator"]), _num(r["denominator"])
                if (r["material"], r["unit"]) in base:
                    if (r["numerator"] or r["denominator"]) and n != dn:
                        out.append(_finding("base_unit_not_one", "material_uom", (r["material"], r["unit"]),
                                            "the base unit converts at other than 1/1"))
                elif not (n > 0 and dn > 0):
                    out.append(_finding("conversion_missing", "material_uom", (r["material"], r["unit"]),
                                        "an alternative unit without a positive numerator and denominator"))
        descr = _keys(d.get("material_description"), ["material"])
        for _, r in mat.iterrows():
            k = (r["material"],)
            missing = [f for f in ("material_type", "industry_sector", "base_unit") if not r[f]]
            if missing:
                out.append(_finding("header_incomplete", "material", k, f"needed to create: {', '.join(missing)}",
                                   vars={"fields": ", ".join(missing)}))
            if k not in descr:
                out.append(_finding("no_description", "material", k, "a material without a description"))
        base_units = {(m, u) for m, u in base}
        for k in sorted(_keys(d.get("material_ean"), ["material", "unit"]) - units - base_units):
            out.append(_finding("ean_unit_missing", "material_ean", k, "an EAN of a unit the material does not have"))
        pl = d.get("material_plant")
        if pl is not None and len(pl):
            flag = dict(zip(mat["material"], mat["batch_managed"]))
            for _, r in pl.iterrows():
                if r["batch_managed"] and flag.get(r["material"]) and r["batch_managed"] != flag[r["material"]]:
                    out.append(_finding("batch_flag_differs", "material_plant", (r["material"], r["plant"]),
                                        "batch management differs between client and plant level: the destination's "
                                        "batch level (TCUCH) decides which one holds", level="warning"))
    assigned = _keys(d.get("material_class"), ["material", "class_type"])
    for k in sorted(_keys(d.get("material_characteristic"), ["material", "class_type"]) - assigned):
        out.append(_finding("value_without_class", "material_characteristic", k,
                            "a characteristic value without a class assignment of that class type"))
    return out


def _num(v: Any) -> float:
    try:
        return float(str(v).strip() or "nan")
    except ValueError:
        return float("nan")
