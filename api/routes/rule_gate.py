"""Precision gate endpoints (docs/phase2/W5-scale-aletheia-spec.md section 9.1), and the bound tests of a rule
(section 9.2, ``/rules/{rule_id}/tests``). Reads need ``view``; starting a review needs ``manage_rules``; answering,
extending and closing one needs ``approve`` or ``review_ai_rules``. Service calls are sync and run through
``db.run_sync`` (api/services/rule_gate.py); every write commits here.
"""
from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import rule_gate, rule_tests
from api.services.rbac import current_user_id, current_user_label, require_any_permission, require_permission

router = APIRouter(prefix="/api/v1", tags=["rule-gate"], dependencies=[Depends(licensed_module())])



class GateReview(BaseModel):
    id: str
    source: str
    source_ref: str
    module: str
    rule_id: Optional[str] = None
    rule_message: Optional[str] = None
    status: str
    population: Optional[int] = None
    hits: Optional[int] = None
    sample_size: int = 0
    census: bool = False
    strata: Optional[dict[str, Any]] = None
    correct: int = 0
    wrong: int = 0
    unsure: int = 0
    open: int = 0
    precision: Optional[float] = None
    precision_low: Optional[float] = None
    thresholds: dict[str, Any] = {}
    reason: Optional[str] = None
    version_id: Optional[str] = None
    created_by_label: Optional[str] = None
    closed_by_label: Optional[str] = None
    created_at: Optional[str] = None
    closed_at: Optional[str] = None
    advice: Optional[bool] = None


class GateSample(BaseModel):
    id: str
    ordinal: int
    grain: Optional[str] = None
    record_key: Optional[str] = None
    field_values: Optional[dict[str, Any]] = None
    origin: str
    verdict: Optional[str] = None
    note: Optional[str] = None
    verdict_by_label: Optional[str] = None


class GateReviewDetail(GateReview):
    samples: list[GateSample] = []


class ReviewPage(BaseModel):
    items: list[GateReview]
    next: Optional[str] = None
    open: int = 0


class StartIn(BaseModel):
    source: Literal["learned", "promotion", "authored", "lifecycle"]
    source_ref: str = Field(min_length=1, max_length=200)


class AnswerIn(BaseModel):
    sample_id: uuid.UUID
    verdict: Literal["correct", "wrong", "unsure"]
    note: Optional[str] = Field(None, max_length=2000)


class AnswersIn(BaseModel):
    answers: list[AnswerIn] = Field(min_length=1, max_length=200)


class AnsweredOut(BaseModel):
    answered: int
    open: int


class ThresholdsIn(BaseModel):
    sample: Optional[int] = Field(None, ge=5, le=500)
    min_low: Optional[float] = Field(None, ge=0.5, le=0.99)
    min_precision: Optional[float] = Field(None, ge=0.5, le=1.0)
    min_evidence: Optional[int] = Field(None, ge=1, le=500)
    provisional_days: Optional[int] = Field(None, ge=1, le=365)


class ThresholdsOut(BaseModel):
    sample: int
    min_low: float
    min_precision: float
    min_evidence: int
    provisional_days: int
    defaults: dict[str, Any]
    mode: str  # MERIDIAN_RULE_GATE: off, advise or enforce


def _actor(request: Request) -> dict:
    return {"user_id": current_user_id(request), "label": current_user_label()}


def _blocked(e: Exception):
    if isinstance(e, rule_gate.ReviewNotFound):
        raise HTTPException(status_code=404, detail="Not found.")
    if isinstance(e, rule_gate.ReviewBlocked):
        raise HTTPException(status_code=409, detail=e.reason)
    raise HTTPException(status_code=422, detail=str(e))


_GUARDED = (rule_gate.ReviewNotFound, rule_gate.ReviewBlocked, ValueError)


async def _read(db: AsyncSession, tenant: Tenant, fn, *args, **kw):
    await _rls(db, tenant)
    try:
        return await db.run_sync(lambda s: fn(s, str(tenant.id), *args, **kw))
    except _GUARDED as e:
        _blocked(e)


async def _write(db: AsyncSession, tenant: Tenant, fn, *args, **kw):
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: fn(s, str(tenant.id), *args, **kw))
    except _GUARDED as e:
        _blocked(e)
    await db.commit()
    return out


def _candidate(s, tenant_id: str, source: str, ref: str) -> rule_gate.Candidate:
    """The candidate a review of (source, ref) is about: the stored body of an earlier review (a grandfathered rule's
    "Review a sample"), else the proposal, generated rule, draft or rule version itself."""
    r = s.execute(text("SELECT module, rule_id, rule_body FROM rule_gate_reviews WHERE tenant_id = CAST(:t AS uuid) "
                       "AND source = :s AND source_ref = :r ORDER BY created_at DESC LIMIT 1"),
                  {"t": tenant_id, "s": source, "r": ref}).fetchone()
    if r:
        return rule_gate.Candidate(source, ref, r.module, r.rule_id, rule_gate._json(r.rule_body))
    if source == "learned":
        p = s.execute(text("SELECT module, body FROM learned_rule_proposals WHERE tenant_id = CAST(:t AS uuid) "
                           "AND id = CAST(:i AS uuid) AND status = 'pending'"), {"t": tenant_id, "i": ref}).fetchone() \
            if _is_uuid(ref) else None
        if p:
            return rule_gate.Candidate(source, ref, p.module, None, {**(rule_gate._json(p.body) or {}), "module": p.module})
    elif source == "promotion":
        from api.services import rule_promotion as rp
        module, _, rid = ref.partition(":")
        try:
            rule = next(x for x in rp.generated_rules(module) if x["id"] == rid)
        except (KeyError, StopIteration):
            rule = None
        if rule:
            return rule_gate.Candidate(source, ref, module, rid, rp.gate_candidate(module, rule))
    elif source == "authored":
        d = s.execute(text("SELECT domain, proposed_rule FROM ai_proposed_rules WHERE tenant_id = CAST(:t AS uuid) "
                           "AND id = CAST(:i AS uuid) AND status = 'draft'"), {"t": tenant_id, "i": ref}).fetchone() \
            if _is_uuid(ref) else None
        if d:
            body = rule_gate._json(d.proposed_rule) or {}
            return rule_gate.Candidate(source, ref, d.domain.split(":", 1)[-1], body.get("id"), body)
    elif source == "lifecycle":
        rid, _, ver = ref.rpartition(":")
        v = s.execute(text("SELECT body FROM rule_versions WHERE tenant_id = CAST(:t AS uuid) AND rule_id = :r "
                           "AND version = CAST(:v AS int)"), {"t": tenant_id, "r": rid, "v": ver}).fetchone() \
            if ver.isdigit() else None
        if v:
            body = rule_gate._json(v.body) or {}
            return rule_gate.Candidate(source, ref, body.get("module") or "", rid, body)
    raise rule_gate.ReviewNotFound(ref)


def _is_uuid(v: str) -> bool:
    try:
        uuid.UUID(v)
        return True
    except ValueError:
        return False


@router.get("/rule-gate/reviews", response_model=ReviewPage, dependencies=[Depends(require_permission("view"))])
async def list_reviews(status: Optional[str] = None, module: Optional[str] = None, source: Optional[str] = None,
                       limit: int = Query(50, ge=1, le=500), after: Optional[str] = None,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _read(db, tenant, lambda s, t: rule_gate.list_reviews(s, t, status=status, module=module,
                                                                       source=source, limit=limit, after=after))


@router.get("/rule-gate/thresholds", response_model=ThresholdsOut, dependencies=[Depends(require_permission("view"))])
async def get_thresholds(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    th = await _read(db, tenant, rule_gate.thresholds)
    return {**th, "defaults": rule_gate.defaults(), "mode": rule_gate.mode()}


@router.put("/rule-gate/thresholds", response_model=ThresholdsOut)
async def put_thresholds(body: ThresholdsIn, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant),
                         _perm: str = Depends(require_permission("manage_rules"))):
    """Change the five values for this tenant (the ones left out keep theirs); audited."""
    th = await _write(db, tenant, rule_gate.set_thresholds, body.model_dump(exclude_none=True), _actor(request))
    return {**th, "defaults": rule_gate.defaults(), "mode": rule_gate.mode()}


@router.get("/rule-gate/reviews/{review_id}", response_model=GateReviewDetail,
            dependencies=[Depends(require_permission("view"))])
async def get_review(review_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _read(db, tenant, rule_gate.get_review, str(review_id))


@router.post("/rule-gate/reviews", response_model=GateReview, status_code=202)
async def start_review(body: StartIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Start a sample review of a candidate, or of a rule that was live before the gate ("Review a sample")."""
    def work(s, t):
        return rule_gate.open_review(s, t, _candidate(s, t, body.source, body.source_ref), _actor(request))
    return await _write(db, tenant, work)


@router.post("/rule-gate/reviews/{review_id}/answers", response_model=AnsweredOut)
async def answer(review_id: uuid.UUID, body: AnswersIn, request: Request, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    answers = [{"sample_id": str(a.sample_id), "verdict": a.verdict, "note": a.note} for a in body.answers]
    return await _write(db, tenant, rule_gate.answer, str(review_id), answers, _actor(request))


@router.post("/rule-gate/reviews/{review_id}/top-up", response_model=GateReview, status_code=202)
async def top_up(review_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    """One more sample on a failed review, once; the verdict is recomputed over all rows when it is closed."""
    return await _write(db, tenant, rule_gate.top_up, str(review_id), _actor(request))


@router.post("/rule-gate/reviews/{review_id}/close", response_model=GateReview)
async def close(review_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    """409 with the reason when rows are open, more than 20% are unsure, or the closer made the rule."""
    return await _write(db, tenant, rule_gate.close, str(review_id), _actor(request))


@router.post("/rule-gate/reviews/{review_id}/switch-off", response_model=GateReview)
async def switch_off(review_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    """Confirm that a rule that was live before the gate, and failed its first sample review, is switched off."""
    return await _write(db, tenant, rule_gate.switch_off, str(review_id), _actor(request))


# ---- the tests bound to a rule (section 9.2) -------------------------------------------------------------------

class ReplayOut(BaseModel):
    at: Optional[str] = None
    ok: Optional[bool] = None
    tests: Optional[int] = None
    changed: Optional[int] = None
    stale: Optional[int] = None


class RuleTestOut(BaseModel):
    id: str
    kind: str
    grain: Optional[str] = None
    record_key: Optional[str] = None
    field_values: Optional[dict[str, Any]] = None
    change_note: Optional[str] = None
    actual: Optional[str] = None
    expected: Optional[str] = None
    answered_by_label: Optional[str] = None


class RuleTestsOut(BaseModel):
    items: list[RuleTestOut]
    last_replay: Optional[ReplayOut] = None


class ReanswerIn(BaseModel):
    expected: Literal["fail", "pass", "out_of_scope"]


@router.get("/rules/{rule_id}/tests", response_model=RuleTestsOut, dependencies=[Depends(require_permission("view"))])
async def rule_tests_of(rule_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _read(db, tenant, rule_tests.list_for_rule, rule_id)


class ReanswerOut(BaseModel):
    id: str
    expected: str


@router.post("/rules/{rule_id}/tests/{test_id}/answer", response_model=ReanswerOut)
async def reanswer_test(rule_id: str, test_id: uuid.UUID, body: ReanswerIn, request: Request,
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                        _perm: str = Depends(require_permission("manage_rules"))):
    """The author re-answers a bound test whose outcome changed with a new version; audited."""
    return await _write(db, tenant, rule_tests.reanswer, rule_id, str(test_id), body.expected, _actor(request))
