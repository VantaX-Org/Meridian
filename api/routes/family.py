"""NXT family link: NXT Jidoku (SAP implementation lifecycle) and NXT Meridian (data quality and migration).

Each product runs on its own. When a project uses both, NXT_FAMILY_ENABLED=1 turns this link on:

- Jidoku sends a target package (the target system's fields, types, mandatory flags and picklists per object).
  Meridian adds each field as an unmapped field mapping, so the migration workbook and rules see the target shape.
  Existing mappings are never overwritten.
- Jidoku reads a DQ result per object: the latest finished run's score, whether it is load ready, and the
  critical and high findings that block the load.

With the flag off every route answers 404, as if the link did not exist. Contract: docs/nxt-family-contract.md.
"""

from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.field_mappings import _set_rls
from api.services.rbac import require_permission, write_audit
from api.services.version_status import finished_sql

router = APIRouter(prefix="/api/v1/family", tags=["nxt-family"])

CONTRACT_VERSION = "1"
# Jidoku types are SF / S/4 metadata types; field_mappings knows four.
_TYPE_MAP = {"date": "date", "datetime": "date", "boolean": "boolean", "bool": "boolean",
             "number": "number", "int": "number", "integer": "number", "decimal": "number", "double": "number"}


def _enabled() -> None:
    if os.getenv("NXT_FAMILY_ENABLED", "").lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=404, detail="Not found")


class TargetField(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    label: Optional[str] = Field(None, max_length=255)
    type: str = "string"
    required: bool = False
    picklist: Optional[str] = Field(None, max_length=255)


class TargetObject(BaseModel):
    entity: str = Field(min_length=1, max_length=255)
    module: str = Field(min_length=1, max_length=100)
    fields: list[TargetField] = Field(default_factory=list, max_length=5000)


class TargetPackage(BaseModel):
    contract_version: str
    engagement_id: str = Field(min_length=1, max_length=200)
    product: str = Field(min_length=1, max_length=100)
    objects: list[TargetObject] = Field(max_length=500)
    source: dict = Field(default_factory=dict)


@router.post("/jidoku/target-package", dependencies=[Depends(_enabled)])
async def receive_target_package(
    body: TargetPackage,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("manage_field_mappings")),
) -> dict:
    """Add the target package's fields as unmapped field mappings. Returns how many were added and how many were
    already there (kept as they are)."""
    if body.contract_version != CONTRACT_VERSION:
        raise HTTPException(status_code=422, detail=f"Unsupported contract_version; this Meridian speaks {CONTRACT_VERSION}")
    await _set_rls(db, tenant.id)
    added = kept = 0
    for obj in body.objects:
        for f in obj.fields:
            dtype = _TYPE_MAP.get(f.type.lower(), "string")
            notes = "; ".join(filter(None, [
                f"Target {obj.entity} ({body.product}) from NXT Jidoku engagement {body.engagement_id}",
                "mandatory in target" if f.required else None,
                f"picklist {f.picklist}" if f.picklist else None,
            ]))
            row = (await db.execute(text("""
                INSERT INTO field_mappings (tenant_id, module, standard_field, standard_label, customer_field,
                                            customer_label, data_type, is_mapped, notes)
                VALUES (:tid, :module, :field, :label, NULL, NULL, :dtype, false, :notes)
                ON CONFLICT (tenant_id, module, standard_field) DO NOTHING
                RETURNING id"""), {"tid": str(tenant.id), "module": obj.module, "field": f.name,
                                   "label": f.label or f.name, "dtype": dtype, "notes": notes})).fetchone()
            if row is None:
                kept += 1
            else:
                added += 1
    await write_audit(db, tenant.id, request, "family.target_package", "engagement", body.engagement_id, None,
                      {"product": body.product, "objects": len(body.objects), "added": added, "kept": kept,
                       "source": body.source})
    await db.commit()
    return {"contract_version": CONTRACT_VERSION, "added": added, "kept": kept}


@router.get("/jidoku/dq-result/{module}", dependencies=[Depends(_enabled)])
async def dq_result(
    module: str,
    engagement_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
) -> dict:
    """The latest finished run's result for one object, in the family contract's dq_result shape."""
    await _set_rls(db, tenant.id)
    t = str(tenant.id)
    run = (await db.execute(text(f"""
        SELECT id::text AS v, run_at, dqs_summary->:m AS summ FROM analysis_versions
         WHERE tenant_id = CAST(:t AS uuid) AND {finished_sql()} AND dqs_summary ? :m
           AND metadata->>'purpose' IS DISTINCT FROM 'process_discovery'
         ORDER BY run_at DESC, id DESC LIMIT 1"""), {"t": t, "m": module})).mappings().first()
    if run is None or not isinstance(run["summ"], dict):
        raise HTTPException(status_code=404, detail="The object has no finished run")
    blocking = (await db.execute(text(
        "SELECT check_id, severity, affected_count FROM findings WHERE version_id = CAST(:v AS uuid) "
        "AND tenant_id = CAST(:t AS uuid) AND module = :m AND severity IN ('critical','high') AND affected_count > 0 "
        "ORDER BY affected_count DESC, check_id LIMIT 200"), {"v": run["v"], "t": t, "m": module})).mappings().all()
    score = run["summ"].get("composite_score")
    return {
        "contract_version": CONTRACT_VERSION,
        "engagement_id": engagement_id,
        "object": module,
        "run_id": run["v"],
        "run_at": run["run_at"].isoformat() if run["run_at"] else None,
        "source_dqs": round(float(score), 2) if score is not None else None,
        "load_ready": not blocking,
        "blocking_issues": [dict(b) for b in blocking],
    }
