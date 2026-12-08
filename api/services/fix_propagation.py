"""Fix propagation: one approved fix, offered to every record that has the same defect.

A steward fixes MRP controller on material 4711 in plant 1000 (MARC, key MATNR=4711|WERKS=1000). The same rule fails
on the material's other plants (MATNR=4711|WERKS=2000): those are the same key's other org-level extensions (MARC
plants and MVKE sales areas for a material; KNB1 company codes and KNVV sales areas for a customer). A record that a
steward merged as a duplicate (dedup_candidates, status merged) carries the same defect under its partner's key.

Each such record with an open issue on the same rule gets a linked item: the same field and value, proposal_source
'propagated', parent_item_id the item it came from. The items go into a draft batch of their own, so they pass
maker-checker like any other fix; nothing is accepted for anyone. Only fields the parent already carries are proposed,
never a new one.

On a dedup merge the losing record's open issues close (resolution 'merged') and its pending fixes move on to the
survivor the same way.
"""
from __future__ import annotations

import json
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.services.remediation import ANCHOR, _key_parts, has_value, store_batch

OPEN = ("open", "in_progress", "waiting_sap", "waiting_requester")
PENDING_BATCH = ("draft", "approved", "awaiting_load")

# A fix still pending for the same record and rule: no second offer.
_NOT_PENDING = """NOT EXISTS (SELECT 1 FROM remediation_items x JOIN remediation_batches xb ON xb.id = x.batch_id
                      WHERE x.tenant_id = ri.tenant_id AND x.check_id = ri.check_id AND x.record_key = ri.record_key
                        AND xb.status IN ('draft', 'approved', 'awaiting_load'))"""

# Other extensions: the same module and rule, a different key that holds the parent's anchor part (MATNR=4711).
SIBLINGS_SQL = f"""
    WITH p AS (SELECT * FROM jsonb_to_recordset(CAST(:parents AS jsonb))
                 AS p(id text, module text, check_id text, record_key text, part text))
    SELECT p.id AS parent_id, ri.id AS issue_id, ri.scope, ri.module, ri.check_id, ri.record_key, ri.grain
      FROM p JOIN record_issues ri
        ON ri.tenant_id = CAST(:tid AS uuid) AND ri.module = p.module AND ri.check_id = p.check_id
       AND ri.record_key <> p.record_key
       AND strpos('|' || ri.record_key || '|', '|' || p.part || '|') > 0
     WHERE ri.status IN {OPEN} AND {_NOT_PENDING}
     ORDER BY ri.record_key"""

# Duplicates: the exact key under the partner's anchor value.
TARGETS_SQL = f"""
    WITH p AS (SELECT * FROM jsonb_to_recordset(CAST(:targets AS jsonb))
                 AS p(id text, module text, check_id text, record_key text))
    SELECT p.id AS parent_id, ri.id AS issue_id, ri.scope, ri.module, ri.check_id, ri.record_key, ri.grain
      FROM p JOIN record_issues ri
        ON ri.tenant_id = CAST(:tid AS uuid) AND ri.module = p.module AND ri.check_id = p.check_id
       AND ri.record_key = p.record_key
     WHERE ri.status IN {OPEN} AND {_NOT_PENDING}
     ORDER BY ri.record_key"""

MERGED_SQL = """
    SELECT record_key_a, record_key_b FROM dedup_candidates
     WHERE tenant_id = CAST(:tid AS uuid) AND status = 'merged' AND object_type = ANY(:types)
       AND (record_key_a = ANY(:keys) OR record_key_b = ANY(:keys))"""

PARENTS_SQL = """
    SELECT it.id::text AS id, it.module, it.check_id, it.record_key, it.field, it.proposed_value, it.confidence,
           it.scope
      FROM remediation_items it
     WHERE it.batch_id = CAST(:bid AS uuid) AND it.field IS NOT NULL"""

CLOSE_LOSER_SQL = f"""
    WITH closed AS (
        UPDATE record_issues ri SET status = 'resolved', resolution = 'merged', resolved_at = now(), updated_at = now()
         WHERE ri.tenant_id = CAST(:tid AS uuid) AND ri.status IN {OPEN} AND ri.record_key = ANY(:keys)
           AND ri.module = ANY(:types)
        RETURNING ri.id)
    INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, to_value, note)
    SELECT CAST(:tid AS uuid), id, CAST(:uid AS uuid), :label, 'status', 'resolved', :note FROM closed"""

LOSER_FIXES_SQL = """
    SELECT it.id::text AS id, it.module, it.check_id, it.record_key, it.field, it.proposed_value, it.confidence,
           it.scope
      FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
     WHERE it.tenant_id = CAST(:tid AS uuid) AND b.status IN ('draft', 'approved', 'awaiting_load')
       AND it.module = ANY(:types) AND it.field IS NOT NULL
       AND split_part(it.record_key, '|', 1) = ANY(:keys)"""


def anchor(module: str, record_key: str) -> Optional[tuple[str, str]]:
    """The key part that names the object (MATNR, KUNNR, ...): the module's anchor field, else the first part."""
    parts = _key_parts(record_key)
    field = ANCHOR.get(module, (None, None))[1]
    if field and field in parts:
        return field, parts[field]
    first = record_key.split("|", 1)[0]
    return tuple(first.split("=", 1)) if "=" in first else None  # type: ignore[return-value]


def swap(record_key: str, field: str, value: str) -> str:
    """The same record key with the anchor part set to another object's value."""
    return "|".join(f"{field}={value}" if p.split("=", 1)[0] == field else p for p in record_key.split("|"))


def aliases(module: str) -> list[str]:
    """Every module name that shares the module's anchor table (material and material_master, ...)."""
    a = ANCHOR.get(module)
    return sorted({module, *(m for m, x in ANCHOR.items() if a and x == a)})


def _bare(key: str) -> str:
    first = key.split("|", 1)[0]
    return first.split("=", 1)[1] if "=" in first else first


def _item(parent: dict, row, via: str) -> dict:
    return {"issue_id": str(row.issue_id), "scope": row.scope, "module": row.module, "check_id": row.check_id,
            "record_key": row.record_key, "grain": row.grain or str(parent["field"]).split(".", 1)[0],
            "field": parent["field"], "current_value": None, "proposed_value": parent["proposed_value"],
            "proposal_source": "propagated", "confidence": parent.get("confidence"),
            "basis": f"same fix as {parent['record_key']} ({via})", "parent_item_id": parent["id"], "via": via}


def offers(session: Session, tenant_id: str, parents: list[dict]) -> list[dict]:
    """Linked items for every other extension and merged duplicate of the parents' records with the same open
    defect. Parents without a value propose nothing."""
    parents = [p for p in parents if has_value(p.get("proposed_value"))]
    if not parents:
        return []
    by_id = {p["id"]: p for p in parents}
    out: dict[tuple[str, str], dict] = {}
    rows = []
    for p in parents:
        a = anchor(p["module"], p["record_key"])
        if a and "|" in p["record_key"]:  # a bare object key has no extensions
            rows.append({"id": p["id"], "module": p["module"], "check_id": p["check_id"],
                         "record_key": p["record_key"], "part": f"{a[0]}={a[1]}"})
    if rows:
        for r in session.execute(text(SIBLINGS_SQL), {"tid": tenant_id, "parents": json.dumps(rows)}):
            out.setdefault((r.check_id, r.record_key), _item(by_id[r.parent_id], r, "extension"))

    targets = []
    for module in sorted({p["module"] for p in parents}):
        group = [p for p in parents if p["module"] == module]
        keyed = [(p, anchor(module, p["record_key"])) for p in group]
        values = sorted({a[1] for _, a in keyed if a} | {f"{a[0]}={a[1]}" for _, a in keyed if a})
        if not values:
            continue
        partner: dict[str, set[str]] = {}
        for ka, kb in session.execute(text(MERGED_SQL), {"tid": tenant_id, "types": aliases(module), "keys": values}):
            partner.setdefault(_bare(ka), set()).add(_bare(kb))
            partner.setdefault(_bare(kb), set()).add(_bare(ka))
        for p, a in keyed:
            if not a:
                continue
            for other in sorted(partner.get(a[1], ())):
                targets.append({"id": p["id"], "module": module, "check_id": p["check_id"],
                                "record_key": swap(p["record_key"], a[0], other)})
    if targets:
        for r in session.execute(text(TARGETS_SQL), {"tid": tenant_id, "targets": json.dumps(targets)}):
            out.setdefault((r.check_id, r.record_key), _item(by_id[r.parent_id], r, "duplicate"))

    own = {(p["check_id"], p["record_key"]) for p in parents}
    return [i for k, i in out.items() if k not in own]


def _summary(items: list[dict]) -> dict:
    return {"count": len(items), "extensions": sum(1 for i in items if i["via"] == "extension"),
            "duplicates": sum(1 for i in items if i["via"] == "duplicate"),
            "items": [{k: i[k] for k in ("parent_item_id", "record_key", "check_id", "field", "proposed_value",
                                         "via")} for i in items]}


def preview(session: Session, tenant_id: str, batch_id: str) -> dict:
    """What approving the batch would offer: counts by kind and the records, for the batch screen."""
    parents = [dict(r._mapping) for r in session.execute(text(PARENTS_SQL), {"bid": batch_id})]
    return _summary(offers(session, tenant_id, parents))


CLEANING_SQL = """
    SELECT id::text AS id, object_type, record_key, check_id, field, record_data_after
      FROM cleaning_queue WHERE id = CAST(:iid AS uuid) AND tenant_id = CAST(:tid AS uuid)"""


def preview_cleaning(session: Session, tenant_id: str, item_id: str) -> Optional[dict]:
    """The same preview for one cleaning-queue proposal: other extensions and merged duplicates with the same open
    defect. None when the proposal does not exist; empty when it names no check or field to match on."""
    row = session.execute(text(CLEANING_SQL), {"iid": item_id, "tid": tenant_id}).fetchone()
    if row is None:
        return None
    table, key = ANCHOR.get(row.object_type, (None, None))
    field = row.field if row.field and "." in row.field else (f"{table}.{row.field}" if table and row.field else None)
    value = (row.record_data_after or {}).get(row.field) if row.field else None
    rk = row.record_key if "=" in row.record_key or key is None else f"{key}={row.record_key}"
    if not row.check_id or field is None or value is None:
        return _summary([])
    parent = {"id": row.id, "module": row.object_type, "check_id": row.check_id, "record_key": rk, "field": field,
              "proposed_value": str(value), "confidence": None}
    return _summary(offers(session, tenant_id, [parent]))


def draft(session: Session, tenant_id: str, batch_id: str, name: str, user_id: Optional[str],
          user_label: Optional[str]) -> Optional[dict]:
    """The linked draft batch for an approved batch, or None when no other record has the defect. The person who
    approved is its maker, so a second person checks it."""
    parents = [dict(r._mapping) for r in session.execute(text(PARENTS_SQL), {"bid": batch_id})]
    items = offers(session, tenant_id, parents)
    if not items:
        return None
    return store_batch(session, tenant_id, f"{name} (also applies)",
                       json.dumps({"propagated_from": str(batch_id)}),
                       [{k: v for k, v in i.items() if k != "via"} for i in items], user_id, user_label)


def merge_handover(session: Session, tenant_id: str, object_type: str, survivor_key: str, merged_key: str,
                   user_id: Optional[str], user_label: Optional[str]) -> dict:
    """After a dedup merge: close the losing record's open issues and pass its pending fixes on to the survivor
    (a linked draft batch, maker-checker as usual). Returns what happened, for the merge response."""
    types = aliases(object_type)
    loser, survivor = _bare(merged_key), _bare(survivor_key)
    keys = []
    for m in types:
        a = ANCHOR.get(m)
        keys += [f"{a[1]}={loser}"] if a else []
    keys = sorted(set(keys) | {merged_key, loser})
    note = f"merged into {survivor_key}"
    # every key of the loser: the object row and its extensions (MATNR=10, MATNR=10|WERKS=1000, ...)
    all_keys = [r[0] for r in session.execute(text(
        "SELECT DISTINCT record_key FROM record_issues WHERE tenant_id = CAST(:tid AS uuid) AND module = ANY(:types) "
        "AND split_part(record_key, '|', 1) = ANY(:keys)"), {"tid": tenant_id, "types": types, "keys": keys})]
    closed = session.execute(text(CLOSE_LOSER_SQL), {"tid": tenant_id, "keys": all_keys, "types": types,
                                                     "uid": user_id, "label": user_label, "note": note}).rowcount \
        if all_keys else 0
    fixes = [dict(r._mapping) for r in session.execute(text(LOSER_FIXES_SQL),
                                                       {"tid": tenant_id, "types": types, "keys": keys})]
    items = []
    for f in fixes:
        if not has_value(f.get("proposed_value")):
            continue
        a = anchor(f["module"], f["record_key"])
        if not a:
            continue
        key = swap(f["record_key"], a[0], survivor)
        items.append({"issue_id": None, "scope": f["scope"], "module": f["module"], "check_id": f["check_id"],
                      "record_key": key, "grain": str(f["field"]).split(".", 1)[0], "field": f["field"],
                      "current_value": None, "proposed_value": f["proposed_value"], "proposal_source": "propagated",
                      "confidence": f.get("confidence"), "basis": f"fix carried over from merged {merged_key}",
                      "parent_item_id": f["id"]})
    batch = store_batch(session, tenant_id, f"Merged {merged_key} into {survivor_key}",
                        json.dumps({"merged_from": merged_key, "survivor": survivor_key}),
                        items, user_id, user_label) if items else None
    return {"issues_closed": closed, "fixes_carried": len(items), "batch_id": batch["id"] if batch else None}
