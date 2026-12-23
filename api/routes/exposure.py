"""Exposure endpoints (docs/phase2/W3-process-spec.md section 13.5): open documents of master records with failing
records. Not a loss. An amount is shown only when it is the stored value of documents that can be listed; when the
evidence snapshot was purged, or the kind was not read, there is no amount.

Paths are written in full under /api/v1 because the section mixes /systems/{system_id}/... and top-level paths.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import blast, proven_cost
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1", tags=["exposure"])

LABEL = {
    "exposure_open_payables": "Open payables of vendors with failing records",
    "exposure_open_receivables": "Open receivables of customers with failing records",
    "exposure_open_purchase_orders": "Open purchase orders of vendors with failing records",
    "exposure_open_sales_orders": "Open sales orders of customers with failing records",
    "exposure_invoices_in_process": "Invoices in process of vendors with failing records",
    "exposure_billing_not_posted": "Billing documents not posted of customers with failing records",
}


class ExposureRow(BaseModel):
    metric: str
    label: str
    kind: str
    documents: int
    by_currency: dict[str, float]
    amount: Optional[float] = None       # the single currency's amount; None for several currencies, or no evidence
    currency: Optional[str] = None
    check_ids: list[str]
    reason: Optional[str] = None         # evidence_purged
    evidence_run_id: Optional[str] = None


class Exposure(BaseModel):
    evidence: Optional[dict[str, Any]] = None
    rows: list[ExposureRow]


class ExposureDocument(BaseModel):
    doc_key: str
    master_key: str
    amount: Optional[float] = None
    currency: Optional[str] = None
    date: Optional[str] = None
    check_ids: list[str]
    cursor: str


class ExposureDocuments(BaseModel):
    items: list[ExposureDocument]
    next: Optional[str] = None


async def _rls(db: AsyncSession, tenant: Tenant) -> str:
    tid = str(tenant.id)
    await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    return tid


def _version(version_id: str) -> str:
    try:
        return str(uuid.UUID(version_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Version not found") from None


@router.get("/insights/exposure", response_model=Exposure, dependencies=[Depends(require_permission("view"))])
async def get_exposure(version_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Per metric: documents, per-currency amounts, the checks involved. ``amount`` is null with reason
    ``evidence_purged`` once the snapshot behind it is gone. A kind that was not read has no row."""
    tid, vid = await _rls(db, tenant), _version(version_id)
    res = (await db.execute(text(
        "SELECT p.metric, p.amount, p.currency, p.by_currency, p.documents, p.check_ids, p.evidence_run_id::text AS run, "
        "r.evidence_date, r.version_id::text AS run_version FROM proven_cost_results p "
        "LEFT JOIN process_evidence_runs r ON r.id = p.evidence_run_id "
        "WHERE p.tenant_id = CAST(:t AS uuid) AND p.version_id = CAST(:v AS uuid) AND p.metric LIKE 'exposure\\_%' "
        "ORDER BY p.metric"), {"t": tid, "v": vid})).mappings().all()
    rows, evidence = [], None
    for r in res:
        if r["metric"] not in proven_cost.EXPOSURE_METRICS:
            continue
        gone = not r["run"] or (r["run_version"] is None or await db.run_sync(
            lambda s, v=r["run_version"]: blast.purged(s, tid, {"version_id": v})))
        by_cur = dict(r["by_currency"] or {})
        cur = r["currency"] if len(by_cur) == 1 else None
        rows.append({"metric": r["metric"], "label": LABEL[r["metric"]], "kind": proven_cost.EXPOSURE_METRICS[r["metric"]],
                     "documents": r["documents"], "by_currency": {} if gone else by_cur, "currency": None if gone else cur,
                     "amount": None if gone or cur is None else float(by_cur[cur]), "check_ids": list(r["check_ids"] or []),
                     "reason": "evidence_purged" if gone else None, "evidence_run_id": r["run"]})
        if evidence is None and r["run"]:
            d = r["evidence_date"]
            evidence = {"run_id": r["run"], "date": d.isoformat() if d else None, "purged": gone}
    return {"evidence": evidence, "rows": rows}


@router.get("/insights/exposure/{metric}/documents", response_model=ExposureDocuments,
            dependencies=[Depends(require_permission("view"))])
async def exposure_documents(metric: str, version_id: str, limit: int = Query(50, ge=1, le=200),
                             after: Optional[str] = Query(None, max_length=500),
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """The documents behind one exposure row, read from the evidence snapshot it was computed from (410 once purged)."""
    if metric not in proven_cost.EXPOSURE_METRICS:
        raise HTTPException(status_code=404, detail="Unknown exposure metric.")
    tid, vid = await _rls(db, tenant), _version(version_id)
    row = (await db.execute(text(
        "SELECT p.evidence_run_id::text, r.system_id::text FROM proven_cost_results p JOIN process_evidence_runs r "
        "ON r.id = p.evidence_run_id WHERE p.tenant_id = CAST(:t AS uuid) AND p.version_id = CAST(:v AS uuid) "
        "AND p.metric = :m"), {"t": tid, "v": vid, "m": metric})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No exposure of this metric for this run.")
    try:
        return await db.run_sync(lambda s: proven_cost.exposure_documents(
            s, tid, vid, row[1], metric, run_id=row[0], limit=limit, after=after))
    except blast.EvidenceError as e:
        raise HTTPException(status_code=e.status, detail=e.detail)
