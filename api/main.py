import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.config import settings
from api.server_error import unhandled_exception_handler
from api.routes.health import router as health_router
from api.routes.upload import router as upload_router
from api.routes.upload_match import router as upload_match_router
from api.routes.versions import router as versions_router
from api.routes.findings import router as findings_router
from api.routes.analyse import router as analyse_router
from api.routes.analysis_status import router as analysis_status_router
from api.routes.reports import router as reports_router
from api.routes.report_library import router as report_library_router
from api.routes.user_guide import router as user_guide_router
from api.routes.help_videos import router as help_videos_router
from api.routes.settings import router as settings_router
from api.routes.llm_settings import router as llm_settings_router
from api.routes.connect import router as connect_router
from api.routes.writeback import router as writeback_router
from api.routes.external_db import router as external_db_router
from api.routes.cleaning import router as cleaning_router
from api.routes.migration import router as migration_router
from api.routes.staging_load import router as staging_load_router
from api.routes.ewm_load import router as ewm_load_router
from api.routes.s4_load import router as s4_load_router
from api.routes.fieldglass_load import router as fieldglass_load_router
from api.routes.cloud_load import router as cloud_load_router
from api.routes.loads import router as loads_router
from api.routes.sap_load_reconcile import router as sap_load_reconcile_router
from api.routes.instance_move import router as instance_move_router
from api.routes.load_plan import router as load_plan_router
from api.routes.exceptions import router as exceptions_router
from api.routes.source_design import router as source_design_router
from api.routes.materials import router as materials_router
from api.routes.runs import router as runs_router
from api.routes.objects import router as objects_router
from api.routes.object_records import router as object_records_router
from api.routes.record_issues import router as record_issues_router
from api.routes.work import router as work_router
from api.routes.work_analytics import router as work_analytics_router
from api.routes.triage import router as triage_router
from api.routes.remediation import router as remediation_router
from api.routes.cleansing_mode import router as cleansing_mode_router
from api.routes.rule_authoring import router as rule_authoring_router
from api.routes.rule_impact import router as rule_impact_router
from api.routes.rule_promotion import router as rule_promotion_router
from api.routes.aletheia_fix_drafts import router as aletheia_fix_drafts_router
from api.routes.fix_quality import router as fix_quality_router
from api.routes.aletheia_anomaly_rules import router as aletheia_anomaly_rules_router
from api.routes.learned_monitors import router as learned_monitors_router
from api.routes.aletheia_survivorship import router as aletheia_survivorship_router
from api.routes.system_objects import router as system_objects_router
from api.routes.field_profiles import by_version_router as field_profiles_by_version_router
from api.routes.field_profiles import router as field_profiles_router
from api.routes.pilot import router as pilot_router
from api.routes.analytics import router as analytics_router
from api.routes.contracts import router as contracts_router
from api.routes.notifications import router as notifications_router
from api.routes.users import router as users_router
from api.routes.roles import router as roles_router
from api.routes.api_keys import router as api_keys_router
from api.routes.me import router as me_router
from api.routes.preferences import router as preferences_router
from api.routes.me_notifications import router as me_notifications_router
from api.routes.systems import router as systems_router
from api.routes.sap_interfaces import router as sap_interfaces_router
from api.routes.master_records import router as master_records_router
from api.routes.merge_explain import router as merge_explain_router
from api.routes.match_depth import router as match_depth_router
from api.routes.golden_writeback import router as golden_writeback_router
from api.routes.ai_feedback import router as ai_feedback_router
from api.routes.insight_feedback import router as insight_feedback_router
from api.routes.client_errors import router as client_errors_router
from api.routes.match_rules import router as match_rules_router
from api.routes.glossary import router as glossary_router
from api.routes.relationships import router as relationships_router
from api.routes.stewardship import router as stewardship_router
from api.routes.mdm_metrics import router as mdm_metrics_router
from api.routes.sync_trigger import router as sync_trigger_router
from api.routes.rule_depth import router as rule_depth_router
from api.routes.rules import router as rules_router
from api.routes.learned_rules import router as learned_rules_router
from api.routes.field_mappings import router as field_mappings_router
from api.routes.family import router as family_router
from api.routes.licence import router as licence_router
from api.routes.config_matches import router as config_matches_router
from api.routes.config_intelligence import router as config_intelligence_router
from api.routes.config_pairing import router as config_pairing_router
from api.routes.reference_data import router as reference_data_router
from api.routes.z_object_intelligence import router as z_object_intelligence_router
from api.routes.connectivity import router as connectivity_router
from api.routes.spro_config import router as spro_config_router
from api.routes.config_impact import router as config_impact_router
from api.routes.insights import router as insights_router
from api.routes.aletheia_engine import router as aletheia_engine_router
from api.routes.assistant import router as assistant_router
from api.routes.owner_digests import router as owner_digests_router
from api.routes.lineage import router as lineage_router
from api.routes.catalogue import router as catalogue_router
from api.routes.business_process import router as business_process_router
from api.routes.events import router as events_router
from api.routes.jobs import router as jobs_router
from api.routes.schedules import router as schedules_router
from api.routes.automation_chain import router as automation_chain_router
from api.routes.academy import router as academy_router
from api.routes.snapshots import router as snapshots_router
from api.routes.ledger import router as ledger_router
from api.routes.decision_reviews import router as decision_reviews_router
from api.routes.source_guard import router as source_guard_router
from api.routes.replays import router as replays_router
from api.routes.rule_precision import router as rule_precision_router
from api.routes.key_forecasts import router as key_forecasts_router
from api.routes.normalisation import router as normalisation_router
from api.routes.process_evidence import router as process_evidence_router
from api.routes.field_usage import router as field_usage_router
from api.routes.blast import router as blast_router
from api.routes.shadow_load import router as shadow_load_router
from api.routes.readiness_forecast import router as readiness_forecast_router
from api.routes.cutover import router as cutover_router
from api.routes.evidence import router as evidence_router
from api.routes.rule_gate import router as rule_gate_router
from api.routes.attributes import router as attributes_router
from api.routes.rule_packs import router as rule_packs_router
from api.routes.exposure import router as exposure_router
from api.routes.pruning import router as pruning_router
from api.routes.value_behaviour import router as value_behaviour_router
from api.routes.simulation import router as simulation_router
from api.routes.simulate import router as simulate_router
from api.routes.depth import router as depth_router
from api.routes.wave_certificates import router as wave_certificates_router
from api.routes.impact_money import router as impact_money_router
from api.routes.webhooks import router as webhooks_router
from api.routes.drift_alerts import router as drift_alerts_router
from api.routes.contract_breaches import router as contract_breaches_router
from api.routes.extraction_changes import router as extraction_changes_router
from api.routes.mining import router as mining_router
from api.routes.process_mining import router as process_mining_router
from api.routes.process_designer import router as process_designer_router
from api.routes.process_export import router as process_export_router
from api.routes.process_discovery import router as process_discovery_router
from api.routes.admin_doctor import router as admin_doctor_router
from api.routes.audit import router as audit_router
from api.routes.survivorship_rules import router as survivorship_rules_router
from api.routes.prom_metrics import router as prom_metrics_router
from api.routes.shell import router as shell_router
from api.routes.attention import router as attention_router
from api.routes.landscape import router as landscape_router
from api.routes.command import router as command_router
from api.routes.policy_packs import router as policy_packs_router
from api.routes.sandbox import router as sandbox_router
from api.routes.digests import router as digests_router
from api.routes.record_history import router as record_history_router
from api.routes.run_predict import router as run_predict_router
from api.routes.system_update import router as system_update_router
from api.routes.retention import router as retention_router
from api.routes.actions import router as actions_router
from api.routes.explain import router as explain_router
from api.routes.people import router as people_router
from api.routes.record_links import router as record_links_router
from api.routes.rule_scope import router as rule_scope_router
from api.routes.reconcile import router as reconcile_router
from api.routes.system_compare import router as system_compare_router
from api.routes.run_timeline import router as run_timeline_router
from api.routes.views import router as views_router
from api.routes.scim import router as scim_router
from api.routes.scim_admin import router as scim_admin_router
from api.routes.status_page import router as status_page_router
from api.routes.diagnostics import router as diagnostics_router
from api.routes.theme import router as theme_router
from api.routes.compliance import router as compliance_router
# Role capability audit (step 6c, docs/roles-and-features.md).
from api.routes.admin_tools import router as admin_tools_router
from api.routes.balance import router as balance_router
from api.routes.collab import router as collab_router
from api.routes.delegations import router as delegations_router
from api.routes.workflows import router as workflows_router
from api.routes.change_requests import router as change_requests_router
from api.routes.dq_firewall import router as dq_firewall_router
from api.routes.governance import router as governance_router
from api.routes.process_analytics import router as process_analytics_router
from api.routes.grid_export import router as grid_export_router
from api.routes.share_links import router as share_links_router
from api.routes.stewardship_template import router as stewardship_template_router
from api.routes.contact_verification import router as contact_verification_router
from api.routes.semantic_types import router as semantic_types_router
from api.routes.data_collection import router as data_collection_router

from api.utils.structured_logging import configure_logging

# Install JSON or text logging before anything else logs.
configure_logging()
logger = logging.getLogger("meridian")


async def _seed_default_admin(session, env: str) -> bool:
    """Seed admin@meridian.local / "admin" (must change password) for a development deployment with no users.

    Never outside MERIDIAN_ENV=development: a well-known default login is not acceptable on a customer
    install, where the installer creates the first administrator with scripts/manage_users.py."""
    from sqlalchemy import text

    if env != "development":
        return False
    # Ensure at least one admin user exists for local auth.
    # Migration 039 FORCEs RLS on `users` — so we MUST set the
    # tenant context before the COUNT / INSERT, otherwise
    # current_setting('app.tenant_id') is empty and the ::uuid
    # cast fails.
    await session.execute(
        text("SET app.tenant_id = '00000000-0000-0000-0000-000000000001'")
    )
    user_count = await session.execute(
        text("SELECT COUNT(*) FROM users WHERE tenant_id = '00000000-0000-0000-0000-000000000001'")
    )
    if user_count.scalar() == 0:
        import uuid as _uuid
        from api.services.local_auth import hash_password
        default_pw = hash_password("admin")
        admin_id = str(_uuid.uuid4())
        await session.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, name, role, password_hash, is_active, "
                "must_change_password) "
                "VALUES (:id, '00000000-0000-0000-0000-000000000001', "
                "'admin@meridian.local', 'Admin', 'platform_admin', :pw, true, true)"
            ),
            {"id": admin_id, "pw": default_pw},
        )
        # Roles are grants: users.role mirrors this unscoped grant (rbac.recompute_users_role).
        await session.execute(
            text(
                "INSERT INTO user_role_scopes (tenant_id, user_id, role_key) "
                "VALUES ('00000000-0000-0000-0000-000000000001', :id, 'platform_admin') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": admin_id},
        )
        await session.commit()
        # The seeded password is public: sign-in answers must_change_password and the
        # interface sends the administrator to the change screen first.
        logger.info("Default admin user created: admin@meridian.local (change the password at first sign-in)")
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Meridian API starting")
    logger.info(f"LLM_PROVIDER: {settings.llm_provider}")
    logger.info(f"LICENCE_KEY: {'set' if settings.licence_key else 'not set'}")
    from api.middleware.licence import check_legacy_licence_at_startup

    check_legacy_licence_at_startup()  # logs an error with the opt-in step when a legacy licence is found

    # The keys that seal SAP passwords (CREDENTIAL_MASTER_KEY) and the stored secrets and session signing secrets
    # (MERIDIAN_DATA_KEY): without them those sit in the database in a form a database read opens. Refuse to serve.
    if settings.env != "development":
        from api.services.crypto import missing_deployment_keys

        missing = missing_deployment_keys()
        if missing:
            msg = (f"{', '.join(missing)} not set: refusing to start. Generate each with `openssl rand -hex 32` and "
                   "set it in .env (or NAME_FILE pointing at a secret file); keep a copy, stored secrets need it.")
            logger.critical(msg)
            raise RuntimeError(msg)

    # A superuser or BYPASSRLS database role turns tenant isolation off without an error: refuse to serve.
    import asyncio as _aio_guard

    from api.services.db_role_guard import UnsafeDatabaseRole, check_urls

    try:  # the async engine's URL and the sync one, each on a throwaway NullPool engine
        await _aio_guard.to_thread(check_urls, [settings.database_url, settings.database_url_sync], settings.env, "API")
    except UnsafeDatabaseRole:
        logger.critical("Database role check failed: refusing to start", exc_info=False)
        raise
    except Exception as e:  # noqa: BLE001 - an unreachable database is /health's job, not a start blocker
        logger.warning(f"Database role check skipped: {type(e).__name__}")

    # Ensure MinIO buckets exist
    try:
        from api.services.storage import ensure_buckets

        ensure_buckets()
        logger.info("MinIO buckets: OK")
    except Exception as e:
        logger.warning(f"MinIO bucket init failed: {e}")

    # Every API worker process runs this startup. One at a time, so two workers never both find no users and each
    # create the default admin.
    from sqlalchemy import text as _text

    from api.deps import engine as _engine

    _lock = None
    try:
        _lock = await _engine.connect()
        await _lock.execute(_text("SELECT pg_advisory_lock(72120261)"))
    except Exception as e:
        logger.warning(f"Startup lock unavailable: {e}")
    try:
        # Ensure dev tenant exists (local dev mode only)
        if settings.auth_mode == "local":
            try:
                from sqlalchemy import text
                from api.deps import async_session_factory

                async with async_session_factory() as session:
                    result = await session.execute(
                        text("SELECT id FROM tenants WHERE id = '00000000-0000-0000-0000-000000000001'")
                    )
                    if result.scalar():
                        logger.info("Dev tenant exists")
                    elif settings.env != "development":
                        # Production first run: the deployment tenant row only. Its modules come from the
                        # licence (LicenceMiddleware), never from this seed; the all-module dev tenant below
                        # is seeded only when MERIDIAN_ENV=development.
                        await session.execute(
                            text(
                                "INSERT INTO tenants (id, name) "
                                "VALUES ('00000000-0000-0000-0000-000000000001', 'Tenant')"
                            )
                        )
                        await session.commit()
                        logger.info("Deployment tenant created (no seeded modules: not a development env)")
                    else:
                        await session.execute(
                            text(
                                "INSERT INTO tenants (id, name, licensed_modules) "
                                "VALUES ('00000000-0000-0000-0000-000000000001', 'Dev Tenant', "
                                "ARRAY['business_partner','material_master','fi_gl','accounts_payable',"
                                "'accounts_receivable','asset_accounting', 'hcm','mm_purchasing','plant_maintenance',"
                                "'production_planning','project_system','sd_customer_master','sd_sales_orders','controlling','interface_health','s4_readiness','banking_tax',"
                                "'employee_central','compensation','benefits','payroll_integration',"
                                "'performance_goals','succession_planning','recruiting_onboarding',"
                                "'learning_management','time_attendance',"
                                "'ewms_stock','ewms_transfer_orders','batch_management','mdg_master_data',"
                                "'grc_compliance','fleet_management','transport_management','wm_interface',"
                                "'cross_system_integration','s4hc_master_data','concur_expense',"
                                "'concur_users','ariba_supplier','ariba_contracts','ariba_procurement'])"
                            )
                        )
                        await session.commit()
                        logger.info("Dev tenant created")

                    # Ensure jwt_secret exists on the dev tenant for local auth
                    from api.services.crypto import store_jwt_secret, tenant_jwt_secret

                    if not await tenant_jwt_secret(session, "00000000-0000-0000-0000-000000000001"):
                        from api.services.local_auth import generate_jwt_secret
                        await store_jwt_secret(session, "00000000-0000-0000-0000-000000000001", generate_jwt_secret())
                        await session.commit()
                        logger.info("Dev tenant jwt_secret generated")

                    await _seed_default_admin(session, settings.env)
            except Exception as e:
                logger.warning(f"Dev tenant init failed: {e}")

        # Rule catalogue + standard upload fields for every tenant, in step with this release
        try:
            import asyncio as _aio

            from api.services.tenant_seed import seed_all
            from workers.db import get_sync_engine

            seeded = await _aio.to_thread(seed_all, get_sync_engine())
            logger.info(f"Tenant catalogues: {seeded}")
        except Exception as e:
            logger.warning(f"Tenant catalogue sync failed: {e}")

        # Stored secrets onto MERIDIAN_DATA_KEY (off the legacy jwt_secret-derived key); warns when it is unset
        try:
            import asyncio as _aio2

            from api.services.crypto import reseal_all
            from workers.db import get_sync_engine as _seal_engine

            await _aio2.to_thread(reseal_all, _seal_engine())
        except Exception as e:  # noqa: BLE001 - decryption still falls back to the legacy key
            logger.warning(f"Stored secret re-seal failed: {type(e).__name__}")
    finally:
        if _lock is not None:
            try:
                await _lock.execute(_text("SELECT pg_advisory_unlock(72120261)"))
            finally:
                await _lock.close()

    # Schedule non-blocking LLM connection test in background
    import asyncio

    async def _llm_startup_test():
        try:
            await asyncio.sleep(2)  # let the rest of startup complete
            from llm.provider import test_llm_connection
            ok = await asyncio.to_thread(test_llm_connection)
            if ok:
                logger.info("LLM connection: OK")
            else:
                logger.warning("LLM connection: FAILED — check LLM_PROVIDER config")
        except Exception as e:
            logger.warning(f"LLM startup check error: {e}")

    asyncio.create_task(_llm_startup_test())

    yield

    # ── Shutdown ──────────────────────────────────────────────────────────────
    # Drain any in-flight audit_log writes so the tail of the log isn't lost
    # when the pod is recycled. Bounded so a stuck DB can't hang shutdown.
    try:
        from api.middleware.audit import flush_pending_audits

        drained = await flush_pending_audits(timeout=10.0)
        if drained:
            logger.info(f"Audit flush drained {drained} pending write(s)")
    except Exception as e:
        logger.warning(f"Audit flush error: {e}")


_API_DOCS = settings.api_docs_enabled()
app = FastAPI(title="Meridian API", version="1.0.0", lifespan=lifespan,
              docs_url="/docs" if _API_DOCS else None,
              redoc_url="/redoc" if _API_DOCS else None,
              openapi_url="/openapi.json" if _API_DOCS else None)
# Unexpected exceptions only; HTTPException keeps FastAPI's own handler.
app.add_exception_handler(Exception, unhandled_exception_handler)


async def _scim_error_handler(request, exc):  # type: ignore[no-untyped-def]
    from fastapi.responses import JSONResponse as _JSON

    from api.services.scim import MEDIA_TYPE

    return _JSON(status_code=exc.status, content=exc.body(), media_type=MEDIA_TYPE)


from api.services.scim import ScimError

# SCIM routes answer every error in the SCIM error schema (RFC 7644 section 3.12).
app.add_exception_handler(ScimError, _scim_error_handler)


async def _live_write_refused_handler(request, exc):  # type: ignore[no-untyped-def]
    from fastapi.responses import JSONResponse as _JSON

    return _JSON(status_code=exc.status, content={"detail": exc.detail})


from api.services.live_write_gate import LiveWriteRefused

# A refused SAP write (api/services/live_write_gate.py) answers as an HTTPException with the same status and detail.
app.add_exception_handler(LiveWriteRefused, _live_write_refused_handler)

# Security headers middleware
from starlette.middleware.base import BaseHTTPMiddleware

# JSON answers load nothing, so they take the strictest policy. The two HTML pages FastAPI generates for /docs
# and /redoc pull Swagger UI and ReDoc from jsdelivr, run an inline bootstrap script and (ReDoc) a blob worker,
# so they get a policy that names exactly that. The product's own pages are served by Next.js, which sets its own
# CSP in frontend/proxy.ts; nginx deliberately sets none, so the two never conflict.
_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
_DOCS_CSP = (
    "default-src 'none'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
    "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com; "
    "connect-src 'self'; worker-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        # setdefault: a route that sets its own policy keeps it (the theme logo needs a sandboxing one).
        response.headers.setdefault(
            "Content-Security-Policy", _DOCS_CSP if request.url.path in ("/docs", "/redoc") else _API_CSP,
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if "server" in response.headers:
            del response.headers["server"]
        return response

# Metrics + request-id — innermost so we time the actual handler path. Added
# first (innermost in Starlette's stack) so duration is measured inside every
# other middleware.
from api.middleware.metrics import MetricsMiddleware
app.add_middleware(MetricsMiddleware)

app.add_middleware(SecurityHeadersMiddleware)

# Object access: a steward or analyst sees only the objects assigned to them (api/services/object_access.py).
# Inside LocalAuth/Licence (reads the user and licence from request.state), outside GZip (filters plain JSON).
from api.services.object_access import ObjectScopeMiddleware
app.add_middleware(ObjectScopeMiddleware)

# Gzip compression for large JSON responses
from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1000)

# CORS — permissive because API port is internal-only (not publicly exposed).
# All browser traffic goes through the Next.js same-origin proxy on :3000.
_cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins if _cors_origins else ["*"],
    allow_credentials=bool(_cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Licence middleware — checks /api/v1/* routes
from api.middleware.licence import LicenceMiddleware
from api.middleware.tenant import TenantMiddleware
from api.middleware.audit import AuditMiddleware

# Audit middleware — logs mutations to audit_log. Added first so it sits
# innermost in the stack, after Tenant + LocalAuth have populated request.state.
app.add_middleware(AuditMiddleware)
app.add_middleware(LicenceMiddleware)
# Tenant middleware — resolves tenant_id and sets Postgres RLS context
app.add_middleware(TenantMiddleware)

# Local auth middleware — JWT verification on every /api/ route. Always mounted: Settings refuses any
# AUTH_MODE other than local/oidc, so no mode runs without it.
from api.middleware.local_auth import LocalAuthMiddleware  # noqa: E402
app.add_middleware(LocalAuthMiddleware)

# Register routers
app.include_router(health_router)
app.include_router(upload_router)
app.include_router(upload_match_router)
app.include_router(versions_router)
app.include_router(findings_router)
app.include_router(analyse_router)
app.include_router(analysis_status_router)
app.include_router(report_library_router)  # before reports_router: /reports/history, /reports/schedules
app.include_router(reports_router)
app.include_router(user_guide_router)
app.include_router(help_videos_router)
app.include_router(settings_router)
app.include_router(llm_settings_router)
app.include_router(connect_router)
app.include_router(writeback_router)
app.include_router(external_db_router)
app.include_router(cleaning_router)
app.include_router(load_plan_router)
app.include_router(migration_router)
app.include_router(staging_load_router)
app.include_router(ewm_load_router)
app.include_router(s4_load_router)
app.include_router(fieldglass_load_router)
app.include_router(cloud_load_router)
app.include_router(loads_router)
app.include_router(sap_load_reconcile_router)
app.include_router(instance_move_router)
app.include_router(exceptions_router)
app.include_router(source_design_router)
app.include_router(record_issues_router)
app.include_router(record_history_router)  # before work: /records/{module}/{key:path} would take /history
app.include_router(work_router)
app.include_router(work_analytics_router)
app.include_router(materials_router)
app.include_router(runs_router)
app.include_router(objects_router)
app.include_router(object_records_router)
app.include_router(triage_router)
app.include_router(remediation_router)
app.include_router(cleansing_mode_router)
app.include_router(rule_authoring_router)
app.include_router(rule_impact_router)
app.include_router(rule_promotion_router)
app.include_router(aletheia_fix_drafts_router)
app.include_router(fix_quality_router)
app.include_router(aletheia_anomaly_rules_router)
app.include_router(learned_monitors_router)
app.include_router(aletheia_survivorship_router)
app.include_router(system_objects_router)
app.include_router(field_profiles_router)
app.include_router(field_profiles_by_version_router)
app.include_router(pilot_router)
app.include_router(analytics_router)
app.include_router(contracts_router)
app.include_router(notifications_router)
app.include_router(users_router)
app.include_router(roles_router)
app.include_router(api_keys_router)
from api.routes.subject_requests import router as subject_requests_router
app.include_router(subject_requests_router)
app.include_router(me_router)
app.include_router(preferences_router)
app.include_router(me_notifications_router)
app.include_router(systems_router)
app.include_router(sap_interfaces_router)
from api.routes.sf_preflight import router as sf_preflight_router
app.include_router(sf_preflight_router)
from api.routes.system_overrides import router as system_overrides_router
app.include_router(system_overrides_router)
from api.routes.mapping_packs import router as mapping_packs_router
app.include_router(mapping_packs_router)
from api.routes.source_profiles import router as source_profiles_router
app.include_router(source_profiles_router)
from api.routes.sf_target_rules import router as sf_target_rules_router
app.include_router(sf_target_rules_router)
app.include_router(master_records_router)
app.include_router(merge_explain_router)
app.include_router(match_depth_router)
app.include_router(golden_writeback_router)
app.include_router(ai_feedback_router)
app.include_router(insight_feedback_router)
app.include_router(client_errors_router)
app.include_router(match_rules_router)
app.include_router(glossary_router)
app.include_router(relationships_router)
app.include_router(stewardship_router)
app.include_router(mdm_metrics_router)
app.include_router(sync_trigger_router)
app.include_router(rule_depth_router)  # before rules_router: /rules/coverage vs /rules/{rule_id}
app.include_router(rules_router)
app.include_router(learned_rules_router)
app.include_router(field_mappings_router)
app.include_router(family_router)
app.include_router(licence_router)
app.include_router(config_matches_router)
app.include_router(config_intelligence_router)
app.include_router(config_pairing_router)
app.include_router(reference_data_router)
app.include_router(z_object_intelligence_router)
app.include_router(connectivity_router)
app.include_router(spro_config_router)
app.include_router(config_impact_router)
app.include_router(insights_router)
app.include_router(aletheia_engine_router)
app.include_router(assistant_router)
app.include_router(owner_digests_router)
app.include_router(lineage_router)
app.include_router(catalogue_router)
app.include_router(business_process_router)
app.include_router(events_router)
app.include_router(jobs_router)
app.include_router(schedules_router)
app.include_router(simulation_router)
app.include_router(simulate_router)
app.include_router(depth_router)
app.include_router(wave_certificates_router)
app.include_router(impact_money_router)
app.include_router(webhooks_router)
app.include_router(drift_alerts_router)
app.include_router(contract_breaches_router)
app.include_router(extraction_changes_router)
app.include_router(mining_router)
app.include_router(process_mining_router)
app.include_router(process_designer_router)
app.include_router(process_export_router)
app.include_router(process_discovery_router)
app.include_router(admin_doctor_router)
app.include_router(audit_router)
app.include_router(survivorship_rules_router)
app.include_router(prom_metrics_router)
app.include_router(shell_router)
app.include_router(attention_router)
app.include_router(landscape_router)
app.include_router(policy_packs_router)
app.include_router(sandbox_router)
app.include_router(digests_router)
app.include_router(run_predict_router)
app.include_router(command_router)
app.include_router(system_update_router)
app.include_router(retention_router)
app.include_router(actions_router)
app.include_router(explain_router)
app.include_router(people_router)
app.include_router(record_links_router)
app.include_router(rule_scope_router)
app.include_router(reconcile_router)
app.include_router(system_compare_router)
app.include_router(run_timeline_router)
app.include_router(views_router)
app.include_router(scim_router)
app.include_router(scim_admin_router)
app.include_router(status_page_router)
app.include_router(diagnostics_router)
app.include_router(theme_router)
app.include_router(compliance_router)
for _r in (admin_tools_router, balance_router, collab_router, delegations_router, workflows_router, change_requests_router, dq_firewall_router,
           governance_router, process_analytics_router,
           grid_export_router, share_links_router, stewardship_template_router, contact_verification_router,
           semantic_types_router, data_collection_router):
    app.include_router(_r)

from api.routes.auth import router as auth_router
app.include_router(auth_router)
from api.routes.auth_mfa import router as auth_mfa_router  # noqa: E402
app.include_router(auth_mfa_router)

from api.routes.auth_oidc import admin_router as sso_admin_router, router as auth_oidc_router
app.include_router(auth_oidc_router)
app.include_router(sso_admin_router)
app.include_router(automation_chain_router)
app.include_router(academy_router)
app.include_router(snapshots_router)
app.include_router(ledger_router)
app.include_router(decision_reviews_router)
app.include_router(source_guard_router)
app.include_router(replays_router)
app.include_router(rule_precision_router)
app.include_router(key_forecasts_router)
app.include_router(normalisation_router)
app.include_router(process_evidence_router)
app.include_router(field_usage_router)
app.include_router(blast_router)
app.include_router(shadow_load_router)
app.include_router(readiness_forecast_router)
app.include_router(cutover_router)
app.include_router(evidence_router)
app.include_router(rule_gate_router)
app.include_router(attributes_router)
app.include_router(rule_packs_router)
app.include_router(exposure_router)
app.include_router(pruning_router)
app.include_router(value_behaviour_router)

from api.openapi_meta import install as _install_openapi

_install_openapi(app)  # docstring summaries and tag descriptions in GET /openapi.json
