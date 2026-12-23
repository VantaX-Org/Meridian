"""Blast radius tasks (docs/phase2/W3-process-spec.md section 14)."""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.worker")


@celery_app.task(name="workers.tasks.blast.assess", bind=True, soft_time_limit=600, time_limit=720)
def assess(self, tenant_id: str, subject_kind: str, subject_id: str) -> dict:
    """A large batch, assessed away from the request. Returns the stored assessment's id and level."""
    from api.config import settings
    from api.services import blast

    if not settings.process_evidence:
        return {"status": "disabled"}
    with Session(get_sync_engine()) as session:
        session.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant_id)})
        got = blast.subject_changes(session, str(tenant_id), subject_kind, subject_id)
        if got is None:
            return {"status": "not_found"}
        changes, sha = got
        a = blast.assess(session, str(tenant_id), subject_kind, subject_id, changes, content_sha256=sha)
        session.commit()
        return {"status": "done", "assessment_id": a["id"], "level": a["level"]}


@celery_app.task(name="workers.tasks.blast.expire_merge_requests", bind=True, soft_time_limit=300, time_limit=360)
def expire_merge_requests(self) -> dict:
    """Pending merge requests past their expiry become expired; their workflow instance is cancelled."""
    from api.config import settings
    from api.services import blast

    if not settings.process_evidence:
        return {"status": "disabled"}
    expired = 0
    with Session(get_sync_engine()) as session:
        # merge_requests is row level secured: walk the tenants that have a pending one past its date
        tenants = [r[0] for r in session.execute(text("SELECT id::text FROM tenants")).fetchall()]
        for tid in tenants:
            session.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
            n = blast.expire_merge_requests(session, tid)
            session.commit()
            expired += n
    return {"status": "done", "expired": expired}
