"""NXT Meridian Academy: read models and the learner/admin actions that are not assessment rules.

Builders for ``/me``, course detail, the admin matrix, attempts; video, transcript and task handlers; assignments,
reminders, unlock, verify. Raw SQL under the tenant's row-level security; nothing here commits."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import text

from api.services import academy as ac
from api.services.rbac import persona_for
from api.services.academy import AcademyError, audit, now

MEDIA = "/api/v1/docs/help-videos"
ROLE_LABELS = {
    "platform_admin": "Platform admin", "programme_lead": "Programme lead", "data_steward": "Data steward",
    "data_owner": "Data owner", "analyst": "Analyst", "sap_basis": "SAP Basis", "auditor": "Auditor", "viewer": "Viewer",
    "process_analyst": "Process analyst", "data_enhancer": "Data enhancer", "data_capturer": "Data capturer",
    "ai_reviewer": "AI reviewer",
}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def video_urls(video_key: Optional[str]) -> dict:
    k = video_key or ""
    return {"mp4": f"{MEDIA}/{k}.mp4", "poster": f"{MEDIA}/{k}.jpg", "captions": f"{MEDIA}/{k}.vtt"} if k else \
        {"mp4": None, "poster": None, "captions": None}


async def _certs(db, user_id) -> list[dict]:
    rows = (await db.execute(text(
        "SELECT x.id, x.kind, x.score_pct, x.serial, x.issued_at, x.expires_at, x.status, x.content, x.path_role, "
        "c.code AS code FROM academy_certificates x LEFT JOIN academy_courses c ON c.id = x.course_id "
        "WHERE x.user_id = :u ORDER BY x.issued_at DESC"), {"u": str(user_id)})).mappings().fetchall()
    return [{"id": str(r["id"]), "kind": r["kind"], "title": (r["content"] or {}).get("title"),
             "code": r["code"] or f"PATH-{r['path_role']}", "serial": r["serial"], "score_pct": r["score_pct"],
             "issued_at": r["issued_at"], "expires_at": r["expires_at"], "status": r["status"]} for r in rows]


async def me(db, tenant_id, user_id) -> dict:
    await ac.ensure_enrollments(db, tenant_id, user_id)
    role = persona_for(await _role(db, user_id))
    enrs = (await db.execute(text(
        "SELECT e.id, e.course_version_id, e.status, e.required, e.due_at, e.source, e.exam_fails, e.exam_locked_until, "
        "c.id AS cid, c.code, c.title, c.kind, v.version, v.questions_per_attempt FROM academy_enrollments e "
        "JOIN academy_courses c ON c.id = e.course_id JOIN academy_course_versions v ON v.id = e.course_version_id "
        "WHERE e.user_id = :u AND c.retired_at IS NULL ORDER BY c.sort, c.code"), {"u": str(user_id)})).mappings().fetchall()
    certs = await _certs(db, user_id)
    valid = {c["code"]: c for c in certs if c["status"] == "valid"}
    courses, t = [], now()
    for e in enrs:
        mods = await ac.module_rows(db, e["course_version_id"])
        prog = await ac.ensure_progress(db, tenant_id, user_id, e["id"], e["course_version_id"])
        st = ac.module_state(mods, prog)
        done = sum(1 for s in st if s["completed"])
        nxt = next(({"module_key": m["key"], "title": m["title"]} for m, s in zip(mods, st) if not s["completed"]), None)
        left = sum(m["duration_s"] for m, s in zip(mods, st) if not s["completed"]) // 60
        att = (await db.execute(text(
            "SELECT count(*), max(score_pct) FROM academy_attempts WHERE enrollment_id = :e AND kind = 'exam' "
            "AND status IN ('submitted','expired')"), {"e": str(e["id"])})).fetchone()
        locked_until = e["exam_locked_until"]
        courses.append({
            "code": e["code"], "title": e["title"], "kind": e["kind"], "version": e["version"], "required": e["required"],
            "source": e["source"], "status": e["status"], "due_at": e["due_at"],
            "overdue": bool(e["required"] and e["due_at"] and e["due_at"] < t and e["status"] != "passed"),
            "modules_total": len(mods), "modules_done": done, "minutes_left": left, "next": nxt,
            "exam": {"unlocked": done == len(mods) and bool(mods) and not (locked_until and locked_until > t),
                     "attempts": att[0], "best_score_pct": att[1], "retry_at": locked_until if locked_until and locked_until > t else None},
            "certificate": valid.get(e["code"])})
    have = {c["code"] for c in courses}
    el = (await db.execute(text(
        "SELECT c.code, c.title, (SELECT count(*) FROM academy_modules m WHERE m.course_version_id = v.id) AS n, "
        "(SELECT coalesce(sum(duration_s), 0) FROM academy_modules m WHERE m.course_version_id = v.id) AS s "
        "FROM academy_courses c JOIN LATERAL (SELECT id FROM academy_course_versions WHERE course_id = c.id "
        "ORDER BY version DESC LIMIT 1) v ON true WHERE c.kind = 'elective' AND c.retired_at IS NULL ORDER BY c.sort"))).fetchall()
    req = [c for c in courses if c["required"]]
    pc = next((c for c in certs if c["kind"] == "path" and c["status"] == "valid"), None)
    return {"role": role, "path": {"role": role, "label": ROLE_LABELS.get(role, role), "required_total": len(req),
                                   "required_passed": sum(1 for c in req if c["status"] == "passed"),
                                   "certificate_id": pc["id"] if pc else None},
            "courses": courses,
            "electives": [{"code": r[0], "title": r[1], "modules_total": r[2], "minutes": int(r[3]) // 60}
                          for r in el if r[0] not in have],
            "certificates": certs}


async def _role(db, user_id) -> str:
    return (await db.execute(text("SELECT role FROM users WHERE id = :u"), {"u": str(user_id)})).scalar() or "viewer"


async def course_detail(db, tenant_id, user_id, code: str) -> dict:
    await ac.ensure_enrollments(db, tenant_id, user_id)
    enr = await ac.get_enrollment(db, user_id, code)
    if not enr:
        raise AcademyError(404, "not_enrolled")
    mods = await ac.module_rows(db, enr["course_version_id"])
    prog = await ac.ensure_progress(db, tenant_id, user_id, enr["id"], enr["course_version_id"])
    st = ac.module_state(mods, prog)
    t = now()
    attempts = (await db.execute(text(
        "SELECT id, attempt_no, started_at, submitted_at, score_pct, passed, status FROM academy_attempts "
        "WHERE enrollment_id = :e AND kind = 'exam' ORDER BY started_at DESC"), {"e": str(enr["id"])})).mappings().fetchall()
    locked = enr["exam_locked_until"]
    return {
        "code": enr["code"], "title": enr["title"], "summary": enr["summary"], "version": enr["version"],
        "pass_mark": enr["pass_mark"], "questions_per_attempt": enr["questions_per_attempt"],
        "time_limit_min": enr["time_limit_min"], "status": enr["status"],
        "modules": [{"key": m["key"], "position": m["position"], "title": m["title"], "objectives": m["objectives"],
                     "duration_s": m["duration_s"], "video": video_urls(m["video_key"]), "transcript_md": m["transcript_md"],
                     "chapters": [{"t": c["t"], "label": c.get("title") or c.get("label", "")} for c in (m["task"] or {}).get("chapters", [])],
                     "task": {"kind": (m["task"] or {}).get("kind"), "instruction": (m["task"] or {}).get("instruction"),
                              "target": (m["task"] or {}).get("target"), "practice": (m["task"] or {}).get("practice")},
                     "progress": s} for m, s in zip(mods, st)],
        "exam": {"unlocked": bool(mods) and all(s["completed"] for s in st) and not (locked and locked > t),
                 "attempts": [{"id": str(a["id"]), "attempt_no": a["attempt_no"], "started_at": a["started_at"],
                               "submitted_at": a["submitted_at"], "score_pct": a["score_pct"], "passed": a["passed"],
                               "status": a["status"]} for a in attempts],
                 "retry_at": locked if locked and locked > t else None}}


async def enrol_self(db, tenant_id, user_id, code: str, request) -> dict:
    c = (await db.execute(text(
        "SELECT c.id, c.title, v.id FROM academy_courses c JOIN LATERAL (SELECT id FROM academy_course_versions "
        "WHERE course_id = c.id ORDER BY version DESC LIMIT 1) v ON true WHERE c.code = :c AND c.retired_at IS NULL"),
        {"c": code})).fetchone()
    if not c:
        raise AcademyError(404, "course_not_found")
    r = (await db.execute(text(
        "INSERT INTO academy_enrollments (tenant_id, user_id, course_id, course_version_id, source, required) "
        "VALUES (:t, :u, :c, :v, 'self', false) ON CONFLICT ON CONSTRAINT uq_academy_enrollments DO NOTHING RETURNING id"),
        {"t": str(tenant_id), "u": str(user_id), "c": str(c[0]), "v": str(c[2])})).fetchone()
    if r:
        await audit(db, tenant_id, request, "academy.enrol", "academy_enrollment", r[0], None, {"course": code, "source": "self"})
    return {"code": code, "enrolled": True, "created": bool(r)}


# --------------------------------------------------------------------------------------------- module progress

async def video_progress(db, tenant_id, user_id, module_key: str, watched_s: int, ended: bool) -> dict:
    enr, mod, prog, _ = await ac.open_module(db, tenant_id, user_id, module_key)
    w = min(max(int(watched_s), 0), mod["duration_s"])
    if ended:
        w = max(w, int(ac.VIDEO_DONE_RATIO * mod["duration_s"]) + (1 if mod["duration_s"] else 0))
        w = min(w, mod["duration_s"])
    await db.execute(text(
        "UPDATE academy_module_progress SET video_watched_s = GREATEST(video_watched_s, :w), "
        "video_done_at = CASE WHEN video_done_at IS NULL AND GREATEST(video_watched_s, :w) >= :need THEN now() ELSE video_done_at END "
        "WHERE id = :i"), {"w": w, "need": ac.VIDEO_DONE_RATIO * mod["duration_s"], "i": str(prog["id"])})
    await ac.settle_module(db, enr["id"], enr["course_version_id"], module_key)
    row = (await db.execute(text("SELECT video_watched_s, video_done_at FROM academy_module_progress WHERE id = :i"),
                            {"i": str(prog["id"])})).fetchone()
    return {"video_watched_s": row[0], "video_done": row[1] is not None}


async def transcript_read(db, tenant_id, user_id, module_key: str) -> dict:
    enr, mod, prog, _ = await ac.open_module(db, tenant_id, user_id, module_key)
    if not (mod["transcript_md"] or "").strip():
        raise AcademyError(409, "no_transcript")
    await db.execute(text(
        "UPDATE academy_module_progress SET video_done_at = COALESCE(video_done_at, now()), "
        "task_evidence = task_evidence || CAST('{\"video_done_via\": \"transcript\"}' AS jsonb) WHERE id = :i"),
        {"i": str(prog["id"])})
    await ac.settle_module(db, enr["id"], enr["course_version_id"], module_key)
    return {"video_done": True}


async def task_open(db, tenant_id, user_id, module_key: str) -> dict:
    enr, mod, prog, _ = await ac.open_module(db, tenant_id, user_id, module_key)
    await db.execute(text("UPDATE academy_module_progress SET task_opened_at = COALESCE(task_opened_at, now()) WHERE id = :i"),
                     {"i": str(prog["id"])})
    await ac.settle_module(db, enr["id"], enr["course_version_id"], module_key)
    t = mod["task"] or {}
    return {"kind": t.get("kind"), "instruction": t.get("instruction"), "target": t.get("target"), "practice": t.get("practice")}


async def task_check(db, tenant_id, user_id, module_key: str, evidence: dict) -> dict:
    enr, mod, prog, _ = await ac.open_module(db, tenant_id, user_id, module_key)
    task = mod["task"] or {}
    seen = False
    if task.get("kind") == "audit":
        seen = bool((await db.execute(text(
            "SELECT 1 FROM audit_log WHERE actor_user_id = :u AND action = :a AND created_at > :s LIMIT 1"),
            {"u": str(user_id), "a": (task.get("match") or {}).get("action") or "", "s": prog["task_opened_at"] or now()})).fetchone())
    ok, reason = ac.check_task(task, evidence, audit_seen=seen)
    att = await ac._insert_attempt(db, tenant_id, user_id, enr, "task", module_key, [], {}, None)
    await db.execute(text(
        "UPDATE academy_attempts SET status = 'submitted', submitted_at = now(), passed = :p, correct = :c, total = 1, "
        "score_pct = :s, answers = CAST(:a AS jsonb) WHERE id = :i"),
        {"p": ok, "c": int(ok), "s": 100 if ok else 0, "a": ac._j({"evidence": evidence, "reason": reason}), "i": str(att["id"])})
    if ok:
        await db.execute(text(
            "UPDATE academy_module_progress SET task_done_at = COALESCE(task_done_at, now()), "
            "task_evidence = task_evidence || CAST(:ev AS jsonb) WHERE id = :i"),
            {"ev": ac._j({"task": evidence}), "i": str(prog["id"])})
        await ac.settle_module(db, enr["id"], enr["course_version_id"], module_key)
    return {"done": ok, **({"reason": reason} if reason else {})}


# --------------------------------------------------------------------------------------------- verify

async def verify(db, serial: str, tenant_id) -> dict:
    """Public facts only: never email, role, attempts or user id. Unknown serial raises 404 (no enumeration hint)."""
    r = (await db.execute(text(
        "SELECT x.serial, x.status, x.issued_at, x.expires_at, x.content, x.score_pct, t.name AS tenant "
        "FROM academy_certificates x JOIN tenants t ON t.id = x.tenant_id WHERE x.serial = :s AND x.tenant_id = :t"),
        {"s": serial.strip().upper(), "t": str(tenant_id)})).mappings().fetchone()
    if not r:
        raise AcademyError(404, "certificate_not_found")
    c = r["content"] or {}
    status = "expired" if r["status"] == "valid" and r["expires_at"] and r["expires_at"] <= now() else r["status"]
    return {"valid": status == "valid", "status": status, "serial": r["serial"], "learner": c.get("learner"),
            "title": c.get("title"), "code": c.get("code"), "version": c.get("version"), "score_pct": r["score_pct"],
            "issued_at": r["issued_at"], "expires_at": r["expires_at"], "tenant": r["tenant"]}


async def certificate_for_pdf(db, cert_id, tenant_id) -> Optional[dict]:
    r = (await db.execute(text(
        "SELECT x.id, x.user_id, x.serial, x.score_pct, x.content, x.content_sha256, x.expires_at, x.report_file_id, "
        "t.name AS tenant FROM academy_certificates x JOIN tenants t ON t.id = x.tenant_id WHERE x.id = :i AND x.tenant_id = :t"),
        {"i": str(cert_id), "t": str(tenant_id)})).mappings().fetchone()
    return dict(r) if r else None


def certificate_pdf_context(c: dict, base_url: str) -> dict:
    ct = c["content"] or {}
    return {"title": f"Certificate {c['serial']}", "serial": c["serial"], "learner": ct.get("learner"),
            "course_title": ct.get("title"), "code": ct.get("code"), "version": ct.get("version"),
            "score_pct": c.get("score_pct", ct.get("score_pct")), "issued": ct.get("issued"),
            "valid_until": ct.get("valid_until"), "tenant": c["tenant"], "sha12": c["content_sha256"][:12],
            "verify_url": f"{base_url}/certificate/{c['serial']}"}


# --------------------------------------------------------------------------------------------- admin

async def catalogue(db) -> list[dict]:
    rows = (await db.execute(text(
        "SELECT c.code, c.title, c.kind, c.summary, c.retired_at, v.version, v.pass_mark, v.questions_per_attempt, "
        "v.time_limit_min, v.published_at, (SELECT count(*) FROM academy_modules m WHERE m.course_version_id = v.id) AS modules, "
        "(SELECT count(*) FROM academy_questions q WHERE q.course_version_id = v.id AND q.pool = 'exam') AS exam_questions "
        "FROM academy_courses c LEFT JOIN LATERAL (SELECT * FROM academy_course_versions WHERE course_id = c.id "
        "ORDER BY version DESC LIMIT 1) v ON true ORDER BY c.sort, c.code"))).mappings().fetchall()
    mods: dict[str, list[dict]] = {}
    for m in (await db.execute(text(
            "SELECT c.code, m.position, m.title, 'lesson' AS kind FROM academy_modules m JOIN academy_course_versions v ON v.id = m.course_version_id "
            "JOIN academy_courses c ON c.id = v.course_id WHERE v.version = (SELECT max(version) FROM academy_course_versions "
            "WHERE course_id = c.id) ORDER BY c.code, m.position"))).mappings().fetchall():
        mods.setdefault(m["code"], []).append({"position": m["position"], "title": m["title"], "kind": m["kind"]})
    stats = {r["code"]: dict(r) for r in (await db.execute(text(
        "SELECT c.code, count(*) AS enrolled, count(*) FILTER (WHERE e.status = 'completed') AS completed "
        "FROM academy_enrollments e JOIN academy_courses c ON c.id = e.course_id GROUP BY c.code"))).mappings().fetchall()}
    return [{**dict(r), "module_list": mods.get(r["code"], []),
             "stats": {"enrolled": stats.get(r["code"], {}).get("enrolled", 0),
                       "completed": stats.get(r["code"], {}).get("completed", 0)}} for r in rows]


async def list_assignments(db) -> list[dict]:
    rows = (await db.execute(text(
        "SELECT a.id, c.code, a.target_kind, a.role_key, a.user_id, a.required, a.due_at, a.due_days, a.created_by_label, "
        "a.created_at, a.revoked_at FROM academy_assignments a JOIN academy_courses c ON c.id = a.course_id "
        "ORDER BY a.created_at DESC"))).mappings().fetchall()
    return [{**dict(r), "id": str(r["id"]), "user_id": str(r["user_id"]) if r["user_id"] else None} for r in rows]


async def _affected_users(db, kind: str, role_key, user_id) -> list[str]:
    if kind == "user":
        return [str(user_id)]
    from api.services.rbac import PERSONA_ALIAS
    keys = [role_key] + ([PERSONA_ALIAS[role_key]] if role_key in PERSONA_ALIAS else [])
    return [str(r[0]) for r in (await db.execute(text(
        "SELECT id FROM users WHERE is_active AND role = ANY(CAST(:k AS text[]))"), {"k": keys})).fetchall()]


async def create_assignment(db, tenant_id, body: dict, request, actor_id: Optional[str], actor_label: str) -> dict:
    c = (await db.execute(text("SELECT id FROM academy_courses WHERE code = :c AND retired_at IS NULL"),
                          {"c": body["course_code"]})).fetchone()
    if not c:
        raise AcademyError(404, "course_not_found")
    kind = body["target_kind"]
    if kind == "role" and not body.get("role_key"):
        raise AcademyError(422, "role_key_required")
    if kind == "user":
        if not body.get("user_id"):
            raise AcademyError(422, "user_id_required")
        if not (await db.execute(text("SELECT 1 FROM users WHERE id = :u"), {"u": str(body["user_id"])})).fetchone():
            raise AcademyError(404, "user_not_found")
    aid = (await db.execute(text(
        "INSERT INTO academy_assignments (tenant_id, course_id, target_kind, role_key, user_id, required, due_at, due_days, "
        "created_by, created_by_label) VALUES (:t, :c, :k, :r, :u, :rq, :d, :dd, :cb, :cl) RETURNING id"),
        {"t": str(tenant_id), "c": str(c[0]), "k": kind, "r": body.get("role_key") if kind == "role" else None,
         "u": str(body["user_id"]) if kind == "user" else None, "rq": body["required"], "d": body.get("due_at"),
         "dd": body.get("due_days"), "cb": actor_id, "cl": actor_label})).scalar()
    users = await _affected_users(db, kind, body.get("role_key"), body.get("user_id"))
    for u in users:
        await ac.ensure_enrollments(db, tenant_id, u)
    await audit(db, tenant_id, request, "academy.assignment.create", "academy_assignment", aid, None,
                {"course": body["course_code"], "target": kind, "role": body.get("role_key"), "required": body["required"],
                 "users": len(users)})
    return {"id": str(aid), "users_affected": len(users)}


async def revoke_assignment(db, tenant_id, assignment_id, request) -> dict:
    r = (await db.execute(text(
        "UPDATE academy_assignments SET revoked_at = now() WHERE id = :i AND revoked_at IS NULL "
        "RETURNING target_kind, role_key, user_id"), {"i": str(assignment_id)})).fetchone()
    if not r:
        raise AcademyError(404, "assignment_not_found")
    users = await _affected_users(db, r[0], r[1], r[2])
    for u in users:
        await ac.ensure_enrollments(db, tenant_id, u)
    await audit(db, tenant_id, request, "academy.assignment.revoke", "academy_assignment", assignment_id, None,
                {"users": len(users)})
    return {"id": str(assignment_id), "revoked": True, "users_affected": len(users)}


async def update_assignment(db, tenant_id, assignment_id, body: dict, request) -> dict:
    """Set or clear the due date of an open assignment and re-apply it to the people it covers."""
    r = (await db.execute(text(
        "UPDATE academy_assignments SET due_at = :d, due_days = :dd WHERE id = :i AND revoked_at IS NULL "
        "RETURNING target_kind, role_key, user_id"),
        {"i": str(assignment_id), "d": body.get("due_at"), "dd": body.get("due_days")})).fetchone()
    if not r:
        raise AcademyError(404, "assignment_not_found")
    users = await _affected_users(db, r[0], r[1], r[2])
    for u in users:
        await ac.ensure_enrollments(db, tenant_id, u)
    await audit(db, tenant_id, request, "academy.assignment.update", "academy_assignment", assignment_id, None,
                {"due_at": str(body.get("due_at")), "due_days": body.get("due_days"), "users": len(users)})
    return {"id": str(assignment_id), "users_affected": len(users)}


async def matrix(db, *, role: Optional[str] = None, status: Optional[str] = None, course: Optional[str] = None,
                 q: Optional[str] = None) -> dict:
    courses = [dict(r) for r in (await db.execute(text(
        "SELECT DISTINCT c.code, c.title, c.kind, c.sort FROM academy_enrollments e JOIN academy_courses c ON c.id = e.course_id "
        "WHERE e.required ORDER BY c.sort, c.code"))).mappings().fetchall()]
    codes = [c["code"] for c in courses if not course or c["code"] == course]
    users = (await db.execute(text(
        "SELECT id, name, email, role FROM users WHERE is_active AND (CAST(:r AS text) IS NULL OR role = :r) "
        "AND (CAST(:q AS text) IS NULL OR name ILIKE :ql OR email ILIKE :ql) ORDER BY name"),
        {"r": role, "q": q, "ql": f"%{q}%" if q else None})).mappings().fetchall()
    enrs: dict[str, dict] = {}
    for r in (await db.execute(text(
            "SELECT e.user_id, c.code, e.status, e.required, e.due_at, e.completed_at, e.last_activity_at, e.id, e.course_version_id, "
            "(SELECT count(*) FROM academy_attempts a WHERE a.enrollment_id = e.id AND a.kind = 'exam' AND a.status <> 'open') AS att, "
            "(SELECT max(score_pct) FROM academy_attempts a WHERE a.enrollment_id = e.id AND a.kind = 'exam' AND a.status <> 'open') AS best, "
            "(SELECT count(*) FROM academy_modules m WHERE m.course_version_id = e.course_version_id) AS mt, "
            "(SELECT count(*) FROM academy_module_progress p WHERE p.enrollment_id = e.id AND p.course_version_id = e.course_version_id "
            "AND p.completed_at IS NOT NULL) AS md FROM academy_enrollments e JOIN academy_courses c ON c.id = e.course_id "
            "WHERE e.required"))).mappings().fetchall():
        enrs.setdefault(str(r["user_id"]), {})[r["code"]] = r
    totals = {"users": 0, "required_cells": 0, "passed": 0, "in_progress": 0, "not_started": 0, "failed": 0, "overdue": 0,
              "fully_certified_users": 0}
    rows = []
    for u in users:
        mine, cells, last = enrs.get(str(u["id"]), {}), {}, None
        for code in codes:
            e = mine.get(code)
            if not e:
                continue
            s = ac.matrix_status(status=e["status"], required=e["required"], due_at=e["due_at"])
            cells[code] = {"status": s, "required": True, "score_pct": e["best"], "attempts": e["att"], "due_at": e["due_at"],
                           "completed_at": e["completed_at"], "modules_done": e["md"], "modules_total": e["mt"]}
            if e["last_activity_at"] and (not last or e["last_activity_at"] > last):
                last = e["last_activity_at"]
        if status and not any(c["status"] == status for c in cells.values()):
            continue
        if not cells and (course or status):
            continue
        rows.append({"user_id": str(u["id"]), "name": u["name"], "email": u["email"], "role": u["role"],
                     "role_label": ROLE_LABELS.get(u["role"], u["role"]), "last_activity_at": last,
                     "required_total": len(cells), "required_passed": sum(1 for c in cells.values() if c["status"] == "passed"),
                     "cells": cells})
        totals["users"] += 1
        for c in cells.values():
            totals["required_cells"] += 1
            totals[c["status"]] += 1
        if cells and all(c["status"] == "passed" for c in cells.values()):
            totals["fully_certified_users"] += 1
    return {"courses": [{k: c[k] for k in ("code", "title", "kind")} for c in courses if c["code"] in codes],
            "totals": totals, "rows": rows}


def matrix_csv(m: dict) -> str:
    from api.services.branded_xlsx import guard_formula_cell
    buf = io.StringIO()
    w = csv.writer(buf)
    codes = [c["code"] for c in m["courses"]]
    w.writerow(["Name", "Email", "Role", "Required passed", "Required total", "Last activity"] + codes)
    for r in m["rows"]:
        w.writerow([guard_formula_cell(x) if isinstance(x, str) else x for x in
                    [r["name"], r["email"], r["role_label"], r["required_passed"], r["required_total"],
                     _iso(r["last_activity_at"]) or ""]] + [r["cells"].get(c, {}).get("status", "") for c in codes])
    return buf.getvalue()


async def user_attempts(db, user_id) -> dict:
    u = (await db.execute(text("SELECT id, name, email, role FROM users WHERE id = :u"), {"u": str(user_id)})).mappings().fetchone()
    if not u:
        raise AcademyError(404, "user_not_found")
    enr = [dict(r) for r in (await db.execute(text(
        "SELECT c.code, e.status, e.required, e.due_at, e.exam_fails, e.exam_locked_until, e.id FROM academy_enrollments e "
        "JOIN academy_courses c ON c.id = e.course_id WHERE e.user_id = :u ORDER BY c.sort"), {"u": str(user_id)})).mappings().fetchall()]
    att = (await db.execute(text(
        "SELECT a.id, c.code AS course_code, a.kind, a.module_key, a.attempt_no, a.started_at, a.submitted_at, a.duration_s, "
        "a.score_pct, a.correct, a.total, a.passed, a.status FROM academy_attempts a JOIN academy_enrollments e ON e.id = a.enrollment_id "
        "JOIN academy_courses c ON c.id = e.course_id WHERE a.user_id = :u ORDER BY a.started_at DESC"), {"u": str(user_id)})).mappings().fetchall()
    return {"user": {**dict(u), "id": str(u["id"])}, "enrollments": [{**e, "id": str(e["id"])} for e in enr],
            "attempts": [{**dict(a), "id": str(a["id"])} for a in att], "certificates": await _certs(db, user_id)}


async def admin_attempt(db, attempt_id) -> dict:
    a = (await db.execute(text("SELECT * FROM academy_attempts WHERE id = :i"), {"i": str(attempt_id)})).mappings().fetchone()
    if not a:
        raise AcademyError(404, "attempt_not_found")
    qs = await ac.questions_by_keys(db, a["course_version_id"], a["question_ids"])
    given = a["answers"] or {}
    return {"id": str(a["id"]), "user_id": str(a["user_id"]), "kind": a["kind"], "module_key": a["module_key"],
            "attempt_no": a["attempt_no"], "status": a["status"], "score_pct": a["score_pct"], "passed": a["passed"],
            "started_at": a["started_at"], "submitted_at": a["submitted_at"], "duration_s": a["duration_s"],
            "questions": [{"key": q["key"], "kind": q["kind"], "prompt": q["prompt"], "options": q["options"],
                           "answer_given": given.get(q["key"]), "correct_answer": q["answer"],
                           "correct": ac.is_correct(q, given.get(q["key"])), "explanation": q["explanation"]} for q in qs]}


async def unlock(db, tenant_id, enrollment_id, request) -> dict:
    r = (await db.execute(text("UPDATE academy_enrollments SET exam_locked_until = NULL WHERE id = :i RETURNING user_id, exam_fails"),
                          {"i": str(enrollment_id)})).fetchone()
    if not r:
        raise AcademyError(404, "enrollment_not_found")
    await audit(db, tenant_id, request, "academy.exam.unlock", "academy_enrollment", enrollment_id, None, {"user_id": str(r[0])})
    return {"id": str(enrollment_id), "unlocked": True}


async def send_reminders(db, tenant_id, body: dict, request) -> dict:
    only = body["only"]
    rows = (await db.execute(text(
        "SELECT e.id, e.user_id, e.status, e.due_at, e.reminded_at, c.code, c.title FROM academy_enrollments e "
        "JOIN academy_courses c ON c.id = e.course_id WHERE e.required AND e.status <> 'passed' "
        "AND (CAST(:c AS text) IS NULL OR c.code = :c)"), {"c": body.get("course_code")})).mappings().fetchall()
    wanted = set(map(str, body.get("user_ids") or []))
    sent = skipped = 0
    t = now()
    for e in rows:
        if wanted and str(e["user_id"]) not in wanted:
            continue
        s = ac.matrix_status(status=e["status"], required=True, due_at=e["due_at"], at=t)
        if s != only:
            continue
        if e["reminded_at"] and e["reminded_at"] > t - timedelta(hours=24):
            skipped += 1
            continue
        await ac.notify(db, tenant_id, e["user_id"], "academy.reminder", f"Training reminder: {e['title']}",
                        "Please complete this required course.", f"/learn/{e['code']}")
        await db.execute(text("UPDATE academy_enrollments SET reminded_at = now() WHERE id = :i"), {"i": str(e["id"])})
        sent += 1
    await audit(db, tenant_id, request, "academy.reminder.send", "academy_enrollment", "bulk", None,
                {"only": only, "course": body.get("course_code"), "sent": sent, "skipped": skipped})
    return {"sent": sent, "skipped": skipped}
