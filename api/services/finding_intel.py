"""What a finding card says beyond the finding itself (wave C, S8 and S10-S12): the likely cause, the impact, the
predicted load failure and the fix, for a rule finding and a move finding alike.

Each part is read from what Meridian already computed and stored; nothing here calls SAP or a model:

  root cause   the strongest cause available, in order: configuration against data (findings.details.root_cause,
               checks/root_cause.py, from the config inventory); who set the failing values (finding_root_causes,
               api/services/root_cause.py, from the change documents: origin, transaction and share, never the user
               name); the move check's structural cause (sap/dictionaries/migration/move_checks.yaml). Records changed
               in SAP after a decision on them (open source_edit reviews, api/services/source_guard.py) are counted
               beside it. Otherwise ``unknown`` with the reason.
  impact       the features and transactions the config impact model (db/seeds/config_impact_rules.yaml) says the
               rule blocks or degrades; the object's score and gates if the rule were fixed (api/services/simulate_fix.py,
               the stored findings rescored); the objects downstream of this one (sap/object_relationships.yaml) whose
               load waits on it when the finding blocks the load.
  prediction   the newest shadow load of the finding's object (api/services/migration/shadow_load.py): how many of
               the finding's failing records are predicted to fail the load, by which predictor, with the SAP message
               learned from past load logs where there is one. ``no_shadow_load`` when none ran.
  fix          the stored draft (api/services/fix_drafter.py) with its verification and four-eyes state; else the fix
               the engine derives as the rule runs, or the reason none can be derived (api/services/fix_derive.py);
               for a move check, the registry's fix.

A part that cannot be filled says ``unknown`` with a reason code; the interface words it. Never a guess.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("meridian.finding_intel")

BLOCKING = ("critical", "high")
TOP_GROUPS = 3
TOP_FEATURES = 5


def _json(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


def _move_parts(check_id: str) -> Optional[tuple[str, str, str]]:
    parts = check_id.split(":")
    return (parts[1], parts[2], parts[3]) if len(parts) == 4 and parts[0] == "move" else None


# ── root cause ────────────────────────────────────────────────────────────────────────────────────────────────

def root_cause_of(details: dict, stored: Optional[dict], check_id: str, source_edits: int) -> dict:
    """The strongest cause: configuration against data, then the origin of the values, then the structural cause of a
    move check; else unknown with the reason. ``stored`` is the finding_root_causes row (status, origins, ...)."""
    out: dict[str, Any] = {"kind": "unknown", "confidence": None, "basis": None, "detail": {}, "origin": None,
                           "source_edits": source_edits, "unknown_reason": None}
    rc = details.get("root_cause") or {}
    origin = None
    if stored and stored.get("status") == "computed" and stored.get("origins"):
        top = (_json(stored["origins"]) or [{}])[0]
        origin = {"origin": top.get("origin"), "tcode": top.get("tcode") or None, "share": top.get("share"),
                  "share_low": top.get("share_low"), "share_high": top.get("share_high"),
                  "analysed": int(stored.get("analysed") or 0), "total": int(stored.get("total") or 0)}
    kind = {"bad_data": "data", "bad_config": "config", "bad_data_and_config": "data_and_config"}.get(
        str(rc.get("root_cause_type")))
    if kind:
        out.update(kind=kind, confidence="medium" if kind == "data_and_config" else "high", basis="config_inventory",
                   detail={"element": rc.get("element_type"),
                           "in_config": len(rc.get("flagged_values_in_config") or []),
                           "not_in_config": len(rc.get("flagged_values_not_in_config") or [])})
        out["origin"] = origin
        return out
    if origin:
        census = origin["analysed"] >= origin["total"]
        out.update(kind="origin", basis="change_documents", confidence="high" if census else "medium",
                   detail=origin, origin=origin)
        return out
    move = _move_parts(check_id)
    if move:
        from api.services.migration import move_checks
        try:
            e = move_checks.entry(move[0], move[1])
            out.update(kind="structural", basis="move_registry", confidence="high",
                       detail={"message_id": move_checks.message_id(move[0], move[1]),
                               "message": str(e.get("message") or ""), "table": move[2], "cite": e.get("cite")})
            return out
        except (move_checks.RegistryError, KeyError):
            pass
    # the change-document trace first: it answers for every rule class once it has run
    if not stored:
        out["unknown_reason"] = "not_computed"
    elif stored.get("status") != "computed":
        out["unknown_reason"] = "no_change_documents"
    else:
        out["unknown_reason"] = "no_origin"
    return out


# ── impact ───────────────────────────────────────────────────────────────────────────────────────────────────

def features_of(check_id: str) -> list[dict]:
    from agents.config_impact import _IMPACT_RANK, _load_impact_rules

    rules = sorted(_load_impact_rules().get(check_id, []),
                   key=lambda r: (-_IMPACT_RANK.get(r.get("impact_type", "cosmetic"), 0), str(r.get("target_feature"))))
    return [{"feature": r.get("target_feature"), "system": r.get("target_system"), "impact": r.get("impact_type"),
             "l1": r.get("l1"), "transactions": list(r.get("blocked_transactions") or [])[:5]}
            for r in rules[:TOP_FEATURES]]


def downstream_of(module: str) -> list[str]:
    from api.services.stewardship import related

    return [r["module"] for r in related(module) if r["relation"] == "downstream"]


# ── prediction ───────────────────────────────────────────────────────────────────────────────────────────────

def _shadow_run(session: Any, tenant_id: str, version_id: str, module: str) -> Optional[str]:
    """The newest analysed migration run with a shadow load that covers ``module``: one made from this analysis run
    first, else the tenant's newest."""
    return session.execute(text("""
        SELECT r.id::text FROM migration_runs r JOIN load_shadow_runs s ON s.run_id = r.id
         WHERE r.tenant_id = CAST(:t AS uuid) AND r.status = 'analysed'
           AND EXISTS (SELECT 1 FROM load_shadow_groups g WHERE g.run_id = r.id AND g.tenant_id = r.tenant_id
                          AND g.module = :m)
         ORDER BY (r.source_version_id = CAST(:v AS uuid)) DESC NULLS LAST, r.completed_at DESC NULLS LAST
         LIMIT 1"""), {"t": str(tenant_id), "v": str(version_id), "m": module}).scalar()


def _predicted_keys(tenant_id: str, run_id: str, module: str) -> Optional[set[str]]:
    """Anchor keys of the module's records predicted to fail the load (blocking, not provisional); None when the
    prediction file cannot be read. Only keys are read: the file holds no field value (shadow_store)."""
    from api.services import columnar
    from api.services.migration import shadow_store
    from api.services.migration.engine import BLOCKING_SEVERITIES
    from api.services.readiness_forecast import anchor_fields, anchor_key

    fields = anchor_fields(module)
    try:
        with columnar.connect(memory_mb=256) as con:
            view = shadow_store.predicted_view(con, str(tenant_id), run_id)
            rows = con.execute(
                f"SELECT DISTINCT record_key FROM {view} WHERE module = ? AND NOT provisional "
                f"AND (severity IN ({', '.join('?' * len(BLOCKING_SEVERITIES))}) OR predictor = 'SL-CT')",
                [module, *BLOCKING_SEVERITIES]).fetchall()
    except (NotImplementedError, LookupError, OSError, RuntimeError) as e:
        logger.warning("shadow predictions of run %s not read: %s", run_id, type(e).__name__)
        return None
    return {anchor_key(r[0], fields) for r in rows}


def prediction_of(session: Any, tenant_id: str, version_id: str, module: str, check_id: str) -> dict:
    from api.services.migration import shadow_load
    from api.services.readiness_forecast import anchor_fields, anchor_key

    run = _shadow_run(session, tenant_id, version_id, module)
    if not run:
        return {"state": "no_shadow_load", "run_id": None, "records": None, "of": None, "groups": []}
    groups = [g for g in shadow_load.groups(session, tenant_id, run, module=module) if not g["provisional"]]
    top = [{"predictor": g["predictor"], "words": g["words"], "target_table": g["target_table"],
            "target_field": g["target_field"], "records": g["records"], "severity": g["severity"],
            "message": g["expected_message"], "learned_from_log": bool(g["expected_message"]),
            "precision": g["measured_precision"]} for g in groups[:TOP_GROUPS]]
    keys = [r[0] for r in session.execute(text(
        "SELECT record_key FROM finding_records WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
        "AND check_id = :c"), {"t": str(tenant_id), "v": str(version_id), "c": check_id}).fetchall()]
    predicted = _predicted_keys(tenant_id, run, module)
    if predicted is None:
        return {"state": "unreadable", "run_id": run, "records": None, "of": len(keys), "groups": top}
    fields = anchor_fields(module)
    hit = sum(1 for k in dict.fromkeys(anchor_key(k, fields) for k in keys) if k in predicted)
    return {"state": "will_fail" if hit else "no_failure_predicted", "run_id": run, "records": hit,
            "of": len(set(anchor_key(k, fields) for k in keys)), "groups": top if hit else []}


# ── fix ──────────────────────────────────────────────────────────────────────────────────────────────────────

def fix_of(draft: Optional[dict], module: str, check_id: str) -> dict:
    from api.services import fix_derive
    from api.services.remediation import module_rules

    if draft:
        return {"status": draft.get("status"), "source": draft.get("source"), "kind": draft.get("kind"),
                "basis": draft.get("basis"), "steps": draft.get("steps") or [],
                "verification": draft.get("verification"), "confidence": draft.get("confidence"),
                "instruction": draft.get("instruction"), "workflow_status": draft.get("workflow_status"),
                "reason": None}
    move = _move_parts(check_id)
    if move:
        from api.services.fix_drafts_bulk import move_draft
        d = move_draft(check_id, module) or {}
        return {"status": "not_drafted", "source": "registry", "kind": "instruction", "basis": d.get("basis"),
                "steps": [], "verification": None, "confidence": None, "instruction": d.get("instruction"),
                "workflow_status": None, "reason": None}
    rule = module_rules(module).get(check_id)
    if not rule:
        return {"status": "none", "source": None, "kind": None, "basis": None, "steps": [], "verification": None,
                "confidence": None, "instruction": None, "workflow_status": None, "reason": "custom_rule"}
    kind, why = fix_derive.classify(rule)
    status = "engine" if kind in ("explicit", *fix_derive.IMPLICIT) else "derivable" if kind else "none"
    return {"status": status, "source": "rule" if kind == "explicit" else "derived" if kind else None, "kind": kind,
            "basis": fix_derive.basis(rule, kind), "steps": [], "verification": None, "confidence": None,
            "instruction": None, "workflow_status": None, "reason": why}


# ── the card ─────────────────────────────────────────────────────────────────────────────────────────────────

async def card(db: AsyncSession, tenant_id: str, version_id: str, check_id: str) -> Optional[dict]:
    """The card's intelligence for one finding of one run, or None when the run holds no such finding."""
    from api.services import fix_drafter as fd
    from api.services.simulate_fix import Selection, load_object_run, simulate

    f = (await db.execute(text(
        "SELECT module, severity, finding_type, details, affected_count FROM findings WHERE tenant_id = CAST(:t AS uuid) "
        "AND version_id = CAST(:v AS uuid) AND check_id = :c"),
        {"t": str(tenant_id), "v": str(version_id), "c": check_id})).mappings().first()
    if f is None:
        return None
    module, details = f["module"], _json(f["details"]) or {}
    stored = (await db.execute(text(
        "SELECT status, analysed, total, origins FROM finding_root_causes WHERE tenant_id = CAST(:t AS uuid) "
        "AND version_id = CAST(:v AS uuid) AND check_id = :c ORDER BY created_at DESC LIMIT 1"),
        {"t": str(tenant_id), "v": str(version_id), "c": check_id})).mappings().first()
    edits = (await db.execute(text(
        "SELECT count(*) FROM decision_reviews WHERE tenant_id = CAST(:t AS uuid) AND check_id = :c "
        "AND kind = 'source_edit' AND status = 'open'"), {"t": str(tenant_id), "c": check_id})).scalar() or 0
    rc = root_cause_of(details, dict(stored) if stored else None, check_id, int(edits))

    blocking = f["severity"] in BLOCKING or (f["finding_type"] == "move" and details.get("level") == "error")
    impact: dict[str, Any] = {"features": features_of(check_id), "score": None,
                              "downstream": downstream_of(module) if blocking else [], "blocks_load": blocking,
                              "unknown_reason": None}
    try:
        run = await load_object_run(db, str(tenant_id), module, str(version_id), None)
        if run is not None:
            sim = await simulate(db, str(tenant_id), run, Selection(rules={check_id}))
            impact["score"] = {"before": sim["before"]["score"], "after": sim["after"]["score"],
                               "delta": sim["delta"]["score"], "breaches_cleared": sim["delta"]["breaches_cleared"],
                               "verdict_before": sim["before"]["verdict"], "verdict_after": sim["after"]["verdict"],
                               "gates_opened": len(sim["delta"]["gates_opened"])}
    except Exception as e:  # noqa: BLE001 - the card shows the rest; the score says unknown
        logger.warning("fix simulation of %s not computed: %s", check_id, type(e).__name__)
    if not impact["features"] and impact["score"] is None:
        impact["unknown_reason"] = "not_in_impact_model"

    try:
        pred = await db.run_sync(lambda s: prediction_of(s, str(tenant_id), str(version_id), module, check_id))
    except Exception as e:  # noqa: BLE001 - no shadow tables or file: say so
        logger.warning("shadow prediction of %s not read: %s", check_id, type(e).__name__)
        pred = {"state": "unreadable", "run_id": None, "records": None, "of": None, "groups": []}

    draft = await fd.load(db, tenant_id, check_id)
    return {"version_id": str(version_id), "check_id": check_id, "module": module, "finding_type": f["finding_type"],
            "root_cause": rc, "impact": impact, "prediction": pred,
            "fix": fix_of(_json(draft) if draft else None, module, check_id)}
