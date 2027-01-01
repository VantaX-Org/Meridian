"""Moving finance master data and open items (slice M3): load order, cutover consistency checks, the Cockpit's
amount sign, and the read-back and totals reconciliation.

The mapping itself is data: sap/dictionaries/mapping_packs/canonical_finance.yaml (the model), sap_finance.yaml (ECC
or S/4 on-premise source to the model) and targets/sap_finance.yaml (the model to the finance DDIC tables, which the
Migration Cockpit staging load and the Cockpit template pair by field name: staging_load, cockpit_templates). The
target map names the Cockpit objects per entity and cites them ([MO]: SAP, "Migration Objects for SAP S/4HANA",
on-premise 1909, https://help.sap.com/doc/69dd0f1ef0034261ab6e617e0b2beb21/1909.000/en-US/MigrationObjects_OP_EN.pdf).
This module adds what is not a mapping:

- ``load_order``: chart of accounts and G/L accounts, then profit and cost centres, then banks, then the asset
  master before its values, then open items and G/L balances last (the target map's edges, load_plan.derived_order);
  with ``partners`` the Customer and Supplier objects the AR/AP open items need ([MO] p.178, p.182).
- ``consistency``: the cutover checks SAP states and no single-table rule sees (the module's CHECKS).
- ``signed``: the Cockpit's posting objects take the posting key from the amount's sign (debit positive, credit
  negative; [MO] p.114, p.179): SAP's unsigned amount with its debit/credit indicator becomes that.
- ``reconcile_masters`` / ``reconcile_totals``: read-back after the Cockpit's Execute, in sap_reconcile's shape
  (Plan: per-record rows, undo plan). Masters are compared per record by their DDIC key. Postings get new document
  numbers in the target, so open items and balances are compared as totals per company code, account and currency.
  Nothing is undoable: the Cockpit's Execute creates the records and SAP reverses a posting only by a reversal
  posting, which Meridian does not make (sap_reconcile.STAGING).

Nothing here writes to or calls a system except the read-backs, which read over the caller's RFC connection.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable, Optional

import pandas as pd

from api.services.migration import mapping_packs as mp
from api.services.migration.load_plan import derived_order
from api.services.migration.sap_reconcile import STAGING, Plan, _qty
from sap.bapi_writeback import _norm

TARGET = "sap_finance"
MO = "SAP, Migration Objects for SAP S/4HANA (on-premise 1909) [MO]"
PARTNERS = {"bp:customer": ("Customer", "p.70", "BSID"), "bp:supplier": ("Supplier", "p.233", "BSIK")}
POSTINGS = ("BSIS", "BSID", "BSIK")  # G/L balance rows are BSIS rows: one Cockpit object with the G/L items
ITEM_TABLES = ("gl_open_item", "ar_open_item", "ap_open_item")
AMOUNTS = ("WRBTR", "DMBTR", "DMBE2", "DMBE3")

# Written gaps: what Meridian cannot name from a verifiable source, so does not ship.
GAPS = {
    "house_bank": "No file or staging Cockpit object for house banks and house bank accounts in [MO]'s list; only "
                  "the direct-transfer objects FI-GL House bank and FI-GL Bank account (ECC sources). T012/T012K rows "
                  "are checked and read back, and are loaded by direct transfer or in the target.",
    "profit_centre_text": "CEPCT is not in Meridian's DDIC bundle: the profit centre text the Profit center object "
                          "requires ([MO] p.185) comes from the project's template.",
    "gl_balance_source": "GLT0 and FAGLFLEXT are not in Meridian's DDIC bundle: G/L balances come from the project's "
                         "template or a pack over its own totals extract.",
    "s4hana_cloud": "S/4HANA Cloud (Migrate Your Data, released finance APIs): no $metadata of a finance service is "
                    "stored with Meridian and the Cloud object list was not read for this slice, so no Cloud object, "
                    "entity or property is named (targets/s4hana_cloud.yaml).",
}


def load_order(partners: bool = False) -> dict:
    """{order, wave, edges, together, ...} of the target map's entities; with ``partners`` the Customer and
    Supplier objects (business partner slice) before the AR and AP open items."""
    tmap = mp._target_file(TARGET)
    together: dict[str, str] = dict(tmap.get("together") or {})
    nodes = [e for e in tmap["entities"] if e not in together]
    edges = [{"before": together.get(e["before"], e["before"]), "after": together.get(e["after"], e["after"]),
              "via": e.get("reason", ""), "required": e.get("required", True)} for e in tmap.get("load_order") or []]
    if partners:
        for node, (name, page, after) in PARTNERS.items():
            nodes.append(node)
            edges.append({"before": node, "after": after, "required": True,
                          "via": f"the open item object needs the {name} object ({MO} {page}, p.178)"})
    got = derived_order(nodes, edges)
    wave = dict(got["wave"])
    for e, with_ in together.items():
        wave[e] = wave[with_]
    order = [x for e in got["order"] for x in [e, *[t for t, w in together.items() if w == e]]]
    return {**got, "order": order, "wave": wave, "together": together}


# ── amounts and dates ───────────────────────────────────────────────────────


def _num(v: Any) -> float:
    return _qty(v)


def sign(amount: Any, debit_credit: Any) -> float:
    """SAP's unsigned amount with its debit/credit indicator (S debit, H credit) as a signed number."""
    a = abs(_num(amount))
    return -a if str(debit_credit).strip().upper() == "H" else a


def signed(rows: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Target rows of the posting entities with each amount signed by SHKZG (debit positive, credit negative), the
    way the Cockpit's posting objects derive the posting key ([MO] p.114, p.179). Other entities pass unchanged."""
    out: dict[str, list[dict]] = {}
    for ent, recs in rows.items():
        if ent not in POSTINGS:
            out[ent] = recs
            continue
        out[ent] = [{**r, **{a: _fmt(sign(r[a], r.get("SHKZG"))) for a in AMOUNTS if str(r.get(a, "")).strip()}}
                    for r in recs]
    return out


def _fmt(x: float) -> str:
    return f"{x:.2f}"


def net_due_date(baseline: str, net_days: Any = "", days_2: Any = "", days_1: Any = "") -> str:
    """The net due date SAP derives for an item: the baseline date plus the net days (ZBD3T), else the second
    discount days (ZBD2T), else the first (ZBD1T). ISO in, ISO out; blank without a baseline."""
    if not baseline:
        return ""
    days = next((int(_num(d)) for d in (net_days, days_2, days_1) if _num(d)), 0)
    return (date.fromisoformat(baseline) + timedelta(days=days)).isoformat()


# ── consistency ─────────────────────────────────────────────────────────────

CHECKS = {
    "text_without_master": "a text or company code row of a master the model does not hold",
    "asset_row_without_master": "an asset allocation, depreciation area or value row of an asset the model lacks",
    "value_without_area": "asset values of a depreciation area the asset has no terms for",
    "acquisition_negative": "the acquisition value must be positive ([MO] p.95)",
    "depreciation_positive": "depreciation values must be negative ([MO] p.95)",
    "depreciation_exceeds_acquisition": "depreciation larger than the acquisition value ([MO] p.95)",
    "acquisition_differs_from_leading_area": "the acquisition value differs from the leading area's (warning)",
    "cost_centre_without_profit_centre": "the cost centre's profit centre is not in the model ([MO] p.130)",
    "profit_centre_text_missing": "the Profit center object requires the profit centre text ([MO] p.185)",
    "house_bank_account_without_bank": "a house bank account of a house bank the model lacks",
    "item_account_missing": "an open item or balance on an account the company code level does not hold",
    "not_a_reconciliation_account": "an AR/AP item posts to an account that is not a reconciliation account of its type",
    "gl_item_not_open_item_managed": "a G/L open item on an account without open item management",
    "amount_invalid": "an amount that is not a number, or a debit/credit indicator other than S or H",
    "due_date_missing": "an AR/AP open item without a baseline date for the due date",
    "balance_from_items": "a balance row of an account whose balance the open items build (warning: keep it out of "
                          "the balance file; [MO] p.112 out of scope 5)",
    "items_off_balance": "the account's open items do not add up to its balance",
    "asset_balance_in_gl": "a G/L balance on an asset balance sheet account ([MO] p.111: never in the balance file)",
    "not_balanced": "debit and credit differ per company code: the migration clearing accounts would not total zero "
                    "([MO] p.180)",
}


def _keys(df: Optional[pd.DataFrame], cols: list[str]) -> set[tuple]:
    if df is None or not len(df):
        return set()
    return set(map(tuple, df[cols].astype(str).values.tolist()))


def _finding(check: str, table: str, key: Iterable, level: str = "error", **extra: Any) -> dict:
    return {"check": check, "level": level, "table": table, "key": list(key), "message": CHECKS[check], **extra}


def _rows(df: Optional[pd.DataFrame]) -> list[dict]:
    return [] if df is None or not len(df) else df.to_dict("records")


def consistency(c: mp.Canonical, params: Optional[dict[str, Any]] = None,
                config: Optional[dict[str, list[dict]]] = None) -> list[dict]:
    """Cutover findings over a canonical finance model, keys only (never values beyond them). ``params``:
    ``clearing_accounts`` (the migration clearing accounts, left out of the balance check), ``leading_area``
    (default "01"), ``tolerance`` (default 0.005). ``config``: the destination's configuration rows; T001 gives
    each company code's local currency for the balance check's key, T095 (KTANSW) and T095B (KTNAFB) the asset
    balance sheet accounts."""
    params, config = params or {}, config or {}
    d = c.data
    tol = float(params.get("tolerance", 0.005))
    out: list[dict] = []

    # masters: children without their master
    for child, parent, cols in (("gl_account_text", "gl_account", ["chart_of_accounts", "gl_account"]),
                                ("cost_centre_text", "cost_centre", ["controlling_area", "cost_centre", "date_to"]),
                                ("profit_centre_text", "profit_centre",
                                 ["controlling_area", "profit_centre", "date_to"])):
        for k in sorted(_keys(d.get(child), cols) - _keys(d.get(parent), cols)):
            out.append(_finding("text_without_master", child, k))
    accounts = {a for _, a in _keys(d.get("gl_account"), ["chart_of_accounts", "gl_account"])}
    # ponytail: account number only; the company code's chart (T001.KTOPL) would make it exact
    for k in sorted(k for k in _keys(d.get("gl_account_company"), ["company_code", "gl_account"])
                    if accounts and k[1] not in accounts):
        out.append(_finding("text_without_master", "gl_account_company", k))
    pcs = {(a, p) for a, p, _ in _keys(d.get("profit_centre"), ["controlling_area", "profit_centre", "date_to"])}
    for r in _rows(d.get("cost_centre")):
        if r["profit_centre"] and pcs and (r["controlling_area"], r["profit_centre"]) not in pcs:
            out.append(_finding("cost_centre_without_profit_centre", "cost_centre",
                                (r["controlling_area"], r["cost_centre"], r["date_to"])))
    texts = _keys(d.get("profit_centre_text"), ["controlling_area", "profit_centre", "date_to"])
    for k in sorted(_keys(d.get("profit_centre"), ["controlling_area", "profit_centre", "date_to"]) - texts):
        out.append(_finding("profit_centre_text_missing", "profit_centre", k))
    for k in sorted(_keys(d.get("house_bank_account"), ["company_code", "house_bank"])
                    - _keys(d.get("house_bank"), ["company_code", "house_bank"])):
        out.append(_finding("house_bank_account_without_bank", "house_bank_account", k))

    # assets
    akey = ["company_code", "asset", "subnumber"]
    assets = _keys(d.get("fixed_asset"), akey)
    for t in ("asset_allocation", "asset_depreciation_area", "asset_value"):
        for k in sorted(_keys(d.get(t), akey) - assets):
            out.append(_finding("asset_row_without_master", t, k))
    areas = {k[:4] for k in _keys(d.get("asset_depreciation_area"), [*akey, "depreciation_area"])}
    lead = str(params.get("leading_area", "01"))
    acq: dict[tuple, dict[str, float]] = defaultdict(dict)
    for r in _rows(d.get("asset_value")):
        k = (r["company_code"], r["asset"], r["subnumber"], r["fiscal_year"], r["depreciation_area"])
        if areas and k[:3] in assets and k[:3] + (r["depreciation_area"],) not in areas:
            out.append(_finding("value_without_area", "asset_value", k))
        a = _num(r["acquisition_value"]) + _num(r["year_acquisitions"])
        dep = sum(_num(r[f]) for f in ("ordinary_depreciation", "special_depreciation", "unplanned_depreciation",
                                       "year_ordinary_depreciation", "year_special_depreciation",
                                       "year_unplanned_depreciation"))
        if a < 0:
            out.append(_finding("acquisition_negative", "asset_value", k))
        if dep > 0:
            out.append(_finding("depreciation_positive", "asset_value", k))
        if abs(dep) > abs(a) + tol:
            out.append(_finding("depreciation_exceeds_acquisition", "asset_value", k))
        acq[k[:4]][r["depreciation_area"]] = _num(r["acquisition_value"])
    for k, by_area in sorted(acq.items()):
        if lead in by_area:
            for area, v in sorted(by_area.items()):
                if area != lead and abs(v - by_area[lead]) > tol:
                    out.append(_finding("acquisition_differs_from_leading_area", "asset_value", (*k, area),
                                        level="warning"))

    # open items and balances
    company = {(r["company_code"], r["gl_account"]): r for r in _rows(d.get("gl_account_company"))}
    recon_type = {"ar_open_item": "D", "ap_open_item": "K"}
    item_sum: dict[tuple, float] = defaultdict(float)
    net: dict[str, float] = defaultdict(float)
    clearing = {str(a) for a in params.get("clearing_accounts") or []}
    keycols = {"gl_open_item": ["company_code", "gl_account", "fiscal_year", "document", "line"],
               "ar_open_item": ["company_code", "customer", "fiscal_year", "document", "line"],
               "ap_open_item": ["company_code", "vendor", "fiscal_year", "document", "line"],
               "gl_balance": ["company_code", "gl_account", "currency", "profit_centre", "segment"]}
    for t in (*ITEM_TABLES, "gl_balance"):
        for r in _rows(d.get(t)):
            k = tuple(r[x] for x in keycols[t])
            acct = r["gl_account"] if t in ("gl_open_item", "gl_balance") else r["reconciliation_account"]
            dc = str(r["debit_credit"]).strip().upper()
            if dc not in ("S", "H") or not _isnum(r["amount_local"]) or (r["amount"] and not _isnum(r["amount"])):
                out.append(_finding("amount_invalid", t, k))
                continue
            master = company.get((r["company_code"], acct))
            if company and master is None:
                out.append(_finding("item_account_missing", t, k))
            elif master is not None:
                if t in recon_type and not r["special_gl"] and master["reconciliation_type"] != recon_type[t]:
                    out.append(_finding("not_a_reconciliation_account", t, k))
                if t == "gl_open_item" and master["open_item_managed"] != "true":
                    out.append(_finding("gl_item_not_open_item_managed", t, k))
            if t in ("ar_open_item", "ap_open_item") and not r["baseline_date"]:
                out.append(_finding("due_date_missing", t, k))
            amt = sign(r["amount_local"], dc)
            if t != "gl_balance":
                item_sum[(r["company_code"], acct)] += amt
            if acct not in clearing:
                net[r["company_code"]] += amt

    # an account's balance is built by its items when its master says so (reconciliation or open item account);
    # without a master, when it has items
    from_items = {k for k, m in company.items() if m["reconciliation_type"] in ("D", "K")
                  or m["open_item_managed"] == "true"} | {k for k in item_sum if k not in company}
    asset_accounts = {str(r.get("KTANSW") or "").strip() for r in config.get("T095") or []} | \
                     {str(r.get("KTNAFB") or "").strip() for r in config.get("T095B") or []}
    bal: dict[tuple, float] = defaultdict(float)
    for r in _rows(d.get("gl_balance")):
        bal[(r["company_code"], r["gl_account"])] += sign(r["amount_local"], r["debit_credit"])
        if r["gl_account"] in asset_accounts - {""}:
            out.append(_finding("asset_balance_in_gl", "gl_balance", tuple(r[x] for x in keycols["gl_balance"])))
    for k in sorted(bal):
        if k in from_items:
            out.append(_finding("balance_from_items", "gl_balance", k, level="warning"))
            if abs(bal[k] - item_sum.get(k, 0.0)) > tol:
                out.append(_finding("items_off_balance", "gl_balance", k))
            net[k[0]] -= bal[k] if k[1] not in clearing else 0.0  # the balance row is not loaded: the items are
    local = {str(r.get("BUKRS")): str(r.get("WAERS") or "") for r in config.get("T001") or []}
    for cc, v in sorted(net.items()):
        if abs(v) > tol:
            out.append(_finding("not_balanced", "company_code", (cc, local.get(cc, "")), difference=round(v, 2)))
    return out


def _isnum(v: Any) -> bool:
    try:
        float(str(v).strip().rstrip("-").replace(",", ""))
        return True
    except ValueError:
        return False


# ── read-back ───────────────────────────────────────────────────────────────

MASTERS = ("SKA1", "SKAT", "SKB1", "CSKB", "CSKS", "CSKT", "CEPC", "ANLA", "ANLZ", "ANLB", "BNKA", "T012", "T012K")
NO_TOTALS_TABLE = ("Accounts without line item display (SKB1.XKRES) have no rows in BSIS, and the totals tables "
                   "(GLT0, FAGLFLEXT) are not in Meridian's dictionary: their balances read back as missing; check "
                   "them in the target's balance display.")


def _where(col: str, values: Iterable[str]) -> str:
    vals = sorted({str(v) for v in values if str(v)})
    return f"{col} IN (" + ", ".join("'" + v.replace("'", "''") + "'" for v in vals) + ")"


def reconcile_masters(conn: Any, rows: dict[str, list[dict]], dictionary: Any, entities: Iterable[str] = MASTERS,
                      name: str = "finance_masters") -> dict:
    """Per-record read-back of the finance masters the Cockpit created: each entity's rows (the target map's
    output) found in its DDIC table by the table's key (``dictionary.keys``), the loaded fields compared. Read by
    the leading key's values only. Nothing is undoable (sap_reconcile.STAGING). ``entities``: another slice's master
    tables read back the same way (move_join: the business partner and material masters)."""
    plan = Plan()
    unread: dict[str, str] = {}
    for ent in entities:
        recs = rows.get(ent) or []
        if not recs:
            continue
        keys = list(dictionary.keys(ent))
        cols = list(dict.fromkeys([*keys, *[c for r in recs for c in r]]))
        if any(k not in recs[0] for k in keys):
            unread[ent] = "The rows do not carry every key field of the table."
            continue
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
                              "diff_fields": sorted(c for c in r if hit is not None and c not in keys
                                                    and _norm(r[c]) != _norm(hit.get(c)))})
            plan.stick(STAGING, f"{ent}#{k}")
    out = plan.out(name)
    out["summary"]["unreadable_tables"] = unread
    return out


def _tally(recs: Iterable[dict], account: str) -> dict[tuple, list[float]]:
    out: dict[tuple, list[float]] = {}
    for r in recs:
        k = (str(r.get("BUKRS", "")).strip(), str(r.get(account, "")).strip(), str(r.get("WAERS", "")).strip())
        t = out.setdefault(k, [0, 0.0, 0.0])
        t[0] += 1
        t[1] += sign(r.get("WRBTR"), r.get("SHKZG"))
        t[2] += sign(r.get("DMBTR"), r.get("SHKZG"))
    return out


def reconcile_totals(conn: Any, rows: dict[str, list[dict]], key_date: str = "", tolerance: float = 0.005) -> dict:
    """Totals reconciliation of the posting objects after the Cockpit's Execute: per entity (BSIS, with the G/L
    balances, BSID, BSIK) and per company code, account (HKONT: the G/L or reconciliation account) and currency, the expected count and signed sums in document and local currency against the target's
    open item index read over RFC (by company code, and by posting date ``key_date``, DATS, when given). The balance
    posting has one item per balance row; its count is compared too. Nothing is undoable (reversal postings only)."""
    plan = Plan()
    summary: dict[str, dict] = {}
    for ent in POSTINGS:
        recs = rows.get(ent) or []
        if not recs:
            continue
        table = ent
        where = _where("BUKRS", (r.get("BUKRS", "") for r in recs))
        if key_date:
            where += f" AND BUDAT = '{key_date.replace('-', '')}'"
        got = conn.read_table_full(table, ["BUKRS", "HKONT", "WAERS", "SHKZG", "WRBTR", "DMBTR"],
                                   ["BUKRS", "HKONT"], where=where)
        there = _tally(got.to_dict(orient="records"), "HKONT")
        want = _tally(recs, "HKONT")
        off = 0
        for k, (n, doc, loc) in sorted(want.items()):
            hit = there.get(k)
            diffs = [] if hit is None else [f for f, a, b in (("COUNT", n, hit[0]), ("WRBTR", doc, hit[1]),
                                                               ("DMBTR", loc, hit[2])) if abs(a - b) > tolerance]
            off += bool(hit is None or diffs)
            plan.rows.append({"record_key": f"BUKRS={k[0]}|HKONT={k[1]}|WAERS={k[2]}", "module": ent,
                              "sent_status": "executed", "found": hit is not None, "unreadable_fields": [],
                              "diff_fields": diffs, "expected_count": n, "expected_amount": round(doc, 2),
                              "expected_local": round(loc, 2), "found_count": hit[0] if hit else 0,
                              "found_amount": round(hit[1], 2) if hit else 0.0,
                              "found_local": round(hit[2], 2) if hit else 0.0})
            plan.stick(STAGING, f"{ent}#{k}")
        summary[ent] = {"keys": len(want), "keys_off": off, "extra": sum(1 for k in there if k not in want),
                        "expected_local": round(sum(v[2] for v in want.values()), 2),
                        "found_local": round(sum(v[2] for k, v in there.items() if k in want), 2)}
    out = plan.out("finance_totals")
    out["summary"]["by_entity"] = summary
    if rows.get("BSIS"):
        out["undo"]["notes"] = sorted({*out["undo"]["notes"], NO_TOTALS_TABLE})
    return out
