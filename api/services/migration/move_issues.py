"""Move findings as record issues: the consistency findings of a move slice's dry run (move_join.findings) reach the
worklist, the readiness forecast and Aletheia by the path rule findings take.

A rule finding is a ``findings`` row of its analysis run, its failing records are ``finding_records`` rows, and
``record_issues`` carries each failing record across runs (api/services/record_issues.py). A move finding takes the
same three, on the analysis run the migration run was made from (``migration_runs.source_version_id``) and in that
run's scope (record_issues.scope_of), with ``finding_type`` 'move' so the rule-only views (the work groups, the rule
replays) keep it apart:

- ``findings``: one row per failing (check, canonical table): severity and DAMA dimension from the registry
  (sap/dictionaries/migration/move_checks.yaml), affected = failing keys, total = rows checked, the pass rate, the
  message, the fix as ``remediation_text`` and why it matters, the rule authority and the source in ``rule_context``;
- ``finding_records``: every failing key (record_issues.store_records, the rule path's writer);
- ``record_issues``: created or re-opened per failing key, and resolved (verified_fixed) for a key of a check that
  ran again and no longer fails, with the events the rule path writes.

The check id is ``move:<model>:<check>:<table>``; the record key is the canonical key, fields joined by ``|``.
Idempotent: a re-run upserts on the same keys. Never fails the dry run: a failure is logged and reported.
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger("meridian.move_issues")


def check_id(model: str, cid: str, table: str) -> str:
    return f"move:{model}:{cid}:{table}"


_FINDING = text("""
    INSERT INTO findings (id, version_id, tenant_id, module, check_id, severity, dimension, affected_count,
                          total_count, pass_rate, details, remediation_text, rule_context, finding_type)
    VALUES (gen_random_uuid(), CAST(:vid AS uuid), CAST(:tid AS uuid), :module, :check_id, :severity, :dimension,
            :affected, :total, :pass_rate, CAST(:details AS jsonb), :fix, CAST(:context AS jsonb), 'move')
    ON CONFLICT (version_id, check_id, tenant_id) DO UPDATE SET
        module = EXCLUDED.module, severity = EXCLUDED.severity, dimension = EXCLUDED.dimension,
        affected_count = EXCLUDED.affected_count, total_count = EXCLUDED.total_count, pass_rate = EXCLUDED.pass_rate,
        details = EXCLUDED.details, remediation_text = EXCLUDED.remediation_text,
        rule_context = EXCLUDED.rule_context, finding_type = 'move'
""")

_REOPEN = text("""
    WITH hit AS (
        UPDATE record_issues ri
           SET status = 'open', resolution = NULL, resolved_version = NULL, resolved_at = NULL,
               reopened_count = ri.reopened_count + 1, updated_at = now()
          FROM finding_records fr
         WHERE fr.version_id = CAST(:vid AS uuid) AND ri.tenant_id = CAST(:tid AS uuid) AND ri.scope = :scope
           AND ri.check_id = fr.check_id AND ri.record_key = fr.record_key
           AND ri.status = 'resolved' AND fr.check_id = ANY(:ids)
        RETURNING ri.id
    )
    INSERT INTO record_issue_events (tenant_id, issue_id, action, from_value, to_value, version_id, user_label)
    SELECT CAST(:tid AS uuid), id, 'reopened', 'resolved', 'open', CAST(:vid AS uuid), 'system' FROM hit
""")

_UPSERT = text("""
    INSERT INTO record_issues (tenant_id, scope, module, check_id, record_key, grain, severity,
                               first_seen_version, last_seen_version)
    SELECT fr.tenant_id, :scope, fr.module, fr.check_id, fr.record_key, fr.grain, f.severity,
           CAST(:vid AS uuid), CAST(:vid AS uuid)
      FROM finding_records fr
      JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
     WHERE fr.version_id = CAST(:vid AS uuid) AND fr.check_id = ANY(:ids)
    ON CONFLICT (tenant_id, scope, check_id, record_key) DO UPDATE
       SET last_seen_version = EXCLUDED.last_seen_version, last_seen_at = now(),
           severity = EXCLUDED.severity, module = EXCLUDED.module
    RETURNING (xmax = 0) AS created
""")

# ponytail: a key that stopped failing is resolved even when its record left the extract; the move's checks read
# every row of the canonical model, so a record they no longer see is not in the move either.
_RESOLVE = text("""
    WITH fixed AS (
        UPDATE record_issues ri
           SET status = 'resolved', resolution = 'verified_fixed', resolved_version = CAST(:vid AS uuid),
               steward_verdict = COALESCE(ri.steward_verdict, 'real'), resolved_at = now(), updated_at = now()
         WHERE ri.tenant_id = CAST(:tid AS uuid) AND ri.scope = :scope AND ri.status <> 'resolved'
           AND ri.check_id = ANY(:ids)
           AND NOT EXISTS (SELECT 1 FROM finding_records fr WHERE fr.version_id = CAST(:vid AS uuid)
                              AND fr.check_id = ri.check_id AND fr.record_key = ri.record_key)
        RETURNING ri.id
    )
    INSERT INTO record_issue_events (tenant_id, issue_id, action, to_value, version_id, user_label)
    SELECT CAST(:tid AS uuid), id, 'auto_resolved', 'resolved', CAST(:vid AS uuid), 'system' FROM fixed
""")


def write(session: Any, tenant_id: str, version_id: str, scope: str, model: str, pack_id: str, run_id: str,
          cons: dict) -> dict:
    """Store ``cons`` (move_join.findings) on analysis run ``version_id`` in ``scope``: findings, finding records and
    record issues. Only the checks that ran are touched: a check that did not run keeps its issues as they are."""
    from api.services.record_issues import store_records

    p: dict[str, Any] = {"tid": str(tenant_id), "vid": str(version_id), "scope": scope}
    ran = {check_id(model, e["id"], e["table"]): e for e in cons.get("evaluated") or []}
    failing = {check_id(model, f["id"], f["table"]): f for f in cons["findings"]}
    ids = sorted(set(ran) | set(failing))
    if not ids:
        return {"status": "written", "version_id": str(version_id), "scope": scope, "checks": 0, "failing_records": 0,
                "created": 0, "reopened": 0, "resolved": 0}
    session.execute(text("DELETE FROM findings WHERE version_id = CAST(:vid AS uuid) AND tenant_id = CAST(:tid AS uuid) "
                         "AND finding_type = 'move' AND check_id = ANY(:ids)"), {**p, "ids": ids})
    for cid, f in failing.items():
        session.execute(_FINDING, {
            **p, "check_id": cid, "module": f["module"], "severity": f["severity"], "dimension": f["dimension"],
            "affected": f["failed"], "total": f["checked"], "pass_rate": f["pass_rate"], "fix": f["fix"],
            "details": json.dumps({"message": f["message"], "table": f["table"], "level": f["level"], "model": model,
                                   "check": f["id"], "pack": pack_id, "migration_run_id": run_id,
                                   "failing_keys_truncated": False}),
            "context": json.dumps({"why_it_matters": f["why_it_matters"], "rule_authority": f["rule_authority"],
                                   "sap_reference": f["source"]})})
    results = [SimpleNamespace(check_id=cid, module=(failing.get(cid) or {}).get("module") or "", grain=cid.split(":")[3],
                               failing_record_keys=list(dict.fromkeys((failing.get(cid) or {}).get("keys") or [])))
               for cid in ids]
    n = store_records(session, str(tenant_id), str(version_id), results)
    reopened = session.execute(_REOPEN, {**p, "ids": ids}).rowcount
    created = sum(1 for (c,) in session.execute(_UPSERT, {**p, "ids": ids}).fetchall() if c)
    resolved = session.execute(_RESOLVE, {**p, "ids": ids}).rowcount
    return {"status": "written", "version_id": str(version_id), "scope": scope, "checks": len(ids),
            "failing_records": n, "created": created, "reopened": reopened, "resolved": resolved}


def store(tenant_id: str, run: Any, model: str, pack_id: str, cons: Optional[dict]) -> dict:
    """``write`` in its own transaction for a dry run's move findings; {status: skipped|failed, reason} otherwise."""
    if cons is None:
        return {"status": "skipped", "reason": "no_consistency"}
    vid = getattr(run, "source_version_id", None)
    if not vid:
        return {"status": "skipped", "reason": "no_source_run"}
    try:
        from api.services.record_issues import scope_of
        from workers.db import get_sync_engine, tenant_session

        with tenant_session(get_sync_engine(), tenant_id) as s:
            meta = s.execute(text("SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid)"),
                             {"v": str(vid)}).scalar()
            out = write(s, tenant_id, str(vid), scope_of(meta or {}), model, pack_id, str(run.id), cons)
            s.commit()
            return out
    except Exception:  # noqa: BLE001 - the dry run already answered; the issues follow on the next one
        logger.warning("move findings not stored as record issues", exc_info=True)
        return {"status": "failed", "reason": "store_failed"}
