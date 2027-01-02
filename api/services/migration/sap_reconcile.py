"""Reconciliation and undo plan of a load into an ABAP target: ECC or S/4HANA on-premise (slice P1.5).

The SuccessFactors side (reconcile.py, slice L8) reads the target back by key, reports per record, keeps a
before-image and plans the undo per entity; an undo only runs as a new, four-eyes approved run. This is the same
design for the three ways Meridian loads an ABAP system, reusing what each path already has:

* BAPI change (a write-back batch run, or a change request of kind change): ``sap/bapi_writeback.py``
  ``write_record`` reads every changed field before the write and keeps it as ``before`` in the record's stored
  result. The read-back here is the same read (``read_current``: RFC_READ_TABLE by the table's key), and values
  compare with the same normalisation the stale check uses (``bapi_writeback._norm``).
* BAPI create (a change request of kind create, ``sap/bapi_create.py``): read back by the created key.
* Migration Cockpit staging (``staging_load.py``): the staging table is read back by its DDIC key fields.

Undo. Nothing here writes. An undo plan becomes the items of a NEW draft write-back batch (proposal source
``undo``); that batch goes through the normal path: approval by a second person, the send guards (live write-back
switch, approved-items hash, creator never sends, sandbox) and the worker's per-record stale check. Each item's
current value is the value the reconciliation found, so a record changed in SAP after the reconciliation is
skipped as stale, never overwritten.

The reversals, per object, and their sources:

* a changed field: the before-image value, written back through the same change BAPI the load used
  (BAPI_MATERIAL_SAVEDATA, BAPI_BUPA_CENTRAL_CHANGE / BAPI_BUPA_ADDRESS_CHANGE / BAPI_BUPA_BANKDETAIL_CHANGE,
  BAPI_CUSTOMER_CHANGEFROMDATA1; the mappings in bapi_writeback.OBJECTS).
* a created material: the client-level deletion flag, MARA.LVORM, through BAPI_MATERIAL_SAVEDATA CLIENTDATA-DEL_FLAG
  (with CLIENTDATAX). SAP deletes a material only by archiving; the deletion flag marks it for that ("Flagging a
  Material Master Record for Deletion",
  https://help.sap.com/saphelp_46c/helpdata/en/ff/515e6149d811d182b80000e829fbfe/content.htm).
* a created business partner (and the partner behind a customer or vendor created under CVI): the archiving flag,
  BUT000.XDELE (KBA 2639100 names BUT000-XDELE the archival flag,
  https://userapps.support.sap.com/sap/support/knowledge/en/2639100), through BAPI_BUPA_CENTRAL_CHANGE
  CENTRALDATA-CENTRALARCHIVINGFLAG (with CENTRALDATA_X). The business partner is then removed by archiving
  (transaction BUPA_PRE_DA sets the flag, SARA archives), which stays a task in SAP.

  The function module documentation in the system (SE37) is the reference for both parameters. Neither is taken on
  trust: the send checks every parameter and field against the connected system's interface
  (RFC_GET_FUNCTION_INTERFACE, DDIF_FIELDINFO_GET) before anything is sent.

Not undoable, each with its reason: records loaded before the before-image existed, a value SAP would not return
before the write, a field that was empty before (a batch never sends an empty value), a record whose commit was not
confirmed, a record SAP holds another value for now, the customer or vendor number under CVI (the flag goes on the
partner; whether CVI carries it to KNA1-LOEVM / LFA1-LOEVM is release-dependent and not verified here: a gap), and
everything loaded through the Migration Cockpit: Meridian fills the staging tables only, the Cockpit's Execute
creates the records, and no remote-enabled reversal of that is documented; objects that post documents (open
items, balances, stock) are reversed in SAP only by a reversal posting, which Meridian does not make.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

import pandas as pd

from sap.bapi_writeback import _norm, parse_key, read_current

SAMPLE_CAP = 100
PROPOSAL_SOURCE = "undo"  # remediation_items.ck_remediation_items_source gains it in migration 250
UNDO_CHECK = "LOAD_UNDO"
FLAG = "X"

# created object -> (write-back module, record key field, the flag field, the change BAPI that sets it)
CREATE_FLAG: dict[str, tuple[str, str, str, str]] = {
    "material": ("material_master", "MATNR", "MARA.LVORM", "BAPI_MATERIAL_SAVEDATA"),
    "business_partner": ("business_partner", "PARTNER", "BUT000.XDELE", "BAPI_BUPA_CENTRAL_CHANGE"),
    "customer": ("business_partner", "PARTNER", "BUT000.XDELE", "BAPI_BUPA_CENTRAL_CHANGE"),
    "vendor": ("business_partner", "PARTNER", "BUT000.XDELE", "BAPI_BUPA_CENTRAL_CHANGE"),
}

NO_IMAGE = "No before-image: this record was written before Meridian kept one, so there is nothing to put back."
IMAGE_UNREAD = ("SAP did not return the value before the write (no read access, or the key matched no single "
                "row), so there is nothing to put back.")
BLANK_BEFORE = ("The field was empty before the load. A write-back batch never sends an empty value, so clearing "
                "it is a task in SAP.")
CHANGED_SINCE = "SAP holds another value now than the load wrote; an undo would overwrite a later change."
UNREADABLE_NOW = "The record could not be read back from SAP now, so the undo cannot be checked against it."
IN_DOUBT = "SAP did not confirm the commit (needs check); look at the record in SAP before undoing anything."
NO_KEY = "The created key is not known, so the record cannot be addressed."
NO_REVERSAL = "Meridian has no documented remote-enabled reversal for this object."
CVI_GAP = ("The archiving flag goes on the business partner. Whether customer/vendor integration carries it to the "
           "customer or vendor deletion flag (KNA1-LOEVM, LFA1-LOEVM) depends on the release and is not verified "
           "here; check it in SAP.")
STAGING = ("Loaded through the Migration Cockpit's staging tables. Meridian fills the staging tables only; the "
           "Cockpit's Execute, a step in SAP, creates the records, and no remote-enabled reversal of it is "
           "documented. Objects that post documents (open items, balances, stock) are reversed in SAP only by a "
           "reversal posting, which Meridian does not make.")
NOT_WRITTEN = ("failed", "stale", "pending", "export_only", "sending")  # nothing confirmed in SAP; 'sending' is in doubt


def _item(system_id: str, module: str, key: str, field: str, current: Optional[str], proposed: str, basis: str) -> dict:
    """A remediation_items row of the undo batch (remediation.store_batch's shape)."""
    return {"issue_id": None, "scope": system_id, "module": module, "check_id": UNDO_CHECK, "record_key": key,
            "grain": None, "field": field, "current_value": current, "proposed_value": proposed,
            "proposal_source": PROPOSAL_SOURCE, "confidence": None, "basis": basis, "parent_item_id": None}


class Plan:
    """Collects per-record rows, undo items and the not-undoable keys by reason."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.items: list[dict] = []
        self.stuck: dict[str, list[str]] = {}
        self.notes: set[str] = set()

    def stick(self, reason: str, key: str) -> None:
        self.stuck.setdefault(reason, []).append(key)

    def out(self, kind: str) -> dict:
        diffs: Counter = Counter(f for r in self.rows for f in r["diff_fields"])
        summary = {"kind": kind, "records": len(self.rows),
                   "found": sum(1 for r in self.rows if r["found"]),
                   "missing": sum(1 for r in self.rows if r["found"] is False),
                   "records_with_diffs": sum(1 for r in self.rows if r["diff_fields"]),
                   "field_diffs": dict(diffs),
                   "by_status": dict(Counter(str(r["sent_status"]) for r in self.rows))}
        return {"summary": summary, "records": self.rows,
                "undo": {"items": self.items, "not_undoable": [{"reason": r, "keys": ks[:SAMPLE_CAP], "count": len(ks)}
                                                               for r, ks in self.stuck.items()],
                         "notes": sorted(self.notes)}}


# ── BAPI change: write-back run records and change requests of kind change ──


def reconcile_changes(conn: Any, system_id: str, records: list[dict]) -> dict:
    """Per-record reconciliation and undo plan of BAPI changes. ``records``: {module, record_key, changes
    {TABLE.FIELD: value sent}, state (committed, needs_check, failed, ...), result (write_record.as_dict())}.
    Reads only: the changed fields by the record's key."""
    plan = Plan()
    for rec in records:
        key, module, state = rec["record_key"], rec["module"], rec.get("state")
        changes: dict = dict(rec.get("changes") or {})
        row = {"record_key": key, "module": module, "sent_status": state, "found": None, "diff_fields": [],
               "unreadable_fields": []}
        plan.rows.append(row)
        if state in NOT_WRITTEN:
            if state == "sending":
                plan.stick(IN_DOUBT, key)
            continue  # SAP never took it: nothing to compare or undo
        now = read_current(conn, parse_key(key), changes)
        row["unreadable_fields"] = sorted(f for f, v in now.items() if v is None)
        row["found"] = any(v is not None for v in now.values())
        row["diff_fields"] = sorted(f for f, v in changes.items()
                                    if now.get(f) is not None and _norm(now[f]) != _norm(v))
        if state == "needs_check":
            plan.stick(IN_DOUBT, key)
            continue
        before = (rec.get("result") or {}).get("before")
        for f, sent in sorted(changes.items()):
            fk = f"{key}#{f}"
            if before is None or f not in before:
                plan.stick(NO_IMAGE, fk)
            elif before[f] is None:
                plan.stick(IMAGE_UNREAD, fk)
            elif now.get(f) is None:
                plan.stick(UNREADABLE_NOW, fk)
            elif _norm(now[f]) != _norm(sent):
                plan.stick(CHANGED_SINCE, fk)
            elif _norm(before[f]) == _norm(sent):
                continue  # the load did not change it
            elif not str(before[f]).strip():
                plan.stick(BLANK_BEFORE, fk)
            else:
                plan.items.append(_item(system_id, module, key, f, now[f], str(before[f]),
                                        "before-image, written back through the load's change BAPI"))
    return plan.out("bapi_change")


# ── BAPI create: change requests of kind create ──────────────────────────────


def reconcile_creates(conn: Any, system_id: str, records: list[dict]) -> dict:
    """Per-record reconciliation and undo plan of BAPI creates. ``records``: {object, sap_key (as bapi_create
    returned it: MATNR=... or PARTNER=...[|KUNNR=...|LIFNR=...]), payload {TABLE.FIELD: value}, status}."""
    from sap.bapi_create import MATERIAL_KEYS

    plan = Plan()
    for rec in records:
        obj, sap_key, payload = rec["object"], rec.get("sap_key") or "", dict(rec.get("payload") or {})
        row = {"record_key": sap_key, "module": obj, "sent_status": rec.get("status"), "found": None,
               "diff_fields": [], "unreadable_fields": []}
        plan.rows.append(row)
        if obj not in CREATE_FLAG:
            plan.stick(NO_REVERSAL, sap_key or str(rec.get("id")))
            continue
        module, kfield, flag, _ = CREATE_FLAG[obj]
        keys = parse_key(sap_key)
        if kfield not in keys:
            plan.stick(NO_KEY, str(rec.get("id")))
            continue
        # structure keys (plant, language, ...) come from the proposal, as the create sent them
        keys = {**{short: str(payload[f]) for f, short in MATERIAL_KEYS.items() if f in payload}, **keys}
        fields = [f for f in payload if "." in f and f.split(".")[0] not in ("BUT100",)]
        now = read_current(conn, keys, set(fields) | {flag})
        row["found"] = now.get(flag) is not None
        row["unreadable_fields"] = sorted(f for f in fields if now.get(f) is None)
        row["diff_fields"] = sorted(f for f in fields if now.get(f) is not None and _norm(now[f]) != _norm(payload[f]))
        target = f"{kfield}={keys[kfield]}"
        flagged = now.get(flag)
        if flagged is None:
            plan.stick(UNREADABLE_NOW, target)
        elif flagged.strip() == FLAG:
            continue  # already flagged
        else:
            plan.items.append(_item(system_id, module, target, flag, flagged, FLAG,
                                    "created by the load: flagged for deletion or archiving, the reversal SAP "
                                    "documents for master data"))
            if obj in ("customer", "vendor"):
                plan.notes.add(CVI_GAP)
    return plan.out("bapi_create")


# ── Migration Cockpit staging ────────────────────────────────────────────────


def reconcile_staging(conn: Any, pick: dict[str, str], tables: dict[str, pd.DataFrame],
                      staging: dict[str, list]) -> dict:
    """Per-record reconciliation of a staging load: each load table's rows found in its staging table by the
    staging table's DDIC key (``staging_load.fields_of``), values compared as the writer sent them
    (``staging_load._cell``). The undo plan lists every record as not undoable (module docstring)."""
    from api.services.migration.staging_load import _cell

    plan = Plan()
    unread: dict[str, str] = {}
    for t, st in pick.items():
        fields = staging.get(st) or []
        by_name = {f.name: f for f in fields}
        keys = [f.name for f in fields if f.key and f.type != "CLNT"]
        df = tables[t]
        cols = [c for c in df.columns if c in by_name]
        if not keys or any(k not in cols for k in keys):
            unread[st] = "The load table does not carry every key field of the staging table."
            continue
        try:
            got = conn.read_table_full(st, cols, keys)
        except Exception as e:  # noqa: BLE001 - e.g. a staging schema the RFC reader cannot see
            unread[st] = f"The staging table could not be read over RFC ({type(e).__name__})."
            continue

        def kv(r: dict) -> str:
            return "|".join(f"{k}={_norm(_cell(r.get(k), by_name[k]))}" for k in keys)

        there = {kv(r): r for r in got.to_dict(orient="records")}
        for r in df[cols].to_dict(orient="records"):
            k = kv(r)
            hit = there.get(k)
            plan.rows.append({"record_key": k, "module": st, "sent_status": "staged", "found": hit is not None,
                              "unreadable_fields": [],
                              "diff_fields": sorted(c for c in cols if hit is not None and c not in keys
                                                    and _norm(_cell(r[c], by_name[c])) != _norm(hit.get(c)))})
            plan.stick(STAGING, f"{st}#{k}")
    out = plan.out("staging")
    out["summary"]["unreadable_tables"] = unread
    return out


def public(res: dict, cap: int = 500) -> dict:
    """What a route returns of a reconcile: the summary, the per-record rows (capped) and the undo plan in counts."""
    return {"summary": res["summary"], "records": res["records"][:cap], "records_truncated": len(res["records"]) > cap,
            "undo": counts(res), "not_undoable": [{k: x[k] for k in ("reason", "count")}
                                                  for x in res["undo"]["not_undoable"]]}


def counts(result: dict) -> dict:
    """The undo plan without keys or values: what a screen and an approver see."""
    u = result["undo"]
    return {"items": len(u["items"]), "not_undoable": sum(x["count"] for x in u["not_undoable"]),
            "reasons": [x["reason"] for x in u["not_undoable"]], "notes": u["notes"]}


# ── EWM: bins and quants (slice P3.3) ────────────────────────────────────────

EWM_UPLOAD = ("Loaded by SAP's own upload in the EWM target (transaction /SCWM/SBUP or /SCWM/SRTUP, or a Migration "
              "Cockpit object): Meridian writes nothing to EWM and no remote-enabled reversal of either is "
              "documented. Stock is reversed in SAP only by a posting, which Meridian does not make.")
PRODUCT_GAP = ("/SCWM/AQUA names the product by MATID, a GUID. Meridian's dictionary holds no table that turns it "
               "into the material number, so without a product map the quants are compared per bin, batch and unit "
               "with the products summed.")


def _where_lgnum(lgnum: str) -> str:
    return "LGNUM = '" + lgnum.replace("'", "''") + "'"


def _qty(v: Any) -> float:
    """An RFC_READ_TABLE or source quantity: trailing minus sign, thousands commas."""
    s = str("" if v is None else v).strip().replace(",", "")
    if s.endswith("-"):
        s = "-" + s[:-1]
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def reconcile_bins(conn: Any, lgnum: str, expected: pd.DataFrame, compare: list[str]) -> dict:
    """Per-bin reconciliation of a bin load: /SCWM/LAGP read over RFC_READ_TABLE for the EWM warehouse ``lgnum``,
    each expected bin (LGPLA) found or missing, the ``compare`` fields (those of /SCWM/LAGP the load carried)
    compared. The summary adds per storage type the bins expected, found, missing, and the bins EWM holds that the
    load did not carry (``extra``). Nothing is undoable (EWM_UPLOAD)."""
    from api.services.migration.ewm_load import LAGP

    cols = list(dict.fromkeys(["LGPLA", "LGTYP", *[c for c in compare if c in expected.columns]]))
    got = conn.read_table_full(LAGP, cols, ["LGNUM", "LGPLA"], where=_where_lgnum(lgnum))
    there = {str(r["LGPLA"]).strip(): r for r in got.to_dict(orient="records")}
    plan = Plan()
    by_type: dict[str, Counter] = {}
    seen: set[str] = set()
    for r in expected.to_dict(orient="records"):
        bin_ = str(r.get("LGPLA") or "").strip()
        if not bin_ or bin_ in seen:
            continue
        seen.add(bin_)
        hit = there.get(bin_)
        c = by_type.setdefault(str(r.get("LGTYP") or "").strip(), Counter())
        c["expected"] += 1
        c["found" if hit is not None else "missing"] += 1
        plan.rows.append({"record_key": f"LGNUM={lgnum}|LGPLA={bin_}", "module": LAGP, "sent_status": "uploaded",
                          "found": hit is not None, "unreadable_fields": [],
                          "diff_fields": sorted(f for f in cols if f != "LGPLA" and hit is not None and f in r
                                                and _norm(r[f]) != _norm(hit.get(f)))})
        plan.stick(EWM_UPLOAD, f"{LAGP}#{bin_}")
    for bin_, row in there.items():
        if bin_ not in seen:
            by_type.setdefault(str(row.get("LGTYP") or "").strip(), Counter())["extra"] += 1
    out = plan.out("ewm_bins")
    out["summary"]["by_storage_type"] = {t: {k: c[k] for k in ("expected", "found", "missing", "extra")}
                                         for t, c in sorted(by_type.items())}
    return out


def reconcile_quants(conn: Any, lgnum: str, expected: pd.DataFrame,
                     products: Optional[dict[str, str]] = None) -> dict:
    """Per bin, product and batch reconciliation of a stock load: /SCWM/AQUA read over RFC_READ_TABLE for ``lgnum``
    (LGPLA, MATID, CHARG, QUAN, UNIT), quants summed per key and compared in count and quantity with ``expected``
    (ewm_load.expected_quants: LGPLA, MATNR, CHARG, QUAN, UNIT). ``products`` {MATID: material number}, when the
    project has it, puts the product in the key; without it the products are summed per bin (PRODUCT_GAP)."""
    from api.services.migration.ewm_load import AQUA

    got = conn.read_table_full(AQUA, ["LGPLA", "MATID", "CHARG", "QUAN", "UNIT"], ["LGPLA", "MATID", "CHARG"],
                               where=_where_lgnum(lgnum))
    with_product = bool(products)

    def key(bin_: Any, product: Any, charg: Any, unit: Any) -> str:
        parts = [f"LGPLA={str(bin_ or '').strip()}"]
        if with_product:
            parts.append(f"MATNR={str(product or '').strip().lstrip('0')}")
        return "|".join(parts + [f"CHARG={str(charg or '').strip()}", f"UNIT={str(unit or '').strip()}"])

    def tally(rows: list[tuple[str, float]]) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        for k, q in rows:
            t = out.setdefault(k, [0, 0.0])
            t[0] += 1
            t[1] += q
        return out

    there = tally([(key(r["LGPLA"], (products or {}).get(str(r["MATID"]).strip(), r["MATID"]), r["CHARG"],
                        r["UNIT"]), _qty(r["QUAN"])) for r in got.to_dict(orient="records")])
    want = tally([(key(r.get("LGPLA"), r.get("MATNR"), r.get("CHARG"), r.get("UNIT")), _qty(r.get("QUAN")))
                  for r in expected.to_dict(orient="records")])
    plan = Plan()
    bins: dict[str, Counter] = {}
    for k, (n, q) in sorted(want.items()):
        hit = there.get(k)
        diffs = [] if hit is None else [f for f, a, b in (("QUANTS", n, hit[0]), ("QUAN", q, hit[1]))
                                        if abs(a - b) > 1e-9]
        plan.rows.append({"record_key": k, "module": AQUA, "sent_status": "uploaded", "found": hit is not None,
                          "unreadable_fields": [], "diff_fields": diffs, "expected_quants": n, "expected_qty": q,
                          "found_quants": hit[0] if hit else 0, "found_qty": hit[1] if hit else 0.0})
        plan.stick(EWM_UPLOAD, f"{AQUA}#{k}")
        b = bins.setdefault(k.split("|", 1)[0], Counter())
        b["keys"] += 1
        b["off"] += bool(hit is None or diffs)
    out = plan.out("ewm_quants")
    if not with_product:
        out["undo"]["notes"] = sorted({*out["undo"]["notes"], PRODUCT_GAP})
    out["summary"].update({
        "bins": len(bins), "bins_with_diffs": sum(1 for b in bins.values() if b["off"]),
        "extra": sum(1 for k in there if k not in want),
        "expected_qty": sum(q for _, q in want.values()), "found_qty": sum(q for _, q in there.values())})
    return out
