"""Bulk verified fix drafts (wave C, S8): a draft for every failing rule and every failing move check of the latest run.

For each object's newest finished analysis run with a stored extraction:

- a failing rule finding (``finding_type`` 'rule') whose rule has no fix of its own is drafted by
  ``fix_drafter.draft_rule``: the fixes derived from the rule's type and source first, then the failing shape, the
  model only when the tenant asks for it (off in bulk by default). Every draft is verified by running the rule on the
  corrected records; only one that fixes records and breaks none is stored, as pending;
- a failing move check (``finding_type`` 'move', api/services/migration/move_issues.py) is drafted as the registry's
  stated fix (sap/dictionaries/migration/move_checks.yaml): a missing partner, an orphan row or a cycle is fixed in the
  source pack or by the load order, never by a value Meridian picks, so the draft is an instruction with no steps.

A draft is stored as the tenant setting ``fix_draft.<check id>`` with ``drafted_by`` (the person who asked for the
run), so the approval that follows is four-eyes: the workflow of kind ``fix_draft`` (api/services/workflow.py) never
lets the drafter approve. Nothing is applied until it is approved; an approved draft with steps becomes the rule's
``auto_fix`` (checks/overrides.py), and a value reaches SAP only through a remediation batch and the live-write gate.

Idempotent: a decided draft (approved or rejected) is left as it is; a pending one is drafted again over the newer run.
The run's per-object counts are kept as ``fix_draft_run``.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text

from api.services import fix_drafter as fd

logger = logging.getLogger("meridian.fix_drafts_bulk")

RUN_KEY = "fix_draft_run"  # not under fix_draft. : checks/overrides.py reads that prefix as drafts
DECIDED = ("approved", "rejected")


def load_sync(session: Any, tenant_id: str, check_id: str) -> Optional[dict]:
    v = session.execute(text("SELECT value FROM tenant_settings WHERE tenant_id = CAST(:t AS uuid) AND key = :k"),
                        {"t": str(tenant_id), "k": fd.KEY_PREFIX + check_id}).scalar()
    return json.loads(v) if isinstance(v, str) else v


def put_sync(session: Any, tenant_id: str, key: str, value: Any) -> None:
    session.execute(text(
        "INSERT INTO tenant_settings (tenant_id, key, value, updated_at) VALUES (CAST(:t AS uuid), :k, "
        "CAST(:v AS jsonb), now()) ON CONFLICT (tenant_id, key) DO UPDATE SET value = EXCLUDED.value, "
        "updated_at = now()"), {"t": str(tenant_id), "k": key, "v": json.dumps(value, default=str)})


def move_draft(check_id: str, module: str) -> Optional[dict]:
    """The registry's fix for a move check id ``move:<model>:<check>:<table>`` as a draft with no steps; None when the
    registry does not describe the check."""
    from api.services.migration import move_checks

    parts = check_id.split(":")
    if len(parts) != 4:
        return None
    _, model, cid, table = parts
    try:
        e = move_checks.entry(model, cid)
    except (move_checks.RegistryError, KeyError):
        return None
    return {"rule_id": check_id, "module": module, "field": table, "status": "pending", "source": "registry",
            "kind": "instruction", "steps": [], "instruction": str(e.get("fix") or ""),
            "message_id": move_checks.message_id(model, cid), "rule_text": str(e.get("message") or ""),
            "basis": {"kind": "registry", "object": f"{model}.{table}", "target": str(e.get("cite") or "")},
            "verification": None, "shape": None, "errors": [], "llm_tried": False, "confidence": None,
            "drafted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _failing(session: Any, tenant_id: str, version_id: str, module: str) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in session.execute(text(
        "SELECT check_id, finding_type FROM findings WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "AND module = :m AND affected_count > 0 AND finding_type IN ('rule', 'move') ORDER BY check_id"),
        {"t": str(tenant_id), "v": str(version_id), "m": module}).fetchall()]


def _modules(session: Any, tenant_id: str) -> list[str]:
    return [r[0] for r in session.execute(text(
        "SELECT DISTINCT module FROM findings WHERE tenant_id = CAST(:t AS uuid) AND affected_count > 0 "
        "AND finding_type IN ('rule', 'move') ORDER BY module"), {"t": str(tenant_id)}).fetchall()]


def _frames(session: Any, meta: dict, module: str, rules: list[dict]) -> Any:
    """The stored extraction of ``module`` with every column the rules and their fixes read (lazily decoded)."""
    from api.services.source_design import dictionary_for
    from checks import auto_fix
    from checks.runner import rule_columns, target_columns
    from workers.dataset import load_dataset

    cols: set[str] = set()
    for r in rules:
        cols |= set(rule_columns(r)) | set(target_columns(r)) | set(auto_fix.columns(r))
    d = dictionary_for(session, meta.get("system_id"))
    return load_dataset(meta["dataset_path"], d, [module], cols, lazy=True)[0]


def draft_module(session: Any, engine: Any, tenant_id: str, module: str, *, requested_by: Optional[str],
                 use_llm: bool = False, refs_of: Any = None) -> dict:
    """Draft every failing rule and move check of ``module``'s newest stored run; the module's counts."""
    from api.services import rule_gate
    from checks.runner import module_rules

    counts: dict[str, Any] = {"module": module, "version_id": None, "failing": 0, "drafted": 0, "instructions": 0,
                              "decided": 0, "none": {}}
    latest = rule_gate.latest_version(session, tenant_id, module)
    if latest is None:
        counts["none"]["no_extraction"] = 1
        return counts
    vid, meta = latest
    counts["version_id"] = vid
    failing = _failing(session, tenant_id, vid, module)
    counts["failing"] = len(failing)
    shipped = {r["id"]: r for r in module_rules(module)}
    todo: list[dict] = []
    stamp = {"drafted_by": requested_by, "version_id": vid}
    for cid, ftype in failing:
        prior = load_sync(session, tenant_id, cid)
        if prior and prior.get("status") in DECIDED:
            counts["decided"] += 1
            continue
        if ftype == "move":
            doc = move_draft(cid, module)
            if doc is None:
                counts["none"]["unknown_check"] = counts["none"].get("unknown_check", 0) + 1
                continue
            put_sync(session, tenant_id, fd.KEY_PREFIX + cid, {**doc, **stamp})
            counts["instructions"] += 1
            continue
        rule = shipped.get(cid)
        if rule is None:
            counts["none"]["custom_rule"] = counts["none"].get("custom_rule", 0) + 1
            continue
        todo.append(rule)
    if todo:
        frames = _frames(session, meta, module, todo)
        refs = refs_of(session, vid, meta, frames) if refs_of else None
        from api.routes.mining import field_text

        for rule in todo:
            try:
                doc = fd.draft_rule(rule, frames, refs, str(tenant_id), use_llm=use_llm)
            except Exception as e:  # noqa: BLE001 - one rule never stops the others
                from checks.base import reraise_soft_limit

                reraise_soft_limit(e)
                logger.warning("fix draft of %s failed: %s", rule["id"], type(e).__name__)
                doc = {"status": "none", "reason": "draft_failed"}
            if doc["status"] != "pending":
                why = str(doc.get("reason") or "nothing_verified")
                counts["none"][why] = counts["none"].get(why, 0) + 1
                continue
            doc.update(module=module, rule_text=rule.get("message"), field_text=field_text(rule["field"], module),
                       **stamp)
            put_sync(session, tenant_id, fd.KEY_PREFIX + rule["id"], doc)
            counts["drafted"] += 1
    return counts


def run(session: Any, engine: Any, tenant_id: str, *, requested_by: Optional[str] = None,
        modules: Optional[list[str]] = None, use_llm: bool = False, refs_of: Any = None) -> dict:
    """Every object (or ``modules``), each committed on its own; the summary is stored as ``fix_draft_run``."""
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out: list[dict] = []
    for m in modules or _modules(session, tenant_id):
        try:
            out.append(draft_module(session, engine, tenant_id, m, requested_by=requested_by, use_llm=use_llm,
                                    refs_of=refs_of))
            session.commit()
        except Exception as e:  # noqa: BLE001 - one object never stops the others
            from checks.base import reraise_soft_limit

            reraise_soft_limit(e)
            session.rollback()
            logger.warning("fix drafts of %s failed: %s", m, type(e).__name__)
            out.append({"module": m, "version_id": None, "failing": 0, "drafted": 0, "instructions": 0, "decided": 0,
                        "none": {"draft_failed": 1}})
    summary = {"status": "done", "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(
        timespec="seconds"), "requested_by": requested_by, "use_llm": use_llm, "modules": out}
    put_sync(session, tenant_id, RUN_KEY, summary)
    session.commit()
    return summary
