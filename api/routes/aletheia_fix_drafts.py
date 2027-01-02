"""Aletheia verified fixes: draft, list, approve and reject ``auto_fix`` drafts, one rule at a time or in bulk.

A draft is derived from the rule's type and source first (api/services/fix_derive.py), verified in-process by running
the rule on the corrected records (api/services/fix_drafter.py) and stored as a pending tenant setting. It does
nothing until a second person approves it: the decision runs through the four-eyes workflow of kind ``fix_draft``
(api/services/workflow.py), so whoever asked for the draft never approves it. Approval is audited, and
``checks.overrides`` then merges the steps onto the rule; a value reaches SAP only through a remediation batch and the
live-write gate. A failing move check gets the registry's stated fix as a draft with no steps.
Reads need ``view``; drafting needs ``manage_rules``; deciding needs ``manage_rules`` and ``approve``.
"""

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.routes.rule_authoring import _dictionary, _latest
from api.services import fix_drafter as fd
from api.services.rbac import current_user_id, require_permission, write_audit

router = APIRouter(prefix="/api/v1/aletheia/fix-drafts", tags=["aletheia"])


class DraftIn(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    rule_id: str = Field(min_length=1, max_length=64)
    system_id: Optional[str] = None
    use_llm: bool = True


class DecisionIn(BaseModel):
    note: Optional[str] = Field(None, max_length=1000)


class MaskCount(BaseModel):
    mask: str
    count: int


class LengthCount(BaseModel):
    length: int
    count: int


class Shape(BaseModel):
    total_failing: int
    blank: int
    masks: list[MaskCount]
    other_masks: int
    lengths: list[LengthCount]
    case: dict[str, int]
    leading_ws: int
    trailing_ws: int
    inner_ws: int
    legend: dict[str, str]


class Verification(BaseModel):
    failing: int
    fixed: int
    rejected: int
    still_failing: int
    touched_passing: int
    broken: int


class Basis(BaseModel):
    kind: str
    object: Optional[str] = None
    target: Optional[str] = None


class FixDraft(BaseModel):
    rule_id: str
    module: Optional[str] = None
    field: Optional[str] = None
    rule_text: Optional[str] = None
    field_text: Optional[str] = None
    status: str  # pending | approved | rejected | none
    source: Optional[str] = None  # derived | deterministic | llm | registry
    kind: Optional[str] = None  # fix_derive kind, or instruction for a move check
    basis: Optional[Basis] = None
    instruction: Optional[str] = None
    message_id: Optional[str] = None
    reason: Optional[str] = None  # why there is no draft (status none)
    steps: list[dict[str, Any]]
    confidence: Optional[str] = None
    shape: Optional[Shape] = None
    verification: Optional[Verification] = None
    drafted_by: Optional[str] = None
    version_id: Optional[str] = None
    errors: list[str] = []
    llm_tried: bool = False
    drafted_at: Optional[str] = None
    decided_at: Optional[str] = None
    decided_by: Optional[str] = None
    note: Optional[str] = None


class FixDraftList(BaseModel):
    drafts: list[FixDraft]


class ModuleCoverage(BaseModel):
    module: str
    rules: int
    with_fix: int  # carries a fix today: its own, or one the engine derives as the rule runs
    explicit: int = 0  # its own auto_fix or fix_value
    implicit: int = 0  # derived by the engine as the rule runs (value list, domain, check table, pattern, copy)
    derived: int = 0  # derived from its source, executable once a verified draft is approved
    executable: int = 0  # explicit + implicit + derived
    by_kind: dict[str, int] = {}
    no_fix: dict[str, int] = {}  # why the rest has none, by reason code


class BulkIn(BaseModel):
    modules: Optional[list[str]] = Field(None, max_length=64)
    use_llm: bool = False


class BulkQueued(BaseModel):
    status: str
    task_id: Optional[str] = None


class BulkModule(BaseModel):
    module: str
    version_id: Optional[str] = None
    failing: int
    drafted: int
    instructions: int
    decided: int
    none: dict[str, int]


class BulkRun(BaseModel):
    status: str  # none | queued | done | timed_out
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    requested_by: Optional[str] = None
    use_llm: bool = False
    modules: list[BulkModule] = []


class BulkDecisionIn(BaseModel):
    rule_ids: list[str] = Field(min_length=1, max_length=500)
    note: Optional[str] = Field(None, max_length=1000)


class BulkDecision(BaseModel):
    rule_id: str
    status: Optional[str] = None
    error: Optional[str] = None


class BulkDecisionOut(BaseModel):
    results: list[BulkDecision]


class Coverage(BaseModel):
    modules: list[ModuleCoverage]


@router.get("/coverage", response_model=Coverage, dependencies=[Depends(require_permission("view"))])
async def coverage():
    """Rules per module and how many carry an auto_fix: the fix-coverage chart."""
    return {"modules": await run_in_threadpool(fd.coverage)}


@router.get("", response_model=FixDraftList, dependencies=[Depends(require_permission("view"))])
async def list_drafts(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    return {"drafts": await fd.list_all(db, tenant.id)}


@router.post("", response_model=FixDraft)
async def create_draft(body: DraftIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Draft and verify a fix for one rule. Stored as pending when something verifies; never applied."""
    from api.routes.mining import field_text
    from api.services.remediation import _rule_frame, module_rules
    rule = module_rules(body.module).get(body.rule_id)
    if not rule or not rule.get("field") or not rule.get("check_class"):
        raise HTTPException(status_code=404, detail="Unknown rule.")
    if "auto_fix" in rule or "fix_value" in rule:
        raise HTTPException(status_code=409, detail="This rule already has a fix.")
    await _rls(db, tenant)
    latest = await _latest(db, tenant, body.module, body.system_id)
    meta = (latest[1] or {}) if latest else {}
    if not meta.get("dataset_path"):
        raise HTTPException(status_code=409, detail="No extraction to draft against.")
    d = await _dictionary(db, meta)

    def work() -> dict:
        from checks.runner import REGISTRY, rule_columns
        from workers.dataset import load_dataset
        frames = load_dataset(meta["dataset_path"], d, [body.module], set(rule_columns(rule)))[0]
        built = _rule_frame(frames, rule, rule["field"], rule.get("grain"))
        if built is None:
            raise HTTPException(status_code=409, detail="The rule's field is not in the extraction.")
        df = built[0].reset_index(drop=True)
        from api.services import fix_derive
        return fd.draft(rule, df, REGISTRY[rule["check_class"]](rule).evaluate, str(tenant.id),
                        use_llm=body.use_llm, refs=frames.frames, derived=fix_derive.candidates(rule))

    doc = await run_in_threadpool(work)
    doc.update(module=body.module, rule_text=rule.get("message"), field_text=field_text(rule["field"], body.module),
               drafted_by=str(current_user_id(request) or "") or None, version_id=str(latest[0]) if latest else None)
    if doc["status"] == "pending":
        await fd.save(db, tenant.id, current_user_id(request), body.rule_id, doc)
        await write_audit(db, tenant.id, request, "fix_draft.create", "rule", body.rule_id, None,
                          {"source": doc["source"], "steps": doc["steps"], "verification": doc["verification"]})
        await db.commit()
    return doc


async def _decide(rule_id: str, status: str, body: DecisionIn, request: Request, db: AsyncSession, tenant: Tenant,
                  role: str) -> dict:
    """One four-eyes decision on a pending draft through the ``fix_draft`` workflow. The draft follows the workflow:
    approved once its last step is, rejected at the first rejection, pending in between."""
    from datetime import datetime, timezone

    from api.routes.workflows import _caller_actions
    from api.services import workflow
    from api.services.rbac import current_user_label
    await _rls(db, tenant)
    doc = await fd.load(db, tenant.id, rule_id)
    if not doc:
        raise HTTPException(status_code=404, detail="No draft for this rule.")
    if doc.get("status") != "pending":
        raise HTTPException(status_code=409, detail="The draft is already decided.")
    uid = current_user_id(request)
    if uid and str(uid) == str(doc.get("drafted_by") or ""):
        raise HTTPException(status_code=403, detail="You asked for this draft; a second person must decide it.")
    actions = await _caller_actions(request, db, tenant, role)
    facts = {"title": f"Fix draft {rule_id}", "modules": [doc["module"]] if doc.get("module") else [],
             "fields": [doc["field"]] if doc.get("field") and "." in str(doc["field"]) else []}
    try:
        def work(s) -> dict:
            workflow.ensure_default(s, str(tenant.id), "fix_draft")
            return workflow.decide_object(
                s, str(tenant.id), "fix_draft", rule_id, doc.get("drafted_by"), None, facts, str(uid) if uid else None,
                current_user_label(), "approve" if status == "approved" else "reject", body.note, actions)
        res = await db.run_sync(work)
    except workflow.WorkflowError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    done = {"approved": "approved", "rejected": "rejected"}.get(res["status"])
    after = {**doc, "workflow_status": res["status"]}
    if done:
        after.update(status=done, note=body.note, decided_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     decided_by=str(uid or ""))
    await fd.save(db, tenant.id, uid, rule_id, after)
    await write_audit(db, tenant.id, request, f"fix_draft.{status}", "rule", rule_id, {"status": doc["status"]},
                      {"status": after["status"], "steps": doc["steps"], "note": body.note})
    await db.commit()
    return after


@router.post("/{rule_id}/approve", response_model=FixDraft)
async def approve(rule_id: str, body: DecisionIn, request: Request, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant), role: str = Depends(require_permission("manage_rules"))):
    return await _decide(rule_id, "approved", body, request, db, tenant, role)


@router.post("/{rule_id}/reject", response_model=FixDraft)
async def reject(rule_id: str, body: DecisionIn, request: Request, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant), role: str = Depends(require_permission("manage_rules"))):
    return await _decide(rule_id, "rejected", body, request, db, tenant, role)


@router.post("/approve-many", response_model=BulkDecisionOut)
async def approve_many(body: BulkDecisionIn, request: Request, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant), role: str = Depends(require_permission("manage_rules"))):
    """Approve many drafts, each through its own four-eyes decision; one refusal never stops the others."""
    out = []
    for rid in dict.fromkeys(body.rule_ids):
        try:
            d = await _decide(rid, "approved", DecisionIn(note=body.note), request, db, tenant, role)
            out.append({"rule_id": rid, "status": d["status"]})
        except HTTPException as e:
            await db.rollback()
            out.append({"rule_id": rid, "error": str(e.detail)})
    return {"results": out}


@router.post("/bulk", response_model=BulkQueued, status_code=202)
async def start_bulk(body: BulkIn, request: Request, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Draft and verify a fix for every failing rule and move check of the latest runs, in the background. The model
    is off unless asked (``use_llm``); every draft waits for a second person."""
    from workers.celery_app import celery_app
    await _rls(db, tenant)
    uid = current_user_id(request)
    await fd.save_run(db, tenant.id, uid, {"status": "queued", "requested_by": str(uid or "") or None,
                                           "use_llm": body.use_llm, "modules": []})
    await write_audit(db, tenant.id, request, "fix_draft.bulk", "rule", "*", None,
                      {"modules": body.modules, "use_llm": body.use_llm})
    await db.commit()
    job = celery_app.send_task("workers.tasks.fix_drafts_bulk.draft_all",
                               args=[str(tenant.id), str(uid) if uid else None, body.modules, body.use_llm])
    return {"status": "queued", "task_id": str(getattr(job, "id", "") or "") or None}


@router.get("/bulk", response_model=BulkRun, dependencies=[Depends(require_permission("view"))])
async def bulk_run(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """The last bulk run: per object, failing checks, drafts stored, instructions, decided ones left alone and why the
    rest has none."""
    await _rls(db, tenant)
    return await fd.load_run(db, tenant.id) or {"status": "none"}
