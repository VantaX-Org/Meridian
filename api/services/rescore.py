"""Targeted re-score after a batch is approved or uploaded: only the records the batch changed, only the rules that
read a changed field. The record's stored failing values (finding_records) with the batch's new values laid over
them run through the same check engine; records that now pass have their open issue resolved, and the object's DQS
is recomputed from the run's findings less those records. The result is provisional until the next extract reads
the source again (the extract re-opens any issue that still fails there)."""

from __future__ import annotations

import asyncio
import json

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.services.remediation import _key_parts, has_value, module_rules

LABEL = "provisional until next extract"
OPEN = "('open', 'in_progress', 'waiting_sap', 'waiting_requester')"

ITEMS_SQL = """
    SELECT module, check_id, record_key, field, proposed_value FROM remediation_items
     WHERE tenant_id = CAST(:tid AS uuid) AND batch_id = CAST(:bid AS uuid) AND field IS NOT NULL"""

FAILING_SQL = """
    SELECT check_id, record_key, field_values FROM finding_records
     WHERE tenant_id = CAST(:tid AS uuid) AND version_id = CAST(:vid AS uuid) AND module = :m
       AND check_id = ANY(:checks) AND record_key = ANY(:keys)"""

RESOLVE_SQL = f"""
    WITH done AS (
        UPDATE record_issues ri SET status = 'resolved', resolution = 'rescored', resolved_at = now(), updated_at = now()
          FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(check_id text, record_key text)
         WHERE ri.tenant_id = CAST(:tid AS uuid) AND ri.module = :m AND ri.check_id = x.check_id
           AND ri.record_key = x.record_key AND ri.status IN {OPEN}
        RETURNING ri.id)
    INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, to_value, note)
    SELECT CAST(:tid AS uuid), id, CAST(:uid AS uuid), :label, 'status', 'resolved', :note FROM done"""


def fixes_of(items: list[dict]) -> dict[str, dict[str, dict[str, str]]]:
    """{module: {record_key: {TABLE.FIELD: new value}}} for items that carry a value."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for i in items:
        if i.get("field") and has_value(i.get("proposed_value")):
            out.setdefault(i["module"], {}).setdefault(i["record_key"], {})[str(i["field"]).upper()] = \
                str(i["proposed_value"])
    return out


def touched_rules(module: str, changed: set[str]) -> list[str]:
    """The module's rules that check one of the changed fields."""
    return [rid for rid, r in module_rules(module).items() if str(r.get("field") or "").upper() in changed]


def passing(module: str, tenant_id: str, check_id: str, rows: list[tuple[str, dict]]) -> set[str]:
    """Record keys of ``rows`` ([(record_key, values)]) that ``check_id`` no longer fails. Trusts the engine's key
    only when every failing key is one of the frame's keys; otherwise (or on a rule error) nothing passes."""
    from checks.runner import run_checks

    recs = [{**vals, **{f"{t}.{k}": v for t in {f.split(".")[0] for f in vals} for k, v in _key_parts(key).items()
                        if f"{t}.{k}" not in vals}} for key, vals in rows]
    keys = {key for key, _ in rows}
    seen: dict[str, set[str] | None] = {}

    def keep(r) -> None:
        if r.check_id == check_id:
            fk = getattr(r, "_all_failing_keys", None)
            seen[check_id] = None if r.error else {str(k) for k in (fk if fk is not None else r.failing_record_keys)}

    off = {rid: {"enabled": False} for rid in module_rules(module) if rid != check_id}
    run_checks(module, pd.DataFrame(recs), tenant_id, overrides=off, on_result=keep)
    failing = seen.get(check_id)
    if failing is None or not failing <= keys:
        return set()
    return keys - failing


async def rescore_batch(db: AsyncSession, tenant_id: str, batch_id: str, user_id: str | None,
                        user_label: str | None) -> dict:
    from agents.config_impact import _load_impact_rules
    from api.services.simulate_fix import apply_fixes, delta_of, load_object_run, load_waves, rebuild, receipt_of
    from api.services.scoring import scoring_config

    p = {"tid": tenant_id, "bid": batch_id}
    items = [dict(r) for r in (await db.execute(text(ITEMS_SQL), p)).mappings().all()]
    out: list[dict] = []
    for module, fixes in fixes_of(items).items():
        run = await load_object_run(db, tenant_id, module, None, None)
        if run is None:
            out.append({"module": module, "run_id": None, "resolved": 0, "rules_run": [], "unscored": True})
            continue
        changed = {f for v in fixes.values() for f in v}
        rules = touched_rules(module, changed)
        stored = (await db.execute(text(FAILING_SQL), {"tid": tenant_id, "vid": run.run_id, "m": module,
                                                       "checks": rules, "keys": list(fixes)})).all()
        by_check: dict[str, list[tuple[str, dict]]] = {}
        for check_id, key, vals in stored:
            by_check.setdefault(check_id, []).append((key, {**{k.upper(): v for k, v in (vals or {}).items()},
                                                            **fixes[key]}))
        cleared: dict[str, set[str]] = {}
        for check_id, rows in by_check.items():
            cleared[check_id] = await asyncio.to_thread(passing, module, tenant_id, check_id, rows)
        done = [{"check_id": c, "record_key": k} for c, ks in cleared.items() for k in sorted(ks)]
        if done:
            await db.execute(text(RESOLVE_SQL), {"tid": tenant_id, "m": module, "rows": json.dumps(done),
                                                 "uid": user_id, "label": user_label or "system",
                                                 "note": f"Re-scored after batch {batch_id}, {LABEL}"})
        thresholds = scoring_config(run.raw_cfg)["thresholds"]
        impact, waves = _load_impact_rules(), await load_waves(db, tenant_id, module)
        base = rebuild(run.findings, module)
        before = receipt_of(base, run, thresholds, impact, waves)
        after = receipt_of(apply_fixes(base, {c: len(k) for c, k in cleared.items()}, set()), run, thresholds,
                           impact, waves)
        out.append({"module": module, "run_id": run.run_id, "before": before["score"], "after": after["score"],
                    "delta": delta_of(before, after), "resolved": len(done),
                    "still_failing": sum(len(r) for r in by_check.values()) - len(done), "rules_run": sorted(by_check)})
    return {"batch_id": batch_id, "provisional": True, "label": LABEL, "modules": out}
