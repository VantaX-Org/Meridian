import json
import logging
import uuid
from functools import lru_cache
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from api.services.run_context import latest_run
from api.services.run_lineage import lineage_sql
from api.services.version_status import finished_sql

from api.deps import Tenant, get_db, get_tenant
from api.models.config_score import ConfigAwareScore, RuleApplicability
from api.services.branded_xlsx import (
    ColumnSpec,
    SheetSpec,
    build_workbook,
    csv_response,
    xlsx_filename,
    xlsx_response,
)
from api.services.rbac import current_user_id, require_permission, scope_from_path
from api.services.tenant_seed import rule_catalogue
from checks import rule_sources
from db.schema import Finding, Report

router = APIRouter(prefix="/api/v1", tags=["findings"])
logger = logging.getLogger("meridian.findings")


@lru_cache(maxsize=1)
def _check_classes() -> dict[tuple[str, str], str]:
    return {(r["module"], r["rid"]): json.loads(r["conditions"])[0].get("check_class")
            for r in rule_catalogue()}


def check_class_of(module: str, check_id: str) -> Optional[str]:
    """The YAML rule's check_class (e.g. ``domain_value_check``); None for rules not
    shipped in the YAML catalogue (tenant custom rules)."""
    return _check_classes().get((module, check_id))


_COMPLETE = finished_sql()


async def _latest_version_ids(db: AsyncSession, tenant: Tenant) -> list[uuid.UUID]:
    """Current state: the latest complete run of each lineage (a system, or one uploaded
    object set; see run_lineage), and of each object within it — never the same check counted
    once per historical run, and never one upload standing in for every uploaded object.
    Callers keep each object once, from the newest of these runs (current_objects)."""
    from api.services.current_state import latest_runs_sql

    return list((await db.execute(text(latest_runs_sql("CAST(:tid AS uuid)")),
                                  {"tid": str(tenant.id)})).scalars().all())


async def _current_pairs(db: AsyncSession, tenant: Tenant) -> list[tuple[uuid.UUID, str]]:
    """Current state as (run, object) pairs: each object once, from the newest of the lineages' latest runs that
    measured it (insights_aggregate.current_objects), the set Home's "Current state of N objects", the objects list
    and every insight view count. Reading every finding of ``_latest_version_ids`` instead counted an object twice
    when two lineages measured it (accounts payable read from a system and also uploaded): Home said 343,209 rule
    failures beside an objects list summing to 343,176."""
    from api.services.insights_aggregate import current_objects

    ids = await _latest_version_ids(db, tenant)
    if not ids:
        return []
    objects = await db.run_sync(lambda s: current_objects(s, str(tenant.id), ids))
    return [(uuid.UUID(o["version_id"]), o["module"]) for o in objects]


def composite_dqs(summaries: list[dict], *, scoring: dict | None) -> dict:
    """One DQS over several modules/versions: module scores weighted by the tenant's
    module weight (default 1); a module with no executed rule (composite None) is not measured
    and does not weigh in; a dimension averages only the modules that measured it
    (``scoring`` = the raw ``tenants.dqs_weights``; ``dqs_summary`` = {module: DQSResult}).
    ``legacy`` is the pre-calibration roll-up (check-count weights, every module's
    dimension). Pure — tested directly."""
    from api.services.scoring import DEFAULT_WEIGHTS, LOW_CONFIDENCE_COVERAGE, scoring_config, tier
    cfg = scoring_config(scoring)
    mods: dict[str, dict] = {}
    for s in summaries:
        for module, r in (s or {}).items():
            if isinstance(r, dict) and r.get("composite_score") is not None:
                mods[module] = r
    weight = {m: cfg["module_weights"].get(m, 1.0) for m in mods}
    total = sum(weight.values())
    if not total:
        return {"composite": None, "dimension_scores": {}, "modules": {}, "thresholds": cfg["thresholds"]}
    dims: dict[str, float] = {}
    for d in DEFAULT_WEIGHTS:
        # stored before coverage was recorded: the module counts as having measured it
        have = [(m, r["dimension_scores"][d]) for m, r in mods.items() if d in (r.get("dimension_scores") or {})
                and (r.get("dimension_coverage") or {}).get(d, 1)]
        w = sum(weight[m] for m, _ in have)
        if w:
            dims[d] = round(sum(v * weight[m] for m, v in have) / w, 2)
    composite = round(sum(r["composite_score"] * weight[m] for m, r in mods.items()) / total, 2)
    raw = round(sum((r["raw_score"] if r.get("raw_score") is not None else r["composite_score"]) * weight[m]
                    for m, r in mods.items()) / total, 2)
    executed = sum(int(r.get("total_checks") or 0) for r in mods.values())
    attempted = executed + sum(int(r.get("skipped_checks") or 0) + int(r.get("errored_checks") or 0)
                               for r in mods.values())
    coverage = round(executed / attempted, 4) if attempted else None
    return {"composite": composite, "raw": raw, "tier": tier(composite, cfg["thresholds"]),
            "dimension_scores": dims,
            "modules": {m: round(float(r["composite_score"]), 2) for m, r in mods.items()},
            "capped": any(r.get("capped") for r in mods.values()),
            # The first capped object's reason, so the score explainer names what holds the score down.
            "cap_reason": next((r.get("cap_reason") for r in mods.values() if r.get("capped") and r.get("cap_reason")), None),
            "coverage": coverage,
            "low_confidence": coverage is not None and coverage < LOW_CONFIDENCE_COVERAGE,
            "thresholds": cfg["thresholds"],
            "legacy": _legacy_composite(mods, cfg)}


def _legacy_composite(mods: dict[str, dict], cfg: dict) -> dict | None:
    """The pre-calibration roll-up over each module's stored ``legacy`` score."""
    legacy = {m: {**r, **r["legacy"]} for m, r in mods.items() if isinstance(r.get("legacy"), dict)}
    weight = {m: cfg["module_weights"].get(m, 1.0) * max(1, int(r.get("total_checks") or 1)) for m, r in legacy.items()}
    total = sum(weight.values())
    if not total:
        return None
    composite = round(sum(r["composite_score"] * weight[m] for m, r in legacy.items()) / total, 2)
    return {"composite": composite, "modules": {m: r["composite_score"] for m, r in legacy.items()}}


async def _scoring_raw(db: AsyncSession, tenant: Tenant) -> dict:
    """The tenant's raw scoring config (``tenants.dqs_weights``)."""
    return (await db.execute(text("SELECT dqs_weights FROM tenants WHERE id = :tid"),
                             {"tid": str(tenant.id)})).scalar() or {}


async def _system_config(db: AsyncSession, tid: str, system_id: Optional[str],
                         objects: list[str]) -> tuple[Optional[Any], Optional[str], Optional[dict[str, dict]]]:
    """Latest completed source config load of a system (or of any system when ``system_id`` is None):
    (load row, system_type, {object: {state, rows}} with rows of ``objects`` only). Config None = not loaded."""
    load = (await db.execute(text(
        "SELECT id::text, system_id::text, system_type, objects, created_at::text FROM config_loads "
        "WHERE tenant_id = :tid AND status = 'completed' AND role = 'source' "
        "AND (CAST(:sid AS text) IS NULL OR system_id::text = :sid) ORDER BY created_at DESC LIMIT 1"),
        {"tid": tid, "sid": system_id})).fetchone()
    system_type = load[2] if load else None
    if system_id and not system_type:
        system_type = (await db.execute(text(
            "SELECT system_type FROM sap_systems WHERE tenant_id = :tid AND id::text = :sid"),
            {"tid": tid, "sid": system_id})).scalar()
    if not load:
        return None, system_type, None
    config: dict[str, dict] = {o["object"]: {"state": o["state"], "rows": []} for o in load[3] or []}
    for obj, vals in (await db.execute(text(
            "SELECT object, \"values\" FROM config_items WHERE tenant_id = :tid AND load_id = CAST(:lid AS uuid) "
            "AND object = ANY(:objs)"), {"tid": tid, "lid": load[0], "objs": objects})).fetchall():
        config.setdefault(obj, {"state": "loaded", "rows": []})["rows"].append(vals)
    return load, system_type, config


@router.get("/findings/config-aware-score", response_model=ConfigAwareScore, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def config_aware_score(
    system_id: Optional[str] = Query(None, description="System whose loaded configuration decides applicability"),
    version_id: Optional[str] = Query(None, description="Default = latest complete run of the system"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Config-aware DQ score next to the existing one. A rule does not apply when the loaded configuration
    shows the feature it checks is not in use (checks/config_applicability.yaml); score = passes / applicable,
    overall, per module and per process L1/L2, with per-rule applicability, the reason, the top failing rules
    and where each L2's configuration is maintained. Config that was not loaded never switches a rule off."""
    from api.services.config_applicability import required_objects, score

    await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant.id)})
    tid = str(tenant.id)
    if version_id:
        vid = version_id
    else:
        vid = await latest_run(db, tid, system_id)
    if not vid:
        raise HTTPException(404, "No completed analysis")
    findings = [dict(r) for r in (await db.execute(text(
        "SELECT module, check_id, severity, affected_count FROM findings "
        "WHERE tenant_id = :tid AND version_id = CAST(:vid AS uuid)"), {"tid": tid, "vid": vid})).mappings().all()]
    load, system_type, config = await _system_config(db, tid, system_id, sorted(required_objects()))
    summaries = (await db.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = CAST(:vid AS uuid)"),
                                  {"vid": vid})).scalars().all()
    result = score(findings, config, system_type)
    return {"version_id": vid, "system_type": system_type,
            "config_load": {"load_id": load[0], "system_type": load[2], "loaded_at": load[4]} if load else None,
            "existing_dqs": composite_dqs(summaries, scoring=await _scoring_raw(db, tenant)), **result}


@router.get("/findings/rules/{check_id}/applicability", response_model=RuleApplicability, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def rule_applicability(
    check_id: str,
    module: Optional[str] = Query(None, description="Rule module; default = the shipped rule's module"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Where a rule applies: one row per active system with the applicability judged from that system's
    latest loaded configuration, the reason, and where that configuration is maintained."""
    from api.services.config_applicability import condition, judge
    from api.services.config_areas import configured_in

    module = module or next((r["module"] for r in rule_catalogue() if r["rid"] == check_id), None)
    if not module:
        raise HTTPException(404, "Unknown rule; pass module")
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant.id)})
    tid = str(tenant.id)
    cond = condition(module, check_id)
    objs = [cond["requires"]["object"]] if cond else []
    systems = (await db.execute(text(
        "SELECT id::text, name, system_type FROM sap_systems WHERE tenant_id = :tid AND is_active ORDER BY name"),
        {"tid": tid})).fetchall()
    rows = []
    for sid, name, st in systems:
        _load, _st, config = await _system_config(db, tid, sid, objs)
        j = judge(module, check_id, config, st)
        rows.append({"system_id": sid, "name": name, "system_type": st, "applicability": j["status"],
                     "reason": j["reason"], "object": j["object"], "configured_in": configured_in(st, objs)})
    return {"check_id": check_id, "module": module, "object": objs[0] if objs else None, "systems": rows}


def failing_record_row(record_key: str, field: Optional[str], field_values: Optional[dict],
                       value_fix_map: Any, record_fixes: Any) -> dict:
    """One failing record of a rule: the checked field (code and its text from the data dictionary, None when the rule
    names no field), the record's current value, and the expected value the rule proposes (the rule's fix for that
    value, else the fix stored for the record; None when the rule proposes none, never invented)."""
    from api.services.cleaning_workbook import field_label

    fv = field_values or {}
    current = None
    if field:
        v = fv[field] if field in fv else fv.get(field.rpartition(".")[2])
        current = None if v is None else str(v)
    expected = None
    if current is not None and isinstance(value_fix_map, dict):
        fix = value_fix_map.get(current)
        if isinstance(fix, dict) and fix.get("suggested_value") is not None:
            expected = str(fix["suggested_value"])
    if expected is None and isinstance(record_fixes, list):
        expected = next((str(e["proposed_value"]) for e in record_fixes
                         if isinstance(e, dict) and e.get("record_key") == record_key
                         and e.get("proposed_value") is not None), None)
    return {"record_key": record_key, "field": field, "field_text": field_label(field) if field else None,
            "current_value": current, "expected_value": expected}


class FailingRecord(BaseModel):
    record_key: str
    field: Optional[str] = None
    field_text: Optional[str] = None
    current_value: Optional[str] = None
    expected_value: Optional[str] = None


class FailingRecordsPage(BaseModel):
    version_id: str
    check_id: str
    module: str
    total: int
    limit: int
    offset: int
    items: list[FailingRecord]


@router.get("/findings/rules/{check_id}/records", response_model=FailingRecordsPage)
async def rule_failing_records(
    check_id: str,
    version_id: uuid.UUID = Query(...),
    limit: int = Query(25, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    """The failing records of one rule in one run, a page at a time: record key, the checked field with its text,
    the current value (sensitive columns arrive masked) and the expected value."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant.id)})
    f = (await db.execute(select(Finding).where(Finding.tenant_id == tenant.id, Finding.version_id == version_id,
                                                Finding.check_id == check_id).limit(1))).scalars().first()
    if f is None:
        raise HTTPException(404, "No such rule in this run")
    details: dict[str, Any] = f.details or {}  # type: ignore[assignment]  # JSON column typed as Column
    field = details.get("field_checked")
    total = (await db.execute(text(
        "SELECT count(*) FROM finding_records WHERE tenant_id = CAST(:t AS uuid) AND version_id = :v AND check_id = :c"),
        {"t": str(tenant.id), "v": version_id, "c": check_id})).scalar() or 0
    rows = (await db.execute(text(
        "SELECT record_key, field_values FROM finding_records WHERE tenant_id = CAST(:t AS uuid) AND version_id = :v "
        "AND check_id = :c ORDER BY record_key LIMIT :l OFFSET :o"),
        {"t": str(tenant.id), "v": version_id, "c": check_id, "l": limit, "o": offset})).fetchall()
    items = [failing_record_row(r.record_key, field, r.field_values, f.value_fix_map, f.record_fixes) for r in rows]
    return {"version_id": str(version_id), "check_id": check_id, "module": f.module, "total": total,
            "limit": limit, "offset": offset, "items": items}


@router.get("/findings/aggregate", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def aggregate_findings(
    version_id: Optional[str] = Query(None, description="One version; default = latest complete run per system"),
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    dimension: Optional[str] = Query(None),
    check_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Severity, module and dimension totals plus the composite DQS, computed server-side
    over the whole result set — the figures the Command Centre headline is built from.
    The same filters as GET /findings narrow the totals (not the DQS, a version figure).

    A finding row is stored for every rule a run evaluated, passing ones included (affected_count 0). The counts
    (``total``, ``severity``, each module's and dimension's ``findings`` and severities) are failing rules only, the
    set the run's score counts (``dqs_summary.critical_count`` ..., ``api.services.scoring``): a run page must never
    say "6 critical, 2 high" where the runs list says "4 critical, 0 high" for the same run. Pass rates average over
    every evaluated rule."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant.id)})
    # Current state (no version_id): each object at its own latest run, never one object from two lineages.
    pairs = None if version_id else await _current_pairs(db, tenant)
    ids = [uuid.UUID(version_id)] if version_id else sorted({v for v, _ in pairs or []}, key=str)
    if not ids:
        return {"version_ids": [], "total": 0, "affected_records": 0,
                "severity": {"critical": 0, "high": 0, "medium": 0, "low": 0}, "by_module": [], "by_dimension": [], "avg_pass_rate": None,
                "dqs": composite_dqs([], scoring=await _scoring_raw(db, tenant)), "previous_dqs": None}
    # tenant_id on every read, not only RLS: a superuser connection bypasses the policy, and another tenant's run id
    # must read as empty.
    p = {"ids": [str(i) for i in ids], "tid": str(tenant.id)}
    narrow = {k: v for k, v in (("module", module), ("dimension", dimension), ("check_id", check_id)) if v}
    where = "".join(f" AND {k} = :{k}" for k in narrow)
    if pairs is not None:
        # (run, object) pairs: an object a newer run of another lineage also measured is read from that run only.
        narrow.update({f"pv{i}": str(v) for i, (v, _) in enumerate(pairs)})
        narrow.update({f"pm{i}": m for i, (_, m) in enumerate(pairs)})
        where += " AND (version_id, module) IN (" + ", ".join(
            f"(CAST(:pv{i} AS uuid), :pm{i})" for i in range(len(pairs))) + ")"
    if severity:
        # A comma list ("critical,high") matches any of them.
        sevs = {f"sev{i}": s for i, s in enumerate(x for x in severity.split(",") if x)}
        where += f" AND severity IN ({', '.join(':' + k for k in sevs)})"
        narrow.update(sevs)
    rows = (await db.execute(text(f"""
        SELECT module, severity, dimension, count(*) AS n, count(*) FILTER (WHERE affected_count > 0) AS failing,
               COALESCE(sum(affected_count), 0) AS affected,
               avg(pass_rate) AS avg_pass, COALESCE(sum(cost_at_risk) FILTER (WHERE affected_count > 0), 0) AS cost
          FROM findings WHERE tenant_id = CAST(:tid AS uuid) AND version_id = ANY(CAST(:ids AS uuid[])){where}
         GROUP BY module, severity, dimension
    """), {**p, **narrow})).mappings().all()
    sev = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    by_module: dict[str, dict] = {}
    by_dim: dict[str, dict] = {}
    for r in rows:
        n = int(r["n"])
        failing = int(r["failing"])
        sev[r["severity"]] = sev.get(r["severity"], 0) + failing
        m = by_module.setdefault(r["module"], {"module": r["module"], "findings": 0, "affected": 0,
                                               "critical": 0, "high": 0, "medium": 0, "low": 0, "_pass": [],
                                               "cost_at_risk": 0.0})
        m["findings"] += failing
        m["cost_at_risk"] = round(m["cost_at_risk"] + float(r["cost"]), 2)
        m["affected"] += int(r["affected"])
        m[r["severity"]] = m.get(r["severity"], 0) + failing
        d = by_dim.setdefault(r["dimension"], {"dimension": r["dimension"], "findings": 0, "_pass": []})
        d["findings"] += failing
        if r["avg_pass"] is not None:
            m["_pass"].append((float(r["avg_pass"]), n))
            d["_pass"].append((float(r["avg_pass"]), n))

    def _avg(entry: dict) -> dict:
        pairs = entry.pop("_pass")
        entry["avg_pass_rate"] = round(sum(v * n for v, n in pairs) / sum(n for _, n in pairs), 2) if pairs else None
        return entry

    rows_s = (await db.execute(text(
        "SELECT id, dqs_summary FROM analysis_versions WHERE tenant_id = CAST(:tid AS uuid) AND id = ANY(CAST(:ids AS uuid[]))"),
        p)).all()
    owned = {(str(v), m) for v, m in pairs} if pairs is not None else None
    # The current state scores each object from the run it is read from, as the counts above do.
    summaries = [s if owned is None or not isinstance(s, dict) else {m: r for m, r in s.items() if (str(vid), m) in owned}
                 for vid, s in rows_s]
    # the run before each of these in its own lineage, for the delta
    previous = (await db.execute(text(f"""
        SELECT DISTINCT ON (lineage) dqs_summary FROM (
            SELECT av.dqs_summary, av.run_at, {lineage_sql('av')} AS lineage
              FROM analysis_versions av
              JOIN analysis_versions cur ON cur.id = ANY(CAST(:ids AS uuid[]))
               AND {lineage_sql('cur')} = {lineage_sql('av')}
             WHERE av.tenant_id = :tid AND av.{_COMPLETE} AND av.run_at < cur.run_at AND av.id <> cur.id
        ) x ORDER BY lineage, run_at DESC
    """), p)).scalars().all()
    scoring = await _scoring_raw(db, tenant)
    prev = composite_dqs(list(previous), scoring=scoring)
    overall = _avg({"_pass": [pair for d in by_dim.values() for pair in d["_pass"]]})
    return {
        "version_ids": p["ids"],
        "total": sum(sev.values()),
        "affected_records": sum(m["affected"] for m in by_module.values()),
        "severity": sev,
        "by_module": sorted((_avg(m) for m in by_module.values()),
                            key=lambda m: (-m["critical"], -m["high"], -m["findings"])),
        "by_dimension": sorted((_avg(d) for d in by_dim.values()), key=lambda d: d["dimension"]),
        "cost_at_risk": round(sum(m["cost_at_risk"] for m in by_module.values()), 2),
        "avg_pass_rate": overall["avg_pass_rate"],
        "dqs": composite_dqs(list(summaries), scoring=scoring),
        "previous_dqs": prev["composite"],
    }


@router.get("/scores/history", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def score_history(
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Composite DQS per complete run, newest first, twice: under the scoring config in
    force when the run was scored (``metadata.scoring``; runs before it was recorded
    count as the defaults) and re-weighted under the tenant's current config."""
    from api.routes.objects import cap_level_of
    from api.services.scoring import rescore
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant.id)})
    current = await _scoring_raw(db, tenant)
    rows = (await db.execute(text(f"""
        SELECT id, run_at, dqs_summary, metadata->'scoring' AS scoring, metadata->>'system_id' AS system_id
          FROM analysis_versions WHERE tenant_id = :tid AND {_COMPLETE} AND dqs_summary IS NOT NULL
         ORDER BY run_at DESC LIMIT :lim
    """), {"tid": str(tenant.id), "lim": limit})).mappings().all()
    out = []
    # Each module's score as stored when the run was scored (no re-weighting), keyed by run.
    then_modules: dict[str, dict[str, float]] = {}
    then_cap: dict[str, dict[str, dict]] = {}  # the stored raw (pre-cap) score and the cap level held, per run and module
    for r in rows:
        summary = r["dqs_summary"] or {}
        then_cap[str(r["id"])] = {m: {"raw_score": v.get("raw_score"), "cap_level": cap_level_of(v)}
                                  for m, v in summary.items() if isinstance(v, dict)}
        then_modules[str(r["id"])] = {m: v["composite_score"] for m, v in summary.items()
                                      if isinstance(v, dict) and v.get("composite_score") is not None}
        then = composite_dqs([summary], scoring=r["scoring"])
        now = composite_dqs([{m: rescore(v, current) for m, v in summary.items() if isinstance(v, dict)}], scoring=current)
        out.append({"version_id": str(r["id"]), "run_at": r["run_at"].isoformat() if r["run_at"] else None,
                    "system_id": r["system_id"], "scoring_recorded": r["scoring"] is not None,
                    "at_the_time": {"composite": then["composite"], "tier": then.get("tier"), "scoring": r["scoring"]},
                    "under_current": {"composite": now["composite"], "tier": now.get("tier"),
                                      "modules": now["modules"]}})
    # Per-module series, each aligned to the composite series above by version_id
    # (same rows, same order; a module is simply absent from a run that lacked it).
    modules: dict[str, list[dict]] = {}
    for r in out:
        for m, c in r["under_current"]["modules"].items():
            modules.setdefault(m, []).append({"version_id": r["version_id"], "composite": c,
                                              "at_the_time": then_modules[r["version_id"]].get(m),
                                              **then_cap[r["version_id"]].get(m, {"raw_score": None, "cap_level": None})})
    return {"history": out, "modules": modules}


def finding_field(f) -> Optional[str]:
    """The field a finding checks: the one the run recorded, else the rule's own field."""
    return (f.details or {}).get("field_checked") or (f.rule_context or {}).get("field")


@router.get("/findings", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_findings(
    version_id: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    dimension: Optional[str] = Query(None),
    check_id: Optional[str] = Query(None),
    baseline: Optional[str] = Query(None, pattern="^(live_config|sap_standard|s4_target)$"),
    sort: Literal["severity", "impact"] = Query("severity", description="impact = $ at risk × blocked SAP features × severity"),
    finding_type: Optional[str] = Query(None, alias="type", description="rule | anomaly"),
    failing: bool = Query(False, description="Only rules with at least one failing record (affected_count > 0)"),
    group_by: Optional[Literal["dimension", "module", "severity", "check_id"]] = Query(
        None, description="also return groups: [{key, label, count}] of the filtered findings"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    advisory: Literal["only", "include", "exclude"] = Query(
        "exclude", description="Findings of advisory rules (below the agreed precision floor): exclude (default), include or only"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    filters_applied: dict = {}
    base = select(Finding).where(Finding.tenant_id == tenant.id)

    if version_id:
        vid = uuid.UUID(version_id)
        base = base.where(Finding.version_id == vid)
        filters_applied["version_id"] = version_id
    else:
        # The current state: each object at its own latest run (``_current_pairs``), as the aggregate counts it.
        base = base.where(tuple_(Finding.version_id, Finding.module).in_(await _current_pairs(db, tenant) or [(uuid.UUID(int=0), "")]))
        filters_applied["version_id"] = "latest"
    if check_id:
        base = base.where(Finding.check_id == check_id)
        filters_applied["check_id"] = check_id
    if advisory == "exclude":
        base = base.where(Finding.advisory.is_(False))
    elif advisory == "only":
        base = base.where(Finding.advisory.is_(True))
        filters_applied["advisory"] = "only"
    else:
        filters_applied["advisory"] = "include"

    if finding_type:
        base = base.where(Finding.finding_type == finding_type)
        filters_applied["type"] = finding_type
    if failing:
        base = base.where(Finding.affected_count > 0)
        filters_applied["failing"] = True
    if module:
        base = base.where(Finding.module == module)
        filters_applied["module"] = module
    if severity:
        # "critical,high" filters to either: the blocking findings in one list.
        severities = [s for s in severity.split(",") if s]
        base = base.where(Finding.severity.in_(severities))
        filters_applied["severity"] = severity
    if dimension:
        base = base.where(Finding.dimension == dimension)
        filters_applied["dimension"] = dimension
    if baseline:
        tag = Finding.details["baseline"].astext
        # findings stored before the tag existed were judged against the live system
        base = base.where(or_(tag == baseline, tag.is_(None)) if baseline == "live_config" else tag == baseline)
        filters_applied["baseline"] = baseline

    # Get total count
    count_stmt = select(func.count()).select_from(base.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    groups = None
    if group_by:
        sub = base.subquery()
        gcol = sub.c[group_by]
        counted = (await db.execute(select(gcol, func.count()).where(gcol.is_not(None)).group_by(gcol)
                                    .order_by(func.count().desc(), gcol).limit(200))).all()
        groups = [{"key": k, "label": _object_label(k) if group_by == "module" else k, "count": n} for k, n in counted]

    # Get paginated results — worst findings first
    severity_order = case(
        (Finding.severity == "critical", 1),
        (Finding.severity == "high", 2),
        (Finding.severity == "medium", 3),
        (Finding.severity == "low", 4),
        else_=5,
    )
    order = [severity_order, Finding.pass_rate.asc()]
    if sort == "impact":
        order.insert(0, Finding.impact_score.desc().nulls_last())
        filters_applied["sort"] = "impact"
    stmt = base.order_by(*order).offset(offset).limit(limit)
    result = await db.execute(stmt)
    findings = result.scalars().all()

    # Glossary enrichment: batch-lookup business names for check_ids
    check_ids = list({f.check_id for f in findings if f.check_id})
    glossary_lookup: dict[str, dict] = {}
    if check_ids:
        placeholders = ", ".join(f":cid{i}" for i in range(len(check_ids)))
        gparams = {"tid": str(tenant.id)}
        gparams.update({f"cid{i}": cid for i, cid in enumerate(check_ids)})
        glossary_result = await db.execute(
            text(f"""
                SELECT gtr.rule_id, gt.business_name, gt.id AS glossary_term_id,
                       gt.business_definition
                FROM glossary_term_rules gtr
                JOIN glossary_terms gt ON gt.id = gtr.term_id AND gt.tenant_id = gtr.tenant_id
                WHERE gtr.rule_id IN ({placeholders})
                  AND gtr.tenant_id = :tid
            """),
            gparams,
        )
        for row in glossary_result.fetchall():
            glossary_lookup[row[0]] = {
                "business_name": row[1],
                "glossary_term_id": str(row[2]),
                "business_definition": row[3],
            }

    return {
        "findings": [
            {
                "id": str(f.id),
                "version_id": str(f.version_id),
                "module": f.module,
                "check_id": f.check_id,
                "check_class": check_class_of(f.module, f.check_id),
                "field": finding_field(f),
                "message": (f.rule_context or {}).get("message") or None,
                "finding_type": f.finding_type,
                "severity": f.severity,
                "dimension": f.dimension,
                "affected_count": f.affected_count,
                "total_count": f.total_count,
                "pass_rate": float(f.pass_rate) if f.pass_rate is not None else None,
                "details": f.details or {},
                "rule_hash": f.rule_hash,
                "rule_revision": f.rule_revision,
                "snapshot_id": str(f.snapshot_id) if f.snapshot_id else None,
                "advisory": bool(f.advisory),
                "baseline": (f.details or {}).get("baseline", "live_config"),
                # the system the data is judged fit for: the running ECC or the S/4HANA target
                "target": "s4hana" if (f.details or {}).get("baseline") == "s4_target" else "ecc",
                "s4_area": (f.details or {}).get("s4_area"),
                "s4_impact": (f.details or {}).get("s4_impact"),
                "remediation_text": f.remediation_text,
                "rule_context": f.rule_context,
                # where the rule comes from: an SAP citation, a dictionary proof or Meridian practice (checks.rule_sources)
                "source": rule_sources.payload(f.check_id, (f.rule_context or {}).get("why_it_matters")),
                "value_fix_map": f.value_fix_map,
                "record_fixes": f.record_fixes,
                "cost_at_risk": float(f.cost_at_risk) if f.cost_at_risk is not None else None,
                "cost_formula": f.cost_formula,
                "impact_score": float(f.impact_score) if f.impact_score is not None else None,
                "created_at": f.created_at.isoformat() if f.created_at else None,
                "business_name": glossary_lookup.get(f.check_id, {}).get("business_name"),
                "glossary_term_id": glossary_lookup.get(f.check_id, {}).get("glossary_term_id"),
                "business_definition": glossary_lookup.get(f.check_id, {}).get("business_definition"),
            }
            for f in findings
        ],
        "total": total,
        "filters_applied": filters_applied,
        **({"group_by": group_by, "groups": groups} if group_by else {}),
    }


def _object_label(module: str) -> str:
    """Match frontend/lib/format.ts:formatModuleName — same as objects.py:_label."""
    return " ".join(w.capitalize() for w in module.split("_"))


# Business words first (the field's description beside its SAP name, the values the rule accepts); the ids and
# bookkeeping a spreadsheet user does not read go to the end, in grey.
_EXPORT_COLUMNS = [
    ColumnSpec("object_label", "Object"),
    ColumnSpec("check_id", "Check", kind="mono"),
    ColumnSpec("message", "Problem"),
    ColumnSpec("field_description", "Field description"),
    ColumnSpec("sap_field", "SAP field", kind="mono"),
    ColumnSpec("severity", "Severity"),
    ColumnSpec("dimension", "Dimension"),
    ColumnSpec("affected_count", "Failing records", kind="int"),
    ColumnSpec("total_count", "Records checked", kind="int"),
    ColumnSpec("pass_rate", "Pass rate", kind="pct", scale=1.0),
    ColumnSpec("possible_values", "Possible values"),
    ColumnSpec("cost_at_risk", "Cost at risk", kind="money"),
    ColumnSpec("remediation_text", "How to fix"),
    ColumnSpec("basis", "Basis"),
    ColumnSpec("id", "ID", kind="mono", muted=True),
    ColumnSpec("module", "Module", muted=True),
    ColumnSpec("finding_type", "Type", muted=True),
    ColumnSpec("impact_score", "Impact score", muted=True),
    ColumnSpec("baseline", "Baseline", muted=True),
    ColumnSpec("created_at", "Created", kind="datetime", muted=True),
]

_SUMMARY_COLUMNS = [
    ColumnSpec("severity", "Severity"),
    ColumnSpec("findings", "Findings", kind="int"),
    ColumnSpec("affected_count", "Affected records", kind="int"),
]



@router.get("/findings/export")
async def export_findings(
    version_id: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    dimension: Optional[str] = Query(None),
    check_id: Optional[str] = Query(None),
    baseline: Optional[str] = Query(None, pattern="^(live_config|sap_standard|s4_target)$"),
    sort: Literal["severity", "impact"] = Query("severity"),
    finding_type: Optional[str] = Query(None, alias="type"),
    failing: bool = Query(False),
    format: Literal["csv", "xlsx"] = Query("xlsx"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """Every finding matching the same filters as GET /findings, as CSV or XLSX.

    ponytail: reuses /findings' filter-building logic inline (no pagination,
    no glossary enrichment — the export is a flat worklist, not the UI table).
    """
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    base = select(Finding).where(Finding.tenant_id == tenant.id)
    if version_id:
        try:
            version_uuid = uuid.UUID(version_id)
        except ValueError:
            raise HTTPException(422, "version_id must be a UUID")
        base = base.where(Finding.version_id == version_uuid)
    else:
        base = base.where(tuple_(Finding.version_id, Finding.module).in_(await _current_pairs(db, tenant) or [(uuid.UUID(int=0), "")]))
    if check_id:
        base = base.where(Finding.check_id == check_id)
    if finding_type:
        base = base.where(Finding.finding_type == finding_type)
    if failing:
        base = base.where(Finding.affected_count > 0)
    if module:
        base = base.where(Finding.module == module)
    if severity:
        base = base.where(Finding.severity == severity)
    if dimension:
        base = base.where(Finding.dimension == dimension)
    if baseline:
        tag = Finding.details["baseline"].astext
        base = base.where(or_(tag == baseline, tag.is_(None)) if baseline == "live_config" else tag == baseline)

    severity_order = case(
        (Finding.severity == "critical", 1),
        (Finding.severity == "high", 2),
        (Finding.severity == "medium", 3),
        (Finding.severity == "low", 4),
        else_=5,
    )
    order = [severity_order, Finding.pass_rate.asc()]
    if sort == "impact":
        order.insert(0, Finding.impact_score.desc().nulls_last())
    stmt = base.order_by(*order)
    findings = (await db.execute(stmt)).scalars().all()

    from api.routes.work import _allowed_values
    from api.services import fix_sheet as fs

    rows = [
        {
            "field_description": fs.field_label(finding_field(f)),
            "sap_field": fs.sap_field(finding_field(f)),
            "possible_values": fs.possible_values(_allowed_values(
                (f.rule_context or {}).get("valid_values_with_labels"), f.module, f.check_id)),
            "id": str(f.id),
            "module": f.module,
            "object_label": _object_label(f.module),
            "check_id": f.check_id,
            "finding_type": f.finding_type,
            "severity": f.severity,
            "dimension": f.dimension,
            "message": (f.rule_context or {}).get("message") or "",
            "affected_count": f.affected_count,
            "total_count": f.total_count,
            "pass_rate": float(f.pass_rate) if f.pass_rate is not None else None,
            "cost_at_risk": float(f.cost_at_risk) if f.cost_at_risk is not None else None,
            "impact_score": float(f.impact_score) if f.impact_score is not None else None,
            "baseline": (f.details or {}).get("baseline", "live_config"),
            "remediation_text": f.remediation_text,
            "basis": rule_sources.describe(rule_sources.source_of(f.check_id),
                                           (f.rule_context or {}).get("why_it_matters")) or "",
            "created_at": f.created_at,
        }
        for f in findings
    ]

    if format == "csv":
        return csv_response(rows, _EXPORT_COLUMNS, "findings", version_id)

    summary_by_severity: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = summary_by_severity.setdefault(row["severity"], {"findings": 0, "affected_count": 0})
        bucket["findings"] += 1
        bucket["affected_count"] += row["affected_count"] or 0
    summary_rows = [
        {"severity": severity, "findings": counts["findings"], "affected_count": counts["affected_count"]}
        for severity, counts in sorted(summary_by_severity.items())
    ]

    data = build_workbook(
        tenant_name=tenant.name,
        run_label=version_id,
        run_id=version_id,
        title="Findings export",
        sheets=[
            SheetSpec(title="Summary", columns=_SUMMARY_COLUMNS, rows=summary_rows),
            SheetSpec(title="Findings", columns=_EXPORT_COLUMNS, rows=rows),
        ],
    )
    return xlsx_response(data, xlsx_filename("findings", version_id))


class S4Check(BaseModel):
    check_id: str
    name: str = ""  # the rule's message from its YAML pack
    module: str | None
    impact: str
    status: str
    affected_count: int
    pass_rate: float | None


class S4Area(BaseModel):
    area: str
    label: str
    simplification_item: str | None
    rules: int
    evaluated: int
    failing: int
    failing_records: int
    blocking_failing: int
    warning_failing: int
    blocking_rules: int = 0
    blocking_evaluated: int = 0
    blocking_unevaluated: int = 0
    status: str
    checks: list[S4Check]


class S4Readiness(BaseModel):
    version_id: str | None
    status: str
    ready: bool
    # complete: every blocking rule was evaluated; incomplete: some were not (ready stays False);
    # not_assessed: no readiness rule was evaluated at all
    assessment: Literal["complete", "incomplete", "not_assessed"] = "not_assessed"
    rules: int
    evaluated: int
    failing: int
    failing_records: int
    blocking_failing: int
    warning_failing: int
    blocking_rules: int = 0
    blocking_evaluated: int = 0
    blocking_unevaluated: int = 0
    areas: list[S4Area]
    # scope=current only: "current", and the runs the objects were read from (newest first); None for one run.
    scope: Optional[Literal["current"]] = None
    version_ids: Optional[list[str]] = None


@router.get("/findings/s4-readiness", response_model=S4Readiness, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def s4_readiness(
    version_id: Optional[str] = Query(None),
    scope: Literal["run", "current"] = Query("run", description="current: every object at the latest complete "
                                                                "run of its lineage; no version_id"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
) -> S4Readiness:
    """S/4HANA conversion readiness of one analysis (default: the latest), per
    simplification area: rules, failing records, blocking vs warning, green/amber/red.
    ``scope=current``: the current state instead, every object at the latest complete run of its
    lineage (``_latest_version_ids``), each object once from the newest run that measured it
    (insights_aggregate.current_objects); ``version_id`` is then None."""
    from api.services.s4_readiness import membership, rollup

    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))
    if scope == "current":
        if version_id:
            raise HTTPException(status_code=422, detail="version_id and scope=current are exclusive")
        from api.services.insights_aggregate import current_objects

        ids = await _latest_version_ids(db, tenant)
        objects = await db.run_sync(lambda s: current_objects(s, str(tenant.id), ids))
        pairs = [(uuid.UUID(o["version_id"]), o["module"]) for o in objects]
        rows = [] if not pairs else (await db.execute(
            select(Finding.check_id, Finding.module, Finding.severity, Finding.affected_count,
                   Finding.pass_rate, Finding.details)
            .where(Finding.tenant_id == tenant.id, tuple_(Finding.version_id, Finding.module).in_(pairs),
                   Finding.check_id.in_(list(membership()))))).mappings().all()
        runs = (await db.execute(text(
            "SELECT id::text FROM analysis_versions WHERE tenant_id = :tid AND id = ANY(CAST(:ids AS uuid[])) "
            "ORDER BY run_at DESC, id DESC"),
            {"tid": str(tenant.id), "ids": sorted({str(v) for v, _ in pairs})})).scalars().all() if pairs else []
        return S4Readiness(version_id=None, scope="current", version_ids=list(runs), **rollup([dict(r) for r in rows]))
    if version_id:
        try:
            vid = uuid.UUID(version_id)
        except ValueError:
            raise HTTPException(status_code=422, detail="version_id must be a UUID")
    else:
        vid = await latest_run(db, tenant.id)
    rows = [] if vid is None else (await db.execute(
        select(Finding.check_id, Finding.module, Finding.severity, Finding.affected_count,
               Finding.pass_rate, Finding.details)
        .where(Finding.tenant_id == tenant.id, Finding.version_id == vid,
               Finding.check_id.in_(list(membership()))))).mappings().all()
    return S4Readiness(version_id=str(vid) if vid else None, **rollup([dict(r) for r in rows]))


class IntelOrigin(BaseModel):
    origin: Optional[str] = None  # migration | interface | dialog | unknown
    tcode: Optional[str] = None
    share: Optional[float] = None
    share_low: Optional[float] = None
    share_high: Optional[float] = None
    analysed: int = 0
    total: int = 0


class IntelRootCause(BaseModel):
    kind: str  # config | data | data_and_config | origin | structural | unknown
    confidence: Optional[str] = None
    basis: Optional[str] = None  # config_inventory | change_documents | move_registry
    detail: dict[str, Any] = {}
    origin: Optional[IntelOrigin] = None
    source_edits: int = 0  # records changed in SAP after a decision on them (open source_edit reviews)
    unknown_reason: Optional[str] = None


class IntelFeature(BaseModel):
    feature: Optional[str] = None
    system: Optional[str] = None
    impact: Optional[str] = None  # full_block | degraded | cosmetic
    l1: Optional[str] = None
    transactions: list[str] = []


class IntelScore(BaseModel):
    before: Optional[float] = None
    after: Optional[float] = None
    delta: Optional[float] = None
    breaches_cleared: list[str] = []
    verdict_before: Optional[str] = None
    verdict_after: Optional[str] = None
    gates_opened: int = 0


class IntelImpact(BaseModel):
    features: list[IntelFeature] = []
    score: Optional[IntelScore] = None
    downstream: list[str] = []
    blocks_load: bool = False
    unknown_reason: Optional[str] = None


class IntelGroup(BaseModel):
    predictor: str
    words: Optional[str] = None
    target_table: Optional[str] = None
    target_field: Optional[str] = None
    records: int = 0
    severity: Optional[str] = None
    message: Optional[dict[str, Any]] = None
    learned_from_log: bool = False
    precision: Optional[float] = None


class IntelPrediction(BaseModel):
    state: str  # will_fail | no_failure_predicted | no_shadow_load | unreadable
    run_id: Optional[str] = None
    records: Optional[int] = None
    of: Optional[int] = None
    groups: list[IntelGroup] = []


class IntelFix(BaseModel):
    status: Optional[str] = None  # pending | approved | rejected | engine | derivable | not_drafted | none
    source: Optional[str] = None
    kind: Optional[str] = None
    basis: Optional[dict[str, Any]] = None
    steps: list[dict[str, Any]] = []
    verification: Optional[dict[str, Any]] = None
    confidence: Optional[str] = None
    instruction: Optional[str] = None
    workflow_status: Optional[str] = None
    reason: Optional[str] = None


class FindingIntel(BaseModel):
    version_id: str
    check_id: str
    module: str
    finding_type: str
    root_cause: IntelRootCause
    impact: IntelImpact
    prediction: IntelPrediction
    fix: IntelFix


@router.get("/findings/intel", response_model=FindingIntel,
            dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def finding_intel(
    version_id: uuid.UUID = Query(..., description="The analysis run holding the finding"),
    check_id: str = Query(..., min_length=1, max_length=200, description="Rule id, or move:<model>:<check>:<table>"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """What the finding card says beyond the finding: root cause, impact, predicted load failure and the fix draft,
    each read from what Meridian stored, or unknown with the reason (api/services/finding_intel.py)."""
    from api.services import finding_intel as fi
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    out = await fi.card(db, str(tenant.id), str(version_id), check_id)
    if out is None:
        raise HTTPException(status_code=404, detail="No such finding in this run.")
    return out


@router.get("/findings/{finding_id}/report-context", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_finding_report_context(
    finding_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Return report-level context for a single finding (cross-finding patterns,
    effort estimates, fix sequencing) extracted from the report JSON."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))
    fid = uuid.UUID(finding_id)

    # Get the finding
    result = await db.execute(
        select(Finding).where(Finding.id == fid, Finding.tenant_id == tenant.id)
    )
    finding = result.scalar_one_or_none()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")

    # Get the report for this version
    report_result = await db.execute(
        select(Report).where(
            Report.version_id == finding.version_id,
            Report.tenant_id == tenant.id,
        )
    )
    report = report_result.scalar_one_or_none()
    report_json = report.report_json if report else None

    # Extract context relevant to this finding's check_id
    report_context = None
    if report_json:
        check_id = finding.check_id
        remediations = report_json.get("remediations", {})

        # Extract cross_finding_patterns that include this check_id
        cross_patterns = [
            p for p in remediations.get("cross_finding_patterns", [])
            if check_id in p.get("affected_check_ids", [])
        ]

        # Extract effort estimate for this check_id
        effort_estimate = next(
            (e for e in remediations.get("effort_estimates", [])
             if e.get("check_id") == check_id),
            None,
        )

        # Extract fix sequence position for this check_id
        fix_sequence = next(
            (s for s in remediations.get("fix_sequence", [])
             if s.get("check_id") == check_id),
            None,
        )

        # Extract flags for this check_id
        flags = [
            f for f in remediations.get("flags", [])
            if f.get("check_id") == check_id
        ]

        report_context = {
            "cross_finding_patterns": cross_patterns,
            "effort_estimate": effort_estimate,
            "fix_sequence": fix_sequence,
            "flags": flags,
            "executive_summary": report_json.get("executive_summary"),
        }

    return {
        "finding_id": str(finding.id),
        "check_id": finding.check_id,
        "module": finding.module,
        "report_context": report_context,
    }


# ── saved views: a user's named filter sets per page ─────────────────────────


class SavedViewIn(BaseModel):
    route: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    filters: dict[str, str] = Field(default_factory=dict)


def _view_owner(request: Request) -> str:
    # AUTH_MODE=local without a login: one shared owner per tenant
    return current_user_id(request) or "local"


@router.get("/saved-views", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_saved_views(
    request: Request,
    route: str = Query(..., min_length=1, max_length=64),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """The current user's saved views for one page, by name."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    rows = await db.execute(text("""
        SELECT id::text, name, filters, created_at FROM saved_views
         WHERE tenant_id = :tid AND user_id = :uid AND route = :route ORDER BY lower(name)
    """), {"tid": str(tenant.id), "uid": _view_owner(request), "route": route})
    return {"views": [dict(r._mapping) for r in rows.fetchall()]}


@router.post("/saved-views", dependencies=[Depends(require_permission("view"))])
async def save_view(
    body: SavedViewIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Create, or overwrite by name, one of the current user's views."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Name is required")
    row = (await db.execute(text("""
        INSERT INTO saved_views (tenant_id, user_id, route, name, filters)
        VALUES (:tid, :uid, :route, :name, CAST(:filters AS jsonb))
        ON CONFLICT (tenant_id, user_id, route, name) DO UPDATE SET filters = EXCLUDED.filters
        RETURNING id::text, name, filters, created_at
    """), {"tid": str(tenant.id), "uid": _view_owner(request), "route": body.route,
           "name": name, "filters": json.dumps(body.filters)})).fetchone()
    await db.commit()
    return dict(row._mapping)


@router.delete("/saved-views/{view_id}", status_code=204, dependencies=[Depends(require_permission("view"))])
async def delete_saved_view(
    view_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Delete one of the current user's views (another user's view is a 404)."""
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    gone = (await db.execute(text("DELETE FROM saved_views WHERE id = :id AND tenant_id = :tid AND user_id = :uid"),
                             {"id": view_id, "tid": str(tenant.id), "uid": _view_owner(request)})).rowcount
    if not gone:
        raise HTTPException(status_code=404, detail="View not found")
    await db.commit()
