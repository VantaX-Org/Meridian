"""SAP EWM as a load destination (phase P3). Meridian writes nothing to EWM: SAP's own uploads do.

GET  /api/v1/migration/ewm/objects                  P3.1: the EWM load objects (the five Migration Cockpit objects,
                                                    the /SCWM/SBUP and /SCWM/SRTUP uploads) in waves, with the
                                                    predecessors SAP documents and the prerequisites outside EWM.
POST /api/v1/migration/runs/{run_id}/ewm/file-template
                                                    P3.2: the collection workbook of a bin (kind=bins) or sortation
                                                    (kind=sortation) upload, laid out as the structure read from the
                                                    target's DDIC, prefilled from the run's LE-WM LAGP rows.
POST /api/v1/migration/runs/{run_id}/ewm/file/check the dry run of a filled upload workbook: the target's rules (P1.1).
                                                    SAP documents no simulation mode for these uploads (docs/load/gaps.md R11).
POST /api/v1/migration/runs/{run_id}/ewm/file       the semicolon separated file to upload in /SCWM/SBUP or
                                                    /SCWM/SRTUP, only when the dry run has no error.
POST /api/v1/migration/runs/{run_id}/ewm/reconcile  P3.3: bins (/SCWM/LAGP) and quants (/SCWM/AQUA) read back over
                                                    RFC_READ_TABLE for one EWM warehouse and compared per bin and per
                                                    bin, product and batch. Reads only; never a PRD system, nor the
                                                    source.

The Cockpit objects use the staging routes (staging_load.py) with the project's Cockpit template. What is cited
and what is a gap: api/services/migration/ewm_load.py.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal, Optional

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.migration import _audit, _read_workbook, _set_rls
from api.routes.sap_load_reconcile import ReconcileOut
from api.routes.staging_load import XLSX, _run, _system
from api.services.rbac import require_permission, scope_from_path

router = APIRouter(prefix="/api/v1/migration", tags=["migration"], dependencies=[Depends(licensed_module())])

FileKind = Literal["bins", "sortation"]


class EwmOrderOut(BaseModel):
    """load_plan.derived_order of the chosen objects, with each object's registry entry and prerequisites."""
    order: list[str]
    wave: dict[str, int]
    edges: list[dict[str, Any]]
    cycles: list[dict[str, Any]]
    prerequisites: dict[str, list[str]]
    objects: dict[str, dict[str, Any]]


class EwmFileCheckOut(BaseModel):
    """The target rules on a filled upload workbook: counts only, no values."""
    kind: str
    rows: int
    errors: int
    warnings: int
    records: int
    rules: int
    not_run: int
    by_rule: list[dict[str, Any]]
    simulation: str


class EwmReconcileOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lgnum: str
    source: str
    bins: Optional[ReconcileOut] = None
    quants: Optional[ReconcileOut] = None
    notes: list[str]


NO_SIMULATION = ("SAP documents no simulation mode for /SCWM/SBUP or /SCWM/SRTUP (docs/load/gaps.md R11): this dry run is "
                 "Meridian's target rules on the file's rows.")


@router.get("/ewm/objects", response_model=EwmOrderOut)
async def ewm_objects(
    chosen: Optional[list[str]] = Query(None, max_length=20),
    _role: str = Depends(require_permission("view")),
):
    """The EWM load objects in load order. ``chosen``: the objects this project loads (default the five Cockpit
    objects); a file upload stands in for the Cockpit object of the same data."""
    from api.services.migration import ewm_load as ewm

    try:
        return ewm.order(chosen)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _target(s: Any, tenant_id: str, run_id: uuid.UUID) -> tuple[Any, Any]:
    """(run, the target's dictionary: the bundle overlaid with its live DDIC)."""
    from api.services.source_design import dictionary_for

    run = _run(s, tenant_id, run_id)
    return run, dictionary_for(s, str(run.dest_system_id))


def _source_tables(s: Any, run: Any, names: set[str]) -> dict[str, pd.DataFrame]:
    """The run's source tables as extracted (the LE-WM LAGP, LQUA), before any mapping."""
    from sqlalchemy import text

    from api.services.source_design import dictionary_for
    from workers.dataset import load_dataset

    meta = (s.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v"),
                      {"v": run.source_version_id}).scalar() or {})
    if not meta.get("dataset_path"):
        return {}
    frames = load_dataset(meta["dataset_path"], dictionary_for(s, run.source_system_id), run.modules, tables=names)[0]
    return {n: df for n, df in frames.frames.items() if n in names and isinstance(df, pd.DataFrame)}


def _template_work(tenant_id: str, run_id: uuid.UUID, kind: str, lgnum: Optional[str],
                   activities: dict[str, str]) -> tuple[bytes, dict]:
    from api.services.migration import ewm_load as ewm
    from sap import ddic_target_rules
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, dictionary = _target(s, tenant_id, run_id)
        lagp = _source_tables(s, run, {"LAGP"}).get("LAGP")
        config = ddic_target_rules.config_rows(s, str(run.dest_system_id))
    alpha = 0
    if lagp is None:
        rows: list[dict] = []
    elif kind == "bins":
        rows = ewm.prefill_bins(lagp, lgnum)
    else:
        got = ewm.prefill_sortation(lagp, activities, lgnum)
        rows, alpha = got["rows"], got["alphanumeric"]
    try:
        data, summary = ewm.build_file_template(dictionary, kind, rows, config,
                                                {"version_id": str(run_id), "lgnum": lgnum or ""})
    except ewm.EwmFileError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return data, {**summary, "alphanumeric_sort_values": alpha, "source_bins": 0 if lagp is None else len(lagp)}


@router.post("/runs/{run_id}/ewm/file-template", response_class=Response)
async def ewm_file_template(
    run_id: uuid.UUID,
    request: Request,
    kind: FileKind = Form(...),
    lgnum: Optional[str] = Form(None, max_length=4),
    activities: Optional[str] = Form(None, max_length=4000),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The collection workbook of a bin or sortation upload. ``lgnum``: the EWM warehouse number, which replaces the
    ERP one (as SAP's download does). ``activities``: JSON {activity: warehouse process category 8 or 2}, the
    target's activities the sortation rows are made for. Writes nothing to any system."""
    try:
        acts = {str(k): str(v) for k, v in (json.loads(activities) if activities else {}).items()}
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="activities: a JSON object {activity: process category}.")
    await _set_rls(db, tenant.id)
    data, summary = await run_in_threadpool(_template_work, str(tenant.id), run_id, kind, lgnum, acts)
    await _audit(db, tenant, request, "ewm_file_template", run_id, 200,
                 {"kind": kind, "prefilled_rows": summary["prefilled_rows"]})
    await db.commit()
    return Response(data, media_type=XLSX,
                    headers={"Content-Disposition": f"attachment; filename=ewm_{kind}_{run_id}.xlsx",
                             "X-Meridian-Prefilled-Rows": str(summary["prefilled_rows"]),
                             "X-Meridian-Alphanumeric-Sort-Values": str(summary["alphanumeric_sort_values"])})


def _file_work(tenant_id: str, run_id: uuid.UUID, data: bytes, name: str) -> tuple[str, pd.DataFrame, dict, Any]:
    """(kind, rows, dry run, the target's dictionary) of a filled upload workbook made for this run."""
    from api.services import sf_roundtrip as rt
    from api.services import sf_target_rules_store as store
    from api.services.migration import ewm_load as ewm
    from sap import ddic_target_rules
    from workers.db import get_sync_engine, tenant_session

    try:
        kind, df, marker = ewm.filled(data, name)
    except rt.InvalidValues as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.rows[:200]})
    except (rt.RoundTripError, ewm.EwmFileError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    if str(marker.get("version_id") or "") != str(run_id):
        raise HTTPException(status_code=422, detail="This workbook was made for another run.")
    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, dictionary = _target(s, tenant_id, run_id)
        sid = str(run.dest_system_id)
        rules = store.load(s, tenant_id, sid)["rules"]
        spec = ewm.OBJECTS[ewm.FILES[kind]]
        if not any(r.get("set") in (spec["table"], spec["structure"]) for r in rules):
            # no stored rules for this table yet: P1.1's generator on the target's dictionary, as it would store them
            rules = ddic_target_rules.generate(dictionary, {spec["table"]: "ewm_load",
                                                            spec["structure"]: "ewm_load"})["rules"]
        values = ddic_target_rules.values_from_config(ddic_target_rules.config_rows(s, sid), rules)
    return kind, df, ewm.dry_run(dictionary, kind, df, rules, values), dictionary


@router.post("/runs/{run_id}/ewm/file/check", response_model=EwmFileCheckOut)
async def ewm_file_check(
    run_id: uuid.UUID,
    filled: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The dry run of a filled upload workbook: the target's rules on every row. Nothing is sent anywhere."""
    data = await _read_workbook(filled)
    await _set_rls(db, tenant.id)
    kind, _, res, _ = await run_in_threadpool(_file_work, str(tenant.id), run_id, data, filled.filename or "f.xlsx")
    return {**res, "kind": kind, "simulation": NO_SIMULATION}


@router.post("/runs/{run_id}/ewm/file", response_class=Response)
async def ewm_file(
    run_id: uuid.UUID,
    request: Request,
    filled: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("export", scope=scope_from_path)),
):
    """The upload file for /SCWM/SBUP or /SCWM/SRTUP: refused while the dry run finds an error."""
    from api.services.migration import ewm_load as ewm

    data = await _read_workbook(filled)
    await _set_rls(db, tenant.id)
    kind, df, res, dictionary = await run_in_threadpool(_file_work, str(tenant.id), run_id, data,
                                                        filled.filename or "f.xlsx")
    if res["errors"]:
        raise HTTPException(status_code=422, detail={"message": f"{res['errors']} rows break the target's rules. "
                                                                "Run the check, fix them and try again.",
                                                     "by_rule": res["by_rule"]})
    try:
        out = ewm.to_csv(dictionary, kind, df)
    except ewm.EwmFileError as e:
        raise HTTPException(status_code=422, detail={"message": str(e), "cells": e.cells[:200]})
    await _audit(db, tenant, request, "ewm_file", run_id, 200, {"kind": kind, "rows": len(df)})
    await db.commit()
    return Response(out, media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=ewm_{kind}_{run_id}.csv"})


def _reconcile_work(tenant_id: str, run_id: uuid.UUID, lgnum: str, bins: Optional[pd.DataFrame],
                    products: Optional[dict[str, str]]) -> dict:
    from api.routes import sap_load_reconcile as slr
    from api.services.migration import ewm_load as ewm
    from api.services.migration import sap_reconcile as sr
    from api.services.migration import staging_load as sl
    from sap.base import SAPConnectorError
    from workers.db import get_sync_engine, tenant_session

    with tenant_session(get_sync_engine(), tenant_id) as s:
        run, dictionary = _target(s, tenant_id, run_id)
        why = sl.target_refusal(_system(s, run.source_system_id), _system(s, run.dest_system_id), write=False)
        if why:
            raise HTTPException(status_code=409, detail=why)
        src = _source_tables(s, run, {"LAGP", "LQUA"})
        source = "filled" if bins is not None else "run"
        if bins is None and "LAGP" in src:
            bins = pd.DataFrame(ewm.prefill_bins(src["LAGP"], lgnum))
        lagp = dictionary.table(ewm.LAGP)
        compare = [c for c in (bins.columns if bins is not None else []) if lagp and c in lagp.fields
                   and c not in ("LGNUM", "LGPLA")]
        out: dict[str, Any] = {"lgnum": lgnum, "source": source, "bins": None, "quants": None, "notes": []}
        conn = slr._connect(s, tenant_id, str(run.dest_system_id))
        try:
            if bins is not None and len(bins):
                out["bins"] = slr._public(sr.reconcile_bins(conn, lgnum, bins, compare))
            else:
                out["notes"].append("No bins to compare: the run has no LAGP rows and no filled workbook was sent.")
            if "LQUA" in src and len(src["LQUA"]):
                res = sr.reconcile_quants(conn, lgnum, ewm.expected_quants(src["LQUA"]), products)
                out["quants"] = slr._public(res)
                out["notes"] += res["undo"]["notes"]
            else:
                out["notes"].append("No quants to compare: the run has no LQUA rows.")
        except SAPConnectorError as e:
            raise HTTPException(status_code=502, detail=f"Target system: {e}"[:300])
        finally:
            conn.close()
    return out


@router.post("/runs/{run_id}/ewm/reconcile", response_model=EwmReconcileOut)
async def ewm_reconcile(
    run_id: uuid.UUID,
    request: Request,
    lgnum: str = Form(..., min_length=1, max_length=4),
    filled: Optional[UploadFile] = File(None),
    products: Optional[str] = Form(None, max_length=2_000_000),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("apply", scope=scope_from_path)),
):
    """After the upload: the EWM warehouse ``lgnum``'s bins and quants read back and compared with what was loaded
    (the filled bin workbook when sent, else the run's LAGP rows; the run's LQUA rows). ``products``: JSON
    {MATID: material number}, when the project has it. Reads only."""
    from api.services import sf_roundtrip as rt
    from api.services.migration import ewm_load as ewm

    bins = None
    if filled is not None:
        try:
            kind, bins, marker = ewm.filled(await _read_workbook(filled), filled.filename or "f.xlsx")
        except (rt.RoundTripError, ewm.EwmFileError) as e:
            raise HTTPException(status_code=422, detail=str(e))
        if kind != "bins" or str(marker.get("version_id") or "") != str(run_id):
            raise HTTPException(status_code=422, detail="Send the filled bin workbook of this run.")
    try:
        pmap = {str(k): str(v) for k, v in json.loads(products).items()} if products else None
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="products: a JSON object {MATID: material number}.")
    await _set_rls(db, tenant.id)
    out = await run_in_threadpool(_reconcile_work, str(tenant.id), run_id, lgnum, bins, pmap)
    await _audit(db, tenant, request, "ewm_reconcile", run_id, 200,
                 {"lgnum": lgnum, **{k: (out[k] or {}).get("summary", {}).get("records") for k in ("bins", "quants")}})
    await db.commit()
    return out
