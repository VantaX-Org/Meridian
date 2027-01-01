"""Moving open purchasing and sales documents and their pricing and sourcing master data (slice M4).

The mapping itself is data: sap/dictionaries/mapping_packs/canonical_documents.yaml (the model), sap_documents.yaml
(ECC or S/4 on-premise source to the model) and targets/sap_documents.yaml (the model to the documents' DDIC tables,
which the Migration Cockpit staging load and the Cockpit template take: staging_load, cockpit_templates). This module
adds what is not a mapping:

- ``open_documents``: which documents are still open and by how much, over several tables, the SAP way (the rules and
  their DDIC fields are in canonical_documents.yaml's header): schedule line open = EKET.MENGE - EKET.WEMNG, sales
  item open = VBAP.KWMENG - the LIPS.LFIMG delivered against it, contract open target = target quantity - released
  (EKAB, or the sales items that reference it), validity against the cutover date. Closed rows and the rows that hang
  off them are dropped and counted. An open order carries the quantity still to deliver; a received but not invoiced
  quantity is a GR/IR balance (finance, slice M3), not an open order, and is only counted here.
- ``consistency``: the model's structural rules (mapping_packs.consistency) plus what needs arithmetic or another
  model: a reference to a supplier, customer or material that neither the move's own business partner and material
  loads (slices M1, M2) nor the destination holds, an open order item at zero, schedule lines that do not add up to
  their item, a schedule line without a date, a contract, condition or source list entry that ended before the cutover.
- ``load_order``: the business partner (M1) and material (M2) orders, then these entities, one derived order
  (load_plan.derived_order), with the ``together`` entities in the wave of the one they load with.
- ``undo_plan`` and ``reconcile``: documents are created by the Cockpit's Execute, a step in SAP. Meridian fills the
  staging tables only and has no remote-enabled reversal of that (sap_reconcile.STAGING), so nothing is undone from
  here: the plan names, per record, the field SAP itself closes it with (a task in SAP). The reconciliation reads the
  destination's tables back and compares counts and open values per document type, organisation and currency.

S/4HANA Cloud: no target map is shipped. The released APIs for these documents (purchase order, sales order,
purchasing info record, pricing conditions) have no $metadata stored with Meridian and SAP's API reference could not be
read offline for this slice, so no entity or property of them is named (a written gap, as targets/s4hana_cloud.yaml
and api_business_partner.yaml). A project pack with ``target: s4hana_cloud`` and its own ``targets`` over these
canonical tables is validated against the destination's stored service documents (sap.s4_catalogue).
"""
from __future__ import annotations

import datetime as _dt
from collections import Counter
from typing import Any, Optional

import pandas as pd

from api.services.migration import mapping_packs as mp
from api.services.migration.load_plan import derived_order
from api.services.migration.sap_reconcile import SAMPLE_CAP, STAGING

TARGET = "sap_documents"
MODEL = "documents"
PRE = ("sap_master_data", "sap_material")  # slices M1 and M2: their entities load first

# SAP's migration objects for this data, by the names SAP Help Portal "Migration Objects for SAP S/4HANA"
# (on-premise) gives them; not re-read offline for this slice. Object ids and staging structures are the
# destination's, read by staging_load.discover; the entities are the ones the object's staging tables pair with.
OBJECTS: dict[str, dict[str, Any]] = {
    "info_record": {"name": "Purchasing info record (with conditions)", "entities": ["EINA", "EINE", "KONH", "KONP",
                                                                                     "A017", "A018"]},
    "source_list": {"name": "Source list", "entities": ["EORD"]},
    "purchase_contract": {"name": "Purchase contract", "entities": ["EKKO", "EKPO", "EKKN"], "category": "K"},
    "scheduling_agreement": {"name": "Scheduling agreement", "entities": ["EKKO", "EKPO", "EKET", "EKKN"],
                             "category": "L"},
    "purchase_order": {"name": "Purchase order (only open PO)", "entities": ["EKKO", "EKPO", "EKET", "EKKN"],
                       "category": "F"},
    "pricing_condition": {"name": "Pricing condition (general)", "entities": ["KONH", "KONP", "A004", "A005", "A016",
                                                                              "A304", "A305"]},
    "customer_material": {"name": "Customer-material info record", "entities": ["KNMT"]},
    "sales_order": {"name": "Sales order (only open SO)", "entities": ["VBAK", "VBKD", "VBAP", "VBEP", "VBPA"],
                    "category": "C"},
    "sales_contract": {"name": "Sales contract", "entities": ["VBAK", "VBKD", "VBAP", "VBPA"], "category": "G"},
}

# Written gaps: what Meridian cannot name from a verifiable source, so does not ship (this module's docstring).
GAPS = {
    "s4hana_cloud": "S/4HANA Cloud (purchase order, sales order, purchasing info record, pricing condition APIs): no "
                    "$metadata is stored with Meridian, so no entity or property is named. A project pack with target "
                    "s4hana_cloud over the destination's stored service documents closes it.",
    "history": "Delivered and invoiced quantities stay in the source: history is not migrated by an open-item object; "
               "a received but not invoiced quantity is a GR/IR balance (finance), only counted here.",
}

# the field SAP closes a created record with (DDIC bundle names; data element in brackets); Meridian sends none of them
CLOSE: dict[str, str] = {
    "EKKO": "the deletion indicator of each item (EKPO.LOEKZ, ELOEK)",
    "EKPO": "the item's deletion indicator (EKPO.LOEKZ, ELOEK)",
    "VBAK": "a reason for rejection on each item (VBAP.ABGRU, one of the destination's own TVAG reasons)",
    "VBAP": "a reason for rejection (VBAP.ABGRU, one of the destination's own TVAG reasons)",
    "KONH": "the condition item's deletion indicator (KONP.LOEVM_KO)",
    "KONP": "the condition item's deletion indicator (KONP.LOEVM_KO)",
    "EINA": "the info record's deletion flag (EINA.LOEKZ, ILOEA)",
    "EINE": "the purchasing organisation data's deletion flag (EINE.LOEKZ, ILOEE)",
    "EORD": "the source list entry's block (EORD.NOTKZ, ORDSP) or its validity end (EORD.BDATU)",
}
CLOSE_NOTE = ("No remote-enabled change of these fields is wired in Meridian for documents (bapi_writeback.OBJECTS "
              "holds none): closing a record is a task in SAP, with the field named per record.")
NOT_CLOSABLE = "SAP closes this with its header or item (the rows the close names), not on its own."

# the reconciliation's grouping per header entity: (document type, organisation, currency) and its item entity
GROUPS: dict[str, dict[str, Any]] = {
    "EKKO": {"key": "EBELN", "by": ["BSART", "EKORG", "WAERS"], "items": "EKPO", "qty": "MENGE", "price": "NETPR",
             "per": "PEINH"},
    "VBAK": {"key": "VBELN", "by": ["AUART", "VKORG", "WAERK"], "items": "VBAP", "qty": "KWMENG", "price": "NETPR",
             "per": "KPEIN"},
    "KONH": {"key": "KNUMH", "by": ["KSCHL", "KAPPL"]},
    "EINE": {"key": "INFNR", "by": ["EKORG", "WAERS"]},
    "EINA": {"key": "INFNR", "by": []},
    "EORD": {"key": "MATNR", "by": ["WERKS"]},
    "KNMT": {"key": "KUNNR", "by": ["VKORG", "VTWEG"]},
}


def _num(v: Any) -> float:
    s = str("" if v is None else v).strip().replace(",", "")
    if s.endswith("-"):
        s = "-" + s[:-1]
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def _fmt(x: float) -> str:
    return f"{round(x, 3):.3f}".rstrip("0").rstrip(".") if x else "0"


def _cutover(params: Optional[dict]) -> str:
    return str((params or {}).get("cutover_date") or "") or _dt.date.today().isoformat()


def _k(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    return df[cols].astype(str).agg("|".join, axis=1) if len(df) else pd.Series([], dtype=object)


def _sum(df: Optional[pd.DataFrame], cols: list[str], val: str, sign: Optional[pd.Series] = None) -> dict[str, float]:
    if df is None or not len(df):
        return {}
    v = df[val].map(_num) * (sign if sign is not None else 1)
    return v.groupby(_k(df, cols)).sum().to_dict()


def _keep(c: mp.Canonical, table: str, mask: pd.Series, report: dict) -> None:
    df = c.data.get(table)
    if df is None:
        return
    report[table] = {"rows": len(df), "kept": int(mask.sum())}
    c.data[table] = df[mask].reset_index(drop=True)
    c.prov[table] = c.prov[table][mask.values].reset_index(drop=True)


def _set(c: mp.Canonical, table: str, col: str, values: pd.Series) -> None:
    c.data[table][col] = values.values
    c.prov[table][col] = [f"{mp.DERIVED}:documents_move.open" if v != "" else "" for v in values]


def _load_target(c: mp.Canonical, table: str, ref: str, ref_item: str) -> None:
    """load_target_quantity of the kept contract items: the open target quantity plus the open quantity of the kept
    items that release against them (they are created in the destination with the reference and release again)."""
    it = c.data[table]
    rel = it[it[ref] != ""]
    again = _sum(rel, [ref, ref_item], "open_quantity")
    _set(c, table, "load_target_quantity", pd.Series(
        [_fmt(_num(o) + again.get(k, 0.0)) if o != "" else ""
         for k, o in zip(_k(it, ["document", "item"]), it["open_target_quantity"])], dtype=object))


def open_documents(c: mp.Canonical, params: Optional[dict] = None) -> dict:
    """Derive the open quantities and drop what is not open (module docstring), in place. ``params``: the pack's
    parameters (``cutover_date`` ISO, blank is today). Returns {table: {rows, kept}, cutover_date,
    received_not_invoiced: item count}."""
    cut = _cutover(params)
    rep: dict[str, Any] = {"cutover_date": cut}
    for t in c.model:
        c.frame(t)
    d = c.data
    live = lambda df, col: (df[col] == "") | (df[col] >= cut)  # noqa: E731 - validity end not before cutover

    # ── purchasing ──
    hdr, it, sl = d["purchase_document"], d["purchase_item"], d["purchase_schedule_line"]
    cat = dict(zip(hdr["document"], hdr["category"]))
    ikey = _k(it, ["document", "item"])
    sl_open = (sl["quantity"].map(_num) - sl["received_quantity"].map(_num)).clip(lower=0)
    _set(c, "purchase_schedule_line", "open_quantity", sl_open.map(_fmt))
    delivered = _sum(sl, ["document", "item"], "received_quantity")
    sl_sum = sl_open.groupby(_k(sl, ["document", "item"])).sum().to_dict() if len(sl) else {}
    hist = d["purchase_history"]
    sign = hist["debit_credit"].map(lambda s: -1 if s == "H" else 1) if len(hist) else None
    invoiced = _sum(hist, ["document", "item"], "quantity", sign)
    released = _sum(d["contract_release"], ["contract", "contract_item"], "quantity")
    qty = it["quantity"].map(_num)
    opn = pd.Series([sl_sum[k] if k in sl_sum else max(q - delivered.get(k, 0.0), 0.0) for k, q in zip(ikey, qty)],
                    index=it.index, dtype=float)
    tgt = it["target_quantity"].map(_num)
    otgt = pd.Series([max(t - released.get(k, 0.0), 0.0) for k, t in zip(ikey, tgt)], index=it.index, dtype=float)
    icat = it["document"].map(cat).fillna("")
    contract = icat == "K"
    _set(c, "purchase_item", "delivered_quantity", pd.Series([_fmt(delivered.get(k, 0.0)) for k in ikey]))
    _set(c, "purchase_item", "invoiced_quantity", pd.Series([_fmt(invoiced.get(k, 0.0)) for k in ikey]))
    _set(c, "purchase_item", "released_quantity", pd.Series([_fmt(released.get(k, 0.0)) if x else ""
                                                             for k, x in zip(ikey, contract)]))
    _set(c, "purchase_item", "open_quantity", pd.Series([_fmt(o) if not x else "" for o, x in zip(opn, contract)]))
    _set(c, "purchase_item", "open_target_quantity", pd.Series([_fmt(o) if x and t else ""
                                                                for o, x, t in zip(otgt, contract, tgt)]))
    per = it["price_unit"].map(_num).replace(0, 1)
    val = (otgt.where(contract, opn) * it["net_price"].map(_num) / per)
    _set(c, "purchase_item", "open_value", val.map(_fmt))
    rep["received_not_invoiced"] = int(sum(1 for k in ikey if delivered.get(k, 0.0) > invoiced.get(k, 0.0)))
    hvalid = hdr[live(hdr, "valid_to")]["document"] if len(hdr) else pd.Series([], dtype=object)
    in_force = it["document"].isin(set(hvalid))
    keep_it = in_force & it["document"].isin(set(hdr["document"])) & (
        (contract & ((tgt == 0) | (otgt > 0))) | (~contract & (it["delivery_complete"] != "true") & (opn > 0)))
    _keep(c, "purchase_item", keep_it, rep)
    _load_target(c, "purchase_item", "contract", "contract_item")
    kept = set(_k(d["purchase_item"], ["document", "item"]))
    sl = d["purchase_schedule_line"]
    _keep(c, "purchase_schedule_line", _k(sl, ["document", "item"]).isin(kept) & (sl["open_quantity"].map(_num) > 0)
          if len(sl) else pd.Series([], dtype=bool), rep)
    aa = d["purchase_account_assignment"]
    _keep(c, "purchase_account_assignment", _k(aa, ["document", "item"]).isin(kept) if len(aa)
          else pd.Series([], dtype=bool), rep)
    _keep(c, "purchase_document", hdr["document"].isin(set(d["purchase_item"]["document"])), rep)

    # ── sales ──
    sh, si, ss = d["sales_document"], d["sales_item"], d["sales_schedule_line"]
    scat = dict(zip(sh["document"], sh["category"]))
    skey = _k(si, ["document", "item"])
    lips = d["delivery_item"]
    sdel = _sum(lips, ["reference_document", "reference_item"], "quantity")
    srel = _sum(si[si["reference_document"] != ""], ["reference_document", "reference_item"], "quantity")
    sq, st = si["quantity"].map(_num), si["target_quantity"].map(_num)
    sopen = pd.Series([max(q - sdel.get(k, 0.0), 0.0) for k, q in zip(skey, sq)], index=si.index, dtype=float)
    sotgt = pd.Series([max(t - srel.get(k, 0.0), 0.0) for k, t in zip(skey, st)], index=si.index, dtype=float)
    scontract = si["document"].map(scat).fillna("") == "G"
    _set(c, "sales_item", "delivered_quantity", pd.Series([_fmt(sdel.get(k, 0.0)) for k in skey]))
    _set(c, "sales_item", "released_quantity", pd.Series([_fmt(srel.get(k, 0.0)) if x else ""
                                                          for k, x in zip(skey, scontract)]))
    _set(c, "sales_item", "open_quantity", pd.Series([_fmt(o) if not x else "" for o, x in zip(sopen, scontract)]))
    _set(c, "sales_item", "open_target_quantity", pd.Series([_fmt(o) if x and t else ""
                                                             for o, x, t in zip(sotgt, scontract, st)]))
    sper = si["pricing_unit"].map(_num).replace(0, 1)
    _set(c, "sales_item", "open_value", (sotgt.where(scontract, sopen) * si["net_price"].map(_num) / sper).map(_fmt))
    # ponytail: VBEP holds no delivered quantity, so the item's deliveries are taken off its lines in date order;
    # lines of a confirmation split (WMENG 0) carry nothing, the destination re-confirms the open quantity
    left = {k: sdel.get(k, 0.0) for k in skey}
    ss_open = pd.Series("", index=ss.index, dtype=object)
    for i in ss.sort_values(["document", "item", "date", "schedule_line"], kind="stable").index:
        k = f"{ss.at[i, 'document']}|{ss.at[i, 'item']}"
        q = _num(ss.at[i, "quantity"])
        take = min(q, left.get(k, 0.0))
        left[k] = left.get(k, 0.0) - take
        ss_open[i] = _fmt(q - take)
    _set(c, "sales_schedule_line", "open_quantity", ss_open)
    svalid = set(sh[live(sh, "valid_to")]["document"]) if len(sh) else set()
    done = si["overall_status"] == "C"  # domain STATV C: completely processed (ECC; blank on an S/4 source)
    keep_si = si["document"].isin(svalid) & (si["rejection_reason"] == "") & ~done & (
        (scontract & ((st == 0) | (sotgt > 0))) | (~scontract & (sopen > 0)))
    _keep(c, "sales_item", keep_si, rep)
    _load_target(c, "sales_item", "reference_document", "reference_item")
    skept = set(_k(d["sales_item"], ["document", "item"]))
    ss = d["sales_schedule_line"]
    _keep(c, "sales_schedule_line", _k(ss, ["document", "item"]).isin(skept) & (ss["open_quantity"].map(_num) > 0)
          if len(ss) else pd.Series([], dtype=bool), rep)
    _keep(c, "sales_document", sh["document"].isin(set(d["sales_item"]["document"])), rep)
    sp = d["sales_partner"]
    docs = set(d["sales_document"]["document"])
    _keep(c, "sales_partner", (sp["document"].isin(docs) & ((sp["item"].map(_num) == 0) | _k(sp, ["document", "item"])
                                                             .isin(skept))) if len(sp) else pd.Series([], dtype=bool),
          rep)

    # ── conditions and source lists ──
    cr = d["condition_record"]
    _keep(c, "condition_record", live(cr, "valid_to") & cr["condition_record"].isin(
        set(d["condition_item"]["condition_record"])) if len(cr) else pd.Series([], dtype=bool), rep)
    ci = d["condition_item"]
    _keep(c, "condition_item", ci["condition_record"].isin(set(d["condition_record"]["condition_record"]))
          if len(ci) else pd.Series([], dtype=bool), rep)
    sl2 = d["source_list"]
    _keep(c, "source_list", live(sl2, "valid_to") if len(sl2) else pd.Series([], dtype=bool), rep)
    return rep


# ── consistency ──────────────────────────────────────────────────────────────


def known_keys(*models: mp.Canonical) -> dict[str, set[str]]:
    """{model.table.field: values} of the key fields the documents model references, from the move's own canonical
    business partner and material models (slices M1, M2). A destination's read-back adds its own sets the same way."""
    refs = set((mp.canonical(MODEL).get("references") or {}).values())
    out: dict[str, set[str]] = {}
    for m in models:
        for ref in refs:
            model, table, field = ref.split(".")
            df = m.data.get(table)
            if model == m.name and df is not None and field in df.columns:
                out.setdefault(ref, set()).update(v for v in df[field] if v)
    return out


def _result(rid: str, table: str, message: str, df: pd.DataFrame, bad: pd.Series) -> dict:
    keys = mp.canonical(MODEL)["tables"][table]["keys"]
    rows = df[bad] if len(df) else df
    return {"id": rid, "table": table, "message": message, "checked": len(df), "failed": len(rows),
            "keys": ["|".join(r) for r in rows[keys].astype(str).drop_duplicates().values.tolist()[:20]]}


def consistency(c: mp.Canonical, known: Optional[dict[str, set[str]]] = None,
                config: Optional[dict[str, list[dict]]] = None, params: Optional[dict] = None) -> list[dict]:
    """The model's structural rules (mapping_packs.consistency) and the checks of the module docstring, in the same
    shape ([{id, table, message, checked, failed, keys}]). ``known``: known_keys of the move's other models, merged
    with what the destination holds; a reference whose model is in neither is not run (``not_run``)."""
    out = mp.consistency(c, config)
    known = known or {}
    d = {t: c.frame(t) for t in c.model}
    for ref, target in (mp.canonical(MODEL).get("references") or {}).items():
        table, field = ref.split(".")
        rid = f"DOC-REF-{table}-{field}".upper().replace("_", "-")
        msg = f"{table}.{field} names a {target.split('.')[1].replace('_', ' ')} neither the move nor the destination holds"
        if target not in known:
            out.append({"id": rid, "table": table, "message": msg, "checked": 0, "failed": 0, "keys": [],
                        "not_run": f"no {target} keys given (the move's own load or the destination's read-back)"})
            continue
        df = d[table]
        out.append(_result(rid, table, msg, df, (df[field] != "") & ~df[field].isin(known[target])
                           if len(df) else pd.Series([], dtype=bool)))
    cut = _cutover(params)
    pi, ph = d["purchase_item"], d["purchase_document"]
    pcat = pi["document"].map(dict(zip(ph["document"], ph["category"]))).fillna("")
    out.append(_result("DOC-PO-OPEN-QTY", "purchase_item", "An order or scheduling agreement item with nothing open",
                       pi, (pcat != "K") & (pi["open_quantity"].map(_num) <= 0)))
    si, sh = d["sales_item"], d["sales_document"]
    scat = si["document"].map(dict(zip(sh["document"], sh["category"]))).fillna("")
    out.append(_result("DOC-SO-OPEN-QTY", "sales_item", "A sales order item with nothing open", si,
                       (scat != "G") & (si["open_quantity"].map(_num) <= 0)))
    for rid, items, lines in (("DOC-PO-SCHEDULE-SUM", "purchase_item", "purchase_schedule_line"),
                              ("DOC-SO-SCHEDULE-SUM", "sales_item", "sales_schedule_line")):
        it, ln = d[items], d[lines]
        s = _sum(ln, ["document", "item"], "open_quantity")
        ik = _k(it, ["document", "item"])
        bad = pd.Series([k in s and o != "" and abs(s[k] - _num(o)) > 1e-6 for k, o in zip(ik, it["open_quantity"])],
                        index=it.index, dtype=bool)
        out.append(_result(rid, items, "The open quantities of the schedule lines do not add up to the item's", it,
                           bad))
    for rid, table, col in (("DOC-PO-SCHEDULE-DATE", "purchase_schedule_line", "delivery_date"),
                            ("DOC-SO-SCHEDULE-DATE", "sales_schedule_line", "date")):
        df = d[table]
        out.append(_result(rid, table, "A schedule line without a date", df, df[col] == ""))
    for rid, table in (("DOC-PO-EXPIRED", "purchase_document"), ("DOC-SO-EXPIRED", "sales_document"),
                       ("DOC-COND-EXPIRED", "condition_record"), ("DOC-SOURCE-EXPIRED", "source_list")):
        df = d[table]
        out.append(_result(rid, table, f"Ended before the cutover date {cut}", df,
                           (df["valid_to"] != "") & (df["valid_to"] < cut)))
    return out


# ── load order ───────────────────────────────────────────────────────────────


def _graph(name: str) -> tuple[list[str], list[dict], dict[str, str]]:
    tmap = mp._target_file(name)
    together: dict[str, str] = dict(tmap.get("together") or {})
    nodes = [s.get("entity", n) for n, s in tmap["entities"].items()]
    nodes = [n for n in dict.fromkeys(nodes) if n not in together]
    edges = [{"before": together.get(e["before"], e["before"]), "after": together.get(e["after"], e["after"]),
              "via": f"{name}: {e.get('reason', '')}", "required": e.get("required", True)}
             for e in tmap.get("load_order") or []]
    return nodes, edges, together


# after the business partner and material loads: which of their entities each document entity needs
_AFTER = [("LFA1", "EINA"), ("MARA", "EINA"), ("MARC", "EINE"), ("LFM1", "EINE"), ("MARC", "EORD"), ("LFA1", "EORD"),
          ("KNVV", "KNMT"), ("MVKE", "KNMT"), ("LFM1", "EKKO"), ("LFB1", "EKKO"), ("MARC", "EKPO"), ("KNVV", "VBAK"),
          ("KNB1", "VBAK"), ("MVKE", "VBAP"), ("MARC", "VBAP"), ("MVKE", "KONH"), ("KNVV", "KONH")]


def load_order(prerequisites: bool = True) -> dict:
    """{order, wave, edges, together, ...}: with ``prerequisites`` the business partner (targets/sap_master_data.yaml)
    and material (targets/sap_material.yaml) entities first, then the documents' own, one derived order."""
    nodes, edges, together = _graph(TARGET)
    if prerequisites:
        for name in PRE:
            n, e, t = _graph(name)
            nodes, edges, together = [*n, *nodes], [*e, *edges], {**t, **together}
        edges += [{"before": b, "after": a, "via": "a document names the master record", "required": True}
                  for b, a in _AFTER]
    got = derived_order(nodes, edges)
    wave = dict(got["wave"])
    for ent, with_ in together.items():
        if with_ in wave:
            wave[ent] = wave[with_]
    order = [x for n in got["order"] for x in [n, *[t for t, w in together.items() if w == n]]]
    return {**got, "order": order, "wave": wave, "together": together}


# ── apply ────────────────────────────────────────────────────────────────────


def apply(pack: dict, sources: dict[str, pd.DataFrame], cat: Optional[dict] = None,
          config: Optional[dict[str, list[dict]]] = None, known: Optional[dict[str, set[str]]] = None,
          templates: Optional[dict[str, pd.DataFrame]] = None) -> dict:
    """mapping_packs.apply (which keeps open documents only: to_canonical runs open_documents for this model) with
    the report's ``consistency``."""
    res = mp.apply(pack, sources, cat, templates, config)
    res["report"]["consistency"] = consistency(res["canonical"], known, config, pack.get("parameters"))
    return res


# ── undo and reconciliation ──────────────────────────────────────────────────


def undo_plan(rows: dict[str, list]) -> dict:
    """What a load of these rows leaves: nothing Meridian can reverse (sap_reconcile.STAGING), and per record the
    field SAP closes it with. {items: [], not_undoable: [{reason, keys, count}], close: [{entity, close, keys, count}],
    notes}."""
    stuck: list[str] = []
    close: list[dict] = []
    for ent, recs in rows.items():
        keys = [f"{ent}#{k}" for k, _, _ in recs]
        stuck += keys
        close.append({"entity": ent, "close": CLOSE.get(ent, NOT_CLOSABLE), "keys": keys[:SAMPLE_CAP],
                      "count": len(keys)})
    return {"items": [], "not_undoable": [{"reason": STAGING, "keys": stuck[:SAMPLE_CAP], "count": len(stuck)}]
            if stuck else [], "close": close, "notes": [CLOSE_NOTE]}


def _totals(frames: dict[str, pd.DataFrame]) -> dict[str, dict[str, dict[str, float]]]:
    """{header entity: {"type|org|currency": {documents, items, open_quantity, open_value}}}."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for ent, g in GROUPS.items():
        h = frames.get(ent)
        if h is None or not len(h):
            continue
        h = h.astype(str).fillna("")
        by = [b for b in g["by"] if b in h.columns]
        grp = h[by].agg("|".join, axis=1) if by else pd.Series("", index=h.index)
        cnt = Counter(grp)
        res = {k: {"documents": float(n), "items": 0.0, "open_quantity": 0.0, "open_value": 0.0} for k, n in cnt.items()}
        items = frames.get(g.get("items", ""))
        if items is not None and len(items):
            of = dict(zip(h[g["key"]], grp))
            for _, r in items.astype(str).iterrows():
                k = of.get(r.get(g["key"], ""))
                if k is None:
                    continue
                q, p, u = _num(r.get(g["qty"])), _num(r.get(g["price"])), _num(r.get(g["per"])) or 1.0
                res[k]["items"] += 1
                res[k]["open_quantity"] += q
                res[k]["open_value"] += q * p / u
        out[ent] = res
    return out


def reconcile(rows: dict[str, list], readback: dict[str, pd.DataFrame]) -> dict:
    """Counts and open values per document type, organisation and currency (GROUPS), what the load sent against
    what the destination's tables hold for the same keys (``readback``: read_back's frames). {groups: [{entity,
    group, sent, found, diff}], missing: {entity: count}, undo: undo_plan}."""
    sent = {ent: pd.DataFrame([r for _, r, _ in recs], dtype=object).fillna("") for ent, recs in rows.items()}
    a, b = _totals(sent), _totals(readback)
    groups = []
    for ent in sorted(set(a) | set(b)):
        for g in sorted(set(a.get(ent, {})) | set(b.get(ent, {}))):
            x = a.get(ent, {}).get(g, {})
            y = b.get(ent, {}).get(g, {})
            diff = {m: round(y.get(m, 0.0) - x.get(m, 0.0), 3) for m in ("documents", "items", "open_quantity",
                                                                         "open_value") if
                    abs(y.get(m, 0.0) - x.get(m, 0.0)) > 1e-6}
            groups.append({"entity": ent, "group": g, "sent": x, "found": y, "diff": diff})
    missing = {}
    for ent, spec in GROUPS.items():
        back = readback.get(ent)
        if ent in sent and len(sent[ent]):
            there = set(back[spec["key"]].astype(str)) if back is not None and spec["key"] in back else set()
            n = int((~sent[ent][spec["key"]].astype(str).isin(there)).sum())
            if n:
                missing[ent] = n
    return {"groups": groups, "missing": missing, "ok": not missing and not any(x["diff"] for x in groups),
            "undo": undo_plan(rows)}


def read_back(conn: Any, rows: dict[str, list], release: str = "ecc6") -> dict[str, pd.DataFrame]:
    """The destination's rows of the reconciled entities (GROUPS and their items) for the sent keys:
    conn.read_table_full per table over its DDIC keys, limited to the range of the sent key (RFC_READ_TABLE)."""
    from sap.ddic import get_dictionary

    d = get_dictionary(release)
    out = {}
    for ent in [*GROUPS, *[g["items"] for g in GROUPS.values() if g.get("items")]]:
        recs = rows.get(ent)
        t = d.table(ent)
        if not recs or t is None:
            continue
        keys = [k for k in t.keys if k != "MANDT"]
        cols = list(dict.fromkeys([*keys, *[p for _, r, _ in recs for p in r if p in t.fields]]))
        first = sorted({str(r.get(keys[0], "")) for _, r, _ in recs} - {""})
        if not first or any("'" in v for v in (first[0], first[-1])):
            continue
        where = f"{keys[0]} BETWEEN '{first[0]}' AND '{first[-1]}'"
        got = conn.read_table_full(ent, cols, keys, where=where)
        out[ent] = got[got[keys[0]].astype(str).isin(first)].reset_index(drop=True)
    return out
