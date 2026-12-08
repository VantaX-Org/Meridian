"""NXT Meridian Academy: enrollment sync, exam draw and scoring, cooldown, module completion, certificates.

The pure functions at the top (serial, cooldown, draw, scoring, key stripping, task checks) hold the assessment rules
of design-academy/ACADEMY-SPEC.md section 2 and run without a database. The async functions below them run raw SQL
under the tenant's row-level security (the caller has set ``app.tenant_id``) and never commit; the route commits.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
GRACE_S = 15
VIDEO_DONE_RATIO = 0.9
SUPERSEDE_GRACE_DAYS = 30
DEFAULT_DUE_DAYS = 30
CHECK_PASS_MARK = 100


class AcademyError(Exception):
    """A rule refusal; the route turns it into an HTTP error whose detail carries ``code`` and any extras."""

    def __init__(self, status: int, code: str, **extra: Any) -> None:
        super().__init__(code)
        self.status, self.code, self.extra = status, code, extra

    def detail(self) -> dict:
        return {"code": self.code, **{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in self.extra.items()}}


def now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------------------------- pure rules

def new_serial(year: Optional[int] = None) -> str:
    """MA-YYYY-XXXXX-XXXXX: ten Crockford base32 characters from the OS random source."""
    body = "".join(CROCKFORD[b & 31] for b in secrets.token_bytes(10))
    return f"MA-{year or now().year}-{body[:5]}-{body[5:]}"


SERIAL_RE = re.compile(r"^MA-\d{4}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}$")


def cooldown_for(fails: int) -> timedelta:
    """1 hour after the 1st and 2nd failed exam, 24 hours after the 3rd and every later one."""
    return timedelta(hours=1) if fails < 3 else timedelta(hours=24)


def add_months(start: datetime, months: int) -> datetime:
    y, m = divmod(start.month - 1 + months, 12)
    year, month = start.year + y, m + 1
    last = [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return start.replace(year=year, month=month, day=min(start.day, last))


def video_is_done(watched_s: int, duration_s: int) -> bool:
    return duration_s > 0 and watched_s >= VIDEO_DONE_RATIO * duration_s


def draw_questions(pool: list[dict], module_keys: list[str], n: int, previous: set[str] | None = None,
                   rng: random.Random | None = None) -> list[dict]:
    """Stratified draw: one question per module first, then fill at random; no repeats; prefer unseen ones."""
    rng = rng or random.SystemRandom()
    previous = previous or set()
    left = list(pool)
    rng.shuffle(left)
    left.sort(key=lambda q: q["key"] in previous)  # stable: unseen first, order inside each group is random
    picked: list[dict] = []
    for mk in module_keys:
        if len(picked) >= n:
            break
        hit = next((q for q in left if q["module_key"] == mk), None)
        if hit:
            picked.append(hit)
            left.remove(hit)
    picked += left[: max(0, n - len(picked))]
    rng.shuffle(picked)
    return picked


def shuffled_options(q: dict, rng: random.Random | None = None) -> list[str]:
    ids = [o["id"] for o in q["options"]]
    (rng or random.SystemRandom()).shuffle(ids)
    return ids


def public_question(q: dict, order: list[str]) -> dict:
    """What the learner may see before submit: prompt and options, never the answer or the explanation."""
    by_id = {o["id"]: o for o in q["options"]}
    return {"key": q["key"], "kind": q["kind"], "module_key": q["module_key"], "prompt": q["prompt"],
            "options": [{"id": i, "text": by_id[i]["text"]} for i in order if i in by_id]}


def is_correct(q: dict, given: Any) -> bool:
    want = list(q["answer"])
    got = [given] if isinstance(given, str) else list(given or [])
    if q["kind"] == "order":
        return got == want
    return len(set(got)) == len(got) and set(got) == set(want)  # single, scenario, multi: all of it or nothing


def score_attempt(questions: list[dict], answers: dict, pass_mark: int) -> dict:
    """Score a draw. ``questions`` carry module_key, kind, answer; returns the totals and the per-question verdicts."""
    results: list[dict] = []
    per_module: dict[str, dict] = {}
    for q in questions:
        ok = is_correct(q, answers.get(q["key"]))
        results.append({"key": q["key"], "correct": ok})
        m = per_module.setdefault(q["module_key"], {"module_key": q["module_key"], "correct": 0, "total": 0})
        m["total"] += 1
        m["correct"] += int(ok)
    correct, total = sum(r["correct"] for r in results), len(questions)
    pct = round(100 * correct / total) if total else 0
    return {"correct": correct, "total": total, "score_pct": pct, "passed": total > 0 and pct >= pass_mark,
            "results": results, "module_scores": list(per_module.values())}


def build_review(questions: list[dict], answers: dict, results: list[dict], passed: bool) -> list[dict]:
    """On a pass every question with the answer and explanation; on a fail only the wrong prompts, no answers."""
    verdict = {r["key"]: r["correct"] for r in results}
    out = []
    for q in questions:
        ok = verdict[q["key"]]
        if passed:
            out.append({"key": q["key"], "prompt": q["prompt"], "your_answer": _as_list(answers.get(q["key"])),
                        "correct": ok, "correct_answer": q["answer"], "explanation": q["explanation"]})
        elif not ok:
            out.append({"key": q["key"], "prompt": q["prompt"], "module_key": q["module_key"],
                        "your_answer": _as_list(answers.get(q["key"])), "correct": False})
    return out


def _as_list(v: Any) -> list:
    return [v] if isinstance(v, str) else list(v or [])


def check_task(task: dict, evidence: dict, *, audit_seen: bool = False) -> tuple[bool, Optional[str]]:
    """Validate a hands-on task by kind (spec 1.5): route (client evidence), audit (server looked), attest."""
    kind = task.get("kind")
    if kind == "route":
        match = task.get("match") or {}
        path = str((evidence or {}).get("path") or "")
        if not re.search(match.get("path") or "$^", path):
            return False, "path_mismatch"
        q = (evidence or {}).get("query") or {}
        if any(str(q.get(k)) != str(v) for k, v in (match.get("query") or {}).items()):
            return False, "query_mismatch"
        return True, None
    if kind == "audit":
        return (True, None) if audit_seen else (False, "action_not_seen")
    if kind == "attest":
        return (True, None) if (evidence or {}).get("attested") is True else (False, "not_attested")
    return False, "unknown_task_kind"


def canonical_sha256(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def matrix_status(*, status: str, required: bool, due_at: Optional[datetime], at: Optional[datetime] = None) -> str:
    """Matrix cell status, first match wins: passed, overdue, failed, in_progress, not_started."""
    if status == "passed":
        return "passed"
    if required and due_at is not None and due_at < (at or now()):
        return "overdue"
    return status if status in ("failed", "in_progress") else "not_started"


# --------------------------------------------------------------------------------------------- database

def _j(v: Any) -> str:
    return json.dumps(v)


async def audit(db: AsyncSession, tenant_id, request, action: str, entity_type: str, entity_id: Any,
                before: Optional[dict] = None, after: Optional[dict] = None) -> None:
    from api.services.rbac import write_audit
    await write_audit(db, tenant_id, request, action, entity_type, str(entity_id), before, after)


async def notify(db: AsyncSession, tenant_id, user_id, type_: str, title: str, body: str, link: str) -> None:
    await db.execute(text(
        "INSERT INTO notifications (tenant_id, user_id, type, title, body, link, is_read, created_at) "
        "VALUES (:t, :u, :ty, :ti, :b, :l, false, now())"),
        {"t": str(tenant_id), "u": str(user_id), "ty": type_, "ti": title, "b": body, "l": link})


async def default_due_days(db: AsyncSession, tenant_id) -> int:
    from api.services.tenant_settings import get_setting
    v = await get_setting(db, tenant_id, "academy.default_due_days")
    return int(v) if isinstance(v, (int, float)) and v > 0 else DEFAULT_DUE_DAYS


async def lock(db: AsyncSession, key: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})


async def ensure_enrollments(db: AsyncSession, tenant_id, user_id) -> None:
    """Enrol the user in every course of the role's path and every live assignment, on the latest course version.

    Idempotent. ``required`` is true if any source says required; ``due_at`` is the earliest due date; ``due_days``
    count from the enrollment's ``created_at``. An enrollment is never deleted: a course that no source covers any
    more only loses ``required`` and its due date, and the progress stays."""
    from api.services.rbac import persona_for
    u = (await db.execute(text("SELECT role FROM users WHERE id = :u AND tenant_id = :t"),
                          {"u": str(user_id), "t": str(tenant_id)})).fetchone()
    if not u:
        return
    role = persona_for(u[0])
    days = await default_due_days(db, tenant_id)
    sources: dict[str, list[dict]] = {}
    for r in (await db.execute(text(
            "SELECT pc.course_id, pc.required FROM academy_path_courses pc JOIN academy_courses c ON c.id = pc.course_id "
            "WHERE pc.role_key = :r AND c.retired_at IS NULL"), {"r": role})).fetchall():
        sources.setdefault(str(r[0]), []).append({"src": "path", "required": r[1], "due_at": None, "due_days": days, "aid": None})
    for r in (await db.execute(text(
            "SELECT a.id, a.course_id, a.required, a.due_at, a.due_days FROM academy_assignments a "
            "JOIN academy_courses c ON c.id = a.course_id WHERE a.revoked_at IS NULL AND c.retired_at IS NULL AND "
            "((a.target_kind = 'role' AND a.role_key = :r) OR (a.target_kind = 'user' AND a.user_id = :u))"),
            {"r": role, "u": str(user_id)})).fetchall():
        sources.setdefault(str(r[1]), []).append({"src": "assignment", "required": r[2], "due_at": r[3],
                                                  "due_days": r[4] if r[4] is not None else days, "aid": str(r[0])})
    existing = {str(r[0]): r[1] for r in (await db.execute(text(
        "SELECT course_id, created_at FROM academy_enrollments WHERE user_id = :u"), {"u": str(user_id)})).fetchall()}
    for cid, srcs in sources.items():
        created = existing.get(cid) or now()
        dues = [s["due_at"] or created + timedelta(days=s["due_days"]) for s in srcs if s["required"]]
        path = next((s for s in srcs if s["src"] == "path"), None)
        asg = next((s for s in srcs if s["src"] == "assignment"), None)
        await db.execute(text(
            "INSERT INTO academy_enrollments (tenant_id, user_id, course_id, course_version_id, source, assignment_id, "
            "required, due_at, created_at) SELECT :t, :u, :c, v.id, :s, :a, :rq, :d, :cr FROM academy_course_versions v "
            "WHERE v.course_id = :c ORDER BY v.version DESC LIMIT 1 "
            "ON CONFLICT ON CONSTRAINT uq_academy_enrollments DO UPDATE SET required = EXCLUDED.required, "
            "due_at = EXCLUDED.due_at, assignment_id = COALESCE(EXCLUDED.assignment_id, academy_enrollments.assignment_id)"),
            {"t": str(tenant_id), "u": str(user_id), "c": cid, "s": "path" if path else "assignment",
             "a": asg["aid"] if asg else None, "rq": any(s["required"] for s in srcs),
             "d": min(dues) if dues else None, "cr": created})
    await db.execute(text(
        "UPDATE academy_enrollments SET required = false, due_at = NULL WHERE user_id = :u AND required "
        "AND NOT (course_id = ANY(CAST(:ids AS uuid[])))"),
        {"u": str(user_id), "ids": list(sources)})


async def get_enrollment(db: AsyncSession, user_id, code: str) -> Optional[dict]:
    r = (await db.execute(text(
        "SELECT e.id, e.course_id, e.course_version_id, e.status, e.required, e.due_at, e.exam_fails, e.exam_locked_until, "
        "e.source, c.code, c.title, c.summary, c.kind, v.version, v.pass_mark, v.questions_per_attempt, v.time_limit_min, "
        "v.validity_months FROM academy_enrollments e JOIN academy_courses c ON c.id = e.course_id "
        "JOIN academy_course_versions v ON v.id = e.course_version_id WHERE e.user_id = :u AND c.code = :c"),
        {"u": str(user_id), "c": code})).mappings().fetchone()
    return dict(r) if r else None


async def module_rows(db: AsyncSession, version_id) -> list[dict]:
    return [dict(r) for r in (await db.execute(text(
        "SELECT key, position, title, objectives, video_key, duration_s, transcript_md, task, legacy_video "
        "FROM academy_modules WHERE course_version_id = :v ORDER BY position"), {"v": str(version_id)})).mappings().fetchall()]


async def ensure_progress(db: AsyncSession, tenant_id, user_id, enrollment_id, version_id) -> dict[str, dict]:
    """One progress row per module. A new row is credited from ``preferences.tours_done`` when the module's
    ``legacy_video`` lesson is done: video done, nothing else, stamped ``video_done_via: tours_done``."""
    mods = await module_rows(db, version_id)
    have = {r["module_key"] for r in (await db.execute(text(
        "SELECT module_key FROM academy_module_progress WHERE enrollment_id = :e AND course_version_id = :v"),
        {"e": str(enrollment_id), "v": str(version_id)})).mappings().fetchall()}
    if len(have) < len(mods):
        prefs = (await db.execute(text("SELECT preferences FROM users WHERE id = :u"), {"u": str(user_id)})).scalar() or {}
        done, when = set(prefs.get("tours_done") or []), prefs.get("tours_done_at") or {}
        for m in mods:
            if m["key"] in have:
                continue
            credited = bool(m["legacy_video"]) and m["legacy_video"] in done
            at = _parse_ts(when.get(m["legacy_video"])) if credited else None
            await db.execute(text(
                "INSERT INTO academy_module_progress (tenant_id, enrollment_id, user_id, course_version_id, module_key, "
                "video_watched_s, video_done_at, task_evidence) VALUES (:t, :e, :u, :v, :k, :w, :d, CAST(:ev AS jsonb)) "
                "ON CONFLICT ON CONSTRAINT uq_academy_module_progress DO NOTHING"),
                {"t": str(tenant_id), "e": str(enrollment_id), "u": str(user_id), "v": str(version_id), "k": m["key"],
                 "w": m["duration_s"] if credited else 0, "d": (at or now()) if credited else None,
                 "ev": _j({"video_done_via": "tours_done"}) if credited else None})
    return {r["module_key"]: dict(r) for r in (await db.execute(text(
        "SELECT * FROM academy_module_progress WHERE enrollment_id = :e AND course_version_id = :v"),
        {"e": str(enrollment_id), "v": str(version_id)})).mappings().fetchall()}


def _parse_ts(v: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def module_state(mods: list[dict], progress: dict[str, dict]) -> list[dict]:
    """Per module: done flags and ``locked`` (a module opens when every earlier one is complete)."""
    out, prev_ok = [], True
    for m in mods:
        p = progress.get(m["key"]) or {}
        complete = bool(p.get("completed_at"))
        out.append({"video_watched_s": p.get("video_watched_s") or 0, "video_done": bool(p.get("video_done_at")),
                    "task_done": bool(p.get("task_done_at")), "check_passed": bool(p.get("check_passed_at")),
                    "completed": complete, "locked": not prev_ok})
        prev_ok = prev_ok and complete
    return out


async def settle_module(db: AsyncSession, enrollment_id, version_id, module_key: str) -> None:
    await db.execute(text(
        "UPDATE academy_module_progress SET completed_at = COALESCE(completed_at, now()) WHERE enrollment_id = :e "
        "AND course_version_id = :v AND module_key = :k AND video_done_at IS NOT NULL AND task_done_at IS NOT NULL "
        "AND check_passed_at IS NOT NULL"), {"e": str(enrollment_id), "v": str(version_id), "k": module_key})
    await db.execute(text(
        "UPDATE academy_enrollments SET last_activity_at = now(), started_at = COALESCE(started_at, now()), "
        "status = CASE WHEN status = 'not_started' THEN 'in_progress' ELSE status END WHERE id = :e"),
        {"e": str(enrollment_id)})


async def open_module(db: AsyncSession, tenant_id, user_id, module_key: str) -> tuple[dict, dict, dict, dict]:
    """(enrollment, module, progress row, state) of the module for this user, on their enrolled version; 404 if none."""
    r = (await db.execute(text(
        "SELECT e.id FROM academy_enrollments e JOIN academy_modules m ON m.course_version_id = e.course_version_id "
        "WHERE e.user_id = :u AND m.key = :k"), {"u": str(user_id), "k": module_key})).fetchone()
    if not r:
        raise AcademyError(404, "module_not_found")
    enr = (await db.execute(text(
        "SELECT e.id, e.course_id, e.course_version_id, e.status, e.exam_fails, e.exam_locked_until, c.code FROM "
        "academy_enrollments e JOIN academy_courses c ON c.id = e.course_id WHERE e.id = :e"), {"e": str(r[0])})).mappings().fetchone()
    assert enr is not None
    mods = await module_rows(db, enr["course_version_id"])
    progress = await ensure_progress(db, tenant_id, user_id, enr["id"], enr["course_version_id"])
    states = module_state(mods, progress)
    i = next(i for i, m in enumerate(mods) if m["key"] == module_key)
    if states[i]["locked"]:
        raise AcademyError(409, "module_locked")
    return dict(enr), mods[i], progress[module_key], states[i]


async def questions_by_keys(db: AsyncSession, version_id, keys: list[str]) -> list[dict]:
    rows = {r["key"]: dict(r) for r in (await db.execute(text(
        "SELECT key, module_key, pool, kind, prompt, options, answer, explanation FROM academy_questions "
        "WHERE course_version_id = :v AND key = ANY(:k)"), {"v": str(version_id), "k": keys})).mappings().fetchall()}
    return [rows[k] for k in keys if k in rows]


async def _next_attempt_no(db: AsyncSession, enrollment_id, kind: str, module_key: Optional[str]) -> int:
    return 1 + int((await db.execute(text(
        "SELECT count(*) FROM academy_attempts WHERE enrollment_id = :e AND kind = :k AND module_key IS NOT DISTINCT FROM CAST(:m AS text)"),
        {"e": str(enrollment_id), "k": kind, "m": module_key})).scalar() or 0)


def attempt_payload(att: dict, questions: list[dict], pass_mark: int) -> dict:
    order = att["option_order"] or {}
    by_key = {q["key"]: q for q in questions}
    return {"attempt_id": str(att["id"]), "kind": att["kind"], "attempt_no": att["attempt_no"],
            "started_at": att["started_at"], "expires_at": att["expires_at"], "pass_mark": pass_mark,
            "answers": att["answers"] or {},
            "questions": [public_question(by_key[k], order.get(k) or [o["id"] for o in by_key[k]["options"]])
                          for k in att["question_ids"] if k in by_key]}


async def start_check(db: AsyncSession, tenant_id, user_id, module_key: str) -> dict:
    enr, mod, prog, _ = await open_module(db, tenant_id, user_id, module_key)
    if not prog["video_done_at"]:
        raise AcademyError(409, "video_not_done")
    pool = await _pool(db, enr["course_version_id"], "check", module_key)
    picked = draw_questions(pool, [module_key], 3)
    if len(picked) < 3:
        raise AcademyError(409, "check_pool_too_small")
    order = {q["key"]: shuffled_options(q) for q in picked}
    att = await _insert_attempt(db, tenant_id, user_id, enr, "check", module_key, [q["key"] for q in picked], order, None)
    return attempt_payload(att, picked, CHECK_PASS_MARK)


async def _pool(db: AsyncSession, version_id, pool: str, module_key: Optional[str] = None) -> list[dict]:
    rows = (await db.execute(text(
        "SELECT key, module_key, pool, kind, prompt, options, answer, explanation FROM academy_questions "
        "WHERE course_version_id = :v AND pool = :p AND (CAST(:m AS text) IS NULL OR module_key = :m)"),
        {"v": str(version_id), "p": pool, "m": module_key})).mappings().fetchall()
    return [dict(r) for r in rows]


async def _insert_attempt(db, tenant_id, user_id, enr: dict, kind: str, module_key, keys, order, expires_at) -> dict:
    no = await _next_attempt_no(db, enr["id"], kind, module_key)
    row = (await db.execute(text(
        "INSERT INTO academy_attempts (tenant_id, user_id, enrollment_id, course_version_id, kind, module_key, attempt_no, "
        "expires_at, question_ids, option_order) VALUES (:t, :u, :e, :v, :k, :m, :n, :x, CAST(:q AS jsonb), CAST(:o AS jsonb)) "
        "RETURNING *"), {"t": str(tenant_id), "u": str(user_id), "e": str(enr["id"]), "v": str(enr["course_version_id"]),
                         "k": kind, "m": module_key, "n": no, "x": expires_at, "q": _j(keys), "o": _j(order)})).mappings().fetchone()
    return dict(row)


async def start_exam(db: AsyncSession, tenant_id, user_id, code: str, request) -> dict:
    enr = await get_enrollment(db, user_id, code)
    if not enr:
        raise AcademyError(404, "not_enrolled")
    await lock(db, f"academy:{enr['id']}")
    open_att = (await db.execute(text(
        "SELECT * FROM academy_attempts WHERE enrollment_id = :e AND kind = 'exam' AND status = 'open'"),
        {"e": str(enr["id"])})).mappings().fetchone()
    if open_att:
        att = dict(open_att)
        if now() <= att["expires_at"] + timedelta(seconds=GRACE_S):
            qs = await questions_by_keys(db, enr["course_version_id"], att["question_ids"])
            return attempt_payload(att, qs, enr["pass_mark"])
        await finish_exam(db, tenant_id, enr, att, {}, request, late=True)
        enr = await get_enrollment(db, user_id, code)
    assert enr is not None
    mods = await module_rows(db, enr["course_version_id"])
    progress = await ensure_progress(db, tenant_id, user_id, enr["id"], enr["course_version_id"])
    if not all(progress.get(m["key"], {}).get("completed_at") for m in mods):
        raise AcademyError(409, "modules_incomplete")
    if enr["exam_locked_until"] and enr["exam_locked_until"] > now():
        raise AcademyError(409, "cooldown", retry_at=enr["exam_locked_until"])
    pool = await _pool(db, enr["course_version_id"], "exam")
    prev = (await db.execute(text(
        "SELECT question_ids FROM academy_attempts WHERE enrollment_id = :e AND kind = 'exam' ORDER BY started_at DESC LIMIT 1"),
        {"e": str(enr["id"])})).scalar()
    picked = draw_questions(pool, [m["key"] for m in mods], min(enr["questions_per_attempt"], len(pool)), set(prev or []))
    if not picked:
        raise AcademyError(409, "exam_pool_empty")
    order = {q["key"]: shuffled_options(q) for q in picked}
    att = await _insert_attempt(db, tenant_id, user_id, enr, "exam", None, [q["key"] for q in picked], order,
                                now() + timedelta(minutes=enr["time_limit_min"]))
    await db.execute(text("UPDATE academy_enrollments SET status = CASE WHEN status IN ('not_started','failed','expired') "
                          "THEN 'in_progress' ELSE status END, started_at = COALESCE(started_at, now()), "
                          "last_activity_at = now() WHERE id = :e"), {"e": str(enr["id"])})
    await audit(db, tenant_id, request, "academy.exam.start", "academy_attempt", att["id"], None,
                {"course": code, "attempt_no": att["attempt_no"]})
    return attempt_payload(att, picked, enr["pass_mark"])


async def autosave(db: AsyncSession, user_id, attempt_id, answers: dict) -> None:
    att = await own_attempt(db, user_id, attempt_id)
    if att["status"] != "open" or (att["expires_at"] and now() > att["expires_at"] + timedelta(seconds=GRACE_S)):
        raise AcademyError(409, "attempt_closed")
    allowed = set(att["question_ids"])
    clean = {k: v for k, v in answers.items() if k in allowed}
    await db.execute(text("UPDATE academy_attempts SET answers = answers || CAST(:a AS jsonb) WHERE id = :i"),
                     {"a": _j(clean), "i": str(attempt_id)})


async def own_attempt(db: AsyncSession, user_id, attempt_id) -> dict:
    r = (await db.execute(text("SELECT * FROM academy_attempts WHERE id = :i AND user_id = :u"),
                          {"i": str(attempt_id), "u": str(user_id)})).mappings().fetchone()
    if not r:
        raise AcademyError(404, "attempt_not_found")
    return dict(r)


async def submit_attempt(db: AsyncSession, tenant_id, user_id, attempt_id, answers: dict, request) -> dict:
    att = await own_attempt(db, user_id, attempt_id)
    enr = (await db.execute(text(
        "SELECT e.id, e.course_id, e.course_version_id, e.exam_fails, c.code FROM academy_enrollments e "
        "JOIN academy_courses c ON c.id = e.course_id WHERE e.id = :e"), {"e": str(att["enrollment_id"])})).mappings().fetchone()
    assert enr is not None
    code = enr["code"]
    full = await get_enrollment(db, user_id, code)
    assert full is not None
    await lock(db, f"academy:{enr['id']}")
    att = await own_attempt(db, user_id, attempt_id)  # re-read under the lock
    if att["status"] != "open":
        return await result_payload(db, att, full)  # idempotent on a closed attempt
    qs = await questions_by_keys(db, att["course_version_id"], att["question_ids"])
    late = bool(att["expires_at"]) and now() > att["expires_at"] + timedelta(seconds=GRACE_S)
    if att["kind"] == "check":
        return await finish_check(db, tenant_id, full, att, qs, answers)
    return await finish_exam(db, tenant_id, full, att, answers, request, late=late)


async def finish_check(db, tenant_id, enr: dict, att: dict, qs: list[dict], answers: dict) -> dict:
    allowed = set(att["question_ids"])
    given = {k: v for k, v in answers.items() if k in allowed}
    sc = score_attempt(qs, given, CHECK_PASS_MARK)
    await _close_attempt(db, att, given, sc, "submitted")
    if sc["passed"]:
        await db.execute(text("UPDATE academy_module_progress SET check_passed_at = COALESCE(check_passed_at, now()) "
                              "WHERE enrollment_id = :e AND course_version_id = :v AND module_key = :k"),
                         {"e": str(enr["id"]), "v": str(att["course_version_id"]), "k": att["module_key"]})
        await settle_module(db, enr["id"], att["course_version_id"], att["module_key"])
    out = _result(att, sc, qs, given, enr["pass_mark"] if enr else CHECK_PASS_MARK)
    out["pass_mark"] = CHECK_PASS_MARK
    return out


async def _close_attempt(db, att: dict, answers: dict, sc: dict, status: str) -> None:
    await db.execute(text(
        "UPDATE academy_attempts SET status = :s, submitted_at = now(), duration_s = GREATEST(0, EXTRACT(EPOCH FROM now() - started_at))::int, "
        "answers = CAST(:a AS jsonb), correct = :c, total = :t, score_pct = :p, module_scores = CAST(:m AS jsonb), passed = :ok WHERE id = :i"),
        {"s": status, "a": _j(answers), "c": sc["correct"], "t": sc["total"], "p": sc["score_pct"],
         "m": _j(sc["module_scores"]), "ok": sc["passed"], "i": str(att["id"])})


def _result(att: dict, sc: dict, qs: list[dict], answers: dict, pass_mark: int, **extra) -> dict:
    return {"attempt_id": str(att["id"]), "status": extra.pop("status", "submitted"), "passed": sc["passed"],
            "score_pct": sc["score_pct"], "correct": sc["correct"], "total": sc["total"], "pass_mark": pass_mark,
            "duration_s": extra.pop("duration_s", None), "module_scores": sc["module_scores"],
            "review": build_review(qs, answers, sc["results"], sc["passed"]), "retry_at": None,
            "certificate": None, "path_certificate": None, **extra}


async def finish_exam(db, tenant_id, enr: dict, att: dict, answers: dict, request, *, late: bool = False) -> dict:
    """Score an exam: on a late submit, from the answers already saved. Updates the enrollment, issues the course
    certificate and, when it completes the role's path, the path certificate; one audit row for the submit."""
    saved = att["answers"] or {}
    given = saved if late else {**saved, **{k: v for k, v in answers.items() if k in set(att["question_ids"])}}
    qs = await questions_by_keys(db, att["course_version_id"], att["question_ids"])
    sc = score_attempt(qs, given, enr["pass_mark"])
    await _close_attempt(db, att, given, sc, "expired" if late else "submitted")
    out = _result(att, sc, qs, given, enr["pass_mark"], status="expired" if late else "submitted")
    user_id = att["user_id"]
    if sc["passed"]:
        await db.execute(text("UPDATE academy_enrollments SET status = 'passed', completed_at = now(), last_activity_at = now(), "
                              "exam_locked_until = NULL WHERE id = :e"), {"e": str(enr["id"])})
        cert = await issue_course_certificate(db, tenant_id, user_id, enr, sc["score_pct"], att["id"], request)
        out["certificate"] = {"id": cert["id"], "serial": cert["serial"], "expires_at": cert["expires_at"]}
        pc = await maybe_issue_path_certificate(db, tenant_id, user_id, request)
        out["path_certificate"] = pc
    else:
        fails = enr["exam_fails"] + 1
        until = now() + cooldown_for(fails)
        await db.execute(text("UPDATE academy_enrollments SET status = 'failed', exam_fails = :f, exam_locked_until = :u, "
                              "last_activity_at = now() WHERE id = :e"), {"f": fails, "u": until, "e": str(enr["id"])})
        out["retry_at"] = until
    await audit(db, tenant_id, request, "academy.exam.submit", "academy_attempt", att["id"], None,
                {"course": enr["code"], "score_pct": sc["score_pct"], "passed": sc["passed"], "late": late})
    return out


async def result_payload(db, att: dict, enr: Optional[dict]) -> dict:
    """The stored result of a closed attempt, or the open attempt with its answers hidden."""
    qs = await questions_by_keys(db, att["course_version_id"], att["question_ids"])
    if att["status"] == "open":
        return attempt_payload(att, qs, enr["pass_mark"] if enr else CHECK_PASS_MARK)
    sc = {"passed": bool(att["passed"]), "score_pct": att["score_pct"] or 0, "correct": att["correct"] or 0,
          "total": att["total"] or 0, "module_scores": att["module_scores"] or [],
          "results": [{"key": q["key"], "correct": is_correct(q, (att["answers"] or {}).get(q["key"]))} for q in qs]}
    out = _result(att, sc, qs, att["answers"] or {}, enr["pass_mark"] if enr else CHECK_PASS_MARK,
                  status=att["status"], duration_s=att["duration_s"])
    if att["kind"] == "exam" and not sc["passed"] and enr:
        out["retry_at"] = enr["exam_locked_until"]
    if att["kind"] == "exam" and sc["passed"]:
        c = (await db.execute(text("SELECT id, serial, expires_at FROM academy_certificates WHERE attempt_id = :a"),
                              {"a": str(att["id"])})).mappings().fetchone()
        out["certificate"] = {"id": str(c["id"]), "serial": c["serial"], "expires_at": c["expires_at"]} if c else None
    return out


async def _tenant_name(db, tenant_id) -> str:
    return (await db.execute(text("SELECT name FROM tenants WHERE id = :t"), {"t": str(tenant_id)})).scalar() or "your organisation"


async def _insert_certificate(db, tenant_id, user_id, *, kind: str, course_id, version_id, path_role, attempt_id,
                              score_pct: int, content: dict, expires_at: datetime) -> dict:
    sha = canonical_sha256(content)
    for _ in range(5):  # the serial is unique; a collision is a 1 in 2^50 event, retry anyway
        serial = new_serial()
        content["serial"] = serial
        sha = canonical_sha256(content)
        row = (await db.execute(text(
            "INSERT INTO academy_certificates (tenant_id, user_id, user_label, kind, course_id, course_version_id, path_role, "
            "attempt_id, score_pct, serial, content, content_sha256, expires_at) VALUES (:t, :u, :l, :k, :c, :v, :p, :a, :s, "
            ":sr, CAST(:ct AS jsonb), :h, :x) ON CONFLICT (serial) DO NOTHING RETURNING id, serial, expires_at"),
            {"t": str(tenant_id), "u": str(user_id), "l": content["learner"], "k": kind, "c": course_id, "v": version_id,
             "p": path_role, "a": attempt_id, "s": score_pct, "sr": serial, "ct": _j(content), "h": sha, "x": expires_at})).mappings().fetchone()
        if row:
            return {"id": str(row["id"]), "serial": row["serial"], "expires_at": row["expires_at"]}
    raise AcademyError(500, "serial_collision")


async def issue_course_certificate(db, tenant_id, user_id, enr: dict, score_pct: int, attempt_id, request) -> dict:
    u = (await db.execute(text("SELECT name FROM users WHERE id = :u"), {"u": str(user_id)})).scalar() or "Learner"
    issued = now()
    until = add_months(issued, enr["validity_months"])
    tname = await _tenant_name(db, tenant_id)
    content = {"learner": u, "title": enr["title"], "code": enr["code"], "version": enr["version"],
               "issued": issued.date().isoformat(), "valid_until": until.date().isoformat(), "score_pct": score_pct,
               "issuer": f"Issued by NXT Meridian Academy for {tname}"}
    cert = await _insert_certificate(db, tenant_id, user_id, kind="course", course_id=str(enr["course_id"]),
                                     version_id=str(enr["course_version_id"]), path_role=None, attempt_id=str(attempt_id),
                                     score_pct=score_pct, content=content, expires_at=until)
    await audit(db, tenant_id, request, "academy.certificate.issue", "academy_certificate", cert["id"], None,
                {"serial": cert["serial"], "course": enr["code"]})
    await notify(db, tenant_id, user_id, "academy.certificate", f"Certificate issued: {enr['title']}",
                 f"You passed with {score_pct} percent. Serial {cert['serial']}.", f"/learn/{enr['code']}")
    return cert


async def maybe_issue_path_certificate(db, tenant_id, user_id, request) -> Optional[dict]:
    """Issue the path certificate once every required course of the role's path holds a valid certificate."""
    from api.services.rbac import persona_for
    role = persona_for((await db.execute(text("SELECT role FROM users WHERE id = :u"), {"u": str(user_id)})).scalar() or "viewer")
    req = (await db.execute(text(
        "SELECT pc.course_id, c.code, c.title FROM academy_path_courses pc JOIN academy_courses c ON c.id = pc.course_id "
        "WHERE pc.role_key = :r AND pc.required AND c.retired_at IS NULL ORDER BY pc.position"), {"r": role})).mappings().fetchall()
    if not req:
        return None
    certs = (await db.execute(text(
        "SELECT course_id, max(score_pct) AS s FROM academy_certificates WHERE user_id = :u AND kind = 'course' "
        "AND status = 'valid' AND expires_at > now() GROUP BY course_id"), {"u": str(user_id)})).mappings().fetchall()
    scores = {str(c["course_id"]): c["s"] for c in certs}
    if not all(str(r["course_id"]) in scores for r in req):
        return None
    if (await db.execute(text("SELECT 1 FROM academy_certificates WHERE user_id = :u AND kind = 'path' AND path_role = :r "
                              "AND status = 'valid' AND expires_at > now()"), {"u": str(user_id), "r": role})).fetchone():
        return None
    vals = [scores[str(r["course_id"])] for r in req]
    lowest, avg = min(vals), round(sum(vals) / len(vals))
    u = (await db.execute(text("SELECT name FROM users WHERE id = :u"), {"u": str(user_id)})).scalar() or "Learner"
    issued = now()
    until = (await db.execute(text(
        "SELECT min(expires_at) FROM academy_certificates WHERE user_id = :u AND kind = 'course' AND status = 'valid' "
        "AND course_id = ANY(CAST(:ids AS uuid[]))"), {"u": str(user_id), "ids": [str(r["course_id"]) for r in req]})).scalar()
    tname = await _tenant_name(db, tenant_id)
    content = {"learner": u, "title": f"Role path: {role}", "code": f"PATH-{role}", "version": 1,
               "issued": issued.date().isoformat(), "valid_until": until.date().isoformat(), "score_pct": lowest,
               "score_average_pct": avg, "courses": [r["code"] for r in req],
               "issuer": f"Issued by NXT Meridian Academy for {tname}"}
    cert = await _insert_certificate(db, tenant_id, user_id, kind="path", course_id=None, version_id=None, path_role=role,
                                     attempt_id=None, score_pct=lowest, content=content, expires_at=until)
    await audit(db, tenant_id, request, "academy.certificate.issue", "academy_certificate", cert["id"], None,
                {"serial": cert["serial"], "path": role})
    await notify(db, tenant_id, user_id, "academy.certificate", "Role path complete",
                 f"Every required course of your path is certified. Serial {cert['serial']}.", "/learn")
    return cert


async def revoke_certificate(db, tenant_id, cert_id, reason: str, request, actor_id: Optional[str], actor_label: str) -> dict:
    if len((reason or "").strip()) < 10:
        raise AcademyError(422, "reason_too_short")
    row = (await db.execute(text("SELECT id, user_id, course_id, status, serial FROM academy_certificates WHERE id = :i"),
                            {"i": str(cert_id)})).mappings().fetchone()
    if not row:
        raise AcademyError(404, "certificate_not_found")
    if row["status"] == "revoked":
        raise AcademyError(409, "already_revoked")
    await db.execute(text("UPDATE academy_certificates SET status = 'revoked', revoked_at = now(), revoked_reason = :r, "
                          "revoked_by = :b, revoked_by_label = :l WHERE id = :i"),
                     {"r": reason.strip(), "b": actor_id, "l": actor_label, "i": str(cert_id)})
    if row["course_id"]:  # back to in progress with the exam locked until an admin unlocks it
        await db.execute(text("UPDATE academy_enrollments SET status = 'in_progress', completed_at = NULL, "
                              "exam_locked_until = now() + interval '100 years' WHERE user_id = :u AND course_id = :c"),
                         {"u": str(row["user_id"]), "c": str(row["course_id"])})
    await audit(db, tenant_id, request, "academy.certificate.revoke", "academy_certificate", cert_id,
                {"status": row["status"]}, {"status": "revoked", "reason": reason.strip()})
    await notify(db, tenant_id, row["user_id"], "academy.certificate", "Certificate revoked",
                 f"Certificate {row['serial']} was revoked: {reason.strip()}", "/learn")
    return {"id": str(cert_id), "status": "revoked"}
