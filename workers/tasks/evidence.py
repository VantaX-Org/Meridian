"""Evidence pack tasks (docs/phase2/W4-programme-spec.md section 10)."""
from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine, tenant_session

logger = logging.getLogger("meridian.worker")


@celery_app.task(bind=True, name="workers.tasks.evidence.build_pack", soft_time_limit=1800, time_limit=2100)
def build_pack(self, tenant_id: str, export_id: str, edition: str, reconciliation_id: str | None = None) -> dict:
    """Build, sign and anchor one pack. Idempotent: a pack that exists is returned as it is. A failure is logged and
    returned, never raised, so a pack that cannot be built does not retry into a loop; it can be asked for again."""
    from api.config import settings
    from api.services import evidence

    if not settings.evidence_pack:
        return {"status": "disabled"}
    if edition not in ("handover", "landed") or (edition == "landed" and not reconciliation_id):
        return {"status": "failed", "error": "edition and reconciliation do not match"}
    with tenant_session(get_sync_engine(), tenant_id) as s:
        have = s.execute(text(
            "SELECT id FROM evidence_packs WHERE tenant_id = CAST(:t AS uuid) AND export_id = CAST(:e AS uuid) "
            "AND edition = :ed AND reconciliation_id IS NOT DISTINCT FROM CAST(:r AS uuid)"),
            {"t": str(tenant_id), "e": str(export_id), "ed": edition,
             "r": reconciliation_id if edition == "landed" else None}).scalar()
        if have:
            return {"status": "exists", "pack_id": str(have)}
        try:
            if edition == "handover":
                manifest, atts = evidence.build_handover(s, str(tenant_id), str(export_id))
            else:
                manifest, atts = evidence.build_landed(s, str(tenant_id), str(export_id), str(reconciliation_id))
            pack = evidence.seal(s, str(tenant_id), manifest, atts, None)
            s.commit()
        except Exception as e:  # noqa: BLE001
            s.rollback()
            logger.warning("evidence pack not built for export %s (%s): %s", export_id, edition, e, exc_info=True)
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"[:300]}
        return {"status": "built", "pack_id": pack["id"], "manifest_sha256": pack["manifest_sha256"]}


def _due(pack_id: str) -> bool:
    """A rotating tenth of the older packs each night, by the pack id and the day."""
    return int(pack_id.replace("-", "")[:8], 16) % 10 == date.today().toordinal() % 10


@celery_app.task(bind=True, name="workers.tasks.evidence.verify_nightly", soft_time_limit=1800, time_limit=2100)
def verify_nightly(self) -> dict:
    """Verify every pack of the last 30 days and a rotating tenth of older ones; a failure tells the tenant's
    administrators and is audited."""
    from api.config import settings
    from api.services import evidence
    from api.services.notifications import create_notification_sync
    from api.services.purge import write_audit_row

    if not settings.evidence_pack:
        return {"status": "disabled"}
    checked = failed = 0
    with get_sync_engine().connect() as c:
        tenants = [str(r[0]) for r in c.execute(text("SELECT id FROM tenants"))]
    for tid in tenants:
        with tenant_session(get_sync_engine(), tid) as s:
            rows = s.execute(text(
                "SELECT id::text, created_at > now() - interval '30 days' FROM evidence_packs "
                "WHERE tenant_id = CAST(:t AS uuid) ORDER BY created_at"), {"t": tid}).fetchall()
            cache: dict = {}
            bad = []
            for pid, recent in rows:
                if not (recent or _due(pid)):
                    continue
                try:
                    out = evidence.verify_pack(s, tid, pid, ledger_cache=cache)
                except Exception as e:  # noqa: BLE001 - an unreadable pack is a failed check
                    logger.warning("evidence pack %s could not be verified: %s", pid, type(e).__name__)
                    s.rollback()
                    out = {"ok": False, "checks": [{"name": "verify", "ok": False, "detail": type(e).__name__}]}
                s.commit()
                checked += 1
                if not out["ok"]:
                    failed += 1
                    bad.append((pid, [x["name"] for x in out["checks"] if not x["ok"]]))
            for pid, names in bad:
                write_audit_row(s, tid, None, "evidence.verify_failed", "evidence_pack", pid, {"checks": names})
            if bad:
                admins = [str(r[0]) for r in s.execute(text(
                    "SELECT id FROM users WHERE tenant_id = CAST(:t AS uuid) AND role = 'admin'"), {"t": tid})]
                for uid in admins:
                    create_notification_sync(
                        tid, uid, "evidence_verify_failed", "An evidence pack no longer verifies",
                        f"{len(bad)} signed evidence pack(s) failed tonight's verification. Open the load "
                        "file's evidence to see which check failed.", "/migration", s)
            s.commit()
    return {"status": "done", "checked": checked, "failed": failed}
