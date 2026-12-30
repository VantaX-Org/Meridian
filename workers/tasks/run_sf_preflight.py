"""SuccessFactors pre-flight on its own, before any extract: count and SF status of every entity set of the
tenant (sap/sf_preflight.py), stored per system as JSON in object storage. Counts and codes only."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.workers.sf_preflight")


def result_key(tenant_id: str, system_id: str) -> str:
    return f"sf-preflight/{tenant_id}/{system_id}.json"


@celery_app.task(bind=True, name="workers.tasks.run_sf_preflight.run_sf_preflight",
                 soft_time_limit=1500, time_limit=1560, acks_late=True, reject_on_worker_lost=True)
def run_sf_preflight(self, tenant_id: str, system_id: str) -> dict:
    """Probe every set, store the result (overwriting the last one: idempotent) and return its summary."""
    from api.config import settings
    from api.services.connectivity_manager import ConnectivityManager, connect_sap_system
    from api.services.storage import upload_file
    from sap.sf_preflight import summary

    with Session(get_sync_engine()) as session:
        session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
        manager = ConnectivityManager(session, tenant_id)
        system = manager._load_system(system_id)
        if system.system_type != "successfactors":
            return {"status": "skipped", "reason": f"{system.system_type} is not SuccessFactors"}
        params = manager._build_connection_params(system)
        try:
            conn = connect_sap_system("successfactors", params)
        finally:
            for k in ("password", "client_secret", "api_key"):
                params.pop(k, None)
        try:
            manager._sf_scope(conn, system_id)  # its overrides and its catalogue cache
            results = manager._sf_preflight(conn, force=True)  # run on its own: always a fresh probe
        finally:
            conn.close()
    out = {"system_id": system_id, "checked_at": datetime.now(timezone.utc).isoformat(),
           "summary": summary(results), "sets": results}
    upload_file(settings.minio_bucket_uploads, result_key(tenant_id, system_id),
                json.dumps(out).encode(), "application/json")
    logger.info("SF pre-flight of %s: %s", system_id, out["summary"])
    return {"status": "complete", "summary": out["summary"]}
