"""NXT Meridian Academy: learner and admin API. Rules live in api/services/academy.py and academy_views.py.

Learner endpoints need the base ``view`` permission and only ever touch the caller's own rows (404 otherwise).
Admin reads need ``manage_training`` or ``view_audit``; admin writes need ``manage_training``.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import academy as ac
from api.services import academy_views as av
from api.services.academy import AcademyError
from api.services.rbac import (current_user_id, current_user_label, has_permission, require_any_permission,
                               require_permission)
from api.services.tenant_settings import set_rls

router = APIRouter(prefix="/api/v1/academy", tags=["academy"])



class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VideoBody(Strict):
    watched_s: int = Field(ge=0, le=86400)
    ended: bool = False


class EvidenceBody(Strict):
    evidence: dict[str, Any] = Field(default_factory=dict)


class AnswersBody(Strict):
    answers: dict[str, Any] = Field(default_factory=dict)


class AssignmentBody(Strict):
    course_code: str = Field(min_length=1, max_length=40)
    target_kind: Literal["role", "user"]
    role_key: Optional[str] = Field(default=None, max_length=60)
    user_id: Optional[uuid.UUID] = None
    required: bool = True
    due_at: Optional[datetime] = None
    due_days: Optional[int] = Field(default=None, ge=1, le=730)


class ReminderBody(Strict):
    user_ids: Optional[list[uuid.UUID]] = None
    course_code: Optional[str] = Field(default=None, max_length=40)
    only: Literal["overdue", "not_started", "in_progress"] = "overdue"


class RevokeBody(Strict):
    reason: str = Field(min_length=10, max_length=500)


async def _ctx(request: Request, tenant: Tenant, db: AsyncSession) -> tuple[uuid.UUID, str]:
    await set_rls(db, tenant.id)
    uid = current_user_id(request)
    try:
        uuid.UUID(str(uid))
    except (ValueError, TypeError):
        raise HTTPException(401, "user required")
    return tenant.id, str(uid)


async def _run(db: AsyncSession, fn: Callable[[], Awaitable[Any]]) -> Any:
    """Run one unit of work; commit on success, roll back and map AcademyError on failure."""
    try:
        out = await fn()
    except AcademyError as e:
        await db.rollback()
        raise HTTPException(e.status, detail=e.detail())
    await db.commit()
    return out


# ------------------------------------------------------------------------------------------------ learner

@router.get("/me", response_model=dict[str, Any])
async def get_me(request: Request, tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                 _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.me(db, tid, uid))


@router.get("/courses/{code}", response_model=dict[str, Any])
async def get_course(code: str, request: Request, tenant: Tenant = Depends(get_tenant),
                     db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.course_detail(db, tid, uid, code))


@router.post("/courses/{code}/enrol", response_model=dict[str, Any])
async def enrol(code: str, request: Request, tenant: Tenant = Depends(get_tenant),
                db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.enrol_self(db, tid, uid, code, request))


@router.post("/modules/{key}/video", response_model=dict[str, Any])
async def post_video(key: str, body: VideoBody, request: Request, tenant: Tenant = Depends(get_tenant),
                     db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.video_progress(db, tid, uid, key, body.watched_s, body.ended))


@router.post("/modules/{key}/transcript-read", response_model=dict[str, Any])
async def post_transcript(key: str, request: Request, tenant: Tenant = Depends(get_tenant),
                          db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.transcript_read(db, tid, uid, key))


@router.post("/modules/{key}/task/open", response_model=dict[str, Any])
async def post_task_open(key: str, request: Request, tenant: Tenant = Depends(get_tenant),
                         db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.task_open(db, tid, uid, key))


@router.post("/modules/{key}/task/check", response_model=dict[str, Any])
async def post_task_check(key: str, body: EvidenceBody, request: Request, tenant: Tenant = Depends(get_tenant),
                          db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: av.task_check(db, tid, uid, key, body.evidence))


@router.post("/modules/{key}/check/attempts", response_model=dict[str, Any])
async def post_check(key: str, request: Request, tenant: Tenant = Depends(get_tenant),
                     db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: ac.start_check(db, tid, uid, key))


@router.post("/courses/{code}/exam/attempts", response_model=dict[str, Any])
async def post_exam(code: str, request: Request, tenant: Tenant = Depends(get_tenant),
                    db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: ac.start_exam(db, tid, uid, code, request))


@router.patch("/attempts/{attempt_id}", response_model=dict[str, Any])
async def patch_attempt(attempt_id: uuid.UUID, body: AnswersBody, request: Request,
                        tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    _tid, uid = await _ctx(request, tenant, db)

    async def go():
        await ac.autosave(db, uid, attempt_id, body.answers)
        return {"saved": True}
    return await _run(db, go)


@router.post("/attempts/{attempt_id}/submit", response_model=dict[str, Any])
async def submit(attempt_id: uuid.UUID, body: AnswersBody, request: Request, tenant: Tenant = Depends(get_tenant),
                 db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    tid, uid = await _ctx(request, tenant, db)
    return await _run(db, lambda: ac.submit_attempt(db, tid, uid, attempt_id, body.answers, request))


@router.get("/attempts/{attempt_id}", response_model=dict[str, Any])
async def get_attempt(attempt_id: uuid.UUID, request: Request, tenant: Tenant = Depends(get_tenant),
                      db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    _tid, uid = await _ctx(request, tenant, db)

    async def go():
        att = await ac.own_attempt(db, uid, attempt_id)
        enr = (await db.execute(text(
            "SELECT e.*, v.pass_mark FROM academy_enrollments e JOIN academy_course_versions v ON v.id = e.course_version_id "
            "WHERE e.id = :i"), {"i": str(att["enrollment_id"])})).mappings().fetchone()
        return await ac.result_payload(db, att, dict(enr) if enr else None)
    return await _run(db, go)


@router.get("/certificates/{cert_id}/pdf", response_class=Response)
async def certificate_pdf(cert_id: uuid.UUID, request: Request, tenant: Tenant = Depends(get_tenant),
                          db: AsyncSession = Depends(get_db), role: str = Depends(require_permission("view"))):
    _tid, uid = await _ctx(request, tenant, db)
    c = await av.certificate_for_pdf(db, cert_id, tenant.id)
    privileged = has_permission(role, "manage_training") or has_permission(role, "view_audit")
    if not c or (str(c["user_id"]) != uid and not privileged):
        raise HTTPException(404, detail={"code": "certificate_not_found"})
    return await _certificate_pdf_response(db, tenant, c)


async def _certificate_pdf_response(db: AsyncSession, tenant: Tenant, c: dict) -> Response:
    """Render once (first download), keep it in report history, serve the stored bytes after that."""
    import asyncio

    from api.services import pdf_reports
    from api.services.branded_xlsx import content_disposition
    from api.services.report_history import read_report_file, store_report_file
    from workers.tasks.send_user_invitation import _resolve_app_base_url

    data = None
    if c["report_file_id"]:
        row = (await db.execute(text("SELECT storage_key, content FROM report_files WHERE id = :f"),
                                {"f": str(c["report_file_id"])})).fetchone()
        if row:
            data = await asyncio.to_thread(read_report_file, row[0], row[1])
    if not data:
        data = await asyncio.to_thread(pdf_reports.render, "academy_certificate.html",
                                       av.certificate_pdf_context(c, _resolve_app_base_url().rstrip("/")))
        fid = await db.run_sync(lambda s: store_report_file(
            s, str(tenant.id), kind="academy_certificate", data=data, file_name=f"{c['serial']}.pdf",
            content_type="application/pdf", params={"certificate_id": str(c["id"])},
            created_by=str(c["user_id"]), name=f"Academy certificate {c['serial']}"))
        if fid:
            await db.execute(text("UPDATE academy_certificates SET report_file_id = CAST(:f AS uuid) WHERE id = :i"),
                             {"f": fid, "i": str(c["id"])})
        await db.commit()
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": content_disposition(f"{c['serial']}.pdf")})


@router.get("/verify/{serial}", response_model=dict[str, Any])
async def verify(serial: str, request: Request, tenant: Tenant = Depends(get_tenant),
                 db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("view"))):
    # Authenticated only. The unauthenticated variant (setting academy.public_verify, default off) is not routed in B1.
    await _ctx(request, tenant, db)
    return await _run(db, lambda: av.verify(db, serial, tenant.id))


# ------------------------------------------------------------------------------------------------ admin

@router.get("/admin/catalogue", response_model=dict[str, Any])
async def admin_catalogue(tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                          _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    return {"courses": await av.catalogue(db)}


@router.get("/admin/assignments", response_model=dict[str, Any])
async def admin_assignments(tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                            _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    return {"assignments": await av.list_assignments(db)}


@router.post("/admin/assignments", response_model=dict[str, Any], status_code=201)
async def admin_assignment_create(body: AssignmentBody, request: Request, tenant: Tenant = Depends(get_tenant),
                                  db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.create_assignment(db, tenant.id, body.model_dump(), request,
                                                       current_user_id(request), current_user_label()))


@router.delete("/admin/assignments/{assignment_id}", response_model=dict[str, Any])
async def admin_assignment_revoke(assignment_id: uuid.UUID, request: Request, tenant: Tenant = Depends(get_tenant),
                                  db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.revoke_assignment(db, tenant.id, assignment_id, request))


class DueBody(Strict):
    due_at: Optional[datetime] = None
    due_days: Optional[int] = Field(default=None, ge=1, le=730)


@router.patch("/admin/assignments/{assignment_id}", response_model=dict[str, Any])
async def admin_assignment_update(assignment_id: uuid.UUID, body: DueBody, request: Request,
                                  tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                                  _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.update_assignment(db, tenant.id, assignment_id, body.model_dump(), request))


@router.get("/admin/matrix", response_model=dict[str, Any])
async def admin_matrix(role: Optional[str] = Query(None), status: Optional[str] = Query(None),
                       course: Optional[str] = Query(None), q: Optional[str] = Query(None, max_length=100),
                       tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                       _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    return await av.matrix(db, role=role, status=status, course=course, q=q)


@router.get("/admin/matrix.csv")
async def admin_matrix_csv(role: Optional[str] = Query(None), status: Optional[str] = Query(None),
                           course: Optional[str] = Query(None), q: Optional[str] = Query(None, max_length=100),
                           tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                           _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    body = av.matrix_csv(await av.matrix(db, role=role, status=status, course=course, q=q))
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="meridian-academy-matrix.csv"'})


@router.get("/admin/users/{user_id}/attempts", response_model=dict[str, Any])
async def admin_user_attempts(user_id: uuid.UUID, tenant: Tenant = Depends(get_tenant),
                              db: AsyncSession = Depends(get_db), _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.user_attempts(db, user_id))


@router.get("/admin/attempts/{attempt_id}", response_model=dict[str, Any])
async def admin_attempt(attempt_id: uuid.UUID, tenant: Tenant = Depends(get_tenant),
                        db: AsyncSession = Depends(get_db), _r: str = Depends(require_any_permission("manage_training", "view_audit"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.admin_attempt(db, attempt_id))


@router.post("/admin/reminders", response_model=dict[str, Any])
async def admin_reminders(body: ReminderBody, request: Request, tenant: Tenant = Depends(get_tenant),
                          db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.send_reminders(db, tenant.id, body.model_dump(), request))


@router.post("/admin/enrollments/{enrollment_id}/unlock", response_model=dict[str, Any])
async def admin_unlock(enrollment_id: uuid.UUID, request: Request, tenant: Tenant = Depends(get_tenant),
                       db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: av.unlock(db, tenant.id, enrollment_id, request))


@router.post("/admin/certificates/{cert_id}/revoke", response_model=dict[str, Any])
async def admin_revoke(cert_id: uuid.UUID, body: RevokeBody, request: Request, tenant: Tenant = Depends(get_tenant),
                       db: AsyncSession = Depends(get_db), _r: str = Depends(require_permission("manage_training"))):
    await set_rls(db, tenant.id)
    return await _run(db, lambda: ac.revoke_certificate(db, tenant.id, cert_id, body.reason, request,
                                                        current_user_id(request), current_user_label()))
