"""Rule precision, demotions and the review queue (docs/phase2/W2-semantic-spec.md section 11.1).

Reading needs ``view``; the policy is set by ``admin``; confirming a proposed demotion needs ``approve``; restoring
or dismissing one needs ``manage_rules`` and a note. The queue verdict needs ``propose`` (what a steward holds).
Responses carry counts, rule ids and the masked field values a steward already sees; never a decision's reason text.
"""
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services import review_queue, rule_precision, rule_tuning
from api.services.purge import Actor
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1", tags=["rule-precision"], dependencies=[Depends(licensed_module())])


class Policy(BaseModel):
    floor: Optional[float] = None
    min_decisions: int
    confidence: float
    min_actors: int
    bulk_cap: int
    agreed_by_label: Optional[str] = None
    agreed_at: Optional[str] = None
    suggested_floor: float = rule_precision.SUGGESTED_FLOOR
    target: float = rule_precision.TARGET_PRECISION


class PolicyIn(BaseModel):
    floor: Optional[float] = Field(default=None, ge=0.5, le=rule_precision.TARGET_PRECISION)
    min_decisions: Optional[int] = Field(default=None, ge=10, le=1000)
    confidence: Optional[float] = Field(default=None, ge=0.8, le=0.99)
    min_actors: Optional[int] = Field(default=None, ge=1, le=5)
    bulk_cap: Optional[int] = Field(default=None, ge=1, le=1000)


class RulePrecision(BaseModel):
    check_id: str
    module: str
    severity: Optional[str] = None
    message: Optional[str] = None
    revision: Optional[int] = None
    rule_hash: Optional[str] = None
    real: int
    reject: int
    queue_real: int
    n_eff: int
    actors: int
    precision: Optional[float] = None
    wilson_low: Optional[float] = None
    wilson_high: Optional[float] = None
    rated: bool
    state: str
    open_undecided: int
    has_tuning_proposal: bool
    computed_at: Optional[str] = None


class Demotion(BaseModel):
    id: str
    check_id: str
    state: str
    restore_reason: Optional[str] = None
    floor: Optional[float] = None
    precision: Optional[float] = None
    wilson_low: Optional[float] = None
    wilson_high: Optional[float] = None
    n_eff: Optional[int] = None
    actors: Optional[int] = None
    proposed_because: Optional[str] = None
    decided_by_label: Optional[str] = None
    note: Optional[str] = None
    created_at: Optional[str] = None
    ended_at: Optional[str] = None


class RulePage(BaseModel):
    policy: Policy
    mode: str
    items: list[RulePrecision]
    next: Optional[str] = None


class Revision(BaseModel):
    revision: int
    rule_hash: str
    source: str
    tenant_version: Optional[int] = None
    first_seen_at: Optional[str] = None
    real: int
    reject: int
    precision: Optional[float] = None


class RuleDetail(BaseModel):
    rule: RulePrecision
    revisions: list[Revision]
    demotions: list[Demotion]


class Job(BaseModel):
    job_id: str


class NoteIn(BaseModel):
    note: str = ""


class QueueItem(BaseModel):
    id: str
    issue_id: str
    check_id: str
    rule_message: Optional[str] = None
    module: str
    record_key: str
    stratum: Optional[str] = None
    reason: str
    field_values: Optional[dict] = None
    assigned_to: Optional[str] = None
    created_at: str


class QueuePage(BaseModel):
    items: list[QueueItem]
    next: Optional[str] = None
    total: int


class QueueSummary(BaseModel):
    pending: int
    mine: int
    rules: int
    by_reason: dict[str, int]


class VerdictIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    verdict: Literal["real", "skip"]
    note: Optional[str] = None


class Skipped(BaseModel):
    id: str
    reason: str


class VerdictOut(BaseModel):
    updated: int
    skipped: list[Skipped]


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


def _policy_out(p: dict) -> Policy:
    return Policy(**{k: p[k] for k in ("floor", "min_decisions", "confidence", "min_actors", "bulk_cap",
                                       "agreed_by_label", "agreed_at")})


def _actor(request: Request) -> Actor:
    return Actor(user_id=current_user_id(request), email=current_user_label(), method=request.method,
                 path=request.url.path)


def _mode() -> str:
    from api.config import settings
    return settings.rule_tuning


@router.get("/rule-precision", response_model=RulePage, dependencies=[Depends(require_permission("view"))])
async def list_rule_precision(state: Optional[Literal["measured", "unrated", "shadow", "proposed", "advisory"]] = None,
                              module: Optional[str] = None, limit: int = Query(50, ge=1, le=500),
                              after: Optional[str] = None, db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    pol = await db.run_sync(lambda s: rule_precision.policy(s, str(tenant.id)))
    page = await db.run_sync(lambda s: rule_precision.list_rules(s, str(tenant.id), state=state, module=module,
                                                                 limit=limit, after=after))
    return RulePage(policy=_policy_out(pol), mode=_mode(), items=[RulePrecision(**i) for i in page["items"]],
                    next=page["next"])


@router.get("/rule-precision/policy", response_model=Policy, dependencies=[Depends(require_permission("view"))])
async def get_policy(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    return _policy_out(await db.run_sync(lambda s: rule_precision.policy(s, str(tenant.id))))


@router.put("/rule-precision/policy", response_model=Policy, dependencies=[Depends(require_permission("manage_settings"))])
async def put_policy(body: PolicyIn, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)):
    """Agree the precision floor and the rest of the policy. Fields left out keep their value; the write is audited."""
    await _rls(db, tenant)
    given = body.model_dump(exclude_unset=True)
    try:
        new = await db.run_sync(lambda s: rule_precision.set_policy(s, str(tenant.id), given, _actor(request)))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await db.commit()
    return _policy_out(new)


@router.post("/rule-precision/recompute", response_model=Job, status_code=202,
             dependencies=[Depends(require_permission("manage_settings"))])
async def recompute(tenant: Tenant = Depends(get_tenant)):
    """Measure precision, evaluate demotions and refill the review queue now (the task also runs after each analysis)."""
    from workers.celery_app import celery_app
    job = celery_app.send_task("workers.tasks.rule_tuning.tune", args=[str(tenant.id)])
    return Job(job_id=str(job.id))


@router.get("/rule-precision/{check_id}", response_model=RuleDetail, dependencies=[Depends(require_permission("view"))])
async def rule_detail(check_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: rule_precision.detail(s, str(tenant.id), check_id))
    if out is None:
        raise HTTPException(status_code=404, detail="This rule has not run.")
    return RuleDetail(rule=RulePrecision(**out["rule"]), revisions=[Revision(**r) for r in out["revisions"]],
                      demotions=[Demotion(**d) for d in out["demotions"]])


async def _demotion_action(db: AsyncSession, tenant: Tenant, fn, *args) -> Demotion:
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: fn(s, str(tenant.id), *args))
    except rule_tuning.DemotionNotFound:
        raise HTTPException(status_code=404, detail="No such demotion.")
    except rule_tuning.WrongState as e:
        raise HTTPException(status_code=409, detail=f"The demotion is {e}, not a state this applies to.")
    await db.commit()
    return Demotion(**out)


@router.post("/rule-demotions/{demotion_id}/confirm", response_model=Demotion,
             dependencies=[Depends(require_permission("approve"))])
async def confirm_demotion(demotion_id: str, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)):
    return await _demotion_action(db, tenant, rule_tuning.confirm, demotion_id, _actor(request))


@router.post("/rule-demotions/{demotion_id}/restore", response_model=Demotion,
             dependencies=[Depends(require_permission("manage_rules"))])
async def restore_demotion(demotion_id: str, body: NoteIn, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)):
    if not body.note.strip():
        raise HTTPException(status_code=400, detail="A note is required.")
    return await _demotion_action(db, tenant, rule_tuning.restore, demotion_id, body.note, _actor(request))


@router.post("/rule-demotions/{demotion_id}/dismiss", response_model=Demotion,
             dependencies=[Depends(require_permission("manage_rules"))])
async def dismiss_demotion(demotion_id: str, body: NoteIn, request: Request, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)):
    if not body.note.strip():
        raise HTTPException(status_code=400, detail="A note is required.")
    return await _demotion_action(db, tenant, rule_tuning.dismiss, demotion_id, body.note, _actor(request))


@router.get("/review-queue", response_model=QueuePage, dependencies=[Depends(require_permission("view"))])
async def list_queue(request: Request, mine: bool = False, check_id: Optional[str] = None, status: str = "pending",
                     limit: int = Query(50, ge=1, le=500), after: Optional[uuid.UUID] = None,
                     db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    me = current_user_id(request) if mine else None
    if mine and not me:
        return QueuePage(items=[], next=None, total=0)
    page = await db.run_sync(lambda s: review_queue.list_items(
        s, str(tenant.id), assignee=me, check_id=check_id, status=status, limit=limit,
        after=str(after) if after else None))
    await db.commit()  # list_items closes decided and stale rows first
    return QueuePage(items=[QueueItem(**i) for i in page["items"]], next=page["next"], total=page["total"])


@router.get("/review-queue/summary", response_model=QueueSummary, dependencies=[Depends(require_permission("view"))])
async def queue_summary(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    out = await db.run_sync(lambda s: review_queue.summary(s, str(tenant.id), current_user_id(request)))
    await db.commit()
    return QueueSummary(**out)


@router.post("/review-queue/verdict", response_model=VerdictOut, dependencies=[Depends(require_permission("propose"))])
async def queue_verdict(body: VerdictIn, request: Request, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)):
    """Real issue (it stays on the queue row and counts until a decision replaces it) or cannot judge (a note is
    required). Not an issue, fix and accept the risk stay on POST /work/decide."""
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: review_queue.verdict(
            s, str(tenant.id), [str(i) for i in body.ids], body.verdict, body.note, _actor(request)))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await db.commit()
    return VerdictOut(**out)
