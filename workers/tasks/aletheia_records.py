"""Celery task: send one run's records to Meridian's own Aletheia engine sidecar (self-hosted, on premise).

Every data object of the run is written, unless switched off in ALETHEIA_RECORD_SEND_OFF, as one JSON Lines file
per object in the tenant's own folder, read only by the tenant's own engine tenant (api/services/aletheia_records.py). Nothing goes to an external or vendor model. Best effort:
a failure here never touches the run.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.workers.aletheia_records")


def frame_rows(df, module: str) -> tuple[list[dict], list[str]]:
    """``df``'s rows as plain dicts (missing values as None) and each row's record key, built as the check engine
    builds it (the anchor table's DDIC key, ``MATNR=..|WERKS=..``)."""
    import pandas as pd

    from checks.base import record_keys
    from checks.frames import _graph
    from sap.ddic import get_dictionary

    anchor = _graph()[1].get(module) or ""
    keys = [f"{anchor}.{k}" for k in get_dictionary("s4hana").keys(anchor) if f"{anchor}.{k}" in df.columns] if anchor else []
    rows = df.astype(object).where(pd.notna(df), None).to_dict(orient="records")
    return rows, [str(k) for k in record_keys(df, keys).tolist()]


@celery_app.task(bind=True, name="workers.tasks.aletheia_records.send_records",
                 soft_time_limit=900, time_limit=960, acks_late=True)
def send_records(self, version_id: str, tenant_id: str, modules: list[str], parquet_path: str) -> dict:
    from api.services import aletheia_records as records
    from workers.dataset import load_module_frame

    records.tenant_folder(tenant_id)  # refuses a run without a tenant
    if not records.records_dir():
        return {"status": "skipped", "reason": "not_configured"}
    with get_sync_engine().connect() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant_id)})
        at = conn.execute(text("SELECT run_at FROM analysis_versions WHERE id = :v"), {"v": version_id}).scalar()
    run_at = at.isoformat() if at else None
    try:  # pre-0.0.858 flat files first, so the engine follows them even when nothing new is sent
        moved = records.migrate_legacy(str(tenant_id))
    except Exception:
        logger.warning("could not move the engine record files of tenant %s into its folder", tenant_id, exc_info=True)
        moved = 0
    out = []
    for module in modules:
        if not records.send_enabled(module):
            out.append({"module": module, "status": "skipped", "reason": "switched_off"})
            continue
        try:
            df = load_module_frame(parquet_path, module).head(records.max_records() + 1)
            rows, keys = frame_rows(df, module)
            out.append(records.write_run(str(tenant_id), version_id, module, rows, keys, run_at))
        except Exception:
            logger.exception("could not send %s records of run %s to the engine", module, version_id)
            out.append({"module": module, "status": "failed"})
    if moved or any(o.get("status") == "sent" for o in out):
        try:
            registered = records.register_engine_tenant(str(tenant_id))
        except Exception:
            logger.warning("engine tenant of %s not registered on its records folder (run %s)", tenant_id, version_id,
                           exc_info=True)
            registered = False
        else:
            if registered:
                logger.info("records of run %s sent to the engine sidecar (tenant registered)", version_id)
            else:
                logger.warning("engine did not accept the records folder of tenant %s (run %s); it reads the folder "
                               "once a later run registers it", tenant_id, version_id)
    return {"status": "done", "modules": out, "moved": moved}
