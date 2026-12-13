"""Academy catalogue loader: frontend/docs/academy/ JSON into the global academy_* tables.

The catalogue is global (English, no tenant). Loading a course version is idempotent: the same version with the
same content hash is a no-op, the same version with changed content is refused. A new MAJOR version supersedes every
valid certificate of the course (30 days of grace) and reopens the changed modules for each enrolled learner; a MINOR
version only adds the new content.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.services.academy import SUPERSEDE_GRACE_DAYS, notify
from api.services.tenant_settings import set_rls

CONTENT_DIR = Path(__file__).resolve().parents[2] / "frontend" / "docs" / "academy"


class SyncError(Exception):
    pass


def _read(root: Path, code: str) -> tuple[dict, dict, str]:
    cb = (root / "courses" / f"{code}.json").read_bytes()
    qb = (root / "questions" / f"{code}.json").read_bytes()
    return json.loads(cb), json.loads(qb), hashlib.sha256(cb + qb).hexdigest()


def validate_content(code: str, version: int, course: dict, qdoc: dict) -> None:
    """Reject content the engine cannot serve: unknown module, answer not among the options, thin check pool."""
    keys = [m["key"] for m in course["modules"]]
    if len(set(keys)) != len(keys):
        raise SyncError(f"{code}: duplicate module key")
    if qdoc.get("course") != code or qdoc.get("version") != version:
        raise SyncError(f"{code}: questions file names another course or version")
    seen: set[str] = set()
    checks = {k: 0 for k in keys}
    for q in qdoc["questions"]:
        if q["key"] in seen:
            raise SyncError(f"{code}: duplicate question key {q['key']}")
        seen.add(q["key"])
        if q["module"] not in checks:
            raise SyncError(f"{code}: question {q['key']} names unknown module {q['module']}")
        ids = [o["id"] for o in q["options"]]
        if not q["answer"] or any(a not in ids for a in q["answer"]):
            raise SyncError(f"{code}: question {q['key']} answer is not among its options")
        if q["kind"] == "single" and len(q["answer"]) != 1:
            raise SyncError(f"{code}: single question {q['key']} needs exactly one answer")
        if q["pool"] == "check":
            checks[q["module"]] += 1
    thin = [k for k, n in checks.items() if n < 3]
    if thin:
        raise SyncError(f"{code}: modules {thin} have fewer than 3 check questions")


async def sync_catalogue(db: AsyncSession, root: Path = CONTENT_DIR) -> dict:
    """Load the catalogue; caller commits. Returns what changed."""
    cat = json.loads((root / "catalogue.json").read_bytes())
    out: dict[str, Any] = {"courses": [], "paths": 0, "superseded": 0}
    for c in cat["courses"]:
        v = max(c["versions"], key=lambda x: x["version"])
        course, qdoc, sha = _read(root, c["code"])
        validate_content(c["code"], v["version"], course, qdoc)
        cid = (await db.execute(text(
            "INSERT INTO academy_courses (code, title, summary, kind, sort) VALUES (:c, :t, :s, :k, :o) "
            "ON CONFLICT ON CONSTRAINT uq_academy_courses_code DO UPDATE SET title = EXCLUDED.title, "
            "summary = EXCLUDED.summary, kind = EXCLUDED.kind, sort = EXCLUDED.sort RETURNING id"),
            {"c": c["code"], "t": c["title"], "s": c.get("summary", ""), "k": c["kind"], "o": c.get("sort", 0)})).scalar()
        have = (await db.execute(text(
            "SELECT id, content_sha256 FROM academy_course_versions WHERE course_id = :c AND version = :v"),
            {"c": str(cid), "v": v["version"]})).fetchone()
        if have:
            if have[1] != sha:
                raise SyncError(f"{c['code']} v{v['version']}: content changed without a new version number")
            continue
        vid = (await db.execute(text(
            "INSERT INTO academy_course_versions (course_id, version, change_kind, changed_modules, content_sha256, "
            "pass_mark, questions_per_attempt, time_limit_min, validity_months) VALUES (:c, :v, :k, CAST(:m AS jsonb), "
            ":h, :p, :q, :t, :y) RETURNING id"),
            {"c": str(cid), "v": v["version"], "k": v.get("change_kind", "major"), "m": json.dumps(v.get("changed_modules") or []),
             "h": sha, "p": v.get("pass_mark", 80), "q": v.get("questions_per_attempt", 15),
             "t": v.get("time_limit_min", 30), "y": v.get("validity_months", 24)})).scalar()
        for i, m in enumerate(course["modules"], 1):
            await db.execute(text(
                "INSERT INTO academy_modules (course_version_id, key, position, title, objectives, video_key, duration_s, "
                "transcript_md, task, legacy_video) VALUES (:v, :k, :p, :t, CAST(:o AS jsonb), :vk, :d, :tr, CAST(:ta AS jsonb), :lv)"),
                {"v": str(vid), "k": m["key"], "p": i, "t": m["title"], "o": json.dumps(m.get("objectives", [])),
                 "vk": m.get("video_key"), "d": m.get("duration_s", 0), "tr": m.get("transcript_md", ""),
                 "ta": json.dumps({**m["task"], "chapters": m.get("chapters", [])}), "lv": m.get("legacy_video")})
        for q in qdoc["questions"]:
            await db.execute(text(
                "INSERT INTO academy_questions (course_version_id, module_key, key, pool, kind, prompt, options, answer, explanation) "
                "VALUES (:v, :m, :k, :p, :kd, :pr, CAST(:o AS jsonb), CAST(:a AS jsonb), :e)"),
                {"v": str(vid), "m": q["module"], "k": q["key"], "p": q["pool"], "kd": q["kind"], "pr": q["prompt"],
                 "o": json.dumps(q["options"]), "a": json.dumps(q["answer"]), "e": q.get("explanation", "")})
        out["courses"].append({"code": c["code"], "version": v["version"], "change_kind": v.get("change_kind", "major")})
        prior = (await db.execute(text(
            "SELECT id FROM academy_course_versions WHERE course_id = :c AND version < :v ORDER BY version DESC LIMIT 1"),
            {"c": str(cid), "v": v["version"]})).scalar()
        if prior and v.get("change_kind", "major") == "major":
            out["superseded"] += await _apply_major(db, cid, prior, vid, v.get("changed_modules") or [], c["title"], c["code"])
    for role, rows in (cat.get("paths") or {}).items():
        await db.execute(text("DELETE FROM academy_path_courses WHERE role_key = :r"), {"r": role})
        for i, r in enumerate(rows, 1):
            await db.execute(text(
                "INSERT INTO academy_path_courses (role_key, course_id, required, position) "
                "SELECT :r, id, :q, :p FROM academy_courses WHERE code = :c"),
                {"r": role, "q": r.get("required", True), "p": i, "c": r["code"]})
            out["paths"] += 1
    return out


async def _apply_major(db: AsyncSession, course_id, old_vid, new_vid, changed: list[str], title: str, code: str) -> int:
    """Per tenant: supersede valid certificates (30 days of grace), move enrollments to the new version, carry the
    progress of unchanged modules over, reopen the changed ones and tell the learner."""
    n = 0
    for (tid,) in (await db.execute(text("SELECT id FROM tenants"))).fetchall():
        await set_rls(db, tid)
        users = [r[0] for r in (await db.execute(text(
            "UPDATE academy_certificates SET status = 'superseded', "
            "expires_at = LEAST(expires_at, now() + make_interval(days => :g)) "
            "WHERE course_id = :c AND status = 'valid' RETURNING user_id"), {"c": str(course_id), "g": SUPERSEDE_GRACE_DAYS})).fetchall()]
        n += len(users)
        for r in (await db.execute(text(
                "SELECT id, user_id, status FROM academy_enrollments WHERE course_id = :c"), {"c": str(course_id)})).fetchall():
            await db.execute(text(
                "INSERT INTO academy_module_progress (tenant_id, enrollment_id, user_id, course_version_id, module_key, "
                "video_watched_s, video_done_at, task_opened_at, task_done_at, task_evidence, check_passed_at, completed_at) "
                "SELECT tenant_id, enrollment_id, user_id, :nv, module_key, video_watched_s, video_done_at, task_opened_at, "
                "task_done_at, task_evidence, check_passed_at, completed_at FROM academy_module_progress "
                "WHERE enrollment_id = :e AND course_version_id = :ov AND NOT (module_key = ANY(CAST(:ch AS text[]))) "
                "ON CONFLICT ON CONSTRAINT uq_academy_module_progress DO NOTHING"),
                {"nv": str(new_vid), "ov": str(old_vid), "e": str(r[0]), "ch": changed})
            await db.execute(text(
                "UPDATE academy_enrollments SET course_version_id = :nv, completed_at = NULL, "
                "status = CASE WHEN status IN ('passed','expired','failed') THEN 'in_progress' ELSE status END, "
                "exam_fails = 0, exam_locked_until = NULL WHERE id = :e"), {"nv": str(new_vid), "e": str(r[0])})
            if r[2] in ("passed", "expired"):
                await notify(db, tid, r[1], "academy.version", f"Course updated: {title}",
                             f"{title} has a new major version. Your certificate stays valid for {SUPERSEDE_GRACE_DAYS} days; "
                             "finish the changed modules and pass the exam again to renew it.", f"/learn/{code}")
    return n
