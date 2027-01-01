"""Reconciliation, per-record report, before-image and undo plan of a move into a SuccessFactors target (slice L8).

Everything about the target comes from its own catalogue (``sap.successfactors.catalogue``): the key of each set,
the Edm type of each property (values are compared normalised by it), whether the set is effective dated,
upsertable and deletable. Nothing here writes to a system: an undo plan becomes load steps that only a new,
four-eyes approved live run sends (``instance_move.load`` behind check_safety, check_live_approval and
auth_preflight).

SAP rules used (SAP SuccessFactors API Reference Guide, OData V2, 2H 2026, "[G]"):
- an effective-dated set read without ``fromDate`` returns only the record in force today; ``fromDate=1900-01-01``
  with an open ``toDate`` returns every slice (``sap.successfactors.FULL_HISTORY``);
- ``purgeType=full`` deletes every time slice of a key and keeps only the ones sent ([G] p.161, p.663-664), so a
  person's before-image re-upserted with a full purge restores that person's history as it was;
- EmpJob and EmpCompensation have no OData DELETE; DELETE is offered only where $metadata says
  ``sap:deletable`` ([G], EC chapter); a hire record cannot be deleted, and addresses, email, national ID and
  emergency contacts cannot be deleted by import either (KBA 2949184).
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

import pandas as pd

from api.services.migration.instance_move import _odata_date, person_of
from sap.successfactors import FULL_HISTORY, odata_date

SAMPLE_CAP = 100
PERSON_FILTER_CHUNK = 100  # ids per "$filter=<person> in ..." read: keeps the URL short
PERSON_PROPS = ("userId", "personIdExternal")  # SF's person keys (instance_move._RAW_PERSON_PROPS)
DELETE_WAVE_BASE = 10_000  # undo deletes run after every restore, children before parents (reverse wave order)
_DATES = ("Edm.DateTime", "Edm.DateTimeOffset")
_NUMBERS = ("Edm.Decimal", "Edm.Double", "Edm.Single", "Edm.Int16", "Edm.Int32", "Edm.Int64", "Edm.Byte")
NO_DELETE = ("The set has no OData DELETE ($metadata sap:deletable is false), so a record the load added cannot be "
             "removed through the API. A hire record cannot be deleted at all, and addresses, email, national ID "
             "and emergency contacts cannot be deleted by import either (SAP KBA 2949184). Remove it by hand in "
             "SuccessFactors if it must go.")
NO_UPSERT = "The set is not upsertable ($metadata), so the before-image cannot be written back."
NO_IMAGE = "No before-image was taken for these records (they were loaded before the before-image store existed)."
INCREMENTAL_LIMIT = ("An incremental restore writes the before-image values back; a field the load filled that was "
                     "empty before stays filled.")


# ── catalogue helpers ────────────────────────────────────────────────────────


def _type(cat: dict, entity: str) -> dict:
    return cat["types"].get(cat["sets"].get(entity, {}).get("type", entity)) or {"keys": [], "properties": {}}


def types_of(cat: dict, entity: str) -> dict[str, Optional[str]]:
    return {p: d.get("type") for p, d in _type(cat, entity)["properties"].items()}


def keys_of(cat: dict, entity: str) -> list[str]:
    return list(_type(cat, entity)["keys"])


def norm(v: Any, edm: Optional[str] = None) -> Optional[str]:
    """One value as a comparable string, by its Edm type: blanks are None, dates (``/Date(ms)/`` as sent, ISO as
    re-read) are YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS in UTC, numbers lose trailing zeros, booleans are lower case."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    if s == "":
        return None
    if edm in _DATES or s.startswith("/Date("):
        ts = pd.to_datetime(odata_date(s), utc=True, errors="coerce")
        if pd.isna(ts):
            return s
        return ts.strftime("%Y-%m-%d") if ts.hour == ts.minute == ts.second == 0 else ts.strftime("%Y-%m-%dT%H:%M:%S")
    if edm in _NUMBERS:
        try:
            d = Decimal(s)
        except InvalidOperation:
            return s
        return format(d.normalize(), "f") if d != 0 else "0"
    if edm == "Edm.Boolean" or isinstance(v, bool):
        return s.lower()
    return s


def sf_key(rec: dict, keys: list[str], types: dict) -> str:
    """The record's $metadata key as ``k=v|k=v`` (the extract's ``__raw_key__`` form, so ``person_of`` reads it)."""
    return "|".join(f"{k}={norm(rec.get(k), types.get(k))}" for k in keys)


def parse_key(key: str) -> dict[str, str]:
    # ponytail: a key value holding "|" would split wrongly; none of SF's person or code keys do
    return dict(p.split("=", 1) for p in key.split("|") if "=" in p)


def _scalars(rec: dict) -> dict:
    """A re-read row without navigation stubs (``{"__deferred": ...}``) and other nested values."""
    return {k: v for k, v in rec.items() if not isinstance(v, (dict, list))}


# ── re-read ──────────────────────────────────────────────────────────────────


def _quote(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def reread(conn, entity: str, cat: dict, people: Optional[set[str]] = None) -> list[dict]:
    """GET the target's rows of ``entity``: every effective-dated slice (fromDate 1900-01-01, gap 11), filtered to
    ``people`` with ``<person key> in (...)`` when the set is keyed by a filterable person property; otherwise the
    whole set. Reads only."""
    t = _type(cat, entity)
    kw = dict(FULL_HISTORY) if cat["sets"].get(entity, {}).get("effective_dated") else {}
    # the person property person_of reads first, so the filter ids and the people match (EmpEmployment has both)
    prop = next((k for k in PERSON_PROPS if k in t["keys"]), None)
    prop = prop if prop and t["properties"].get(prop, {}).get("filterable", True) else None
    if prop is None or people is None:
        return [_scalars(r) for r in conn.read_entity_set(entity, **kw).to_dict("records")]
    ids = sorted(people)
    out: list[dict] = []
    for i in range(0, len(ids), PERSON_FILTER_CHUNK):
        f = f"{prop} in {','.join(_quote(x) for x in ids[i:i + PERSON_FILTER_CHUNK])}"
        out += [_scalars(r) for r in conn.read_entity_set(entity, filter_expr=f, **kw).to_dict("records")]
    return out


def people_of(cat: dict, entity: str, payloads: list[dict]) -> set[str]:
    keys, types = keys_of(cat, entity), types_of(cat, entity)
    return {person_of(sf_key(p, keys, types)) for p in payloads}


# ── compare and per-record report ────────────────────────────────────────────


def reconcile_records(entity: str, sent: list[tuple[str, dict]], target: list[dict], cat: dict,
                      status_of: Optional[dict[str, dict]] = None) -> tuple[dict, list[dict]]:
    """(summary, per-record rows) for one entity. ``sent``: (move record key, payload); ``target``: the re-read rows
    (``reread``); ``status_of``: {move record key: {status, http_code, message}} of the load.

    Records join on the catalogue key, values compare normalised by Edm type, so a history row the load sent is
    found when the re-read holds its slice; only properties both sides carry are compared. Extra rows are target
    rows of the loaded people (or keys) the load did not send, such as history the target already held."""
    keys, types = keys_of(cat, entity), types_of(cat, entity)
    eff = bool(cat["sets"].get(entity, {}).get("effective_dated"))
    by_key = {sf_key(r, keys, types): r for r in target}
    sent_keys: set[str] = set()
    per_person: Counter = Counter()
    diffs: Counter = Counter()
    sample: list[dict] = []
    rows: list[dict] = []
    found = history_sent = history_found = 0
    missing: list[str] = []
    for rk, payload in sent:
        sk = sf_key(payload, keys, types)
        sent_keys.add(sk)
        who = person_of(sk)
        per_person[who] += 1
        t = by_key.get(sk)
        diff = sorted(p for p, v in payload.items() if t is not None and p in t and p not in keys
                      and norm(v, types.get(p)) != norm(t[p], types.get(p)))
        for p in diff:
            diffs[p] += 1
            if len(sample) < SAMPLE_CAP:
                sample.append({"key": sk, "field": p, "source": payload[p], "target": t[p] if t else None})
        is_history = eff and per_person[who] > 1
        history_sent += is_history
        if t is None:
            missing.append(sk)
        else:
            found += 1
            history_found += is_history
        st = (status_of or {}).get(rk) or {}
        rows.append({"entity": entity, "record_key": rk, "sf_key": sk, "sent_status": st.get("status"),
                     "http_code": st.get("http_code"), "message": st.get("message"), "found": t is not None,
                     "diff_fields": diff})
    extra = sorted(k for k in by_key if k not in sent_keys)
    summary = {"entity": entity, "effective_dated": eff, "source_rows": len(sent), "target_rows": len(target),
               "found": found, "missing": len(missing), "extra": len(extra),
               "missing_in_target": sorted(missing)[:SAMPLE_CAP], "extra_in_target": extra[:SAMPLE_CAP],
               "history_rows_sent": history_sent, "history_rows_found": history_found,
               "field_diffs": dict(diffs), "sample": sample,
               "records_with_diffs": sum(1 for r in rows if r["diff_fields"]),
               "failed_in_load": sum(1 for r in rows if r["sent_status"] == "failed")}
    return summary, rows


# ── before-image ─────────────────────────────────────────────────────────────


def image_key(cat: dict, entity: str, key: str) -> str:
    """What one before-image entry covers: the whole person (or object) on an effective-dated set, since a full
    purge restore replaces all of its slices; the one record key on any other set."""
    return person_of(key) if cat["sets"].get(entity, {}).get("effective_dated") else key


def before_image(entity: str, cat: dict, planned: list[dict], target: list[dict]) -> dict[str, list[dict]]:
    """{image key: the target rows it covers, as read before the load} for the ``planned`` payloads only. An
    empty list records that the target held nothing there, so a later run never mistakes the load's own rows for
    the before state."""
    keys, types = keys_of(cat, entity), types_of(cat, entity)
    out: dict[str, list[dict]] = {image_key(cat, entity, sf_key(p, keys, types)): [] for p in planned}
    for r in target:
        ik = image_key(cat, entity, sf_key(r, keys, types))
        if ik in out:
            out[ik].append(_scalars(r))
    return out


# ── undo plan ────────────────────────────────────────────────────────────────


def undo_plan(entity: str, cat: dict, wave: int, sent_keys: list[str], images: dict[str, list[dict]]) -> dict:
    """What undoing the load of ``entity`` takes, from the catalogue and SAP's rules (module docstring):

    - effective-dated set: every loaded person with a before-image re-upserted with purgeType=full (their slices
      as before, the load's removed); a person new to the target is deleted key by key if the set is deletable;
    - any other set: changed keys re-upserted (incremental) from the before-image; new keys deleted if deletable;
    - whatever the catalogue does not allow, or has no before-image, is listed as not undoable with the reason."""
    s = cat["sets"].get(entity, {})
    keys, types = keys_of(cat, entity), types_of(cat, entity)
    eff, deletable, upsertable = bool(s.get("effective_dated")), bool(s.get("deletable")), bool(s.get("upsertable"))
    before = {sf_key(r, keys, types) for rows in images.values() for r in rows}
    restore: list[str] = []
    delete: list[str] = []
    stuck: dict[str, list[str]] = {}
    for k in dict.fromkeys(sent_keys):
        ik = image_key(cat, entity, k)
        if ik not in images:
            stuck.setdefault(NO_IMAGE, []).append(k)
        elif images[ik] and (eff or k in before):  # restore the person (or key) as it was
            if upsertable:
                restore.append(ik)
            else:
                stuck.setdefault(NO_UPSERT, []).append(k)
        elif deletable:  # the load added it
            delete.append(k)
        else:
            stuck.setdefault(NO_DELETE, []).append(k)
    restore = list(dict.fromkeys(restore))
    return {"entity": entity, "wave": wave, "effective_dated": eff, "deletable": deletable, "upsertable": upsertable,
            "restore": {"purge_type": "full" if eff else "incremental", "keys": restore},
            "delete": delete, "not_undoable": [{"reason": r, "keys": ks} for r, ks in stuck.items()],
            "notes": [] if eff or not restore else [INCREMENTAL_LIMIT]}


def undo_counts(plan: dict) -> dict:
    """The undo plan without key lists: what the screen and the approver see."""
    return {"entity": plan["entity"], "wave": plan["wave"], "effective_dated": plan["effective_dated"],
            "restore_purge_type": plan["restore"]["purge_type"], "restore": len(plan["restore"]["keys"]),
            "delete": len(plan["delete"]), "not_undoable": sum(len(x["keys"]) for x in plan["not_undoable"]),
            "reasons": [x["reason"] for x in plan["not_undoable"]] + plan["notes"]}


def undo_hash(plans: list[dict]) -> str:
    """What an undo approval is bound to: every key it restores or deletes. A new reconciliation voids it."""
    return hashlib.sha256(json.dumps(plans, sort_keys=True, default=str).encode()).hexdigest()


def undo_approval_hash(recon_id: str, plan_hash: Optional[str]) -> str:
    """The move_plan_approvals hash of an undo: never equal to a load's plan hash, so a load approval never
    authorises an undo and the reverse."""
    return f"undo:{recon_id}:{plan_hash}"


def restore_payload(row: dict, cat: dict, entity: str) -> dict:
    """A before-image row as an upsert payload: the properties the catalogue lets an upsert write (keys always),
    blanks left out, dates back in OData form."""
    props = _type(cat, entity)["properties"]
    out = {}
    for p, v in row.items():
        d = props.get(p)
        if d is None or not (d.get("key") or d.get("upsertable", True)) or norm(v) is None:
            continue
        out[p] = _odata_date(v) if d.get("type") in _DATES else v
    return out


_KEY_LITERAL = {"Edm.Int64": "{}L", "Edm.Decimal": "{}M", "Edm.Int32": "{}", "Edm.Int16": "{}", "Edm.Byte": "{}",
                "Edm.Boolean": "{}", "Edm.Double": "{}d", "Edm.Guid": "guid'{}'"}


def key_path(entity: str, key: str, cat: dict) -> str:
    """The OData V2 address of one record, ``Set(k1='a',k2=datetime'2020-01-01T00:00:00')``, typed by $metadata."""
    types, parts = types_of(cat, entity), parse_key(key)
    lit = []
    for k in keys_of(cat, entity):
        v, edm = parts.get(k, ""), types.get(k)
        if edm in _DATES:
            ts = pd.to_datetime(v, utc=True)
            lit.append(f"{k}=datetime'{ts.strftime('%Y-%m-%dT%H:%M:%S')}'")
        elif edm in _KEY_LITERAL:
            lit.append(f"{k}={_KEY_LITERAL[edm].format(v)}")
        else:
            lit.append(f"{k}={_quote(v)}")
    return f"{entity}({','.join(lit)})"


def undo_steps(plans: list[dict], images: dict[str, dict[str, list[dict]]], cat: dict) -> list[dict]:
    """Load steps (``instance_move.load``) for an undo: one restore upsert step per entity in the load's wave
    order, batched by whole person (``person_batches``: a full purge never splits a person), then one delete step
    per entity in reverse wave order (children before parents)."""
    from api.services.migration.instance_move import person_batches

    out = []
    for p in plans:
        e = p["entity"]
        keys, types = keys_of(cat, e), types_of(cat, e)
        want = set(p["restore"]["keys"])
        recs = [(sf_key(r, keys, types), restore_payload(r, cat, e))
                for ik, rows in (images.get(e) or {}).items() if ik in want for r in rows]
        if recs:
            step = {"entity": e, "wave": p["wave"], "method": "upsert", "pass": 1,
                    "purge_type": p["restore"]["purge_type"], "undo": "restore"}
            out.append({**step, "batches": person_batches(step, recs)})
    for p in plans:
        if p["delete"]:
            recs = [(k, {"path": key_path(p["entity"], k, cat)}) for k in p["delete"]]
            out.append({"entity": p["entity"], "wave": DELETE_WAVE_BASE - p["wave"], "method": "delete", "pass": 1,
                        "undo": "delete", "batches": [recs[i:i + 1000] for i in range(0, len(recs), 1000)]})
    return out
