"""Load a migration run's cleaned records into Migration Cockpit staging tables of its target system.

GET  /api/v1/migration/runs/{run_id}/staging       dry run: staging tables read from the target, the suggested
                                                   table for each load table, and the validation of each. No write.
POST /api/v1/migration/runs/{run_id}/staging/load  explicit load. ``testrun`` (the default) sends IV_TESTRUN='X' only.
                                                   Any call needs MERIDIAN_LIVE_WRITEBACK_ENABLED,
                                                   MERIDIAN_STAGING_LOAD_FUNCTION, a non-sandbox tenant, a target that
                                                   is not PRD, differs from the source and is flagged as a migration
                                                   target (check_safety), and a target that answers a ping
                                                   (auth_preflight). A real load also needs the run's four-eyes
                                                   approval (check_live_approval: approved, and by a user other than
                                                   the preparer and the one starting the load). It
                                                   validates and, when the function supports it, test-runs every
                                                   table first; any failure stops the load before the first write.
POST /api/v1/migration/runs/{run_id}/staging/template
                                                   slice P1.3: the data-collection workbook of a migration object, laid
                                                   out as the project's Cockpit template when one is sent, else as the
                                                   object's staging tables read from the target (read only, never a PRD
                                                   system); help, DDIC dropdowns and the run's rows prefilled.
POST /api/v1/migration/runs/{run_id}/staging/template/cockpit-file
                                                   the filled workbook written into the Cockpit template, in its own
                                                   format: the file the customer uploads in the Migration Cockpit.

The service (api/services/migration/staging_load.py) states the function module interface and what is discovered.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import _audit, _load_approval, _read_workbook, _set_rls
from api.services.rbac import current_user_id, require_permission, scope_from_path

router = APIRouter(prefix="/api/v1/migration", tags=["migration"], dependencies=[Depends(licensed_module())])


class StagingLoadIn(BaseModel):
    migration_object: Optional[str] = Field(None, max_length=120)
    # load table -> staging table; omitted tables use the suggestion
    tables: dict[str, str] = Field(default_factory=dict)
    testrun: bool = True


def _work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str], chosen: dict[str, str],
          mode: str) -> dict:
    """mode: dry (validate only), test (IV_TESTRUN), load (validate, test-run, then write)."""
    from api.config import settings
    from api.services.golden_writeback import connect_system
    from api.services.migration import staging_load as sl
    from api.services.migration.export import load_run_tables
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = s.execute(text("SELECT * FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                        {"r": run_id, "t": tenant_id}).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        if run.status not in ("analysed", "exported"):
            raise HTTPException(status_code=409, detail="The run has not finished analysing.")
        if not run.dest_system_id:
            raise HTTPException(status_code=409, detail="The run has no target system.")
        tables, _ = load_run_tables(s, run)
        conn = None
        try:
            if mode != "dry":
                why = sl.target_refusal(_system(s, run.source_system_id), _system(s, run.dest_system_id), write=True)
                if why:
                    raise HTTPException(status_code=409, detail=why)
            conn = connect_system(s, tenant_id, str(run.dest_system_id))
            if mode != "dry":
                from api.services.migration.instance_move import auth_preflight

                why = auth_preflight(conn)
                if why:
                    raise HTTPException(status_code=502, detail=why)
            if not hasattr(conn, "call"):
                raise HTTPException(status_code=409, detail="Staging tables need an RFC connection to the target.")
            found = sl.discover(conn, migration_object)
            if not found["available"]:
                raise HTTPException(status_code=409, detail=f"{sl.MAPPING_TABLE} is not in the target system.")
            staging = found["tables"]
            pick = {**sl.suggest({t: list(df.columns) for t, df in tables.items()}, staging),
                    **{k: v for k, v in chosen.items() if k in tables}}
            unknown = [v for v in pick.values() if v not in staging]
            if unknown:
                raise HTTPException(status_code=422, detail=f"Not a staging table of this object: {unknown[0]}")
            checks = [{"table": t, "staging_table": st, **sl.validate(tables[t], staging[st])} for t, st in pick.items()]
            out = {"mapping": found["mapping"], "staging_tables": {t: [f.__dict__ for f in fs] for t, fs in staging.items()},
                   "unmatched": [t for t in tables if t not in pick], "checks": checks,
                   "ok": bool(checks) and all(c["ok"] for c in checks),
                   "function": settings.staging_load_function or None, "results": []}
            if mode == "dry" or not out["ok"]:
                return out
            writer: sl.StagingWriter = sl.FunctionModuleWriter(conn, settings.staging_load_function)
            tests = [writer.write(st, tables[t], staging[st], testrun=True) for t, st in pick.items()]
            out["results"] = tests
            if mode == "test" or any(r["status"] not in ("checked", "skipped") for r in tests):
                return out
            out["results"] = []
            for t, st in pick.items():
                r = writer.write(st, tables[t], staging[st], testrun=False)
                out["results"].append(r)
                if r["status"] != "written":
                    break  # ponytail: no rollback of tables already written; the staging data is re-loadable in the Cockpit
            return out
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        finally:
            if conn is not None and hasattr(conn, "close"):
                conn.close()


def _system(s, sid) -> dict:
    """The sap_systems row check_safety and the PRD check read; {} for a run without that system."""
    if not sid:
        return {}
    row = s.execute(text("SELECT id, name, system_type, host, client, sysnr, base_url, company_id, migration_target, "
                         "environment FROM sap_systems WHERE id = :s"), {"s": str(sid)}).mappings().first()
    return dict(row) if row else {"id": str(sid)}


def _store_log(tenant_id: str, run_id: uuid.UUID, results: list[dict]) -> None:
    """Wave 4: keep the messages the load returned as a load log of the run (source ``staging_load``), so the shadow
    load can count them. They carry a type and a text and no record key. Never fails the load: it already ran."""
    import logging

    from api.config import settings

    if not settings.shadow_load:
        return
    try:
        from api.services.migration import shadow_load
        from workers.db import get_sync_engine, tenant_session

        with tenant_session(get_sync_engine(), tenant_id) as s:
            shadow_load.store_staging_log(s, tenant_id, str(run_id), results)
            s.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger("meridian.shadow_load").warning("staging load messages not stored", exc_info=True)


@router.get("/runs/{run_id}/staging")
async def staging_dry_run(
    run_id: uuid.UUID,
    migration_object: Optional[str] = Query(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """Dry run: reads the staging metadata from the target and validates the run's load tables. Writes nothing."""
    await _set_rls(db, tenant.id)
    return await run_in_threadpool(_work, str(tenant.id), run_id, migration_object, {}, "dry")


@router.post("/runs/{run_id}/staging/load")
async def staging_load(
    run_id: uuid.UUID,
    body: StagingLoadIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """Explicit load into the staging tables (or a test run). Gated by the server flag, the sandbox and four eyes."""
    from api.config import settings
    from api.services.sandbox import held_back

    await _set_rls(db, tenant.id)
    if not settings.live_writeback_enabled:
        raise HTTPException(status_code=403, detail="Live write-back is off on this server.")
    if not settings.staging_load_function:
        raise HTTPException(status_code=409, detail="No staging load function is configured for this server.")
    if await held_back(db, tenant.id, "write_back", "staging", str(run_id)):
        await db.commit()
        return {"status": "skipped", "reason": "sandbox"}
    if not body.testrun:
        from api.services.migration.instance_move import check_live_approval

        a = await _load_approval(db, tenant, run_id)
        me = current_user_id(request)
        refused = check_live_approval({"decision": a.decision, "decided_by": a.decided_by} if a.decision else None,
                                      str(me) if me else None)
        if refused:
            raise HTTPException(status_code=refused[0], detail=refused[1])
    out = await run_in_threadpool(_work, str(tenant.id), run_id, body.migration_object, body.tables,
                                  "test" if body.testrun else "load")
    await run_in_threadpool(_store_log, str(tenant.id), run_id, out["results"])
    await _audit(db, tenant, request, "staging_testrun" if body.testrun else "staging_load", run_id, 200,
                 {"by": str(current_user_id(request)), "migration_object": body.migration_object,
                  "results": [{k: r.get(k) for k in ("table", "status", "rows", "reason")} for r in out["results"]]})
    await db.commit()
    return out


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _template_work(tenant_id: str, run_id: uuid.UUID, migration_object: Optional[str],
                   template: Optional[tuple[bytes, str]]) -> tuple[bytes, dict]:
    """The collection workbook (cockpit_templates.build) with the run's load tables as the prefill."""
    from api.services.golden_writeback import connect_system
    from api.services.migration import cockpit_templates as ct
    from api.services.migration import staging_load as sl
    from api.services.migration.export import load_run_tables
    from api.services.migration.workbook_formats import WorkbookError
    from sap import ddic_target_rules
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run = s.execute(text("SELECT * FROM migration_runs WHERE id = :r AND tenant_id = :t"),
                        {"r": run_id, "t": tenant_id}).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found.")
        if run.status not in ("analysed", "exported"):
            raise HTTPException(status_code=409, detail="The run has not finished analysing.")
        tables, dictionary = load_run_tables(s, run)
        if template:
            try:
                sheets = ct.from_template(*template)
            except WorkbookError as e:
                raise HTTPException(status_code=422, detail=str(e))
        else:
            if not run.dest_system_id:
                raise HTTPException(status_code=409, detail="Send the Cockpit template, or give the run a target system.")
            why = sl.target_refusal(_system(s, run.source_system_id), _system(s, run.dest_system_id), write=False)
            if why:
                raise HTTPException(status_code=409, detail=why)
            conn = None
            try:
                conn = connect_system(s, tenant_id, str(run.dest_system_id))
                if not hasattr(conn, "call"):
                    raise HTTPException(status_code=409, detail="Staging tables need an RFC connection to the target.")
                found = sl.discover(conn, migration_object)
            except SAPConnectorError as e:
                raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
            finally:
                if conn is not None and hasattr(conn, "close"):
                    conn.close()
            if not found["tables"]:
                raise HTTPException(status_code=409, detail="The target has no staging tables for this object.")
            sheets = ct.from_staging(found["tables"])
        # check-table codes from the configuration Meridian already synced for the target (no call to it)
        config = ddic_target_rules.config_rows(s, str(run.dest_system_id)) if run.dest_system_id else {}
    prefill = {t: df.to_dict(orient="records") for t, df in tables.items()}
    marker = ct.marker_of(None, version_id=str(run_id), basis="template" if template else "staging",
                          template_file=template[1] if template else None, migration_object=migration_object)
    return ct.build(sheets, dictionary, prefill=prefill, config=config, marker=marker)


@router.post("/runs/{run_id}/staging/template", response_class=Response)
async def staging_template(
    run_id: uuid.UUID,
    request: Request,
    template: Optional[UploadFile] = File(None),
    migration_object: Optional[str] = Form(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The data-collection workbook of a Migration Cockpit object: the layout of the sent Cockpit template, else of
    the object's staging tables read from the target. Writes nothing to any system."""
    tpl = (await _read_workbook(template), template.filename or "template.xml") if template else None
    await _set_rls(db, tenant.id)
    content, summary = await run_in_threadpool(_template_work, str(tenant.id), run_id, migration_object, tpl)
    await _audit(db, tenant, request, "staging_template", run_id, 200,
                 {"migration_object": migration_object, "basis": "template" if tpl else "staging",
                  "sheets": len(summary["sheets"]), "prefilled_rows": summary["prefilled_rows"]})
    await db.commit()
    return Response(content, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename=collection_{run_id}.xlsx",
                             "X-Meridian-Prefilled-Rows": str(summary["prefilled_rows"]),
                             "X-Meridian-Required-Blank": str(summary["required_blank"])})


@router.post("/runs/{run_id}/staging/template/cockpit-file", response_class=Response)
async def staging_cockpit_file(
    run_id: uuid.UUID,
    filled: UploadFile = File(...),
    template: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The filled collection workbook written into the project's Cockpit template, in the template's own format:
    the file to upload in the Migration Cockpit. A formula or Excel error is refused with its cell."""
    import re

    from api.services import sf_roundtrip as rt
    from api.services.migration import cockpit_templates as ct
    from api.services.migration.workbook_formats import WorkbookError, media_type

    data, tpl = await _read_workbook(filled), await _read_workbook(template)
    name = template.filename or "template.xml"
    try:
        out, ext = await run_in_threadpool(ct.to_cockpit, data, tpl, name, filled.filename or "filled.xlsx")
    except rt.InvalidValues as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.rows[:200]})
    except (rt.RoundTripError, WorkbookError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", name.rsplit(".", 1)[0]) or "cockpit"
    return Response(out, media_type=media_type(ext),
                    headers={"Content-Disposition": f"attachment; filename={stem}_filled.{ext}"})
