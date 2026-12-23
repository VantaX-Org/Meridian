"""Ledger endpoints (docs/phase2/W1-foundation-spec.md section 10.2).

The decision ledger is read here; it is written by database triggers (migration 200), carry-forward and back-fill.
Input hashes are never returned. Permissions are this codebase's actions: ``view`` to read, ``manage_settings``
(administrators) for verify, back-fill and export.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services import ledger, ledger_carry
from api.services.rbac import require_permission, scope_from_path, write_audit

router = APIRouter(prefix="/api/v1/ledger", tags=["ledger"], dependencies=[Depends(licensed_module())])


class LedgerRow(BaseModel):
    seq: int
    decision: str
    origin: str
    reason: Optional[str] = None
    module: str
    check_id: str
    grain: Optional[str] = None
    record_key: Optional[str] = None
    field_set: list[str] = []
    field: Optional[str] = None
    value_before: Optional[str] = None
    value_after: Optional[str] = None
    note: Optional[str] = None
    anchored: bool
    snapshot_version_id: Optional[str] = None
    rule_hash: Optional[str] = None
    actor_label: str
    approver_label: Optional[str] = None
    decided_at: str
    row_hash: str


class LedgerPage(BaseModel):
    items: list[LedgerRow]
    next_seq: Optional[int] = None


class LedgerTrail(BaseModel):
    items: list[LedgerRow]


class LedgerHead(BaseModel):
    last_seq: int
    last_hash: str
    anchored_seq: Optional[int] = None
    anchored_at: Optional[str] = None


class LedgerVerify(BaseModel):
    ok: bool
    rows_checked: int
    anchors_checked: int
    payloads_erased: int
    errors: list[str]


class CarryForwardOut(BaseModel):
    mode: str
    considered: int
    carried: int
    reapplied: int
    reopened: int
    anchored: int
    unanchored: int
    rule_changed: int
    ledger_seq_at: Optional[int] = None


class JobOut(BaseModel):
    job_id: str


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})


@router.get("", response_model=LedgerPage, dependencies=[Depends(require_permission("view"))])
async def list_ledger(
    module: Optional[str] = None, check_id: Optional[str] = None, record_key: Optional[str] = None,
    decision: Optional[str] = None, actor: Optional[str] = None, after_seq: Optional[int] = None,
    limit: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
):
    """Newest first; ``after_seq`` is the cursor (the previous page's ``next_seq``)."""
    await _rls(db, tenant)
    rows = await db.run_sync(lambda s: ledger.list_rows(
        s, str(tenant.id), module=module, check_id=check_id, record_key=record_key, decision=decision, actor=actor,
        after_seq=after_seq, limit=limit))
    return LedgerPage(items=[LedgerRow(**r) for r in rows], next_seq=rows[-1]["seq"] if len(rows) == limit else None)


@router.get("/head", response_model=LedgerHead, dependencies=[Depends(require_permission("view"))])
async def ledger_head(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    return await db.run_sync(lambda s: ledger.head(s, str(tenant.id)))


@router.get("/verify", response_model=LedgerVerify, dependencies=[Depends(require_permission("manage_settings"))])
async def ledger_verify(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Recompute every row hash, walk the chain and check the anchors in the audit log."""
    await _rls(db, tenant)
    return await db.run_sync(lambda s: ledger.verify(s, str(tenant.id)))


@router.get("/records/{module}/{record_key:path}", response_model=LedgerTrail,
            dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def record_trail(module: str, record_key: str, scope: Optional[str] = None,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Every decision on one record, oldest first."""
    await _rls(db, tenant)
    rows = await db.run_sync(lambda s: ledger.trail(s, str(tenant.id), scope, module, record_key))
    return LedgerTrail(items=[LedgerRow(**r) for r in rows])


@router.get("/carry-forward/{version_id}", response_model=CarryForwardOut,
            dependencies=[Depends(require_permission("view"))])
async def carry_forward_summary(version_id: str, db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: ledger_carry.summary(s, str(tenant.id), version_id))
    except Exception:  # an id that is not a uuid names no run
        out = None
    if out is None:
        raise HTTPException(status_code=404, detail="No carry-forward summary for this run.")
    return out


@router.post("/backfill", response_model=JobOut, status_code=202,
             dependencies=[Depends(require_permission("manage_settings"))])
async def ledger_backfill(request: Request, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    """Write ledger rows for the decisions that predate the ledger (they carry no input hash until the next run)."""
    from workers.celery_app import celery_app

    job = celery_app.send_task("workers.tasks.ledger.backfill_ledger", args=[str(tenant.id)])
    return JobOut(job_id=str(job.id))


@router.get("/export", response_class=StreamingResponse, dependencies=[Depends(require_permission("manage_settings"))])
async def ledger_export(request: Request, format: Literal["jsonl", "csv"] = "jsonl",
                        db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """The whole ledger in ledger order, without input hashes. Audited as ``ledger.export``."""
    await _rls(db, tenant)
    # ponytail: built in memory, a ledger is a few hundred thousand small rows; stream per page if one ever is not
    chunks = await db.run_sync(lambda s: list(ledger.export(s, str(tenant.id), format)))
    await write_audit(db, tenant.id, request, "ledger.export", "decision_ledger", format, None, {"format": format})
    await db.commit()
    media = "application/x-ndjson" if format == "jsonl" else "text/csv"
    return StreamingResponse(iter(chunks), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="decision-ledger.{format}"'})
