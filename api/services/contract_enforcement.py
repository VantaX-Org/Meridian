"""Data contract enforcement: per object of a contract's scope, the thresholds a run must meet.

Thresholds (``contracts.thresholds``), each optional, are checked on every object of the contract's scope
(api/services/contract_compliance.scope_modules) in a run's stored dqs_summary:

  min_score               the shown score (after the critical cap) is at least this; an unmeasured object breaches
  max_critical_breaches   at most this many critical rules over tolerance (receipt_math.breach_ids)
  dimensions              {dimension: minimum} for each measured dimension (an unmeasured one is not judged)

Without ``thresholds`` the contract's quality_contract applies per object (``min_dqs`` as min_score and its dimension
minimums). A breach is ``{contract_id, name, enforce, module, metric, threshold, actual}``. After each run the
contract evaluation records them in contract_breaches (``record_run``); the receipt, the landscape and the object
contract summary compute them the same way from the stored summary. An enforced contract's breaches block pinning
the run as the baseline unless forced with a reason. Deterministic; no LLM.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import text

from api.services.contract_compliance import DIMENSIONS, scope_modules
from api.services.receipt_math import breach_ids

_ACTIVE = "status = 'active' AND (expires_at IS NULL OR expires_at > now())"


def effective_thresholds(contract: dict) -> dict:
    t = contract.get("thresholds")
    if isinstance(t, dict) and t:
        return t
    q = contract.get("quality_contract") or {}
    out: dict[str, Any] = {}
    if isinstance(q.get("min_dqs"), (int, float)):
        out["min_score"] = float(q["min_dqs"])
    dims = {d: float(v) for d, v in q.items() if d in DIMENSIONS and isinstance(v, (int, float))}
    if dims:
        out["dimensions"] = dims
    return out


def object_breaches(contract: dict, module: str, summary: dict | None) -> list[dict]:
    """The contract's breaches on one object's stored summary."""
    t = effective_thresholds(contract)
    s = summary if isinstance(summary, dict) else {}
    base = {"contract_id": str(contract["id"]), "name": contract.get("name"), "enforce": bool(contract.get("enforce")),
            "module": module}
    out = []
    if isinstance(t.get("min_score"), (int, float)):
        score = s.get("composite_score")
        if score is None or float(score) < float(t["min_score"]):
            out.append({**base, "metric": "score", "threshold": float(t["min_score"]),
                        "actual": None if score is None else float(score)})
    if isinstance(t.get("max_critical_breaches"), (int, float)) and s:
        n = len(breach_ids(s))
        if n > int(t["max_critical_breaches"]):
            out.append({**base, "metric": "critical_breaches", "threshold": float(t["max_critical_breaches"]),
                        "actual": float(n)})
    for b in s.get("_record_breaches") or []:  # record breaches stored for this run (record_breaches)
        if b.get("contract_id") == base["contract_id"]:
            out.append({**base, "metric": b["metric"], "threshold": b["threshold"], "actual": b["actual"]})
    coverage = s.get("dimension_coverage") or {}
    for dim, minimum in sorted((t.get("dimensions") or {}).items()):
        v = (s.get("dimension_scores") or {}).get(dim)
        if dim in DIMENSIONS and isinstance(minimum, (int, float)) and v is not None and coverage.get(dim) != 0 \
                and float(v) < float(minimum):
            out.append({**base, "metric": dim, "threshold": float(minimum), "actual": float(v)})
    return out


def breaches_of(contracts: list[dict], summary: dict, modules: list[str] | None = None) -> list[dict]:
    """Every contract's breaches over the objects of one run's summary (``modules`` narrows them)."""
    run_modules = [m for m in (modules or sorted(summary)) if isinstance(summary.get(m), dict)]
    return [b for c in contracts for m in scope_modules(c, run_modules) for b in object_breaches(c, m, summary.get(m))]


def active_sync(session, tenant_id: str) -> list[dict]:
    return [dict(r) for r in session.execute(text(f"SELECT * FROM contracts WHERE tenant_id = :t AND {_ACTIVE} "
                                                  "ORDER BY name, id"), {"t": tenant_id}).mappings().all()]


async def active(db, tenant_id: str) -> list[dict]:
    return [dict(r) for r in (await db.execute(text(f"SELECT * FROM contracts WHERE tenant_id = :t AND {_ACTIVE} "
                                                    "ORDER BY name, id"), {"t": tenant_id})).mappings().all()]


async def summary_of(db, tenant_id: str, run_id: str) -> dict:
    """The run's stored summary, with the record breaches of its delta extraction (contract_breaches rows whose metric
    starts ``records:``) put under their object as ``_record_breaches``, so pinning, the receipt and the readiness
    certificate see them through ``object_breaches``. An object the summary does not hold gets none."""
    s = (await db.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = :t"),
                          {"v": run_id, "t": tenant_id})).scalar()
    s = s if isinstance(s, dict) else {}
    rows = (await db.execute(text(
        "SELECT contract_id::text AS contract_id, module, metric, threshold, actual FROM contract_breaches "
        "WHERE tenant_id = :t AND version_id = CAST(:v AS uuid) AND metric LIKE 'records:%'"),
        {"v": run_id, "t": tenant_id})).mappings().all()
    for r in rows:
        if isinstance(s.get(r["module"]), dict):
            s[r["module"]].setdefault("_record_breaches", []).append(
                {"contract_id": r["contract_id"], "metric": r["metric"], "threshold": float(r["threshold"] or 0),
                 "actual": None if r["actual"] is None else float(r["actual"])})
    return s


async def breaches_for_run(db, tenant_id: str, contract: dict, run_id: str, modules: list[str] | None = None) -> list[dict]:
    return breaches_of([contract], await summary_of(db, tenant_id, run_id), modules)


def record_run(session, tenant_id: str, version_id: str) -> int:
    """Write the run's breaches of every active contract (enforced or not) to contract_breaches. Idempotent."""
    summary = session.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = :t"),
                              {"v": version_id, "t": tenant_id}).scalar() or {}
    rows = breaches_of(active_sync(session, tenant_id), summary if isinstance(summary, dict) else {})
    session.execute(text("DELETE FROM contract_breaches WHERE tenant_id = :t AND version_id = CAST(:v AS uuid) "
                         "AND metric NOT LIKE 'records:%'"), {"t": tenant_id, "v": version_id})  # record breaches are theirs
    for b in rows:
        session.execute(text("""
            INSERT INTO contract_breaches (tenant_id, contract_id, version_id, module, metric, threshold, actual, enforced)
            VALUES (:t, CAST(:c AS uuid), CAST(:v AS uuid), :m, :metric, :th, :a, :e)
            ON CONFLICT (contract_id, version_id, module, metric) DO NOTHING"""),
            {"t": tenant_id, "c": b["contract_id"], "v": version_id, "m": b["module"], "metric": b["metric"],
             "th": b["threshold"], "a": b["actual"], "e": b["enforce"]})
    return len(rows)


# ── record breaches (docs/phase2/W5-scale-aletheia-spec.md section 7.3) ──────────────────────────────────────────

RECORD_PREFIX = "records:"
_STREAM_TERMS = ("stream", "schema")


def record_breaches(session, tenant_id: str, version_id: str, contract: dict, counts: dict[str, int], tolerance: int) -> int:
    """Write the contract's record breaches for one run: one row per clause with violations (metric ``records:<clause>``,
    threshold the tolerance, actual the count) when the clauses' violations together exceed the tolerance, and one for
    the stream or schema term when it was broken. Replaces what an earlier evaluation of the same run wrote. Returns
    the rows written."""
    module = (contract.get("record_contract") or {}).get("module") or "record_contract"
    session.execute(text("DELETE FROM contract_breaches WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) "
                         "AND contract_id = CAST(:c AS uuid) AND metric LIKE 'records:%'"),
                    {"t": tenant_id, "v": version_id, "c": str(contract["id"])})
    clauses = {k: n for k, n in counts.items() if k not in _STREAM_TERMS and n > 0}
    rows = {k: (n, tolerance) for k, n in clauses.items()} if sum(clauses.values()) > tolerance else {}
    rows.update({k: (counts[k], 0) for k in _STREAM_TERMS if counts.get(k)})
    for k, (n, th) in sorted(rows.items()):
        session.execute(text("""
            INSERT INTO contract_breaches (tenant_id, contract_id, version_id, module, metric, threshold, actual, enforced)
            VALUES (CAST(:t AS uuid), CAST(:c AS uuid), CAST(:v AS uuid), :m, :metric, :th, :a, :e)
            ON CONFLICT (contract_id, version_id, module, metric) DO UPDATE SET threshold = EXCLUDED.threshold,
                actual = EXCLUDED.actual, enforced = EXCLUDED.enforced"""),
            {"t": tenant_id, "c": str(contract["id"]), "v": version_id, "m": module, "metric": f"{RECORD_PREFIX}{k}",
             "th": float(th), "a": float(n), "e": bool(contract.get("enforce"))})
    return len(rows)
