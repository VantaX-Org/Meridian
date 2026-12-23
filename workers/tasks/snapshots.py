"""Snapshot tasks: verify one snapshot, and the nightly seal, compact and verify.

docs/phase2/W1-foundation-spec.md section 11. Both are idempotent and return ``{"status": "disabled"}`` at once when
MERIDIAN_SNAPSHOT_MANIFEST is off.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text

from workers.celery_app import celery_app

logger = logging.getLogger("meridian.snapshots")

BACKFILL_PER_NIGHT = 200  # versions sealed per tenant per night, newest first


def _enabled() -> bool:
    from api.config import settings
    return bool(settings.snapshot_manifest)


@celery_app.task(name="workers.tasks.snapshots.verify_snapshot", bind=True, soft_time_limit=3600, time_limit=3900)
def verify_snapshot(self, tenant_id: str, version_id: str, job_id: str | None = None) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from api.services import jobs, snapshot_store
    from workers.db import get_sync_engine, tenant_session

    try:
        with tenant_session(get_sync_engine(), tenant_id) as session:
            out = snapshot_store.verify(session, tenant_id, version_id)
    except Exception as e:  # noqa: BLE001
        if job_id:
            jobs.finish_job(tenant_id, job_id, "failed", error=type(e).__name__)
        raise
    if job_id:
        jobs.finish_job(tenant_id, job_id, "completed" if out.get("ok") else "failed", result=out,
                        error=None if out.get("ok") else out.get("status"))
    return out


def _due_compactions(session, tenant_id: str, days: int) -> list[tuple[str, str, str, str, str]]:
    """(manifest id, version id, table, kind, ...) of tombstones older than ``days`` still waiting for a rewrite."""
    return [tuple(r) for r in session.execute(text("""
        SELECT DISTINCT m.id::text, m.version_id::text, e.table_name, COALESCE(e.detail->>'kind', 'table'), ''
          FROM snapshot_events e JOIN snapshot_manifests m ON m.id = e.manifest_id
         WHERE e.tenant_id = CAST(:t AS uuid) AND e.event = 'tombstone' AND e.table_name IS NOT NULL
           AND e.created_at < now() - make_interval(days => :d)
           AND NOT EXISTS (SELECT 1 FROM snapshot_events p WHERE p.manifest_id = m.id AND p.event = 'purged')"""),
        {"t": tenant_id, "d": days}).fetchall()]


def _verify_queue(session, tenant_id: str) -> list[str]:
    """Version ids, the least recently verified first (never verified first of all). Purged ones are left out."""
    return [r[0] for r in session.execute(text("""
        SELECT m.version_id::text FROM snapshot_manifests m
         WHERE m.tenant_id = CAST(:t AS uuid)
           AND NOT EXISTS (SELECT 1 FROM snapshot_events p WHERE p.manifest_id = m.id AND p.event = 'purged')
         ORDER BY (SELECT max(e.created_at) FROM snapshot_events e
                    WHERE e.manifest_id = m.id AND e.event IN ('verified', 'verify_failed')) NULLS FIRST,
                  m.sealed_at"""), {"t": tenant_id})]


def nightly_for_tenant(session, tenant_id: str) -> dict[str, Any]:
    from api.config import settings
    from api.services import snapshot_store

    out: dict[str, Any] = {"sealed": 0, "compacted": 0, "verified": 0, "failed": 0}
    unsealed = [r[0] for r in session.execute(text("""
        SELECT v.id::text FROM analysis_versions v
         WHERE v.tenant_id = CAST(:t AS uuid) AND v.metadata->>'dataset_path' IS NOT NULL AND v.status <> 'failed'
           AND NOT EXISTS (SELECT 1 FROM snapshot_manifests m WHERE m.tenant_id = v.tenant_id AND m.version_id = v.id)
         ORDER BY v.run_at DESC LIMIT :n"""), {"t": tenant_id, "n": BACKFILL_PER_NIGHT})]
    for vid in unsealed:
        try:
            out["sealed"] += bool(snapshot_store.backfill(session, tenant_id, vid))
        except Exception as e:  # noqa: BLE001 - one unreadable version must not stop the rest
            session.rollback()
            logger.warning("snapshot back-fill of %s failed: %s", vid, type(e).__name__)
    if settings.snapshot_erasure_compact_days > 0:
        for mid, vid, table, kind, _ in _due_compactions(session, tenant_id, settings.snapshot_erasure_compact_days):
            try:
                if table in snapshot_store.pending_tombstones(session, tenant_id, vid, kind):
                    out["compacted"] += bool(snapshot_store.compact(session, tenant_id, mid, table, kind)["compacted"])
            except Exception as e:  # noqa: BLE001
                session.rollback()
                logger.warning("snapshot compaction of %s %s failed: %s", vid, table, type(e).__name__)
    budget = int(settings.snapshot_verify_gb_per_night) * (1 << 30)
    for vid in _verify_queue(session, tenant_id) if budget > 0 else []:
        if budget <= 0:
            break
        try:
            r = snapshot_store.verify(session, tenant_id, vid, byte_budget=budget)
        except Exception as e:  # noqa: BLE001
            session.rollback()
            logger.warning("snapshot verify of %s failed: %s", vid, type(e).__name__)
            continue
        budget -= int(r.get("bytes", 0))
        out["verified"] += 1
        out["failed"] += int(not r.get("ok"))
    return out


@celery_app.task(name="workers.tasks.snapshots.nightly", bind=True, soft_time_limit=14400, time_limit=15000)
def nightly(self) -> dict:
    if not _enabled():
        return {"status": "disabled"}
    from sqlalchemy.orm import Session

    from workers.db import get_sync_engine, tenant_session

    engine = get_sync_engine()
    with Session(engine) as s:
        tenant_ids = [str(r[0]) for r in s.execute(text("SELECT id FROM tenants")).fetchall()]
    total: dict[str, Any] = {"tenants": 0, "sealed": 0, "compacted": 0, "verified": 0, "failed": 0}
    for tid in tenant_ids:
        try:
            with tenant_session(engine, tid) as session:
                r = nightly_for_tenant(session, tid)
            total["tenants"] += 1
            for k in ("sealed", "compacted", "verified", "failed"):
                total[k] += r[k]
        except Exception:  # noqa: BLE001 - one tenant must not stop the others
            logger.exception("snapshot nightly failed for tenant %s", tid)
    return total
