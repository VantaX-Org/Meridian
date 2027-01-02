"""Meridian's Aletheia engine sidecar: its status for Administration, and what it learned from the run trend for
Insights. Both answer 200 when the engine is off; the body says why (api/services/aletheia_engine.py)."""
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.insights import _agg
from sqlalchemy import text

from api.services import aletheia_cleaning as cleaning
from api.services import aletheia_engine as engine
from api.services import aletheia_foresight as foresight
from api.services import aletheia_reason as reasoning
from api.services import aletheia_sentinel as sentinel_svc
from api.services import insights_aggregate as agg
from api.services.rbac import require_permission
from api.services.scoring import scoring_config

router = APIRouter(tags=["aletheia"])


# Fields read from the engine's own JSON are typed Any: the engine, not Meridian, decides their type.
class EngineLicence(BaseModel):
    valid: bool
    licensed: bool
    reason: Any = None
    deployment: Any = None
    expires: str | None = None
    max_tenants: Any = None


class EngineStatus(BaseModel):
    """contract: "next" when the engine has the main-line routes after v1.8.0, "1.8.0" when it answers without them,
    None when it is off or could not say. features: each main-line feature Meridian uses (engine.NEXT_FEATURES),
    True when offered, False when the engine needs an upgrade for it, None when unknown."""
    configured: bool
    live: bool
    token_set: bool
    tenant: str
    version: Any = None
    build: Any = None
    licence: EngineLicence | None = None
    usage: Any = None
    contract: str | None = None
    features: dict[str, bool | None] = {}


class EngineRange(BaseModel):
    metric: str
    mean: Any = None
    low: Any = None
    high: Any = None
    n: Any = None
    latest: float | None = None
    outside: bool


class EngineLink(BaseModel):
    source: Any = None
    target: Any = None
    lag: Any = None
    correlation: Any = None


class EngineDrivers(BaseModel):
    """available False plus a reason when the engine cannot be used; runs, ranges and links when it can."""
    lineage: str
    labels: dict[str, str]
    available: bool
    reason: str | None = None
    runs: int | None = None
    ranges: list[EngineRange] | None = None
    links: list[EngineLink] | None = None


@router.get("/api/v1/aletheia/engine", response_model=EngineStatus, dependencies=[Depends(require_permission("view"))])
async def get_engine_status(tenant: Tenant = Depends(get_tenant)):
    return await run_in_threadpool(engine.status, str(tenant.id))


@router.get("/api/v1/insights/engine-drivers", response_model=EngineDrivers, response_model_exclude_unset=True,
            dependencies=[Depends(require_permission("view"))])
async def get_engine_drivers(version_id: Optional[uuid.UUID] = None, system_id: Optional[str] = None,
                             limit: int = Query(12, ge=3, le=50),
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    trend = await _agg(db, tenant, agg.trends, version_id and str(version_id), system_id, limit)
    out = await run_in_threadpool(engine.learn_trend, str(tenant.id), trend["runs"])
    return {"lineage": trend["lineage"], "labels": engine.METRICS, **out}


class Evidence(BaseModel):
    """What a result was computed from, how, and how sure it is (0..100, None when the method has no single figure)."""
    inputs: list[str]
    method: str
    confidence: int | None = None
    runs: int | None = None
    first_run: str | None = None
    last_run: str | None = None


class BandPoint(BaseModel):
    date: str | None = None
    point: float
    low: float
    high: float


class GoLive(BaseModel):
    status: str  # reached | projected | not_converging | beyond_horizon
    projected: str | None = None
    earliest: str | None = None
    latest: str | None = None


class Projection(BaseModel):
    available: bool
    reason: str | None = None  # too_few_runs | undated
    latest: float | None = None
    slope_per_30d: float | None = None
    next: BandPoint | None = None
    go_live: GoLive | None = None
    band: list[BandPoint] | None = None
    evidence: Evidence


class NormalRange(BaseModel):
    mean: Any = None
    low: Any = None
    high: Any = None
    n: Any = None
    latest: float | None = None
    outside: bool | None = None


class Surprise(BaseModel):
    metric: Any = None
    version_id: str | None = None
    label: str | None = None
    run_at: str | None = None
    expected: Any = None
    observed: Any = None
    z: Any = None
    severity: str


class ModelPromotion(BaseModel):
    """Engine main line: the promotion gate's verdict on the retrained world model. action bootstrap | adapt | revert |
    reuse | restart; on adapt, promoted says whether it beat the model before it on held-out error."""
    action: Any = None
    promoted: Any = None
    reason: Any = None
    version: Any = None


class ModelProposals(BaseModel):
    """Engine main line: surprises checked against the series Meridian sent; kept ones become derived facts naming
    the run, refused ones say why (the observed value did not match, or it was already kept)."""
    kept: int
    refused: int
    refusals: list[str]


class EngineLayer(BaseModel):
    available: bool
    reason: str | None = None
    normal: NormalRange | None = None
    surprises: list[Surprise]
    methodology: list[str]
    evidence: Evidence
    promotion: ModelPromotion | None = None
    proposals: ModelProposals | None = None


class ForesightRun(BaseModel):
    version_id: str | None = None
    label: str | None = None
    run_at: str | None = None
    composite: float | None = None


class Foresight(BaseModel):
    lineage: str
    labels: dict[str, str]
    target: float
    target_source: str  # query | tenant
    runs: list[ForesightRun]
    projection: Projection
    engine: EngineLayer


@router.get("/api/v1/aletheia/foresight", response_model=Foresight,
            dependencies=[Depends(require_permission("view"))])
async def get_foresight(version_id: Optional[uuid.UUID] = None, system_id: Optional[str] = None,
                        limit: int = Query(12, ge=3, le=50), target: Optional[float] = Query(None, ge=0, le=100),
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Composite projection with a 95% band and a go-live date, plus what the Aletheia engine learned from the same
    run trend. The projection is deterministic and answers without the engine."""
    source = "query"
    if target is None:
        row = (await db.execute(text("SELECT dqs_weights FROM tenants WHERE id = :tid"),
                                {"tid": str(tenant.id)})).fetchone()
        target = float(scoring_config((row[0] if row else None) or {})["thresholds"]["target"])
        source = "tenant"
    trend = await _agg(db, tenant, agg.trends, version_id and str(version_id), system_id, limit)
    out = await run_in_threadpool(foresight.foresight, str(tenant.id), trend["runs"], target)
    return {"lineage": trend["lineage"], "labels": engine.METRICS, "target_source": source, **out}


class Anomaly(BaseModel):
    metric: str
    version_id: str | None = None
    label: str | None = None
    run_at: str | None = None
    expected: Any = None
    observed: Any = None
    z: Any = None
    severity: str


class CausalRisk(BaseModel):
    kind: str  # rule | dimension
    driver: str
    name: str
    change: Any = None
    effect: Any = None  # composite points the driver explains
    confidence: int


class ReasonLayer(BaseModel):
    available: bool
    reason: str | None = None
    anomalies: list[Any]
    risks: list[Any]
    evidence: Evidence


class ReasonDeterministic(BaseModel):
    available: bool
    reason: str | None = None
    anomalies: list[Anomaly]
    risks: list[CausalRisk]
    anomaly_evidence: Evidence
    risk_evidence: Evidence


class Reason(BaseModel):
    lineage: str
    labels: dict[str, str]
    runs: list[ForesightRun]
    deterministic: ReasonDeterministic
    engine: ReasonLayer


@router.get("/api/v1/aletheia/reason", response_model=Reason, dependencies=[Depends(require_permission("view"))])
async def get_reason(version_id: Optional[uuid.UUID] = None, system_id: Optional[str] = None,
                     limit: int = Query(12, ge=3, le=50), db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)):
    """Anomalies and causal risks over the run history: a z-score and driver ranking that answer without the engine,
    plus the engine's own reasoning layer. Only scores and per-rule counts leave Meridian, never record values."""
    data = await _agg(db, tenant, reasoning.load, version_id and str(version_id), system_id, limit)
    out = await run_in_threadpool(reasoning.reason, str(tenant.id), data["runs"], data["rules"], data["rule_names"])
    return {"lineage": data["lineage"], "labels": engine.METRICS, **out}


class CleaningPattern(BaseModel):
    """Pattern counts of a rule's listed failing values; never a value."""
    listed: int
    blank: int
    masks: list[dict[str, Any]]
    leading_ws: int
    trailing_ws: int
    inner_ws: int
    case: dict[str, int]


class CleaningSuggestion(BaseModel):
    value: str
    source: str  # fix_draft | value_fix_map | rule_auto_fix
    covered: int
    base: int
    confidence: int
    evidence: str


class CleaningItem(BaseModel):
    rule: str
    message: str
    field: str
    field_label: str
    severity: str
    dimension: str
    check_class: str | None = None
    affected: int
    total: int
    pass_rate: float | None = None
    kind: str  # auto | fill | pick | review
    explanation: str
    pattern: CleaningPattern | None = None
    suggestion: CleaningSuggestion | None = None


class CleaningBatch(BaseModel):
    id: str
    kind: str
    field: str
    field_label: str
    rules: list[str]
    affected: int
    suggested: int
    instruction: str
    evidence: str


class RuleChange(BaseModel):
    rule: str
    before: int
    after: int


class CleaningChanges(BaseModel):
    available: bool
    previous: dict[str, Any] | None = None
    new: list[RuleChange]
    resolved: list[RuleChange]
    worse: list[RuleChange]
    better: list[RuleChange]
    narrative: str


class RuleRange(BaseModel):
    rule: str
    mean: Any = None
    low: Any = None
    high: Any = None
    n: Any = None
    latest: float
    outside: bool


class CleaningEngine(BaseModel):
    available: bool
    reason: str | None = None
    runs: int
    ranges: list[RuleRange]
    evidence: Evidence


class CleaningPlan(BaseModel):
    version_id: str
    run_label: str | None = None
    module: str
    items: list[CleaningItem]
    batches: list[CleaningBatch]
    changes: CleaningChanges
    engine: CleaningEngine


@router.get("/api/v1/aletheia/cleaning-plan", response_model=CleaningPlan,
            dependencies=[Depends(require_permission("view"))])
async def get_cleaning_plan(module: str, version_id: Optional[uuid.UUID] = None, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)):
    """Why each failing rule of one object fails, the fix Meridian can suggest with confidence and evidence, the fix
    batches, and what changed since the previous run. Failing values are reduced to pattern counts in Meridian; the
    engine is sent per-rule failure counts only."""
    from api.services.pdf_reports import _modules
    from api.services.run_context import latest_run

    if module not in _modules():
        raise HTTPException(status_code=422, detail=f"Unknown module: {module}")
    vid = str(version_id) if version_id else await latest_run(db, tenant.id, module=module)
    if not vid:
        raise HTTPException(status_code=404, detail="No run of this object yet.")
    data = await _agg(db, tenant, cleaning.load, str(vid), module)
    return await run_in_threadpool(cleaning.build, data)


class SentinelRun(BaseModel):
    version_id: str | None = None
    label: str | None = None
    run_at: str | None = None


class SentinelBasis(BaseModel):
    metric: Any = None
    expected: Any = None
    observed: Any = None
    z: Any = None
    low: Any = None
    high: Any = None


class SentinelNovelty(BaseModel):
    available: bool
    reason: str | None = None
    surprises: list[Surprise]
    methodology: list[str]
    evidence: Evidence


class SentinelDrift(BaseModel):
    available: bool
    reason: str | None = None
    ranges: list[EngineRange]
    evidence: Evidence


class SentinelDeterministic(BaseModel):
    available: bool
    reason: str | None = None
    anomalies: list[Anomaly]
    evidence: Evidence


class Sentinel(BaseModel):
    """One object's run trend through the spiking sentinel (novelty), the learned ranges (drift) and the
    deterministic z-score. verdict: novel | drift | unusual | steady | too_few_runs."""
    module: str
    lineage: str
    labels: dict[str, str]
    latest: SentinelRun | None = None
    verdict: str
    basis: list[SentinelBasis]
    runs: list[ForesightRun]
    novelty: SentinelNovelty
    drift: SentinelDrift
    deterministic: SentinelDeterministic


@router.get("/api/v1/aletheia/sentinel", response_model=Sentinel, dependencies=[Depends(require_permission("view"))])
async def get_sentinel(module: str, version_id: Optional[uuid.UUID] = None, system_id: Optional[str] = None,
                       limit: int = Query(12, ge=3, le=50), db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)):
    """Whether the latest run of one object looks like its earlier runs. The spiking network senses novelty and the
    learned ranges show drift; neither explains the cause, the rule findings do. Only this object's run-level scores
    and counts go to the engine, never record values. Answers 200 with the engine off: the deterministic layer stays."""
    from api.services.pdf_reports import _modules

    if module not in _modules():
        raise HTTPException(status_code=422, detail=f"Unknown module: {module}")
    trend = await _agg(db, tenant, agg.trends, version_id and str(version_id), system_id, limit, module)
    out = await run_in_threadpool(sentinel_svc.sentinel, str(tenant.id), trend["runs"], module)
    return {"lineage": trend["lineage"], "labels": engine.METRICS, **out}


# ── the engine's fact graph: records sent, standing answers, foresight, chat, search, teach, to-learn ──────────
# Records of every object (SuccessFactors and ECC HCM included) go only to the self-hosted sidecar; what comes
# back is filtered by the caller's object access (api/services/aletheia_records.filter_items / filter_proof).

_FACT_LINEAGE = ("Meridian's own Aletheia engine sidecar (self-hosted), fact graph over the extracts this tenant "
                 "sent; filtered to the objects you may read. No external or vendor model sees these records.")


class FactGraph(BaseModel):
    """One fact-graph read. available False: the engine is off or did not answer (reason says which); withheld
    counts the items left out because they name an object the caller may not read."""
    lineage: str
    available: bool
    reason: Any = None
    withheld: int = 0
    result: Any = None


def _scoped(res: dict, allowed: Optional[frozenset[str]], *lists: str) -> dict:
    """The engine reply with each named list filtered to `allowed`; withheld counts what was dropped."""
    from api.services import aletheia_records as records

    if not res.get("available"):
        return {"lineage": _FACT_LINEAGE, "available": False, "reason": res.get("reason")}
    body = dict(res.get("result") or {})
    dropped = 0
    for name in lists:
        items = body.get(name) or []
        kept = records.filter_items(items, allowed)
        dropped += len(items) - len(kept)
        body[name] = kept
    return {"lineage": _FACT_LINEAGE, "available": True, "withheld": dropped, "result": body}


def _allowed(request: Request) -> Optional[frozenset[str]]:
    from api.services.object_access import objects_for_request

    return objects_for_request(request)


@router.get("/api/v1/aletheia/fact-graph/records", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_records(request: Request, tenant: Tenant = Depends(get_tenant)):
    """What each object's latest run sent to the engine sidecar: run id, record count, run date (no record values)."""
    from api.services import aletheia_records as records

    rows = await run_in_threadpool(records.sent, str(tenant.id))
    allowed = _allowed(request)
    kept = [r for r in rows if allowed is None or r.get("module") in allowed]
    return {"lineage": "Manifests of the record files the worker wrote for the engine sidecar, one per object.",
            "available": bool(records.records_dir()), "reason": None if records.records_dir() else "not_configured",
            "withheld": len(rows) - len(kept),
            "result": {"objects": kept, "switched_off": sorted(records.send_off())}}


@router.get("/api/v1/aletheia/fact-graph/standing", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_standing(request: Request, tenant: Tenant = Depends(get_tenant)):
    """Answers the engine gave before, re-checked against the latest extract: stands, revised or withdrawn. A new
    extract changes the engine's data signature, so its answers are re-checked (retracted when they no longer hold)."""
    return _scoped(await run_in_threadpool(engine.standing, str(tenant.id)), _allowed(request), "answers")


@router.get("/api/v1/aletheia/fact-graph/foresight", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_foresight(request: Request, days: int = Query(7, ge=1, le=90),
                               tenant: Tenant = Depends(get_tenant)):
    """Standing answers likely to move within `days`, from how often their facts moved before."""
    return _scoped(await run_in_threadpool(engine.foresight, str(tenant.id), days), _allowed(request), "at_risk", "unrated")


@router.get("/api/v1/aletheia/fact-graph/learn", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_learn(request: Request, tenant: Tenant = Depends(get_tenant)):
    """Terms people asked about that the engine could not answer, and how many questions teaching each would unlock."""
    return _scoped(await run_in_threadpool(engine.to_learn, str(tenant.id)), _allowed(request), "learn")


@router.get("/api/v1/aletheia/fact-graph/search", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_search(request: Request, q: str = Query(..., min_length=1, max_length=200),
                            module: Optional[str] = None, tenant: Tenant = Depends(get_tenant)):
    """Search the engine's memory; results that name an object the caller may not read are left out."""
    from api.services.object_access import require_object

    if module:
        require_object(request, module)
    return _scoped(await run_in_threadpool(engine.memory_search, str(tenant.id), q), _allowed(request), "results")


@router.get("/api/v1/aletheia/fact-graph/chat", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_chat(request: Request, q: str = Query(..., min_length=1, max_length=500),
                          module: Optional[str] = None, tenant: Tenant = Depends(get_tenant)):
    """Ask the fact graph. The answer comes with the facts it rests on (entity, attribute, value, source, version);
    when any of those belongs to an object the caller may not read, the answer is withheld."""
    from api.services import aletheia_records as records
    from api.services.object_access import require_object

    if module:
        require_object(request, module)
    res = await run_in_threadpool(engine.chat, str(tenant.id), q)
    if not res.get("available"):
        return {"lineage": _FACT_LINEAGE, "available": False, "reason": res.get("reason")}
    proof = records.filter_proof(res.get("result") or {}, _allowed(request))
    return {"lineage": _FACT_LINEAGE, "available": True, "withheld": int(bool(proof.get("withheld"))), "result": proof}


@router.get("/api/v1/aletheia/fact-graph/record", response_model=FactGraph,
            dependencies=[Depends(require_permission("view"))])
async def fact_graph_record(request: Request, days: int = Query(7, ge=1, le=90),
                            tenant: Tenant = Depends(get_tenant)):
    """The engine's own record: the answers it stands behind, what it took back and which facts moved, and its
    hash-chained ledger (entries, head hash). Engine main line; on v1.8.0 the reason is engine_upgrade_needed."""
    return _scoped(await run_in_threadpool(engine.record, str(tenant.id), days), _allowed(request),
                   "answers", "retractions")


class TeachBody(BaseModel):
    term: str
    attribute: str
    forget: bool = False


@router.post("/api/v1/aletheia/fact-graph/teach", response_model=FactGraph,
             dependencies=[Depends(require_permission("manage_rules"))])
async def fact_graph_teach(body: TeachBody, tenant: Tenant = Depends(get_tenant)):
    """Teach the engine what a word means (term to attribute), or forget it. The engine refuses an attribute it does
    not know and lists the ones it does."""
    term, attribute = body.term.strip(), body.attribute.strip()
    if not term or not attribute:
        raise HTTPException(status_code=422, detail="term and attribute are required")
    res = await run_in_threadpool(engine.teach, str(tenant.id), term, attribute, body.forget)
    if not res.get("available"):
        return {"lineage": _FACT_LINEAGE, "available": False, "reason": res.get("reason")}
    return {"lineage": _FACT_LINEAGE, "available": True, "result": res.get("result")}
