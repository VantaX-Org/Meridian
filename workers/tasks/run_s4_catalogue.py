"""Read the $metadata of every released OData service registered for an S/4HANA Cloud destination and store it
(api/services/s4_service_documents.refresh, migration 252). GET only: schema, never data."""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

from sap.s4_target_rules import is_s4_cloud
from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.workers.s4_catalogue")


@celery_app.task(bind=True, name="workers.tasks.run_s4_catalogue.run_s4_catalogue",
                 soft_time_limit=600, time_limit=660, acks_late=True, reject_on_worker_lost=True)
def run_s4_catalogue(self, tenant_id: str, system_id: str) -> dict:
    """Refresh the stored service documents (a document unchanged is kept: idempotent) and say per service."""
    from api.services.connectivity_manager import ConnectivityManager, connect_sap_system
    from api.services.s4_service_documents import refresh

    with Session(get_sync_engine()) as session:
        session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
        manager = ConnectivityManager(session, tenant_id)
        system = manager._load_system(system_id)
        if not is_s4_cloud(system.system_type):
            return {"status": "skipped", "reason": f"{system.system_type} is not S/4HANA Cloud or SAP BTP"}
        params = manager._build_connection_params(system)
        try:
            conn = connect_sap_system(system.system_type, params)
        finally:
            for k in ("password", "client_secret", "api_key"):
                params.pop(k, None)
        try:
            services = refresh(session, tenant_id, system_id, conn)
        finally:
            conn.close()
    logger.info("S/4HANA Cloud service documents of %s: %s", system_id, services)
    return {"status": "complete", "services": services}


@celery_app.task(bind=True, name="workers.tasks.run_s4_catalogue.run_s4_value_lists",
                 soft_time_limit=900, time_limit=960, acks_late=True, reject_on_worker_lost=True)
def run_s4_value_lists(self, tenant_id: str, system_id: str) -> dict:
    """Read the value-help collections the stored value_list target rules need (GET only) and keep them per service
    (api/services/s4_service_documents.read_values). Idempotent: a read replaces the last one."""
    from api.services.connectivity_manager import ConnectivityManager, connect_sap_system
    from api.services.s4_service_documents import read_values

    with Session(get_sync_engine()) as session:
        session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
        manager = ConnectivityManager(session, tenant_id)
        system = manager._load_system(system_id)
        if not is_s4_cloud(system.system_type):
            return {"status": "skipped", "reason": f"{system.system_type} is not S/4HANA Cloud or SAP BTP"}
        params = manager._build_connection_params(system)
        try:
            conn = connect_sap_system(system.system_type, params)
        finally:
            for k in ("password", "client_secret", "api_key"):
                params.pop(k, None)
        try:
            services = read_values(session, tenant_id, system_id, conn)
        finally:
            conn.close()
    logger.info("S/4HANA Cloud value lists of %s: %s", system_id, {k: v["read"] for k, v in services.items()})
    return {"status": "complete", "services": services}
