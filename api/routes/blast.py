"""Blast endpoints (docs/phase2/W3-process-spec.md section 13.3): open documents of a record, the document list behind a
total, assessments of fix batches, write-backs and merges, and the requests a risky merge waits in.

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
"""
from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import blast, workflow
from api.middleware.licence import licensed_module
from api.services.rbac import current_user_id, current_user_label, require_permission, scope_from_path

router = APIRouter(prefix="/api/v1", tags=["blast"])

LARGE_BATCH = 2000  # records above this are assessed by a worker


class Evidence(BaseModel):
    run_id: str
    date: Optional[str] = None
    doc_from: Optional[str] = None
    stale: bool = False


class KindOut(BaseModel):
    kind: str
    label: str
    status: str                       # ok | partial | not_read | stale
    documents: Optional[int] = None   # None when the kind was not read: no number is shown
    by_currency: Optional[dict[str, float]] = None
    oldest_date: Optional[str] = None
    next_due_date: Optional[str] = None
    flags: dict[str, int] = {}


class RecordBlast(BaseModel):
    evidence: Optional[Evidence] = None
    level: str
    kinds: list[KindOut]
    not_checked: list[str]


class DocumentOut(BaseModel):
    doc_key: str
    currency: Optional[str] = None
    items: int
    date: Optional[str] = None
    due_date: Optional[str] = None
    amount: Optional[float] = None
    follow_on: Optional[int] = None
    cursor: str


class DocumentPage(BaseModel):
    evidence: Optional[Evidence] = None
    items: list[DocumentOut]
    next: Optional[str] = None


class Risk(BaseModel):
    code: str
    level: str
    records: int
    documents: int = 0
    by_currency: Optional[dict[str, float]] = None
    by_kind: dict[str, Any] = {}
    sample: list[str] = []


class Assessment(BaseModel):
    id: str
    subject_kind: str
    subject_id: str
    level: str                        # none | info | second_approver | unknown
    gate: str
    second_approver_required: bool
    records: int
    kinds: dict[str, Any]
    risks: list[Risk]
    evidence: Optional[dict[str, Any]] = None
    computed_at: Any = None


class AssessBody(BaseModel):
    subject_kind: Literal["fix_batch", "writeback_request", "golden_writeback", "merge"]
    subject_id: str = Field(min_length=1, max_length=200)


class DecideBody(BaseModel):
    note: Optional[str] = Field(None, max_length=4000)


class RejectBody(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)


class MergeRequestOut(BaseModel):
    id: str
    match_score_id: str
    domain: str
    survivor_key: str
    merged_key: str
    reason: Optional[str] = None
    status: str
    requested_by_label: Optional[str] = None
    decided_by_label: Optional[str] = None
    decision_note: Optional[str] = None
    created_at: Any = None
    decided_at: Any = None
    expires_at: Any = None
    assessment: Optional[Assessment] = None


async def _rls(db: AsyncSession, tenant: Tenant) -> str:
    tid = str(tenant.id)
    await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    return tid


def _uuid(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found") from None


@router.get("/blast/records/{module}/{record_key:path}", response_model=RecordBlast,
            dependencies=[Depends(licensed_module()), Depends(require_permission("view", scope=scope_from_path))])
async def record_blast(module: str, record_key: str, system_id: uuid.UUID,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Open documents of one record, per kind. A kind whose tables were not read says so and shows no number."""
    tid = await _rls(db, tenant)
    return await db.run_sync(lambda s: blast.for_record(s, tid, str(system_id), module, record_key))


@router.get("/blast/documents", response_model=DocumentPage, dependencies=[Depends(require_permission("view"))])
async def blast_documents(system_id: uuid.UUID, object: Literal["vendor", "customer", "material"], object_id: str,
                          kind: str, org_key: str = "", limit: int = Query(50, ge=1, le=200),
                          after: Optional[str] = Query(None, max_length=500),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The documents behind one total: a bounded read of the evidence snapshot. 410 when the snapshot was purged."""
    tid = await _rls(db, tenant)
    try:
        return await db.run_sync(lambda s: blast.documents(s, tid, str(system_id), object, object_id, kind,
                                                           org_key=org_key, limit=limit, after=after))
    except blast.EvidenceError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)


@router.post("/blast/assess", response_model=Assessment, dependencies=[Depends(require_permission("analyse"))],
             responses={202: {"description": "A large batch is assessed by a worker: {job_id}"}})
async def assess_subject(body: AssessBody, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)):
    tid = await _rls(db, tenant)
    if body.subject_kind != "writeback_request":
        _uuid(body.subject_id, "Subject")
    got = await db.run_sync(lambda s: blast.subject_changes(s, tid, body.subject_kind, body.subject_id))
    if got is None:
        raise HTTPException(status_code=404, detail="Nothing to assess: the subject does not exist or holds no changes.")
    changes, sha = got
    if len(changes) > LARGE_BATCH:
        from workers.tasks.blast import assess as assess_task
        job = assess_task.delay(tid, body.subject_kind, body.subject_id)
        return JSONResponse(status_code=202, content={"job_id": str(job.id)})
    a = await db.run_sync(lambda s: blast.assess(s, tid, body.subject_kind, body.subject_id, changes,
                                                 content_sha256=sha, actor=current_user_id(request)))
    await db.commit()
    return a


@router.get("/blast/assessments/{subject_kind}/{subject_id}", response_model=Assessment,
            dependencies=[Depends(require_permission("view"))])
async def latest_assessment(subject_kind: str, subject_id: str, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)) -> dict:
    tid = await _rls(db, tenant)
    a = await db.run_sync(lambda s: blast.latest(s, tid, subject_kind, subject_id))
    if a is None:
        raise HTTPException(status_code=404, detail="No assessment of this subject yet.")
    return a


# ── merge requests ────────────────────────────────────────────────────────────


async def _request_out(db: AsyncSession, tid: str, r: dict) -> dict:
    a = None
    if r.get("assessment_id"):
        row = (await db.execute(text(f"SELECT {blast._COLS} FROM blast_assessments WHERE id = CAST(:a AS uuid) "
                                     "AND tenant_id = CAST(:t AS uuid)"), {"a": r["assessment_id"], "t": tid})).mappings().first()
        a = blast._out(dict(row)) if row else None
    return {**{k: r[k] for k in ("id", "match_score_id", "domain", "survivor_key", "merged_key", "reason", "status",
                                 "requested_by_label", "decided_by_label", "decision_note", "created_at", "decided_at",
                                 "expires_at")}, "assessment": a}


@router.get("/merge-requests", dependencies=[Depends(require_permission("view"))])
async def list_merge_requests(status: Literal["pending", "approved", "rejected", "expired", "merged", "failed"] = "pending",
                              limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)) -> dict:
    tid = await _rls(db, tenant)
    rows = (await db.execute(text(f"SELECT {blast._MR_COLS} FROM merge_requests WHERE tenant_id = CAST(:t AS uuid) "
                                  "AND status = :s ORDER BY created_at DESC LIMIT :n"),
                             {"t": tid, "s": status, "n": limit})).mappings().all()
    return {"items": [await _request_out(db, tid, dict(r)) for r in rows]}


def _facts(r: dict) -> dict:
    return {"title": f"Merge {r['merged_key']} into {r['survivor_key']}", "modules": [r["domain"]], "fields": [],
            "records": 2}


@router.post("/merge-requests/{request_id}/approve", dependencies=[Depends(require_permission("approve"))])
async def approve_merge_request(request_id: str, body: DecideBody, request: Request,
                                db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The second person approves: the merge runs with the frozen payload. 403 for the requester; 409 when the payload,
    or the open documents the approval was based on, changed since the request."""
    from api.routes import merge_explain as me

    tid = await _rls(db, tenant)
    r = await db.run_sync(lambda s: blast.merge_request(s, tid, _uuid(request_id, "Merge request")))
    if r is None:
        raise HTTPException(status_code=404, detail="Merge request not found.")
    if r["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"This merge request is {r['status']}.")
    uid, label = current_user_id(request), current_user_label()
    if uid and uid == r["requested_by"]:
        raise HTTPException(status_code=403, detail="The person who asked for the merge cannot approve it.")
    payload = blast.merge_payload(r["match_score_id"], r["domain"], r["survivor_key"], r["merged_key"], r["overrides"])
    if blast.sha256_of(payload) != r["payload_sha256"]:
        raise HTTPException(status_code=409, detail="The merge request changed after it was made; ask for the merge again.")
    old = await db.run_sync(lambda s: s.execute(text(f"SELECT {blast._COLS} FROM blast_assessments WHERE id = "
                                                      "CAST(:a AS uuid)"), {"a": r["assessment_id"]}).mappings().first()
                            if r["assessment_id"] else None)
    fresh = await db.run_sync(lambda s: blast.assess_merge(s, tid, payload, uid))
    if old is not None and blast.comparable(blast._out(dict(old))) != blast.comparable(fresh):
        await db.commit()
        raise HTTPException(status_code=409, detail="The open documents of these records changed since the request. "
                                                    "Reject it and ask for the merge again.")
    try:
        res = await db.run_sync(lambda s: workflow.decide_object(
            s, tid, "merge", r["match_score_id"], r["requested_by"], r["requested_by_label"],
            {**_facts(r), **blast.facts(fresh)}, uid, label, "approve", body.note, {"approve"}))
    except workflow.WorkflowError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    if res["status"] != "approved":  # a definition with more steps: still waiting
        await db.commit()
        return {"status": "pending", "event_id": None}
    await db.execute(text("UPDATE merge_requests SET status = 'approved', decided_by = CAST(:u AS uuid), "
                          "decided_by_label = :l, decision_note = :n, decided_at = now() "
                          "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                     {"u": uid, "l": label, "n": body.note, "i": r["id"], "t": tid})
    try:
        async with db.begin_nested():
            row = await me._pair_row(db, tid, uuid.UUID(r["match_score_id"]))
            merged = await me._merge_pair(db, tid, row, r["survivor_key"], r["overrides"], r["reason"])
            if merged is None:
                raise HTTPException(status_code=409, detail="These records are already in one golden record, or one "
                                                            "of them has no golden record yet.")
            await me._accept(db, tid, r["match_score_id"], r["reason"])
    except (HTTPException, me.mdm_merge.PairConstraintError) as e:
        why = e.detail if isinstance(e, HTTPException) else str(e)
        await db.execute(text("UPDATE merge_requests SET status = 'failed', decision_note = :n WHERE id = CAST(:i AS uuid) "
                              "AND tenant_id = CAST(:t AS uuid)"), {"n": str(why)[:1000], "i": r["id"], "t": tid})
        await db.commit()
        raise HTTPException(status_code=409, detail=f"The merge was approved but did not run: {why}")
    await db.execute(text("UPDATE merge_requests SET status = 'merged' WHERE id = CAST(:i AS uuid) "
                          "AND tenant_id = CAST(:t AS uuid)"), {"i": r["id"], "t": tid})
    await db.commit()
    return {"status": "merged", "event_id": merged["event_id"]}


@router.post("/merge-requests/{request_id}/reject", dependencies=[Depends(require_permission("approve"))])
async def reject_merge_request(request_id: str, body: RejectBody, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    tid = await _rls(db, tenant)
    r = await db.run_sync(lambda s: blast.merge_request(s, tid, _uuid(request_id, "Merge request")))
    if r is None:
        raise HTTPException(status_code=404, detail="Merge request not found.")
    if r["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"This merge request is {r['status']}.")
    uid, label = current_user_id(request), current_user_label()
    if uid and uid == r["requested_by"]:
        raise HTTPException(status_code=403, detail="The person who asked for the merge cannot reject it; withdraw it instead.")
    try:
        await db.run_sync(lambda s: workflow.decide_object(
            s, tid, "merge", r["match_score_id"], r["requested_by"], r["requested_by_label"], _facts(r), uid, label,
            "reject", body.reason, {"approve"}))
    except workflow.WorkflowError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
    await db.execute(text("UPDATE merge_requests SET status = 'rejected', decided_by = CAST(:u AS uuid), "
                          "decided_by_label = :l, decision_note = :n, decided_at = now() "
                          "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                     {"u": uid, "l": label, "n": body.reason, "i": r["id"], "t": tid})
    await db.commit()
    return {"status": "rejected"}
