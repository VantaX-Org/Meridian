"""AI-assisted rule authoring: describe a rule, get validated YAML, dry-run it, save a draft.

Drafts land in ai_proposed_rules with status 'draft' (domain ``dq_rule:<module>``)
for the rule lifecycle to promote; nothing here changes the shipped rule files.
"""

import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _row, _rls
from api.services import rule_authoring as ra
from api.services import rule_gate, rule_tests
from api.services.rbac import (current_user_id, current_user_label, require_any_permission, require_permission)
from api.services.version_status import finished_sql

router = APIRouter(prefix="/api/v1/rule-authoring", tags=["rule-authoring"])

_DONE = finished_sql()


class Describe(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=5, max_length=2000)
    system_id: Optional[uuid.UUID] = None


class RuleIn(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    rule_yaml: str = Field(min_length=1, max_length=20_000)
    system_id: Optional[uuid.UUID] = None
    rationale: Optional[str] = Field(None, max_length=2000)


class GeneratedRuleOut(BaseModel):
    rule_yaml: str
    rule: Optional[dict[str, Any]] = None
    valid: bool
    errors: list[str]


class DryRunOut(BaseModel):
    """Evaluated: hits, population, pass_rate, sample. Not evaluated: reason."""
    version_id: str
    evaluated: bool
    reason: Optional[str] = None
    hits: Optional[int] = None
    population: Optional[int] = None
    pass_rate: Optional[float] = None
    sample: Optional[list[dict[str, Any]]] = None


class SavedDraftOut(BaseModel):
    id: str
    status: str
    rule: dict[str, Any]


class DraftRowOut(BaseModel):
    id: str
    domain: str
    proposed_rule: Any = None
    rationale: Optional[str] = None
    status: str
    created_at: Optional[str] = None


class DraftListOut(BaseModel):
    items: list[DraftRowOut]


class PublishedDraftOut(BaseModel):
    id: str
    name: str
    module: str
    severity: str
    enabled: bool
    draft_id: str


async def _latest(db: AsyncSession, tenant: Tenant, module: str, system_id) -> Optional[tuple]:
    await _rls(db, tenant)
    return (await db.execute(text(f"""
        SELECT id, metadata FROM analysis_versions
         WHERE tenant_id = :tid AND {_DONE} AND metadata->'modules' @> to_jsonb(CAST(:m AS text))
           AND (CAST(:sid AS text) IS NULL OR metadata->>'system_id' = CAST(:sid AS text))
         ORDER BY run_at DESC LIMIT 1"""),
        {"tid": str(tenant.id), "m": module, "sid": str(system_id) if system_id else None})).fetchone()


async def _dictionary(db: AsyncSession, meta: Optional[dict]):
    from api.services.source_design import dictionary_for
    sid = (meta or {}).get("system_id")
    return await db.run_sync(lambda s: dictionary_for(s, sid))


async def _validated(db, tenant, body: RuleIn):
    latest = await _latest(db, tenant, body.module, body.system_id)
    d = await _dictionary(db, latest[1] if latest else None)
    rule, errors = ra.validate_rule_yaml(body.rule_yaml, body.module, d)
    if errors:
        raise HTTPException(status_code=422, detail={"errors": errors})
    return rule, latest, d


@router.post("/generate", response_model=GeneratedRuleOut)
async def generate(
    body: Describe,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    """Plain English to rule YAML. The LLM gets field metadata and aggregate profile stats only."""
    from llm.provider import AI_UNAVAILABLE_MSG, is_llm_disabled
    if is_llm_disabled():
        raise HTTPException(status_code=503, detail=AI_UNAVAILABLE_MSG)
    latest = await _latest(db, tenant, body.module, body.system_id)
    profiles = {}
    if latest:
        rows = await db.execute(text("SELECT table_name, field, stats FROM field_profiles "
                                     "WHERE version_id = :v AND module = :m"), {"v": latest[0], "m": body.module})
        profiles = {f"{r.table_name}.{r.field}": r.stats for r in rows.fetchall()}
    d = await _dictionary(db, latest[1] if latest else None)
    ctx = ra.prompt_context(body.module, profiles, d)
    if not ctx["fields"]:
        raise HTTPException(status_code=400, detail=f"No fields known for module {body.module}.")
    out = await run_in_threadpool(ra.generate, str(tenant.id), body.description, ctx)
    if out is None:
        raise HTTPException(status_code=503, detail=AI_UNAVAILABLE_MSG)
    rule, errors = ra.validate_rule_yaml(out, body.module, d)
    return {"rule_yaml": out, "rule": rule, "valid": not errors, "errors": errors}


@router.post("/dry-run", response_model=DryRunOut, response_model_exclude_unset=True)
async def dry_run(
    body: RuleIn,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    """Run the rule against the module's latest extraction. Computed locally; sample values masked."""
    rule, latest, d = await _validated(db, tenant, body)
    if not latest or not (latest[1] or {}).get("dataset_path"):
        raise HTTPException(status_code=404, detail="No extraction of this module to test against.")
    from workers.dataset import load_dataset
    from checks.runner import rule_columns
    try:
        # ponytail: loads the dataset per request; cache frames per version if authors iterate a lot
        frames = (await run_in_threadpool(load_dataset, latest[1]["dataset_path"], d, [body.module],
                                          set(rule_columns(rule))))[0]
    except Exception:
        raise HTTPException(status_code=404, detail="The latest extraction could not be read.")
    return {"version_id": str(latest[0]), **(await run_in_threadpool(ra.dry_run, rule, frames))}


@router.post("/drafts", response_model=SavedDraftOut)
async def save_draft(
    body: RuleIn,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    rule, _, _ = await _validated(db, tenant, body)
    row = (await db.execute(text("""
        INSERT INTO ai_proposed_rules (tenant_id, domain, proposed_rule, rationale, status)
        VALUES (:tid, :domain, CAST(:rule AS jsonb), :why, 'draft') RETURNING id
    """), {"tid": str(tenant.id), "domain": f"dq_rule:{body.module}", "rule": json.dumps(rule, default=str),
           "why": body.rationale or f"AI-assisted draft by {current_user_label()}"})).fetchone()
    await db.commit()
    return {"id": str(row[0]), "status": "draft", "rule": rule}


@router.get("/drafts", response_model=DraftListOut)
async def list_drafts(
    module: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    await _rls(db, tenant)
    rows = await db.execute(text(
        "SELECT id, domain, proposed_rule, rationale, status, created_at FROM ai_proposed_rules "
        "WHERE tenant_id = :tid AND domain LIKE 'dq_rule:%' AND (CAST(:d AS text) IS NULL OR domain = CAST(:d AS text)) "
        "ORDER BY created_at DESC"), {"tid": str(tenant.id), "d": f"dq_rule:{module}" if module else None})
    return {"items": [_row(r) for r in rows.fetchall()]}


async def _draft_row(db: AsyncSession, tenant: Tenant, draft_id: uuid.UUID):
    await _rls(db, tenant)
    row = (await db.execute(text(
        "SELECT id, domain, proposed_rule FROM ai_proposed_rules "
        "WHERE id = :id AND tenant_id = :tid AND status = 'draft' AND domain LIKE 'dq_rule:%'"),
        {"id": str(draft_id), "tid": str(tenant.id)})).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Draft not found")
    return row


@router.put("/drafts/{draft_id}", response_model=SavedDraftOut)
async def update_draft(
    draft_id: uuid.UUID,
    body: RuleIn,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    """Replace a draft's rule (and optionally its module and rationale). Still never published."""
    await _draft_row(db, tenant, draft_id)
    rule, _, _ = await _validated(db, tenant, body)
    await db.execute(text(
        "UPDATE ai_proposed_rules SET domain = :domain, proposed_rule = CAST(:rule AS jsonb), "
        "rationale = COALESCE(:why, rationale) WHERE id = :id AND tenant_id = :tid"),
        {"domain": f"dq_rule:{body.module}", "rule": json.dumps(rule, default=str), "why": body.rationale,
         "id": str(draft_id), "tid": str(tenant.id)})
    await db.commit()
    return {"id": str(draft_id), "status": "draft", "rule": rule}


@router.delete("/drafts/{draft_id}", status_code=204)
async def delete_draft(
    draft_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    await _draft_row(db, tenant, draft_id)
    await db.execute(text("DELETE FROM ai_proposed_rules WHERE id = :id AND tenant_id = :tid"),
                     {"id": str(draft_id), "tid": str(tenant.id)})
    await db.commit()


@router.post("/drafts/{draft_id}/publish", response_model=PublishedDraftOut)
async def publish_draft(
    draft_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("manage_rules")),
):
    """Validate the draft again, create the tenant rule and remove the draft. Runs on every later analysis."""
    import yaml
    from api.routes.rules import _EXPR_ERROR, _safe_expression

    row = await _draft_row(db, tenant, draft_id)
    module = row[1].split(":", 1)[1]
    proposed = row[2] if isinstance(row[2], dict) else {}
    body = RuleIn(module=module, rule_yaml=yaml.safe_dump(proposed, sort_keys=False))
    rule, _, _ = await _validated(db, tenant, body)
    for key in ("fail_when", "condition"):
        expr = rule.get(key)
        if expr is not None and not (isinstance(expr, str) and _safe_expression(expr)):
            raise HTTPException(status_code=422, detail=_EXPR_ERROR)
    # Phase 2 wave 5: an approved intent check, then a passing sample review (api/services/rule_gate.py)
    from fastapi.responses import JSONResponse

    from api.config import settings
    tid, h = str(tenant.id), rule_gate.candidate_hash(proposed)
    intent = None
    if settings.rule_intent:
        intent = await db.run_sync(lambda s: rule_tests.for_draft(s, tid, str(draft_id), h))
        if not intent or intent["status"] != "approved":
            return JSONResponse(status_code=409, content={"detail": "intent_check_required",
                                                          "intent_id": intent["id"] if intent else None})
    cand = rule_gate.Candidate("authored", str(draft_id), module, rule["id"], proposed)
    try:
        review = await db.run_sync(lambda s: rule_gate.require(s, tid, cand))
    except rule_gate.GateRequired as g:
        await db.commit()  # keep the review the gate just opened
        return rule_gate.conflict(g)
    cond = {k: v for k, v in rule.items() if k not in ("id", "module", "severity", "message")}
    created = (await db.execute(text("""
        INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source)
        VALUES (:tid, :name, :desc, :m, 'custom', :sev, true, CAST(:cond AS jsonb), 'custom')
        ON CONFLICT (tenant_id, name, module) DO UPDATE SET enabled = true, severity = EXCLUDED.severity,
                                                            description = EXCLUDED.description,
                                                            conditions = EXCLUDED.conditions, updated_at = now()
        RETURNING id, name, module, severity, enabled
    """), {"tid": str(tenant.id), "name": f"{rule['id']}: {rule['message']}", "desc": rule["message"],
           "m": module, "sev": rule["severity"], "cond": json.dumps(cond, default=str)})).fetchone()
    await db.execute(text("DELETE FROM ai_proposed_rules WHERE id = :id AND tenant_id = :tid"),
                     {"id": str(draft_id), "tid": str(tenant.id)})
    if review:
        await db.run_sync(lambda s: rule_gate.bind_rule(s, tid, review["id"], rule["id"]))
    if intent:
        await db.run_sync(lambda s: rule_tests.bind_rule(s, tid, intent["id"], rule["id"]))
    await db.commit()
    return {"id": str(created[0]), "name": created[1], "module": created[2], "severity": created[3],
            "enabled": created[4], "draft_id": str(draft_id)}


# ---- intent check (Phase 2, Wave 5, docs/phase2/W5-scale-aletheia-spec.md section 9.2) ----------------------------

class IntentIn(BaseModel):
    description: str = Field(min_length=5, max_length=2000)


class AnswerIn(BaseModel):
    test_id: uuid.UUID
    expected: str = Field(pattern="^(fail|pass|out_of_scope)$")


class IntentAnswersIn(BaseModel):
    answers: list[AnswerIn] = Field(min_length=1, max_length=100)


class ApproveIn(BaseModel):
    read_rule_text: bool = False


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


class IntentCheckOut(BaseModel):
    id: str
    draft_id: str
    module: str
    description: Optional[str] = None
    paraphrase: Optional[str] = None
    paraphrase_complete: Optional[bool] = None
    rule_text: Optional[str] = None  # the rule as YAML, for a reading that is not complete
    status: str
    version_id: Optional[str] = None
    gate_review_id: Optional[str] = None
    created_by_label: Optional[str] = None
    approved_by_label: Optional[str] = None
    tests: list[RuleTestOut] = []
    previous_mismatches: list[dict[str, Any]] = []


class IntentAnsweredOut(BaseModel):
    answered: int
    open: int
    mismatches: list[str]


class IntentApprovedOut(BaseModel):
    intent: IntentCheckOut
    review: dict[str, Any]


def _intent_actor(request: Request) -> dict:
    return {"user_id": current_user_id(request), "label": current_user_label()}


async def _intent_call(db: AsyncSession, tenant: Tenant, fn, *args, commit: bool = True):
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: fn(s, str(tenant.id), *args))
    except rule_gate.ReviewNotFound:
        raise HTTPException(status_code=404, detail="Not found.")
    except rule_gate.ReviewBlocked as e:
        raise HTTPException(status_code=409, detail=e.reason)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if commit:
        await db.commit()
    return out


@router.post("/drafts/{draft_id}/intent", response_model=IntentCheckOut, status_code=202)
async def start_intent(draft_id: uuid.UUID, body: IntentIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Read the draft back in words and choose real records that test it. Built in the worker (status ``building``)."""
    return await _intent_call(db, tenant, rule_tests.open_check, str(draft_id), body.description,
                              _intent_actor(request))


@router.get("/intent/{intent_id}", response_model=IntentCheckOut)
async def get_intent(intent_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                     _perm: str = Depends(require_any_permission("manage_rules", "approve"))):
    return await _intent_call(db, tenant, rule_tests.get, str(intent_id), commit=False)


@router.post("/intent/{intent_id}/answers", response_model=IntentAnsweredOut)
async def answer_intent(intent_id: uuid.UUID, body: IntentAnswersIn, request: Request,
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                        _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    answers = [{"test_id": str(a.test_id), "expected": a.expected} for a in body.answers]
    return await _intent_call(db, tenant, rule_tests.answer, str(intent_id), answers, _intent_actor(request))


@router.post("/intent/{intent_id}/approve", response_model=IntentApprovedOut)
async def approve_intent(intent_id: uuid.UUID, body: ApproveIn, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant),
                         _perm: str = Depends(require_any_permission("approve", "review_ai_rules"))):
    """Approve the reading and the answered tests. Opens the precision gate review, seeded with the confirmed
    failing records. 409 on a mismatch or an unanswered test; 422 when part of the rule has no plain reading and the
    rule text was not confirmed read."""
    from fastapi.encoders import jsonable_encoder
    out = await _intent_call(db, tenant, rule_tests.approve, str(intent_id), _intent_actor(request), body.read_rule_text)
    return jsonable_encoder(out)
