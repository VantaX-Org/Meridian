"""Academy daily job: expire certificates, warn before expiry, remind on due dates, close lapsed exam attempts.

Idempotent per day. Reminders only write notification rows (no mail), at most one per enrollment per 24 hours.
"""
import asyncio
import logging
import os
from types import SimpleNamespace

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from api.services import academy as ac
from db.tls import async_connect_args
from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.academy")

# due in 7 days, due today, then every 7 days overdue
_REMIND_OFFSETS = (7, 0)


def _async_url() -> str:
    url = os.getenv("DATABASE_URL") or os.getenv("DATABASE_URL_SYNC", "")
    if not url:
        raise RuntimeError("DATABASE_URL not configured")
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if "+asyncpg" not in url else url


def _job_request() -> SimpleNamespace:
    return SimpleNamespace(method="JOB", url=SimpleNamespace(path="/job/academy_daily"), state=SimpleNamespace(), headers={})


def reminder_due(days_to_due: int) -> bool:
    """True on the 7-day and due-day marks, then each 7 days overdue."""
    return days_to_due in _REMIND_OFFSETS or (days_to_due < 0 and days_to_due % 7 == 0)


async def run_tenant(db, tenant_id: str) -> dict:
    await db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
    out = {"expired": 0, "expiry_warned": 0, "reminded": 0, "attempts_closed": 0}
    # 1. certificates past expiry
    for c in (await db.execute(text(
            "SELECT c.id, c.user_id, c.course_id, co.code, co.title FROM academy_certificates c "
            "LEFT JOIN academy_courses co ON co.id = c.course_id WHERE c.status = 'valid' AND c.expires_at < now()"))).mappings().fetchall():
        await db.execute(text("UPDATE academy_certificates SET status = 'expired' WHERE id = :i"), {"i": str(c["id"])})
        if c["course_id"]:
            await db.execute(text("UPDATE academy_enrollments SET status = 'expired' WHERE user_id = :u AND course_id = :c "
                                  "AND status = 'passed'"), {"u": str(c["user_id"]), "c": str(c["course_id"])})
        await ac.notify(db, tenant_id, c["user_id"], "academy.expired", f"Certificate expired: {c['title'] or 'path'}",
                        "Retake the exam to renew it.", f"/learn/{c['code']}" if c["code"] else "/learn")
        out["expired"] += 1
    # 2. 30-day expiry warning, once per certificate (marker in content)
    for c in (await db.execute(text(
            "SELECT c.id, c.user_id, co.code, co.title FROM academy_certificates c LEFT JOIN academy_courses co ON co.id = c.course_id "
            "WHERE c.status = 'valid' AND c.expires_at BETWEEN now() AND now() + interval '30 days' "
            "AND NOT (c.content ? 'expiry_warned')"))).mappings().fetchall():
        await db.execute(text("UPDATE academy_certificates SET content = content || '{\"expiry_warned\": true}'::jsonb WHERE id = :i"),
                         {"i": str(c["id"])})
        await ac.notify(db, tenant_id, c["user_id"], "academy.expiring", f"Certificate expires soon: {c['title'] or 'path'}",
                        "Your certificate expires within 30 days.", f"/learn/{c['code']}" if c["code"] else "/learn")
        out["expiry_warned"] += 1
    # 3. due-date reminders
    for e in (await db.execute(text(
            "SELECT e.id, e.user_id, co.code, co.title, (e.due_at::date - current_date) AS d FROM academy_enrollments e "
            "JOIN academy_courses co ON co.id = e.course_id WHERE e.required AND e.status NOT IN ('passed','expired') "
            "AND e.due_at IS NOT NULL AND (e.reminded_at IS NULL OR e.reminded_at < now() - interval '24 hours')"))).mappings().fetchall():
        if not reminder_due(e["d"]):
            continue
        late = e["d"] < 0
        await ac.notify(db, tenant_id, e["user_id"], "academy.reminder",
                        f"{'Overdue' if late else 'Due soon'}: {e['title']}", "Please complete this required course.", f"/learn/{e['code']}")
        await db.execute(text("UPDATE academy_enrollments SET reminded_at = now() WHERE id = :i"), {"i": str(e["id"])})
        out["reminded"] += 1
    # 4. open exam attempts past expiry plus grace: score from the saved answers
    for a in (await db.execute(text(
            "SELECT id, user_id FROM academy_attempts WHERE kind = 'exam' AND status = 'open' "
            f"AND expires_at < now() - interval '{ac.GRACE_S} seconds'"))).mappings().fetchall():
        await ac.submit_attempt(db, tenant_id, a["user_id"], a["id"], {}, _job_request())
        out["attempts_closed"] += 1
    return out


async def _run() -> dict:
    sync = get_sync_engine()
    with Session(sync) as s:
        tenant_ids = [str(r[0]) for r in s.execute(text("SELECT id FROM tenants"))]
    engine = create_async_engine(_async_url(), pool_pre_ping=True, connect_args=async_connect_args())
    maker = async_sessionmaker(engine, expire_on_commit=False)
    out = {}
    try:
        for tid in tenant_ids:
            try:
                async with maker() as db:
                    out[tid] = await run_tenant(db, tid)
                    await db.commit()
            except Exception:  # one tenant's failure never stops the others
                logger.exception("academy_daily failed for tenant %s", tid)
    finally:
        await engine.dispose()
    return out


@celery_app.task(name="workers.tasks.academy.academy_daily", soft_time_limit=540, time_limit=600)
def academy_daily() -> dict:
    return asyncio.run(_run())
