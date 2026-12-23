"""Business Process Document API -- L1-L5 process readiness."""

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services.rbac import require_permission, scope_from_path
from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1/business-process", tags=["business-process"], dependencies=[Depends(licensed_module())])
logger = logging.getLogger("meridian.business_process")

NO_PROCESS_DEFINITION = "no_process_definition"


@router.get("/{version_id}/{module}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_business_process(
    version_id: str,
    module: str,
    system_id: str = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Generate L1-L5 business process document for a module and version."""
    await db.execute(text(f"SET app.tenant_id = \'{str(tenant.id)}\'"))

    # Load findings for this version
    result = await db.execute(
        text("""
            SELECT check_id, pass_rate, affected_count, severity,
                   details->>'message' as message, module, details->>'error' as error
            FROM findings
            WHERE version_id = :vid AND tenant_id = :tid
        """),
        {"vid": version_id, "tid": str(tenant.id)},
    )
    rows = result.fetchall()
    findings_by_check = {
        r[0]: {"pass_rate": float(r[1]) if r[1] is not None else None,
               "affected_count": r[2], "severity": r[3],
               "message": r[4] or "", "error": r[6]}
        for r in rows
    }

    # Load SPRO config (baseline fallback)
    from api.services.spro_reader import SPROReader

    from api.services.source_design import live_config_for_version
    system_type, live_cfg = await live_config_for_version(db, version_id)
    reader = SPROReader(system_type, None, snapshot_loader=live_cfg.get)
    try:
        spro_config_dfs = reader.read_config(module)
    except ValueError:
        # no SPRO/FO tables registered for this object: its process steps still read, without config notes
        spro_config_dfs = {}
    spro_config = {
        t: df.to_dict(orient="records") if not df.empty else []
        for t, df in spro_config_dfs.items()
    }

    # Load config impact results
    impact_result = await db.execute(
        text("SELECT feature, system, status, blocking_findings, "
             "total_affected_records, opportunity_cost_summary "
             "FROM config_impact_results "
             "WHERE version_id = :vid AND tenant_id = :tid"),
        {"vid": version_id, "tid": str(tenant.id)},
    )
    config_impact = [
        {"feature": r[0], "system": r[1], "status": r[2],
         "blocking_findings": r[3], "total_affected_records": r[4],
         "opportunity_cost_summary": r[5]}
        for r in impact_result.fetchall()
    ]

    from api.services.process_writer import generate_process_document

    # L6: the field actions of the system's newest evidence run (None: no evidence, every activity then has l6 [])
    actions, l6_evidence = None, None
    from api.config import settings
    if settings.process_evidence:
        from api.services.process_discovery import field_actions as fa
        sid = (await db.execute(text("SELECT metadata->>'system_id' FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = CAST(:t AS uuid)"),
                                {"v": version_id, "t": str(tenant.id)})).scalar()
        if sid:
            by_l5, l6_evidence = await db.run_sync(lambda s: fa.by_l5(s, str(tenant.id), sid))
            actions = by_l5 if l6_evidence else None

    doc = generate_process_document(module, findings_by_check, spro_config, config_impact,
                                    field_actions=actions, l6_evidence=l6_evidence)
    if not doc:
        # the process page reads an empty list as "this object has no process definition"
        return {"version_id": version_id, "module": module, "processes": [], "reason": NO_PROCESS_DEFINITION}
    return {"version_id": version_id, "module": module, "processes": doc}
