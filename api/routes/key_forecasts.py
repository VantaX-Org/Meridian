"""Key and number collision forecast (docs/phase2/W2-semantic-spec.md section 11.2).

GET    /key-forecasts/scenarios, POST (create), GET/PATCH/DELETE /scenarios/{id}
POST   /key-forecasts/scenarios/{id}/run                   queue a forecast of both sealed snapshots
GET    /key-forecasts/runs/{run_id}, /collisions, /segments
GET    /key-forecasts/scenarios/{id}/rules, PUT           strategy per source group; POST /rules/decide
GET    /key-forecasts/scenarios/{id}/overrides, PUT       exceptions per record;     POST /overrides/decide
POST   /key-forecasts/scenarios/{id}/validate, /agree
GET    /key-forecasts/scenarios/{id}/mapping              the mapping file, streamed, audited
GET    /key-forecasts/merge-impact                        what a steward merge would mean for an open forecast

Permissions view, analyse, approve, export, admin; tenant RLS; no stack traces. Every number comes from SQL or Python.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import key_forecast as kf
from api.services.golden_keys import KEY_OBJECTS
from api.services.object_access import require_object
from api.services.purge import Actor
from api.services.rbac import current_user_id, current_user_label, require_permission, write_audit

router = APIRouter(prefix="/api/v1/key-forecasts", tags=["key-forecasts"], dependencies=[Depends(licensed_module())])


class TargetIn(BaseModel):
    system_id: str
    version_id: Optional[str] = None
    org: Optional[str] = Field(None, description="The company code or plant to merge into (the two org kinds).")


class SourceIn(BaseModel):
    system_id: str
    version_id: Optional[str] = None
    org: Optional[list[str]] = None


class ScenarioIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["system", "company_code", "plant"]
    target: TargetIn
    sources: list[SourceIn] = Field(min_length=1)
    objects: list[str] = Field(min_length=1, description="material, customer, vendor, business_partner.")


class ScenarioPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    kind: Optional[Literal["system", "company_code", "plant"]] = None
    target: Optional[TargetIn] = None
    sources: Optional[list[SourceIn]] = None
    objects: Optional[list[str]] = None
    status: Optional[Literal["archived"]] = None


class RunOut(BaseModel):
    id: str
    scenario_id: str
    status: str
    inputs: Optional[dict[str, Any]] = None
    summary: Optional[dict[str, Any]] = Field(None, description="Per object: counts by class and by range state.")
    ranges: Optional[list[dict[str, Any]]] = Field(None, description="Target number range intervals with capacity.")
    segments: Optional[dict[str, Any]] = None
    coverage: Optional[dict[str, Any]] = Field(None, description="tables_missing, ranges_unresolved, identity_fields_missing.")
    result_sha256: Optional[str] = None
    error: Optional[str] = None
    requested_by_label: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None


class ScenarioOut(BaseModel):
    id: str
    name: str
    kind: str
    target: dict[str, Any]
    sources: list[dict[str, Any]]
    objects: list[str]
    status: str
    agreed_by_label: Optional[str] = None
    agreed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    latest_run: Optional[RunOut] = None


class ScenarioList(BaseModel):
    items: list[ScenarioOut]


class RunStarted(BaseModel):
    run_id: str
    job_id: str


class Collision(BaseModel):
    source_system_id: str
    source_key: str
    group_value: str
    # `class` is a keyword: sent as "class" through the alias
    cls: str = Field(alias="class")
    target_key: Optional[str] = None
    evidence: str
    fields_compared: Optional[int] = None
    fields_equal: Optional[int] = None
    range_state: str
    reached_in_months: Optional[float] = None
    strategy: Optional[str] = None
    proposed_target_key: Optional[str] = None
    needs_decision: bool
    score: Optional[float] = None  # match score of a pair scored by the match engine (evidence fuzzy_score)
    override: Optional[dict[str, Any]] = None

    model_config = {"populate_by_name": True}


class CollisionPage(BaseModel):
    items: list[Collision]
    next: Optional[str] = None


class SegmentPage(BaseModel):
    tables: list[dict[str, Any]]
    items: list[dict[str, Any]]
    next: Optional[str] = None


class RuleIn(BaseModel):
    object: str
    source_system_id: str
    group_value: str = ""
    strategy: Literal["keep", "offset", "external_range", "renumber_internal"]
    params: dict[str, Any] = Field(default_factory=dict)


class RuleOut(BaseModel):
    id: str
    object: str
    source_system_id: str
    group_value: str
    strategy: str
    params: dict[str, Any]
    basis: Optional[dict[str, Any]] = None
    status: str
    proposed_by_label: Optional[str] = None
    decided_by_label: Optional[str] = None
    decided_at: Optional[datetime] = None


class RuleList(BaseModel):
    items: list[RuleOut]


class OverrideIn(BaseModel):
    object: str
    source_system_id: str
    source_key: str
    action: Literal["map_to_existing", "new_number", "keep", "exclude"]
    target_key: Optional[str] = None
    note: Optional[str] = Field(None, max_length=1000)


class OverrideOut(BaseModel):
    id: str
    object: str
    source_system_id: str
    source_key: str
    action: str
    target_key: Optional[str] = None
    origin: str
    merge_event_id: Optional[str] = None
    status: str
    note: Optional[str] = None
    proposed_by_label: Optional[str] = None
    decided_by_label: Optional[str] = None
    decided_at: Optional[datetime] = None


class OverridePage(BaseModel):
    items: list[OverrideOut]
    next: Optional[str] = None


class DecideIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    decision: Literal["confirm", "reject"]


class Decided(BaseModel):
    updated: int
    skipped: list[dict[str, str]]


class Violation(BaseModel):
    code: str
    count: int
    examples: list[str]


class Validation(BaseModel):
    ok: bool
    violations: list[Violation]


class ImpactScenario(BaseModel):
    id: str
    name: str
    source_key: str
    target_key: str


class MergeImpact(BaseModel):
    cross_system: bool
    scenarios: list[ImpactScenario]


def _actor() -> Actor:
    return Actor(user_id=current_user_id(), email=current_user_label(), method="API", path="api.routes.key_forecasts")


async def _run(db: AsyncSession, tenant: Tenant, fn, *args, **kw):
    """The service call on the session, a refusal as its HTTP status, the commit after."""
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: fn(s, str(tenant.id), *args, **kw))
    except kf.KeyForecastError as e:
        await db.rollback()
        detail: Any = e.message if e.data is None else {"detail": e.message, "violations": e.data}
        raise HTTPException(status_code=e.status, detail=detail)
    await db.commit()
    return out


@router.get("/scenarios", response_model=ScenarioList, dependencies=[Depends(require_permission("view"))])
async def list_scenarios(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.list_scenarios)


@router.post("/scenarios", response_model=ScenarioOut, status_code=201, dependencies=[Depends(require_permission("analyse"))])
async def create_scenario(body: ScenarioIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.create_scenario, body.model_dump(), _actor())


@router.get("/scenarios/{scenario_id}", response_model=ScenarioOut, dependencies=[Depends(require_permission("view"))])
async def get_scenario(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.get_scenario, scenario_id)


@router.patch("/scenarios/{scenario_id}", response_model=ScenarioOut, dependencies=[Depends(require_permission("analyse"))])
async def patch_scenario(scenario_id: str, body: ScenarioPatch, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.update_scenario, scenario_id, body.model_dump(exclude_unset=True), _actor())


@router.delete("/scenarios/{scenario_id}", status_code=204, dependencies=[Depends(require_permission("manage_settings"))])
async def delete_scenario(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _run(db, tenant, kf.delete_scenario, scenario_id, _actor())
    return Response(status_code=204)


@router.post("/scenarios/{scenario_id}/run", response_model=RunStarted, status_code=202,
             dependencies=[Depends(require_permission("analyse"))])
async def run_scenario(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.request_run, scenario_id, _actor())  # the job is sent after this commit


@router.get("/runs/{run_id}", response_model=RunOut, dependencies=[Depends(require_permission("view"))])
async def get_run(run_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.get_run, run_id)


@router.get("/runs/{run_id}/collisions", response_model=CollisionPage, response_model_by_alias=True,
            dependencies=[Depends(require_permission("view"))])
async def collisions(request: Request, run_id: str, object: str = Query(...), cls: Optional[str] = Query(None, alias="class"),
                     group: Optional[str] = None, needs_decision: Optional[bool] = None,
                     limit: int = Query(50, ge=1, le=500), after: Optional[str] = None,
                     db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    ko = KEY_OBJECTS.get(object)
    if ko is None:
        raise HTTPException(status_code=400, detail=f"Unknown object: {object}.")
    require_object(request, ko.domain)
    page = await _run(db, tenant, kf.collisions_page, run_id, object, cls=cls, group=group, needs_decision=needs_decision,
                      limit=limit, after=after)
    return {"items": [{**i, "class": i["class"]} for i in page["items"]], "next": page["next"]}


@router.get("/runs/{run_id}/segments", response_model=SegmentPage, dependencies=[Depends(require_permission("view"))])
async def segments(run_id: str, table: Optional[str] = None, side: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                   after: Optional[str] = None, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.segments_page, run_id, table, side, limit, after)


@router.get("/scenarios/{scenario_id}/rules", response_model=RuleList, dependencies=[Depends(require_permission("view"))])
async def list_rules(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.list_rules, scenario_id)


@router.put("/scenarios/{scenario_id}/rules", response_model=RuleOut, dependencies=[Depends(require_permission("analyse"))])
async def put_rule(scenario_id: str, body: RuleIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.set_rule, scenario_id, body.model_dump(), _actor())


@router.post("/rules/decide", response_model=Decided, dependencies=[Depends(require_permission("approve"))])
async def decide_rules(body: DecideIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.decide_rules, body.ids, body.decision, _actor())


@router.get("/scenarios/{scenario_id}/overrides", response_model=OverridePage, dependencies=[Depends(require_permission("view"))])
async def list_overrides(scenario_id: str, object: Optional[str] = None, status: Optional[str] = None,
                         limit: int = Query(50, ge=1, le=500), after: Optional[str] = None,
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.list_overrides, scenario_id, object=object, status=status, limit=limit, after=after)


@router.put("/scenarios/{scenario_id}/overrides", response_model=OverrideOut, dependencies=[Depends(require_permission("analyse"))])
async def put_override(scenario_id: str, body: OverrideIn, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.set_override, scenario_id, body.model_dump(), _actor())


@router.post("/overrides/decide", response_model=Decided, dependencies=[Depends(require_permission("approve"))])
async def decide_overrides(body: DecideIn, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.decide_overrides, body.ids, body.decision, _actor())


@router.post("/scenarios/{scenario_id}/validate", response_model=Validation, dependencies=[Depends(require_permission("view"))])
async def validate(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    from api.services import columnar

    return await _run(db, tenant, kf.validate, scenario_id, columnar.API_MEMORY_MB)


@router.post("/scenarios/{scenario_id}/agree", response_model=ScenarioOut, dependencies=[Depends(require_permission("approve"))])
async def agree(scenario_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, kf.agree, scenario_id, _actor())


@router.get("/scenarios/{scenario_id}/mapping", response_class=StreamingResponse, dependencies=[Depends(require_permission("export"))])
async def download_mapping(request: Request, scenario_id: str, object: str = Query(...),
                           format: Literal["csv", "parquet"] = Query("csv"), db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)):
    ko = KEY_OBJECTS.get(object)
    if ko is None:
        raise HTTPException(status_code=400, detail=f"Unknown object: {object}.")
    require_object(request, ko.domain)
    stream = await _run(db, tenant, kf.open_mapping, scenario_id, object, format)
    await write_audit(db, tenant.id, request, "key_forecast.export", "key_merge_scenario", scenario_id, None,
                      {"object": object, "format": format})
    await db.commit()
    media = "text/csv" if format == "csv" else "application/octet-stream"
    return StreamingResponse(stream, media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="key-mapping-{object}.{format}"'})


@router.get("/merge-impact", response_model=MergeImpact, dependencies=[Depends(require_permission("view"))])
async def merge_impact(domain: str, survivor: str, merged: str, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)):
    from api.services import mdm_merge

    await _rls(db, tenant)
    return await mdm_merge.key_impact(db, str(tenant.id), domain, survivor, merged)
