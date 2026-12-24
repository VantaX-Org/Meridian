"""Decision reviews endpoints (docs/phase2/W1-foundation-spec.md section 10.3).

One queue for decisions that need a second look: ``input_changed`` (carry-forward) and ``source_edit`` (the source
edit guard, lane C). Reading needs ``view``; resolving needs ``approve``.
"""
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services import decision_reviews
from api.services.rbac import current_user_id, current_user_label, require_permission

router = APIRouter(prefix="/api/v1/decision-reviews", tags=["decision-reviews"],
                   dependencies=[Depends(licensed_module())])


class Review(BaseModel):
    id: str
    kind: str
    status: str
    module: str
    check_id: str
    rule_message: Optional[str] = None
    grain: Optional[str] = None
    record_key: Optional[str] = None
    decision: str
    decided_at: Optional[str] = None
    decided_by: Optional[str] = None
    before_values: Optional[dict] = None
    after_values: Optional[dict] = None
    changed_fields: list[str] = []
    timing: Optional[str] = None
    match: Optional[str] = None
    changed_by: Optional[str] = None
    changed_tcode: Optional[str] = None
    changed_at: Optional[str] = None
    change_count: Optional[int] = None
    judged_field_changed: Optional[bool] = None
    version_id: Optional[str] = None
    issue_id: Optional[str] = None
    created_at: Optional[str] = None


class ReviewPage(BaseModel):
    items: list[Review]
    next: Optional[str] = None
    total: int


class ReviewSummary(BaseModel):
    open: dict[str, int]
    mine: int
    shadow: int
    oldest_at: Optional[str] = None


class ResolveBody(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["confirm", "revise", "dismiss"]
    note: str = ""


class Skipped(BaseModel):
    id: str
    reason: str


class ResolveOut(BaseModel):
    updated: int
    skipped: list[Skipped]


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


@router.get("", response_model=ReviewPage, dependencies=[Depends(require_permission("view"))])
async def list_reviews(
    request: Request, kind: Optional[Literal["input_changed", "source_edit"]] = None, status: str = "open",
    module: Optional[str] = None, mine: bool = False, judged: Optional[bool] = None, limit: int = Query(50, ge=1, le=500),
    after: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
):
    await _rls(db, tenant)
    me = current_user_id(request) if mine else None
    if mine and not me:
        return ReviewPage(items=[], next=None, total=0)
    page = await db.run_sync(lambda s: decision_reviews.list_reviews(
        s, str(tenant.id), kind=kind, status=status, module=module, assignee=me, judged=judged, limit=limit,
        after=str(after) if after else None))
    return ReviewPage(items=[Review(**r) for r in page["items"]], next=page["next"], total=page["total"])


@router.get("/summary", response_model=ReviewSummary, dependencies=[Depends(require_permission("view"))])
async def reviews_summary(request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    me = current_user_id(request)
    return await db.run_sync(lambda s: decision_reviews.summary(s, str(tenant.id), me))


@router.post("/resolve", response_model=ResolveOut, dependencies=[Depends(require_permission("approve"))])
async def resolve_reviews(body: ResolveBody, request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    """Confirm (sign off again on the new values), revise (withdraw the decision) or dismiss (a source edit)."""
    if body.action == "confirm" and not body.note.strip():
        raise HTTPException(status_code=400, detail="A note is required to confirm.")
    await _rls(db, tenant)
    me = current_user_id(request)
    known = (await db.execute(text("SELECT 1 FROM users WHERE id::text = :u AND tenant_id = CAST(:t AS uuid)"),
                              {"u": str(me), "t": str(tenant.id)})).scalar() if me else None
    actor = {"user_id": str(me) if known else None, "label": current_user_label()}
    out = await db.run_sync(lambda s: decision_reviews.resolve(
        s, str(tenant.id), [str(i) for i in body.ids], body.action, body.note, actor))
    await db.commit()
    return out
