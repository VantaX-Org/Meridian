"""Celery beat schedule — 5-trigger pipeline.

Time zone: the Celery app runs in Africa/Johannesburg (workers/celery_app.py, timezone=...), so every crontab hour
and minute below is SAST (UTC+2, no DST), not UTC. Entry names such as "daily-analysis-02am" are historical keys and
are kept; the comment next to each crontab is the time it really fires, in SAST.

Triggers (SAST):
  1. daily_analysis    — 00:00 daily
  2. weekly_cleaning   — 01:00 Monday
  3. monthly_report    — 02:00 1st of month
  4. daily_digest      — 04:00 daily
  5. weekly_archive    — 22:00 Saturday

Also: board pack by email to the alert channels set to weekly (Monday 05:00 SAST) or
monthly (the 1st, 05:00 SAST) — workers/tasks/send_report_pack.py.
Scheduled reports (report_schedules, migration 089): every 15 minutes the due schedules are
generated, kept in the report history and delivered — workers/tasks/report_schedules.py.
"""

import gzip
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from celery.schedules import crontab
from croniter import croniter
from sqlalchemy import text
from sqlalchemy.orm import Session

from workers.celery_app import celery_app
from workers.db import get_sync_engine
import workers.tasks.send_report_pack  # noqa: F401 — registers the board pack beat tasks
import workers.tasks.report_schedules  # noqa: F401 — registers the scheduled report tasks
import workers.tasks.process_schedules  # noqa: F401 — registers the process discovery schedule tick
import workers.tasks.health_samples  # noqa: F401 — registers the 5-minute health sample (status page uptime)
import workers.tasks.learned_monitor_interim  # noqa: F401 — registers the 15-minute interim learned monitor

logger = logging.getLogger("meridian.scheduler")

SAST = timezone(timedelta(hours=2))

# The EWM flash is one customer's tool: it is not in the production images, and its task and beat entry exist only
# when this is set (and the code is present).
EWM_FLASH_ENABLED = os.getenv("EWM_FLASH_ENABLED", "").lower() in ("1", "true", "yes")
if EWM_FLASH_ENABLED:
    try:
        import workers.tasks.ewm_flash  # noqa: F401 — registers the daily EWM warehouse flash
    except ModuleNotFoundError:  # production images leave the tool out: run it from a source checkout instead
        logging.getLogger("meridian.scheduler").warning(
            "EWM_FLASH_ENABLED is set but the EWM flash is not in this image; its beat entry is skipped")
        EWM_FLASH_ENABLED = False


def _get_redis():
    import redis
    return redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))


def _get_tenants(session: Session) -> list[dict]:
    result = session.execute(text("SELECT id, name, licensed_modules, dqs_weights FROM tenants"))
    return [dict(r._mapping) for r in result.fetchall()]


def _set_rls(session: Session, tenant_id: str) -> None:
    session.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})


# ── Trigger 1: daily_analysis — 00:00 SAST ──────────────────────────────────


@celery_app.task(name="workers.scheduler.daily_analysis",
                 soft_time_limit=1800, time_limit=1860)
def daily_analysis():
    """Dashboard cache for each tenant's latest analysed run.

    AI batch quality is scored per sync batch in run_sync (compute_sync_quality vs the
    profile baseline, written to sync_runs), not here.

    Does not re-run checks: fresh data arrives through sync_profiles
    (sync_profile_scheduler -> run_sync -> run_checks), and run_checks writes dqs_history.
    Re-scoring the last parquet here only re-measured old data under today's date."""
    logger.info("Trigger 1: daily_analysis starting")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for tenant in tenants:
        tid = str(tenant["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # Get latest complete version
                row = session.execute(
                    text("""
                        SELECT id, run_at, dqs_summary
                        FROM analysis_versions
                        WHERE tenant_id = :tid AND status IN ('complete', 'agents_complete')
                        ORDER BY run_at DESC LIMIT 1
                    """),
                    {"tid": tid},
                ).fetchone()
                if not row:
                    logger.info(f"  tenant={tid}: no complete version, skipping")
                    continue

                version = dict(row._mapping)
                version_id = str(version["id"])
                dqs_summary = version.get("dqs_summary")
                today = datetime.now(SAST).date()

                run_date = version["run_at"]
                if hasattr(run_date, "date"):
                    run_date = run_date.date()
                if run_date >= today:
                    logger.info(f"  tenant={tid}: already ran today, skipping")
                    continue

                # Cache dashboard summary in Redis
                try:
                    r = _get_redis()
                    cache_key = f"dashboard:{tid}"
                    r.setex(cache_key, 300, json.dumps({
                        "version_id": version_id,
                        "dqs_summary": dqs_summary if isinstance(dqs_summary, dict) else {},
                        "cached_at": datetime.now(timezone.utc).isoformat(),
                    }))
                except Exception as e:
                    logger.warning(f"  tenant={tid}: Redis cache failed: {e}")

        except Exception as e:
            logger.error(f"  tenant={tid}: daily_analysis failed: {e}", exc_info=True)


# ── Trigger 2: weekly_cleaning_batch — 01:00 SAST Monday ────────────────────

# Runs an UPDATE ... RETURNING on cleaning_queue and writes one cleaning_audit row per changed item, actor
# 'system:scheduler' (the same columns as api.routes.cleaning._create_audit).
_AUTO_AUDIT_SQL = """
    WITH changed AS ({update}
        RETURNING cq.id, cq.rule_id, cq.record_key, cq.object_type, cq.record_data_before, cq.record_data_after)
    INSERT INTO cleaning_audit (id, tenant_id, queue_id, rule_id, action, actor_name, record_key, object_type,
                                data_before, data_after, metadata_, created_at)
    SELECT gen_random_uuid(), CAST(:tid AS uuid), id, rule_id, '{action}', 'system:scheduler', record_key, object_type,
           record_data_before, record_data_after, '{{}}'::jsonb, now()
      FROM changed
"""


@celery_app.task(name="workers.scheduler.weekly_cleaning_batch",
                 soft_time_limit=1800, time_limit=1860)
def weekly_cleaning_batch():
    """Auto-approve auto items, apply standardisations, materialise metrics."""
    logger.info("Trigger 2: weekly_cleaning_batch starting")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for tenant in tenants:
        tid = str(tenant["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # 1. Auto-approve detected items where rule automation_level=auto. Each approval writes a
                # cleaning_audit row with actor 'system:scheduler' in the same statement.
                result = session.execute(
                    text(_AUTO_AUDIT_SQL.format(action="approved", update="""
                        UPDATE cleaning_queue cq
                        SET status = 'approved', approved_by = NULL  -- NULL = automation (see cleaning_audit)
                        WHERE cq.tenant_id = :tid
                          AND cq.status = 'detected'
                          AND EXISTS (
                              SELECT 1 FROM cleaning_rules cr
                              WHERE cr.id = cq.rule_id AND cr.automation_level = 'auto'
                          )""")),
                    {"tid": tid},
                )
                auto_approved = result.rowcount
                logger.info(f"  tenant={tid}: auto-approved {auto_approved} items")

                # 2. Auto-apply standardisation items that automation approved (approved_by NULL, rule 'auto').
                # A human-approved item stays 'approved' so a second user applies it (four-eyes).
                result = session.execute(
                    text(_AUTO_AUDIT_SQL.format(action="applied", update="""
                        UPDATE cleaning_queue cq
                        SET status = 'applied', applied_at = now(),
                            rollback_deadline = now() + interval '72 hours'
                        WHERE cq.tenant_id = :tid
                          AND cq.status = 'approved'
                          AND cq.approved_by IS NULL
                          AND EXISTS (
                              SELECT 1 FROM cleaning_rules cr
                              WHERE cr.id = cq.rule_id AND cr.category = 'standardisation'
                                AND cr.automation_level = 'auto'
                          )""")),
                    {"tid": tid},
                )
                auto_applied = result.rowcount
                logger.info(f"  tenant={tid}: auto-applied {auto_applied} standardisation items")

                # 3. Materialise cleaning_metrics for the week — one row per
                # object type actually present in the queue (not a fixed list).
                today = datetime.now(SAST).date().isoformat()
                statuses = ["detected", "recommended", "approved", "rejected", "applied", "verified", "rolled_back"]
                per_type: dict[str, dict[str, int]] = {}
                for ot, st, cnt in session.execute(
                    text("""
                        SELECT object_type, status, COUNT(*) FROM cleaning_queue
                        WHERE tenant_id = :tid GROUP BY object_type, status
                    """),
                    {"tid": tid},
                ).fetchall():
                    per_type.setdefault(ot or "unknown", {s_: 0 for s_ in statuses})
                    if st in statuses:
                        per_type[ot or "unknown"][st] = cnt
                for obj_type, counts in per_type.items():
                    session.execute(
                        text("""
                            INSERT INTO cleaning_metrics (id, tenant_id, period, period_type, object_type,
                                detected, recommended, approved, rejected, applied, verified,
                                rolled_back, auto_approved, created_at)
                            VALUES (gen_random_uuid(), :tid, :period, 'weekly', :ot,
                                :detected, :recommended, :approved, :rejected, :applied, :verified,
                                :rolled_back, :auto_approved, now())
                            ON CONFLICT (tenant_id, period, period_type, object_type) DO UPDATE SET
                                detected = EXCLUDED.detected, recommended = EXCLUDED.recommended,
                                approved = EXCLUDED.approved, rejected = EXCLUDED.rejected,
                                applied = EXCLUDED.applied, verified = EXCLUDED.verified,
                                rolled_back = EXCLUDED.rolled_back, auto_approved = EXCLUDED.auto_approved
                        """),
                        {"tid": tid, "period": today, "ot": obj_type, **counts, "auto_approved": auto_approved},
                    )

                # 4. Rollup steward_metrics for the week
                session.execute(
                    text("""
                        INSERT INTO steward_metrics (id, tenant_id, user_id, period,
                            items_processed, items_approved, items_rejected, total_review_hours,
                            dqs_impact, created_at)
                        SELECT gen_random_uuid(), :tid, approved_by,
                            :period,
                            COUNT(*),
                            COUNT(*) FILTER (WHERE status = 'approved' OR status = 'applied'),
                            COUNT(*) FILTER (WHERE status = 'rejected'),
                            0, 0, now()
                        FROM cleaning_queue
                        WHERE tenant_id = :tid
                          AND approved_by IS NOT NULL
                          AND detected_at >= now() - interval '7 days'
                        GROUP BY approved_by
                        ON CONFLICT (tenant_id, user_id, period) DO UPDATE SET
                            items_processed = EXCLUDED.items_processed,
                            items_approved = EXCLUDED.items_approved,
                            items_rejected = EXCLUDED.items_rejected
                    """),
                    {"tid": tid, "period": today},
                )

                # 5. Generate weekly summary in MinIO
                summary_result = session.execute(
                    text("""
                        SELECT
                            COUNT(*) FILTER (WHERE status = 'detected') as findings,
                            COUNT(*) FILTER (WHERE status IN ('approved', 'applied')) as cleaned,
                            COUNT(*) FILTER (WHERE status = 'rejected') as rejected
                        FROM cleaning_queue
                        WHERE tenant_id = :tid AND detected_at >= now() - interval '7 days'
                    """),
                    {"tid": tid},
                )
                summary_row = summary_result.fetchone()
                if summary_row:
                    summary = dict(summary_row._mapping)
                    try:
                        from api.config import settings
                        from api.services.storage import upload_file
                        upload_file(
                            settings.minio_bucket_reports,
                            f"reports/{tid}/weekly_summary_{today}.json",
                            json.dumps(summary, default=str).encode(),
                            "application/json",
                        )
                    except Exception as e:
                        logger.warning(f"  tenant={tid}: MinIO weekly summary write failed: {e}")

                session.commit()

        except Exception as e:
            logger.error(f"  tenant={tid}: weekly_cleaning_batch failed: {e}", exc_info=True)


def _create_stripe_invoice(session: Session, tenant_id: str, billing: dict) -> str | None:
    """Create Stripe invoice items for exception billing. Returns invoice ID or None."""
    from api.config import settings as app_settings
    stripe_key = app_settings.stripe_api_key or ""
    if not stripe_key:
        return None

    # Look up tenant's stripe_customer_id
    cust_result = session.execute(
        text("SELECT stripe_customer_id FROM tenants WHERE id = :tid"),
        {"tid": tenant_id},
    )
    row = cust_result.fetchone()
    if not row or not row[0]:
        return None

    stripe_customer_id = row[0]

    try:
        import stripe
        stripe.api_key = stripe_key

        # Add base fee line item
        base_fee = billing.get("base_fee", 0)
        if base_fee > 0:
            stripe.InvoiceItem.create(
                customer=stripe_customer_id,
                amount=int(base_fee * 100),  # Stripe uses cents
                currency="zar",
                description="Meridian Monthly Base Fee",
            )

        # Add tier line items
        tier_labels = {
            1: ("Tier 1 (Auto-resolved)", "tier1"),
            2: ("Tier 2 (Steward)", "tier2"),
            3: ("Tier 3 (Complex)", "tier3"),
            4: ("Tier 4 (Custom)", "tier4"),
        }
        tier_prices = {1: 25.0, 2: 150.0, 3: 500.0, 4: 250.0}

        for tier_num, (label, prefix) in tier_labels.items():
            count = billing.get(f"{prefix}_count", 0)
            amount = billing.get(f"{prefix}_amount", 0)
            if count > 0 and amount > 0:
                stripe.InvoiceItem.create(
                    customer=stripe_customer_id,
                    amount=int(amount * 100),
                    currency="zar",
                    description=(
                        f"Meridian Exception Processing — {label} "
                        f"({count} items × R{tier_prices[tier_num]:.2f} = R{amount:.2f})"
                    ),
                )

        # Create and finalize the invoice
        invoice = stripe.Invoice.create(
            customer=stripe_customer_id,
            auto_advance=True,
            collection_method="charge_automatically",
        )

        logger.info(f"  tenant={tenant_id}: Stripe invoice created: {invoice.id}")
        return invoice.id

    except Exception as e:
        logger.warning(f"  tenant={tenant_id}: Stripe invoice creation failed: {e}")
        return None


# ── Trigger 3: monthly_report — 02:00 SAST 1st of month ─────────────────────


def _record_impact(session: Session, tid: str, version_id: str) -> float:
    """Price one run into impact_records, replacing that run's earlier rows; return the annual risk mitigated.

    Same pricing as GET /analytics/impact, so the stored rows, the board report and the screen agree.
    """
    from api.services.analytics_engine import BusinessImpactAnalytics
    own_model = session.execute(text("SELECT cost_model FROM tenants WHERE id = :tid"), {"tid": tid}).scalar()
    findings = [dict(r._mapping) for r in session.execute(text(
        "SELECT module, check_id, dimension, affected_count FROM findings"
        " WHERE tenant_id = :tid AND version_id = :vid"), {"tid": tid, "vid": version_id})]
    exceptions = [dict(r._mapping) for r in session.execute(text(
        "SELECT type, category FROM exceptions WHERE tenant_id = :tid"), {"tid": tid})]
    impacts = BusinessImpactAnalytics(own_model if isinstance(own_model, dict) else None).quantify_impact(
        findings, exceptions)

    session.execute(text("DELETE FROM impact_records WHERE tenant_id = :tid AND version_id = :vid"),
                    {"tid": tid, "vid": version_id})
    session.execute(text("""
        INSERT INTO impact_records (id, tenant_id, version_id, category, annual_risk_zar, mitigated_zar,
                                    finding_count, calculation_method)
        VALUES (gen_random_uuid(), :tid, :vid, :category, :risk, :mitigated, :n, :method)
    """), [{"tid": tid, "vid": version_id, "category": i["category"], "risk": i["annual_risk"],
            "mitigated": i["mitigated"], "n": i["finding_count"], "method": i["calculation_method"]}
           for i in impacts])
    return sum(i["mitigated"] for i in impacts)


@celery_app.task(name="workers.scheduler.monthly_report",
                 soft_time_limit=1800, time_limit=1860)
def monthly_report():
    """Generate PDF, calculate cost avoidance and exception billing."""
    logger.info("Trigger 3: monthly_report starting")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for tenant in tenants:
        tid = str(tenant["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # Get latest complete version
                result = session.execute(
                    text("""
                        SELECT id FROM analysis_versions
                        WHERE tenant_id = :tid AND status IN ('complete', 'agents_complete')
                        ORDER BY run_at DESC LIMIT 1
                    """),
                    {"tid": tid},
                )
                version_row = result.fetchone()
                if not version_row:
                    continue

                version_id = str(version_row[0])

                # 1. Price the run into impact_records (one set per run, replaced on a re-run) and commit
                # before the PDF is enqueued, so the board report reads this run's impact.
                annual_mitigated = _record_impact(session, tid, version_id)
                session.commit()
                _set_rls(session, tid)  # the commit hands the connection back; the next one needs the tenant again
                from workers.tasks.generate_pdf import generate_pdf
                generate_pdf.delay(version_id, tid)
                logger.info(f"  tenant={tid}: enqueued generate_pdf for version={version_id}")

                # 2. Calculate cost_avoidance for previous month
                now = datetime.now(SAST)
                prev_month = (now.replace(day=1) - timedelta(days=1))
                period = prev_month.strftime("%Y-%m")

                # The month's share of the annual risk mitigated, in the tenant's currency.
                mitigated = annual_mitigated / 12
                # The tenant's monthly subscription (cost model ``subscription_monthly``); unset, 0, so the
                # ROI multiple stays 0 rather than come from an invented fee. Same currency as the risk.
                from checks import cost as cost_model
                own_model = session.execute(text("SELECT cost_model FROM tenants WHERE id = :tid"),
                                            {"tid": tid}).scalar()
                subscription_cost = cost_model.effective(own_model if isinstance(own_model, dict) else None)[
                    "subscription_monthly"] or 0

                session.execute(
                    text("""
                        INSERT INTO cost_avoidance (id, tenant_id, period, period_type,
                            subscription_cost_zar, risk_mitigated_zar, exceptions_value_zar,
                            cleaning_value_zar, cumulative_roi_multiple, created_at)
                        VALUES (gen_random_uuid(), :tid, :period, 'monthly',
                            :sub, :mitigated, 0, 0,
                            CASE WHEN :sub > 0 THEN :mitigated / :sub ELSE 0 END,
                            now())
                        ON CONFLICT DO NOTHING
                    """),
                    {"tid": tid, "period": period, "sub": subscription_cost, "mitigated": mitigated},
                )

                # 3. Generate exception billing
                try:
                    from api.services.exception_engine import ExceptionBillingCalculator

                    # Fetch resolved exceptions for billing period
                    exc_result = session.execute(
                        text("""
                            SELECT billing_tier FROM exceptions
                            WHERE tenant_id = :tid
                              AND status IN ('resolved', 'verified', 'closed')
                              AND to_char(resolved_at, 'YYYY-MM') = :period
                              AND billing_tier IS NOT NULL
                        """),
                        {"tid": tid, "period": period},
                    )
                    exceptions_list = [{"billing_tier": r[0]} for r in exc_result.fetchall()]

                    billing_calc = ExceptionBillingCalculator()
                    billing = billing_calc.calculate_billing(exceptions_list, period)

                    if billing:
                        session.execute(
                            text("""
                                INSERT INTO exception_billing (id, tenant_id, period,
                                    tier1_count, tier2_count, tier3_count, tier4_count,
                                    tier1_amount, tier2_amount, tier3_amount, tier4_amount,
                                    base_fee, total_amount, created_at)
                                VALUES (gen_random_uuid(), :tid, :period,
                                    :t1c, :t2c, :t3c, :t4c,
                                    :t1a, :t2a, :t3a, :t4a,
                                    :bf, :total, now())
                                ON CONFLICT DO NOTHING
                            """),
                            {
                                "tid": tid, "period": period,
                                "t1c": billing.get("tier1_count", 0),
                                "t2c": billing.get("tier2_count", 0),
                                "t3c": billing.get("tier3_count", 0),
                                "t4c": billing.get("tier4_count", 0),
                                "t1a": billing.get("tier1_amount", 0),
                                "t2a": billing.get("tier2_amount", 0),
                                "t3a": billing.get("tier3_amount", 0),
                                "t4a": billing.get("tier4_amount", 0),
                                "bf": billing.get("base_fee", 0),
                                "total": billing.get("total_amount", 0),
                            },
                        )

                        # Commit billing record before calling Stripe to avoid orphaned invoices
                        session.commit()

                        # 4. Create Stripe invoice if tenant has stripe_customer_id
                        stripe_invoice_id = _create_stripe_invoice(session, tid, billing)
                        if stripe_invoice_id:
                            session.execute(
                                text("""
                                    UPDATE exception_billing
                                    SET stripe_invoice_id = :inv_id
                                    WHERE tenant_id = :tid AND period = :period
                                """),
                                {"inv_id": stripe_invoice_id, "tid": tid, "period": period},
                            )
                            session.commit()

                except Exception as e:
                    logger.warning(f"  tenant={tid}: exception billing failed: {e}")

                session.commit()

        except Exception as e:
            logger.error(f"  tenant={tid}: monthly_report failed: {e}", exc_info=True)


# ── Trigger 4: daily_digest — 04:00 SAST ────────────────────────────────────


@celery_app.task(name="workers.scheduler.daily_digest",
                 soft_time_limit=600, time_limit=660)
def daily_digest():
    """Generate daily digest with findings, cleaning, exceptions, and predictions."""
    logger.info("Trigger 4: daily_digest starting")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for tenant in tenants:
        tid = str(tenant["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # 1. Load items created in last 24h
                findings_result = session.execute(
                    text("""
                        SELECT COUNT(*) FROM findings
                        WHERE tenant_id = :tid AND created_at >= now() - interval '24 hours'
                    """),
                    {"tid": tid},
                )
                new_findings = findings_result.scalar() or 0

                cleaning_result = session.execute(
                    text("""
                        SELECT COUNT(*) FROM cleaning_queue
                        WHERE tenant_id = :tid AND detected_at >= now() - interval '24 hours'
                    """),
                    {"tid": tid},
                )
                new_cleaning = cleaning_result.scalar() or 0

                exception_result = session.execute(
                    text("""
                        SELECT COUNT(*) FROM exceptions
                        WHERE tenant_id = :tid AND created_at >= now() - interval '24 hours'
                    """),
                    {"tid": tid},
                )
                new_exceptions = exception_result.scalar() or 0

                # 2. Predictive early warnings if enough history
                early_warnings: list[dict] = []
                history_count_result = session.execute(
                    text("SELECT COUNT(DISTINCT (recorded_at AT TIME ZONE 'UTC')::date) "
                         "FROM dqs_history WHERE tenant_id = :tid"),
                    {"tid": tid},
                )
                history_points = history_count_result.scalar() or 0

                if history_points >= 3:
                    try:
                        from api.services.analytics_engine import DQS_HISTORY_DAILY_SQL, PredictiveAnalytics
                        # Averaged per (module, day): several systems scoring the same module
                        # on the same day must collapse into one data point, not one per system.
                        rows = session.execute(
                            text(DQS_HISTORY_DAILY_SQL.format(module_filter="")),
                            {"tid": tid},
                        ).mappings().all()
                        pa = PredictiveAnalytics()
                        forecasts = pa.forecast_dqs([dict(r) for r in rows])
                        early_warnings = pa.generate_early_warnings(forecasts, {})
                    except Exception as e:
                        logger.warning(f"  tenant={tid}: predictive analytics failed: {e}")

                # 2b. Anomaly warning — flag low-quality sync runs in last 24h
                anomaly_warning = None
                try:
                    low_quality = session.execute(
                        text("""
                            SELECT sp.domain, sr.ai_quality_score
                            FROM sync_runs sr
                            JOIN sync_profiles sp ON sp.id = sr.profile_id
                            WHERE sr.tenant_id = :tid
                              AND sr.started_at > now() - interval '24 hours'
                              AND sr.ai_quality_score IS NOT NULL
                              AND sr.ai_quality_score < 0.7
                            ORDER BY sr.ai_quality_score ASC
                            LIMIT 5
                        """),
                        {'tid': tid},
                    ).fetchall()
                    if low_quality:
                        summary = ', '.join(
                            f"{r[0]} ({r[1]:.2f})" for r in low_quality
                        )
                        anomaly_warning = f'Data anomalies detected in {len(low_quality)} sync run(s): {summary}'
                        logger.info(f"  tenant={tid}: anomaly warning: {anomaly_warning}")
                except Exception as e:
                    logger.warning(f"  tenant={tid}: anomaly digest check failed: {e}")

                # 3. Generate next-best actions
                next_actions: list[dict] = []
                try:
                    from api.services.analytics_engine import PrescriptiveAnalytics
                    # Same inputs as GET /analytics/prescriptive: latest complete version's
                    # findings, open cleaning items and exceptions, the tenant's planner config.
                    def rows(sql: str) -> list[dict]:
                        return [dict(r) for r in session.execute(text(sql), {"tid": tid}).mappings()]
                    findings = rows("""
                        SELECT * FROM findings WHERE tenant_id = :tid AND version_id = (
                            SELECT id FROM analysis_versions WHERE tenant_id = :tid AND status = 'complete'
                            ORDER BY run_at DESC LIMIT 1)""")
                    queue = rows("SELECT * FROM cleaning_queue WHERE tenant_id = :tid "
                                 "AND status IN ('detected', 'recommended') LIMIT 100")
                    excs = rows("SELECT * FROM exceptions WHERE tenant_id = :tid "
                                "AND status IN ('open', 'investigating') LIMIT 100")
                    from api.services.analytics_engine import planner_config
                    from api.services.insights_impact import tenant_currency
                    trow = session.execute(text("SELECT alert_thresholds, cost_model FROM tenants WHERE id = :tid"),
                                           {"tid": tid}).fetchone()
                    thresholds = (trow[0] if trow else None) or {}
                    presc = PrescriptiveAnalytics(planner_config(thresholds.get("planner") or {},
                                                                 tenant_currency(trow[1] if trow else None)))
                    next_actions = presc.generate_next_best_actions(findings, queue, excs, limit=5)
                except Exception as e:
                    logger.warning(f"  tenant={tid}: prescriptive analytics failed: {e}")

                # 4. Inbox notification. notifications has no metadata column: the warnings and
                # top actions go into the body text.
                lines = [f"{new_findings} new findings, {new_cleaning} cleaning items, {new_exceptions} exceptions"]
                lines += [f"Next: {a['title']} ({a['severity']}, {a['affected_count']} records)" for a in next_actions]
                if early_warnings:
                    lines.append(f"{len(early_warnings)} early warning(s) on DQS forecasts")
                if anomaly_warning:
                    lines.append(anomaly_warning)
                try:
                    session.execute(
                        text("INSERT INTO notifications (tenant_id, type, title, body) "
                             "VALUES (:tid, 'daily_digest', 'Daily digest', :body)"),
                        {"tid": tid, "body": "\n".join(lines)},
                    )
                    session.commit()
                except Exception as e:
                    session.rollback()
                    logger.warning(f"  tenant={tid}: digest notification not stored: {type(e).__name__}")

                # 5. Send email if configured
                resend_key = os.getenv("RESEND_API_KEY")
                if resend_key and (new_findings > 0 or new_cleaning > 0 or new_exceptions > 0):
                    try:
                        from workers.tasks.send_notifications import send_notification

                        # Get latest version for notification context
                        ver_result = session.execute(
                            text("""
                                SELECT id FROM analysis_versions
                                WHERE tenant_id = :tid AND status IN ('complete', 'agents_complete')
                                ORDER BY run_at DESC LIMIT 1
                            """),
                            {"tid": tid},
                        )
                        ver_row = ver_result.fetchone()
                        if ver_row:
                            send_notification.delay(str(ver_row[0]), tid, "scheduled_daily")
                    except Exception as e:
                        logger.warning(f"  tenant={tid}: digest notification failed: {e}")

                logger.info(
                    f"  tenant={tid}: digest — {new_findings} findings, "
                    f"{new_cleaning} cleaning, {new_exceptions} exceptions"
                )

        except Exception as e:
            logger.error(f"  tenant={tid}: daily_digest failed: {e}", exc_info=True)


@celery_app.task(name="workers.scheduler.contract_freshness",
                 soft_time_limit=300, time_limit=360)
def contract_freshness():
    """Hourly: data contracts whose newest analysis is older than max_age_hours."""
    from api.services.contract_compliance import evaluate_freshness

    engine = get_sync_engine()
    with Session(engine) as session:
        tenants = _get_tenants(session)
    for tenant in tenants:
        tid = str(tenant["id"])
        with Session(engine) as session:
            _set_rls(session, tid)
            evaluate_freshness(session, tid)
            session.commit()


@celery_app.task(name="workers.scheduler.escalate_exceptions",
                 soft_time_limit=300, time_limit=360)
def escalate_exceptions():
    """Raise escalation_tier of open exceptions as their SLA deadline approaches.

    Tier 1: >8h left, 2: 2–8h, 3: <2h, 4: SLA breached. Never downgrades.
    """
    from api.services.exception_engine import ExceptionBillingCalculator

    calc = ExceptionBillingCalculator()
    engine = get_sync_engine()
    with Session(engine) as session:
        tenants = _get_tenants(session)
    raised = 0
    for tenant in tenants:
        tid = str(tenant["id"])
        with Session(engine) as session:
            _set_rls(session, tid)
            rows = session.execute(
                text("SELECT id, sla_deadline, escalation_tier FROM exceptions "
                     "WHERE tenant_id = :tid AND status NOT IN ('resolved', 'closed') "
                     "AND sla_deadline IS NOT NULL"),
                {"tid": tid},
            ).fetchall()
            for eid, sla, tier in rows:
                new_tier = calc.calculate_escalation({"sla_deadline": sla})
                if new_tier > (tier or 1):
                    session.execute(
                        text("UPDATE exceptions SET escalation_tier = :t WHERE id = :id"),
                        {"t": new_tier, "id": eid},
                    )
                    raised += 1
            session.commit()
    logger.info(f"escalate_exceptions: raised {raised} exception(s)")
    return {"raised": raised}


# ── Trigger 5: weekly_archive — 22:00 SAST Saturday ───────────────────────────


@celery_app.task(name="workers.scheduler.weekly_archive",
                 soft_time_limit=1800, time_limit=1860)
def weekly_archive():
    """Archive analysis versions past retention and prune Redis."""
    logger.info("Trigger 5: weekly_archive starting")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for tenant in tenants:
        tid = str(tenant["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # 1-3. Archive whole analysis versions past retention to MinIO
                #      (one object per version — never overwritten), then delete
                #      their findings. The latest complete version per tenant is
                #      always kept so comparisons and reports stay valid.
                retention_days = int(os.getenv("FINDINGS_RETENTION_DAYS", "365"))
                versions = session.execute(
                    text("""
                        SELECT v.id FROM analysis_versions v
                        WHERE v.tenant_id = :tid
                          AND v.run_at < now() - make_interval(days => :days)
                          AND v.id <> (SELECT id FROM analysis_versions
                                        WHERE tenant_id = :tid AND status LIKE '%complete%'
                                        ORDER BY run_at DESC LIMIT 1)
                          AND EXISTS (SELECT 1 FROM findings f WHERE f.version_id = v.id)
                          -- a legal hold on the tenant or on this version keeps its findings
                          AND NOT EXISTS (SELECT 1 FROM legal_holds h WHERE h.tenant_id = :tid
                                          AND h.released_at IS NULL
                                          AND (h.scope = 'tenant' OR h.version_id = v.id))
                          -- findings still referenced by exceptions / write-back audit stay live
                          AND NOT EXISTS (SELECT 1 FROM findings f JOIN exceptions e ON e.linked_finding_id = f.id
                                          WHERE f.version_id = v.id)
                          AND NOT EXISTS (SELECT 1 FROM findings f JOIN write_back_log w ON w.finding_id = f.id
                                          WHERE f.version_id = v.id)
                    """),
                    {"tid": tid, "days": retention_days},
                ).fetchall()
                for (vid,) in versions:
                    rows = [dict(r._mapping) for r in session.execute(
                        text("SELECT * FROM findings WHERE tenant_id = :tid AND version_id = :vid"),
                        {"tid": tid, "vid": vid},
                    ).fetchall()]
                    keys: dict[str, list[str]] = {}
                    for cid, rk in session.execute(
                        text("SELECT check_id, record_key FROM finding_records WHERE version_id = :vid"),
                        {"vid": vid},
                    ).fetchall():
                        keys.setdefault(cid, []).append(rk)
                    for r in rows:
                        r["failing_record_keys"] = keys.get(r["check_id"], [])
                    archive_key = f"archive/{tid}/findings/{vid}.json.gz"
                    payload = gzip.compress(json.dumps(
                        rows, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o)
                    ).encode())
                    try:
                        from api.config import settings
                        from api.services.storage import upload_file
                        upload_file(settings.minio_bucket_reports, archive_key, payload, "application/gzip")
                    except Exception as e:
                        logger.error(f"  tenant={tid}: archive of version {vid} failed, keeping findings: {e}")
                        continue
                    session.execute(
                        text("DELETE FROM findings WHERE tenant_id = :tid AND version_id = :vid"),
                        {"tid": tid, "vid": vid},
                    )
                    session.execute(text("DELETE FROM finding_records WHERE version_id = :vid"), {"vid": vid})
                    session.execute(
                        text("UPDATE analysis_versions SET metadata = COALESCE(metadata, '{}'::jsonb) "
                             "|| jsonb_build_object('findings_archive', CAST(:key AS text)) WHERE id = :vid"),
                        {"vid": vid, "key": archive_key},
                    )
                    session.commit()
                    logger.info(f"  tenant={tid}: archived {len(rows)} findings of version {vid} → {archive_key}")

                # 4. Prune Redis cache keys older than 7 days
                try:
                    r = _get_redis()
                    cursor = 0
                    prefix = f"dashboard:{tid}"
                    while True:
                        cursor, keys = r.scan(cursor, match=f"{prefix}*", count=100)
                        for key in keys:
                            ttl = r.ttl(key)
                            if ttl == -1:  # No expiry set — clean up
                                r.delete(key)
                        if cursor == 0:
                            break
                except Exception as e:
                    logger.warning(f"  tenant={tid}: Redis prune failed: {e}")

        except Exception as e:
            logger.error(f"  tenant={tid}: weekly_archive failed: {e}", exc_info=True)


# ── Trigger 6: sync_profile_scheduler — every 5 minutes ──────────────────────

@celery_app.task(name="workers.scheduler.sync_profile_scheduler",
                 soft_time_limit=120, time_limit=180)
def sync_profile_scheduler():
    """Check active sync_profiles for due next_run_at and enqueue run_sync tasks.

    Reads schedule_cron from each profile and computes next_run_at if not set.
    Enqueues run_sync for any profile whose next_run_at is in the past.
    """
    logger.info("sync_profile_scheduler started")
    engine = get_sync_engine()

    with Session(engine) as session:
        tenants = _get_tenants(session)

    for t in tenants:
        tid = str(t["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)

                # run_sync's hard time_limit is EXTRACT_TIME_LIMIT + 60s; a run still
                # 'running' past that was killed (time limit, worker restart) and will
                # never finish. Sweeping earlier marks live multi-hour extractions failed.
                from workers.tasks.run_extraction import EXTRACT_TIME_LIMIT
                session.execute(text("""
                    UPDATE sync_runs SET status = 'failed', completed_at = now(),
                        error_detail = 'Interrupted: worker stopped before the run finished'
                    WHERE tenant_id = :tid AND status = 'running'
                      AND started_at < now() - make_interval(secs => :stale_after)
                """), {"tid": tid, "stale_after": EXTRACT_TIME_LIMIT + 600})

                # Due profiles, skipping any whose system already has a sync running. SKIP LOCKED
                # keeps two overlapping beat ticks from picking the same profile.
                due_profiles = session.execute(text("""
                    SELECT p.id, p.schedule_cron, p.system_id, p.modules, p.domain
                    FROM sync_profiles p
                    WHERE p.tenant_id = :tid AND p.active = true AND p.schedule_cron IS NOT NULL
                      AND (p.next_run_at IS NULL OR p.next_run_at <= now())
                      AND NOT EXISTS (
                          SELECT 1 FROM sync_runs r JOIN sync_profiles q ON q.id = r.profile_id
                          WHERE r.status = 'running' AND q.system_id = p.system_id)
                    FOR UPDATE OF p SKIP LOCKED
                """), {"tid": tid}).fetchall()

                # Advance next_run_at and commit before dispatch, so a crash or a slow broker
                # cannot leave the profile due and enqueue it again on the next tick.
                # ponytail: a busy system's profile stays due and runs on the first tick after it frees.
                dispatch, systems = [], set()
                tenant_tz = tenant_timezone(session, tid) if due_profiles else None
                for profile_id, schedule_cron, system_id, modules, domain in due_profiles:
                    if system_id in systems:
                        continue
                    systems.add(system_id)
                    dispatch.append((str(profile_id), list(modules or []) or [domain]))
                    session.execute(text("UPDATE sync_profiles SET next_run_at = :next WHERE id = :pid"),
                                    {"next": _compute_next_run(schedule_cron, tenant_tz), "pid": profile_id})
                session.commit()

                # Enqueue each sync, unless the licence no longer covers any of its modules (as run_sync
                # reads them); the schedule has already moved on, so it is not retried every tick
                from api.middleware.licence import licensed_modules_of
                from workers.tasks.run_sync import run_sync
                for profile_id, modules in dispatch:
                    if licensed_modules_of(modules):
                        run_sync.delay(profile_id, tid, trigger="scheduled")
                        logger.info(f"  tenant={tid}: enqueued run_sync for profile={profile_id}")
                    else:
                        logger.warning(f"  tenant={tid}: profile={profile_id} not run, no module is licensed")

        except Exception as e:
            logger.warning(f"  tenant={tid}: sync_profile_scheduler failed: {e}")

    logger.info("sync_profile_scheduler complete")


def use_tenant_tz() -> bool:
    return os.getenv("MERIDIAN_SCHEDULE_USE_TENANT_TZ", "").lower() in ("1", "true", "yes")


def schedule_zone(tz_name: str | None = None):
    """Zone a user extraction schedule's cron is read in. SAST (UTC+2, fixed) unless MERIDIAN_SCHEDULE_USE_TENANT_TZ=1
    and the tenant has a valid timezone (triage_settings.timezone, the one process discovery schedules use). Off by
    default: that column defaults to UTC, so reading it would silently move every existing schedule."""
    if tz_name and use_tenant_tz():
        try:
            return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("unknown tenant timezone %r, reading schedules in SAST", tz_name)
    return SAST


def tenant_timezone(session: Session, tenant_id: str) -> str | None:
    if not use_tenant_tz():
        return None
    return session.execute(text("SELECT timezone FROM triage_settings WHERE tenant_id = CAST(:t AS uuid)"),
                           {"t": str(tenant_id)}).scalar()


def _compute_next_run(cron_expression: str, tz_name: str | None = None):
    """Compute next run time from a cron expression, read in schedule_zone(tz_name). Returns an aware datetime."""
    zone = schedule_zone(tz_name)
    try:
        return croniter(cron_expression, datetime.now(zone)).get_next(datetime)
    except Exception:  # an expression croniter rejects: retry in a day rather than every tick
        return datetime.now(zone) + timedelta(hours=24)


# ── Trigger 7: reap_orphans — every 10 minutes ───────────────────────────────

REAP_REASON = "interrupted (worker restart or deploy)"
REAP_STALE_SECONDS = int(os.environ.get("MERIDIAN_REAP_STALE_SECONDS", "3600"))
# A failed download keeps its staged parquet this long so it can be resumed (POST /connectivity/extract/.../resume).
RESUME_RETENTION_SECONDS = int(float(os.environ.get("MERIDIAN_RESUME_RETENTION_HOURS", "72")) * 3600)
# Row tables a Celery task drives through queued/running, each with its task_id column.
_REAP_TABLES = ("migration_runs", "system_comparisons", "migration_reconciliations")


def _live_task_ids() -> set[str] | None:
    """Ids of every task a worker is running, holding or has scheduled for a retry. None when no worker replies,
    so the reaper never takes "cannot tell" for "dead"."""
    insp = celery_app.control.inspect(timeout=5)
    replies = [insp.active(), insp.reserved(), insp.scheduled()]
    if replies[0] is None:
        return None
    ids: set[str] = set()
    for reply in replies:
        for tasks in (reply or {}).values():
            ids.update(str((t.get("request") or t).get("id")) for t in tasks)
    return ids


def _reap_tenant(session: Session, tid: str, live: set[str]) -> int:
    from api.services import jobs
    from workers.tasks.run_extraction import EXTRACT_TIME_LIMIT, _release_system_lock, delete_staging

    now, reaped = datetime.now(timezone.utc).timestamp(), 0
    for job in jobs.list_jobs(tid, active_only=True, limit=jobs.INDEX_KEEP):
        # A queued job may wait in the broker behind a full extraction, so it gets the longer allowance.
        stale = REAP_STALE_SECONDS if job["status"] == "running" else EXTRACT_TIME_LIMIT + 600
        if now - float(job.get("updated_at") or now) < stale or live & set(job.get("task_ids") or []):
            continue
        jobs.finish_job(tid, job["id"], "failed", error=REAP_REASON)
        reaped += 1
        vid = job.get("version_id") or (job["id"] if job.get("kind") in ("analysis", "upload") else None)
        if not vid:
            continue
        registered = session.execute(text("SELECT 1 FROM analysis_versions WHERE id = CAST(:v AS uuid)"),
                                     {"v": str(vid)}).first()
        if job.get("kind") == "extraction":
            # The staged parquet stays for RESUME_RETENTION_SECONDS so the download can be resumed; see below.
            _release_system_lock(job.get("system_id"), str(vid))
        elif registered:
            session.execute(text("UPDATE analysis_versions SET status = 'failed' "
                                 "WHERE id = CAST(:v AS uuid) AND status IN ('pending', 'running')"), {"v": str(vid)})

    # A failed download past its resume window: its staged parquet goes. delete_prefix of a purged prefix is one
    # empty listing, so no purged mark is kept. A job record outlives this window (7 days); purge.py takes the rest.
    for job in jobs.list_jobs(tid, limit=jobs.INDEX_KEEP):
        vid = job.get("version_id")
        if job.get("kind") != "extraction" or job.get("status") != "failed" or not vid \
                or now - float(job.get("finished_at") or now) < RESUME_RETENTION_SECONDS:
            continue
        if session.execute(text("SELECT 1 FROM analysis_versions WHERE id = CAST(:v AS uuid)"),
                           {"v": str(vid)}).first() is None:
            delete_staging(tid, str(vid))

    # Task time limits here are 31 minutes, so a queued or running row older than a full extraction allowance
    # whose task no worker holds is dead.
    # ponytail: messages still waiting in the broker are not inspected; the age floor covers them.
    for table in _REAP_TABLES:
        reaped += len(session.execute(text(f"""
            UPDATE {table} SET status = 'failed', error_detail = :reason, completed_at = now()
            WHERE tenant_id = :tid AND status IN ('queued', 'running')
              AND created_at < now() - make_interval(secs => :stale)
              AND (task_id IS NULL OR NOT task_id = ANY(:live)) RETURNING id
        """), {"reason": REAP_REASON, "tid": tid, "stale": EXTRACT_TIME_LIMIT + 600, "live": list(live)}).fetchall())
    session.commit()
    return reaped


@celery_app.task(name="workers.scheduler.reap_orphans", soft_time_limit=120, time_limit=180)
def reap_orphans():
    """Fail jobs whose worker died (restart, deploy, OOM) and free their locks. A failed download keeps its staged
    files for the resume window, then they are deleted. A job whose task a worker still holds is never touched."""
    live = _live_task_ids()
    if live is None:
        logger.warning("reap_orphans: no worker replied; skipped")
        return
    engine = get_sync_engine()
    with Session(engine) as session:
        tenants = _get_tenants(session)
    for t in tenants:
        tid = str(t["id"])
        try:
            with Session(engine) as session:
                _set_rls(session, tid)
                n = _reap_tenant(session, tid, live)
                if n:
                    logger.warning(f"  tenant={tid}: reaped {n} orphaned jobs")
        except Exception as e:
            logger.warning(f"  tenant={tid}: reap_orphans failed: {e}")


# ── Beat schedule configuration ──────────────────────────────────────────────

celery_app.conf.beat_schedule = {
    "daily-analysis-02am": {
        "task": "workers.scheduler.daily_analysis",
        "schedule": crontab(hour=0, minute=0),  # 00:00 SAST
    },
    "weekly-cleaning-monday-03am": {
        "task": "workers.scheduler.weekly_cleaning_batch",
        "schedule": crontab(hour=1, minute=0, day_of_week=1),  # 01:00 SAST Monday
    },
    "weekly_owner_digest": {
        "task": "workers.tasks.send_owner_digests.send_owner_digests",
        "schedule": crontab(hour=3, minute=30, day_of_week=1),  # Mon 03:30 SAST, after weekly_cleaning
    },
    "monthly-report-1st-04am": {
        "task": "workers.scheduler.monthly_report",
        "schedule": crontab(hour=2, minute=0, day_of_month=1),  # 02:00 SAST 1st
    },
    "daily-digest-06am": {
        "task": "workers.scheduler.daily_digest",
        "schedule": crontab(hour=4, minute=0),  # 04:00 SAST
    },
    "weekly-archive-sunday-midnight": {
        "task": "workers.scheduler.weekly_archive",
        "schedule": crontab(hour=22, minute=0, day_of_week=6),  # 22:00 SAST Saturday
    },
    "reap-orphans-every-10min": {
        "task": "workers.scheduler.reap_orphans",
        "schedule": crontab(minute="9-59/10"),
    },
    "sync-profile-scheduler-every-5min": {
        "task": "workers.scheduler.sync_profile_scheduler",
        "schedule": crontab(minute="*/5"),  # Check every 5 minutes for due sync profiles
    },
    "academy-daily": {
        "task": "workers.tasks.academy.academy_daily",
        "schedule": crontab(hour=3, minute=20),  # certificate expiry, due-date reminders, lapsed exam attempts
    },
    "triage-sla-sweep-every-5min": {
        "task": "workers.tasks.triage_sla.sla_sweep",
        "schedule": crontab(minute="*/5"),  # auto-assign, start SLA clocks, at-risk/breach escalation
    },
    "workflow-sla-sweep-every-15min": {
        "task": "workers.tasks.workflows.sla_sweep",
        "schedule": crontab(minute="4,19,34,49"),  # approval steps past due: the escalation chain, level by level
    },
    "stewardship-queue-populate-every-15min": {
        "task": "workers.tasks.populate_stewardship_queue.populate_queue",
        "schedule": crontab(minute="*/15"),  # Every 15 minutes — populates queue, then chains ai_triage
    },
    "stewardship-ai-triage-every-15min": {
        "task": "workers.tasks.ai_triage.triage_queue_items",
        "schedule": crontab(minute="7,22,37,52"),  # Offset by 7 min from population to avoid overlap
    },
    "daily-mdm-snapshot-03am": {
        "task": "workers.tasks.snapshot_mdm_metrics.snapshot_mdm_metrics",
        "schedule": crontab(hour=1, minute=30),  # 01:30 SAST
    },
    "weekly-ai-health-narrative-monday-06am": {
        "task": "workers.tasks.ai_health_narrative.generate_health_narrative",
        "schedule": crontab(hour=4, minute=15, day_of_week=1),  # 04:15 SAST Monday (offset from daily_digest)
    },
    "licence-revalidation-every-6h": {
        "task": "revalidate_licence",
        "schedule": crontab(minute=0, hour="*/6"),  # Every 6 hours — keeps manifest fresh
    },
    "alert-digest-daily": {
        "task": "workers.tasks.send_notifications.send_alert_digest",
        "schedule": crontab(hour=4, minute=30),  # after the 00:00 SAST analysis
        "args": ("daily",),
    },
    "alert-digest-weekly-monday": {
        "task": "workers.tasks.send_notifications.send_alert_digest",
        "schedule": crontab(hour=4, minute=45, day_of_week=1),
        "args": ("weekly",),
    },
    "report-pack-weekly-monday": {
        "task": "workers.tasks.send_report_pack.send_report_pack",
        "schedule": crontab(hour=5, minute=0, day_of_week=1),  # Mon 05:00 SAST, after the 04:45 digests
        "args": ("weekly",),
    },
    "report-pack-monthly-1st": {
        "task": "workers.tasks.send_report_pack.send_report_pack",
        "schedule": crontab(hour=5, minute=0, day_of_month=1),  # 1st, 05:00 SAST
        "args": ("monthly",),
    },
    "report-schedules-every-15min": {
        "task": "workers.tasks.report_schedules.run_due_report_schedules",
        "schedule": crontab(minute="1,16,31,46"),  # due slots are on the quarter hour or later; idempotent per slot
    },
    "process-discovery-schedules-every-5min": {
        "task": "workers.tasks.process_schedules.run_due_process_schedules",
        "schedule": crontab(minute="2-59/5"),  # offset from the :00 ticks; a due slot is claimed under a row lock, one run per slot
    },
    "forced-update-check-every-15min": {
        "task": "forced_update_check",
        "schedule": crontab(minute="3,18,33,48"),  # waits for idle workers + update window
    },
    "contract-freshness-hourly": {
        "task": "workers.scheduler.contract_freshness",
        "schedule": crontab(minute=7),
    },
    "exception-escalation-every-30min": {
        "task": "workers.scheduler.escalate_exceptions",
        "schedule": crontab(minute="*/30"),
    },
    "health-samples-every-5min": {
        "task": "workers.tasks.health_samples.sample_health",
        "schedule": crontab(minute="*/5"),  # status page uptime: one row per component per 5-minute slot
    },
    "learned-monitor-interim-every-15min": {
        "task": "workers.tasks.learned_monitor_interim.check_interim",
        "schedule": crontab(minute="*/15"),  # volume of an extraction whose analysis has not finished
    },
    "health-check-every-30min": {
        "task": "workers.tasks.run_health_check.check_all_systems",
        "schedule": crontab(minute="*/30"),  # Every 30 minutes — check all system connections
    },
    "nightly-mining-all-tenants-0230": {
        "task": "workers.tasks.mining.orchestrator.nightly_mining_all_tenants",
        "schedule": crontab(hour=0, minute=30),  # 00:30 SAST
    },
    "purge-expired-0230": {
        "task": "workers.tasks.purge_expired.purge_expired",
        "schedule": crontab(hour=2, minute=30),  # 02:30 SAST: retention policy per tenant (dry run until enabled)
    },
    "webhook-deliveries-every-minute": {
        "task": "workers.tasks.webhooks.deliver_due_webhooks",
        "schedule": crontab(),  # due deliveries and retries (backoff 1, 2, 4, 8 minutes; 5 attempts)
    },
    "learned-rules-from-fixes-0145": {
        "task": "workers.tasks.fix_mining.mine_rules_from_fixes",
        "schedule": crontab(hour=1, minute=45),  # daily: propose rules stewards keep fixing by hand (never enabled)
    },
    "prune-process-events-0315": {
        "task": "workers.tasks.run_process_discovery.prune_events",
        "schedule": crontab(hour=3, minute=15),  # old process events and surplus discovery runs
    },
    "digests-every-5min": {
        "task": "workers.tasks.digests.send_due_digests",
        "schedule": crontab(minute="4-59/5"),  # due digest slots; each slot claimed once (digest_deliveries)
    },
    "ledger-anchor-nightly-0110": {
        "task": "workers.tasks.ledger.anchor_nightly",
        "schedule": crontab(hour=1, minute=10),  # 01:10 SAST: anchor each tenant's ledger head into the audit chain
    },
    "snapshots-nightly-0130": {
        "task": "workers.tasks.snapshots.nightly",
        "schedule": crontab(hour=1, minute=30),  # 01:30 SAST: seal unsealed versions, compact due tombstones, verify
    },
    "rule-tuning-nightly-0210": {
        "task": "workers.tasks.rule_tuning.nightly",
        "schedule": crontab(hour=2, minute=10),  # 02:10 SAST: rule identity back-fill, precision, demotions, review queue
    },
    "normalisation-nightly-0240": {
        "task": "workers.tasks.normalisation.nightly",
        "schedule": crontab(hour=2, minute=40),  # 02:40 SAST: learn the word list from steward decisions
    },
    "process-evidence-weekly": {
        "task": "workers.tasks.process_evidence.schedule_tick",
        "schedule": crontab(hour=2, minute=0, day_of_week="sunday"),  # Sunday 02:00 SAST: tenants set to weekly (default off)
    },
    "process-evidence-prune-0330": {
        "task": "workers.tasks.process_evidence.prune_evidence",
        "schedule": crontab(hour=3, minute=30),  # 03:30 SAST: keep MERIDIAN_EVIDENCE_KEEP evidence snapshots per system
    },
    "readiness-forecast-nightly-0210": {
        "task": "workers.tasks.readiness_forecast.nightly",
        "schedule": crontab(hour=2, minute=10),  # 02:10 SAST: daily readiness snapshot and exit forecast per wave
    },
    "cutover-nightly-0240": {
        "task": "workers.tasks.cutover.nightly",
        "schedule": crontab(hour=2, minute=40),  # 02:40 SAST: capture step timings, store the cutover simulation
    },
    "evidence-verify-nightly-0310": {
        "task": "workers.tasks.evidence.verify_nightly",
        "schedule": crontab(hour=3, minute=10),  # 03:10 SAST: verify recent evidence packs, notify on a failure
    },
    "rule-gate-reassess-0220": {
        "task": "workers.tasks.rule_gate.reassess",
        "schedule": crontab(hour=2, minute=20),  # 02:20 SAST: grandfather once, reassess provisional rules, renew suppressions
    },
    "merge-requests-expire-hourly": {
        "task": "workers.tasks.blast.expire_merge_requests",
        "schedule": crontab(minute=0),  # hourly: pending merge requests past their expiry
    },
    "reconcile-work-counts-0340": {
        "task": "workers.tasks.reconcile_work_counts.reconcile_work_counts",
        "schedule": crontab(hour=3, minute=40),  # 03:40 SAST: work_counts vs a live count, drift logged and repaired
    },
}

if EWM_FLASH_ENABLED:
    celery_app.conf.beat_schedule["ewm-flash-daily"] = {
        "task": "workers.tasks.ewm_flash.run_daily",
        "schedule": crontab(hour=0, minute=10),  # 00:10 SAST; the task reports on the SAST day just ended
    }

# Beat keeps sending while a long run holds all four slots of the single queue, so every entry that fires every
# 15 minutes or more often expires after its own interval: a tick not picked up in time is dropped, not stacked
# behind the next one. Seconds, by beat entry name (tests/test_beat_schedule.py checks coverage).
BEAT_EXPIRES = {
    "reap-orphans-every-10min": 600,
    "sync-profile-scheduler-every-5min": 300,
    "triage-sla-sweep-every-5min": 300,
    "workflow-sla-sweep-every-15min": 900,
    "stewardship-queue-populate-every-15min": 900,
    "stewardship-ai-triage-every-15min": 900,
    "report-schedules-every-15min": 900,
    "process-discovery-schedules-every-5min": 300,
    "forced-update-check-every-15min": 900,
    "health-samples-every-5min": 300,
    "learned-monitor-interim-every-15min": 900,
    "webhook-deliveries-every-minute": 60,
    "digests-every-5min": 300,
}
for _name, _secs in BEAT_EXPIRES.items():
    celery_app.conf.beat_schedule[_name]["options"] = {"expires": _secs}
