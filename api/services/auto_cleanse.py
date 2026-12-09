"""Unattended auto-cleanse: apply only the fixes calibrated confidence vouches for, inside a hard blast-radius cap.

Opt-in per tenant (``auto_cleanse_settings.enabled``, default off). The flow is always plan, then apply:

* ``plan`` is the dry run. It writes nothing to SAP. It picks the batch items whose calibrated lower bound
  (api/services/fix_calibration.py, the Wilson interval of how often stewards kept such a proposal) reaches the
  tenant's floor, cuts the list at the cap, and stores the report plus one ``auto_cleanse_changes`` row per change.
  Those rows hold the old and the new value and are the rollback record.
* ``apply`` turns a dry run into a normal batch write-back run (the same worker, stale-value check and SAP RETURN
  check as a human send). It refuses first, before it touches anything, unless MERIDIAN_LIVE_WRITEBACK_ENABLED is on.
* ``rollback`` queues the reverse run (new value back to old) the same way, behind the same flag.

An uncalibrated proposal (too few steward decisions) is never eligible: the rule's own label is not enough.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Callable, Optional

from sqlalchemy import text

from api.config import settings as app_settings
from api.services import fix_calibration as fc

# No setting can lift the cap above this, whatever a tenant stores.
HARD_CAP = 500
DEFAULTS = {"enabled": False, "min_lower_bound": 0.95, "max_records": 100, "max_share": 0.05}
ACTOR = "auto_cleanse"

LIVE_OFF = ("Live write-back is off (MERIDIAN_LIVE_WRITEBACK_ENABLED). Nothing was sent to SAP; the dry run and the "
            "rollback record are kept.")


class Blocked(Exception):
    """An apply or rollback that must not go ahead; the message is the reason shown to the user."""


def cap(cfg: dict, total: int) -> int:
    """How many records one run may change: the setting, the share of the batch, and HARD_CAP, whichever is least."""
    return max(0, min(int(cfg["max_records"]), int(total * float(cfg["max_share"])), HARD_CAP))


def select_eligible(items: list[dict], curves: dict[str, list[dict]], cfg: dict,
                    supported: Callable[[dict], bool]) -> tuple[list[dict], list[dict]]:
    """(chosen, skipped). Chosen are unreviewed rule proposals with a value, a BAPI mapping and a calibrated lower
    bound at or above the floor, highest bound first, cut at the cap. Each skipped entry says why."""
    ok, skipped = [], []
    for i in items:
        src = i.get("origin_source") or i.get("proposal_source")
        label = i.get("origin_confidence") or i.get("confidence")
        why = None
        if i.get("proposal_source") != src or src not in curves or label not in fc.SCORE:
            why = "not an unreviewed calibrated proposal"
        elif not supported(i):
            why = "no BAPI mapping for the field"
        else:
            cal = fc.calibrate(curves[src], fc.SCORE[label], label)
            if not cal["calibrated"]:
                why = cal["reason"]
            elif cal["low"] < float(cfg["min_lower_bound"]):
                why = f"calibrated lower bound {cal['low']:.2f} is under the floor {float(cfg['min_lower_bound']):.2f}"
            else:
                ok.append({**i, "_low": cal["low"]})
        if why:
            skipped.append({"item_id": str(i.get("id")), "record_key": i.get("record_key"), "field": i.get("field"),
                            "reason": why})
    ok.sort(key=lambda x: -x["_low"])
    limit = cap(cfg, len(items))
    for i in ok[limit:]:
        skipped.append({"item_id": str(i.get("id")), "record_key": i.get("record_key"), "field": i.get("field"),
                        "reason": f"over the blast-radius cap of {limit}"})
    return ok[:limit], skipped


async def get_settings(db, tid: str) -> dict:
    r = (await db.execute(text("SELECT enabled, min_lower_bound, max_records, max_share, updated_by, updated_at "
                               "FROM auto_cleanse_settings WHERE tenant_id = :t"), {"t": tid})).fetchone()
    if not r:
        return {**DEFAULTS, "updated_by": None, "updated_at": None}
    return {"enabled": bool(r[0]), "min_lower_bound": float(r[1]), "max_records": int(r[2]),
            "max_share": float(r[3]), "updated_by": r[4], "updated_at": r[5].isoformat() if r[5] else None}


async def audit(db, tid: str, user: str, action: str, run_id: str, after: dict) -> None:
    await db.execute(text(
        "INSERT INTO audit_log (tenant_id, actor_user_id, actor_email, action, entity_type, entity_id, method, path, "
        "status_code, after_json) VALUES (:t, (SELECT id FROM users WHERE CAST(id AS text) = :u AND tenant_id = :t), "
        "NULLIF(:l, ''), :a, 'auto_cleanse_run', :ei, 'POST', '/api/v1/auto-cleanse', 200, CAST(:af AS jsonb))"),
        {"t": tid, "u": user, "l": user, "a": action, "ei": run_id, "af": json.dumps(after, default=str)})


async def save_settings(db, tid: str, user: str, body: dict) -> dict:
    cfg = {**await get_settings(db, tid), **body}
    await db.execute(text(
        "INSERT INTO auto_cleanse_settings (tenant_id, enabled, min_lower_bound, max_records, max_share, updated_by, "
        "updated_at) VALUES (:t, :e, :lb, :mr, :ms, :u, now()) ON CONFLICT (tenant_id) DO UPDATE SET "
        "enabled = :e, min_lower_bound = :lb, max_records = :mr, max_share = :ms, updated_by = :u, updated_at = now()"),
        {"t": tid, "e": cfg["enabled"], "lb": cfg["min_lower_bound"], "mr": min(int(cfg["max_records"]), HARD_CAP),
         "ms": cfg["max_share"], "u": user})
    await audit(db, tid, user, "auto_cleanse.settings", tid, {k: cfg[k] for k in DEFAULTS})
    return await get_settings(db, tid)


async def plan(db, tid: str, batch_id: str, user: str) -> dict:
    """Dry run. Reads the batch, stores the report and the rollback record, sends nothing anywhere."""
    from api.routes.remediation import _items
    from api.routes.writeback import field_support
    from api.services.remediation import has_value

    cfg = await get_settings(db, tid)
    if not cfg["enabled"]:
        raise Blocked("Auto-cleanse is off for this tenant. Switch it on in its settings first.")
    items = [i for i in await _items(db, batch_id)
             if i.get("field") and has_value(i.get("proposed_value"))]
    curves = await db.run_sync(lambda s: fc.load(s, tid))
    chosen, skipped = select_eligible(
        items, curves, cfg,
        lambda i: bool(field_support(i["module"], {"field": i["field"], "record_key": i["record_key"]})["supported"]))
    report = {"batch_items": len(items), "eligible": len(chosen), "skipped": len(skipped),
              "cap": cap(cfg, len(items)), "min_lower_bound": cfg["min_lower_bound"], "skipped_detail": skipped[:200]}
    run_id = str(uuid.uuid4())
    await db.execute(text("INSERT INTO auto_cleanse_runs (id, tenant_id, batch_id, status, report, created_by) "
                          "VALUES (:id, :t, :b, 'dry_run', CAST(:r AS jsonb), :u)"),
                     {"id": run_id, "t": tid, "b": batch_id, "r": json.dumps(report, default=str), "u": user})
    if chosen:
        await db.execute(text(
            "INSERT INTO auto_cleanse_changes (tenant_id, run_id, item_id, system_id, module, record_key, field, "
            "old_value, new_value, confidence_low) VALUES (:t, :r, :i, :s, :m, :k, :f, CAST(:o AS jsonb), "
            "CAST(:n AS jsonb), :lo)"),
            [{"t": tid, "r": run_id, "i": i.get("id"), "s": str(i["scope"]), "m": i["module"], "k": i["record_key"],
              "f": i["field"], "o": json.dumps(i.get("current_value"), default=str),
              "n": json.dumps(i["proposed_value"], default=str), "lo": i["_low"]} for i in chosen])
    await audit(db, tid, user, "auto_cleanse.dry_run", run_id, report | {"skipped_detail": None})
    return {"run_id": run_id, "status": "dry_run", "report": report}


async def _block(db, tid: str, run_id: str, user: str, reason: str) -> None:
    await db.execute(text("UPDATE auto_cleanse_runs SET status = 'blocked', block_reason = :r WHERE id = :id "
                          "AND tenant_id = :t"), {"r": reason, "id": run_id, "t": tid})
    await audit(db, tid, user, "auto_cleanse.blocked", run_id, {"reason": reason})


async def _send(db, tid: str, run: dict, rows: list[dict], user: str, enqueue: Callable[[str, str], Any],
                reverse: bool) -> str:
    """Create the write-back run with its records and queue it. The only code here that leads to SAP."""
    wb_id = str(uuid.uuid4())
    by: dict[tuple, tuple[dict, dict]] = {}
    for r in rows:
        new, old = (r["old_value"], r["new_value"]) if reverse else (r["new_value"], r["old_value"])
        ch, based = by.setdefault((r["system_id"], r["module"], r["record_key"]), ({}, {}))
        ch[r["field"]], based[r["field"]] = new, old
    await db.execute(text(
        "INSERT INTO writeback_runs (id, tenant_id, batch_id, status, requested_by, requested_label) "
        "VALUES (:id, :t, :b, 'queued', :u, :u)"), {"id": wb_id, "t": tid, "b": run["batch_id"], "u": ACTOR})
    await db.execute(text(
        "INSERT INTO writeback_run_records (tenant_id, run_id, seq, system_id, module, record_key, changes, based_on) "
        "VALUES (:t, :r, :seq, :s, :m, :k, CAST(:c AS jsonb), CAST(:b AS jsonb))"),
        [{"t": tid, "r": wb_id, "seq": n, "s": s, "m": m, "k": k, "c": json.dumps(ch, default=str),
          "b": json.dumps(based, default=str)} for n, ((s, m, k), (ch, based)) in enumerate(sorted(by.items()))])
    await db.commit()
    enqueue(wb_id, tid)
    return wb_id


async def _load(db, tid: str, run_id: str, kind: str, status: str) -> tuple[dict, list[dict]]:
    r = (await db.execute(text("SELECT id, batch_id, kind, status, of_run_id FROM auto_cleanse_runs "
                               "WHERE id = :id AND tenant_id = :t"), {"id": run_id, "t": tid})).fetchone()
    if not r:
        raise Blocked("Run not found.")
    run = {"id": str(r[0]), "batch_id": str(r[1]), "kind": r[2], "status": r[3], "of_run_id": r[4]}
    if run["kind"] != kind or run["status"] != status:
        raise Blocked(f"Only a {kind} run in status {status} can be used here; this one is {run['kind']} {run['status']}.")
    rows = (await db.execute(text("SELECT system_id, module, record_key, field, old_value, new_value "
                                  "FROM auto_cleanse_changes WHERE run_id = :id AND tenant_id = :t"),
                             {"id": run_id, "t": tid})).fetchall()
    return run, [dict(zip(("system_id", "module", "record_key", "field", "old_value", "new_value"), x)) for x in rows]


async def apply(db, tid: str, run_id: str, user: str, enqueue: Optional[Callable[[str, str], Any]] = None) -> dict:
    """Send a dry run. The live write-back flag is the first check; with it off nothing is queued and nothing is sent."""
    run, rows = await _load(db, tid, run_id, "forward", "dry_run")
    if not app_settings.live_writeback_enabled:
        await _block(db, tid, run_id, user, LIVE_OFF)
        await db.commit()
        raise Blocked(LIVE_OFF)
    if not (await get_settings(db, tid))["enabled"]:
        raise Blocked("Auto-cleanse is off for this tenant.")
    from api.services.sandbox import held_back
    if await held_back(db, tid, "writeback", "auto_cleanse", run_id):
        raise Blocked("Sandbox mode is on; nothing is sent to SAP.")
    if not rows:
        raise Blocked("The dry run found nothing eligible.")
    if enqueue is None:
        from api.routes.writeback import _enqueue as enqueue
    wb_id = await _send(db, tid, run, rows, user, enqueue, reverse=False)
    await db.execute(text("UPDATE auto_cleanse_runs SET status = 'queued', writeback_run_id = :w, applied_at = now(), "
                          "applied_by = :u WHERE id = :id AND tenant_id = :t"),
                     {"w": wb_id, "u": user, "id": run_id, "t": tid})
    await audit(db, tid, user, "auto_cleanse.apply", run_id, {"writeback_run_id": wb_id, "records": len(rows)})
    await db.commit()
    return {"run_id": run_id, "status": "queued", "writeback_run_id": wb_id}


async def rollback(db, tid: str, run_id: str, user: str,
                   enqueue: Optional[Callable[[str, str], Any]] = None) -> dict:
    """One click: queue the reverse run for an applied run. Same flag, same worker, same stale-value check."""
    run, rows = await _load(db, tid, run_id, "forward", "queued")
    if not app_settings.live_writeback_enabled:
        await _block(db, tid, run_id, user, LIVE_OFF)
        await db.commit()
        raise Blocked(LIVE_OFF)
    if enqueue is None:
        from api.routes.writeback import _enqueue as enqueue
    rb_id = str(uuid.uuid4())
    await db.execute(text("INSERT INTO auto_cleanse_runs (id, tenant_id, batch_id, kind, of_run_id, status, report, "
                          "created_by) VALUES (:id, :t, :b, 'rollback', :o, 'queued', '{}', :u)"),
                     {"id": rb_id, "t": tid, "b": run["batch_id"], "o": run_id, "u": user})
    await db.execute(text("INSERT INTO auto_cleanse_changes (tenant_id, run_id, system_id, module, record_key, field, "
                          "old_value, new_value) SELECT tenant_id, :n, system_id, module, record_key, field, "
                          "new_value, old_value FROM auto_cleanse_changes WHERE run_id = :o AND tenant_id = :t"),
                     {"n": rb_id, "o": run_id, "t": tid})
    wb_id = await _send(db, tid, run, rows, user, enqueue, reverse=True)
    await db.execute(text("UPDATE auto_cleanse_runs SET writeback_run_id = :w, applied_at = now(), applied_by = :u "
                          "WHERE id = :id AND tenant_id = :t"), {"w": wb_id, "u": user, "id": rb_id, "t": tid})
    await db.execute(text("UPDATE auto_cleanse_runs SET status = 'rolled_back' WHERE id = :id AND tenant_id = :t"),
                     {"id": run_id, "t": tid})
    await audit(db, tid, user, "auto_cleanse.rollback", run_id, {"rollback_run_id": rb_id, "writeback_run_id": wb_id})
    await db.commit()
    return {"run_id": rb_id, "status": "queued", "writeback_run_id": wb_id}
