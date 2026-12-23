"""Post-analysis: money proven lost/held in transactions, attributed to findings. Deterministic."""
import json
import logging
from datetime import date

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine

logger = logging.getLogger("meridian.worker")

_UPSERT = text("""
    INSERT INTO proven_cost_results (tenant_id, version_id, metric, amount, currency, by_currency,
                                     documents, check_ids, items)
    VALUES (:t, :v, :metric, :amount, :currency, CAST(:by_currency AS jsonb), :documents, :check_ids,
            CAST(:items AS jsonb))
    ON CONFLICT (version_id, metric) DO UPDATE SET amount = EXCLUDED.amount, currency = EXCLUDED.currency,
        by_currency = EXCLUDED.by_currency, documents = EXCLUDED.documents, check_ids = EXCLUDED.check_ids,
        items = EXCLUDED.items, computed_at = now()
""")

_UPSERT_EXPOSURE = text("""
    INSERT INTO proven_cost_results (tenant_id, version_id, metric, amount, currency, by_currency,
                                     documents, check_ids, items, evidence_run_id)
    VALUES (:t, :v, :metric, :amount, :currency, CAST(:by_currency AS jsonb), :documents, :check_ids,
            CAST(:items AS jsonb), CAST(:run AS uuid))
    ON CONFLICT (version_id, metric) DO UPDATE SET amount = EXCLUDED.amount, currency = EXCLUDED.currency,
        by_currency = EXCLUDED.by_currency, documents = EXCLUDED.documents, check_ids = EXCLUDED.check_ids,
        items = EXCLUDED.items, evidence_run_id = EXCLUDED.evidence_run_id, computed_at = now()
""")


def compute_exposure(session: Session, version_id: str, tenant_id: str, system_id: str | None) -> dict[str, int]:
    """Exposure from open documents (docs/phase2/W3-process-spec.md section 12): the metrics whose kind the evidence
    snapshot read. Stale rows of a metric that can no longer be computed are removed, so no old amount stays."""
    import duckdb

    from api.config import settings
    from api.services import process_evidence as pe, proven_cost as pc

    if not settings.process_evidence or not system_id:
        return {}
    rows = pc.exposure(session, tenant_id, version_id, str(system_id))
    session.execute(text("DELETE FROM proven_cost_results WHERE version_id = :v AND tenant_id = :t "
                         "AND metric LIKE 'exposure\\_%' AND NOT (metric = ANY(:keep))"),
                    {"v": version_id, "t": tenant_id, "keep": [r["metric"] for r in rows]})
    if not rows:
        return {}
    run = pe.current(session, tenant_id, str(system_id))
    if run is None:
        return {}
    con = duckdb.connect()
    try:
        for r in rows:
            try:
                r["items"] = pc.exposure_items(con, session, run, r["metric"],
                                               pc.exposure_failing(session, tenant_id, version_id, r["metric"]))
            except Exception as e:  # noqa: BLE001 - the amount stays traceable through the document list endpoint
                logger.warning(f"compute_proven_cost {version_id}: exposure items of {r['metric']}: {type(e).__name__}")
    finally:
        con.close()
    session.execute(_UPSERT_EXPOSURE, [{
        "t": tenant_id, "v": version_id, "metric": r["metric"], "amount": r["amount"], "currency": r["currency"],
        "by_currency": json.dumps(r["by_currency"] or {}),
        "documents": r["documents"], "check_ids": r["check_ids"], "items": json.dumps(r["items"]),
        "run": r["evidence_run_id"]} for r in rows])
    return {r["metric"]: r["documents"] for r in rows}


@celery_app.task(bind=True, name="workers.tasks.compute_proven_cost.compute_proven_cost",
                 soft_time_limit=600, time_limit=660)
def compute_proven_cost(self, version_id: str, tenant_id: str, parquet_path: str) -> dict[str, int]:
    from api.services import proven_cost as pc
    from api.services.merge_explain import REVIEW_FLOOR
    from api.services.source_design import dictionary_for
    from sap.extraction_plan import PROVEN_COST_DATA
    from workers.dataset import load_dataset

    with Session(get_sync_engine()) as session:
        session.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant_id)})
        try:
            metadata = session.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"),
                                       {"v": version_id}).scalar() or {}
            system_id = metadata.get("system_id")
            try:
                frames, _, _, _ = load_dataset(parquet_path, dictionary_for(session, system_id), None,
                                               tables=set(PROVEN_COST_DATA))
            except ValueError as e:
                if not str(e).startswith("No table parquet files"):
                    raise
                logger.info(f"compute_proven_cost {version_id}: bundle has no transaction tables; nothing to cost")
                return {}
            failing: dict[str, set[str]] = {}
            # positional row:N keys can never be attributed; leave them in the DB
            for cid, key in session.execute(text(
                    "SELECT check_id, record_key FROM finding_records WHERE version_id = :v AND tenant_id = :t"
                    " AND record_key NOT LIKE 'row:%'"),
                    {"v": version_id, "t": tenant_id}):
                failing.setdefault(cid, set()).add(key)
            pairs = [(a, b) for a, b in session.execute(text("""
                SELECT candidate_a_key, candidate_b_key FROM match_scores
                WHERE tenant_id = :t AND domain = 'business_partner'
                  AND auto_action <> 'dismissed' AND total_score >= :floor"""),
                {"t": tenant_id, "floor": REVIEW_FLOOR})]
            rows = pc.compute(frames, date.today(), pc.vendor_clusters(pairs), failing)
            session.execute(_UPSERT, [{
                "t": tenant_id, "v": version_id, "metric": r["metric"], "amount": r["amount"],
                "currency": r["currency"], "by_currency": json.dumps(r["by_currency"]),
                "documents": r["documents"], "check_ids": r["check_ids"], "items": json.dumps(r["items"]),
            } for r in rows])
            done = {r["metric"]: r["documents"] for r in rows}
            try:
                with session.begin_nested():
                    done.update(compute_exposure(session, version_id, tenant_id, system_id))
            except Exception:  # noqa: BLE001 - exposure never costs the four proven metrics
                logger.exception(f"compute_proven_cost {version_id}: exposure failed")
            session.commit()
            return done
        except SoftTimeLimitExceeded:
            # a timeout is a failure, not an empty panel: log it and let Celery record FAILURE
            session.rollback()
            logger.error(f"compute_proven_cost {version_id}: soft time limit hit; no proven cost written")
            raise
        except Exception:
            session.rollback()
            logger.exception(f"compute_proven_cost {version_id}: failed")
            raise
