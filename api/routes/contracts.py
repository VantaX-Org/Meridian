"""Data contracts API routes."""

import json
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.services.rbac import current_user_id, require_permission
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services.rbac import scope_from_path

router = APIRouter(prefix="/api/v1", tags=["contracts"])


# ── Pydantic models ──────────────────────────────────────────────────────────


class Thresholds(BaseModel):
    """Per object of the contract's scope (api/services/contract_enforcement.py)."""
    min_score: Optional[float] = Field(None, ge=0, le=100)
    max_critical_breaches: Optional[int] = Field(None, ge=0)
    dimensions: Optional[dict[Literal["completeness", "accuracy", "consistency", "timeliness", "uniqueness",
                                      "validity"], float]] = None


class EnforcementBody(BaseModel):
    enforce: bool
    thresholds: Optional[Thresholds] = None


class CreateContractBody(BaseModel):
    name: str
    description: Optional[str] = None
    producer: str
    consumer: str
    schema_contract: Optional[dict] = None
    quality_contract: Optional[dict] = None
    freshness_contract: Optional[dict] = None
    volume_contract: Optional[dict] = None
    record_contract: Optional[dict] = None  # per changed-record clauses (api/services/record_contracts.py)
    enforce: bool = False
    thresholds: Optional[Thresholds] = None


class UpdateContractBody(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    producer: Optional[str] = None
    consumer: Optional[str] = None
    schema_contract: Optional[dict] = None
    quality_contract: Optional[dict] = None
    freshness_contract: Optional[dict] = None
    volume_contract: Optional[dict] = None
    record_contract: Optional[dict] = None
    # activation only through PUT /contracts/{id}/activate (`approve`, not the author)
    status: Optional[Literal["draft", "pending_approval"]] = None


class ContractOut(BaseModel):
    """A contracts row (migrations 008, 104, 110)."""
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    description: Optional[str] = None
    producer: str
    consumer: str
    schema_contract: Optional[dict[str, Any]] = None
    quality_contract: Optional[dict[str, Any]] = None
    freshness_contract: Optional[dict[str, Any]] = None
    volume_contract: Optional[dict[str, Any]] = None
    record_contract: Optional[dict[str, Any]] = None
    status: str
    created_by: Optional[uuid.UUID] = None
    approved_by: Optional[uuid.UUID] = None
    created_at: datetime
    activated_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    version: int = 1
    enforce: bool = False
    thresholds: Optional[dict[str, Any]] = None


class ContractWithCompliance(ContractOut):
    latest_compliant: Optional[bool] = None
    last_checked: Optional[datetime] = None


class ContractList(BaseModel):
    contracts: list[ContractWithCompliance]
    total: int


class ContractStatusOut(BaseModel):
    id: str
    status: str


class EnforcementOut(BaseModel):
    id: str
    enforce: bool
    thresholds: Optional[dict[str, Any]] = None


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _set_rls(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.execute(text(f"SET app.tenant_id = '{str(tenant_id)}'"))


def _row_to_dict(row) -> dict:
    return dict(row._mapping) if row else {}


async def _record_contract_errors(db: AsyncSession, record_contract: dict) -> list[str]:
    """Why the record contract term cannot be saved or activated (empty when it can)."""
    from api.services import record_contracts
    from api.services.source_design import dictionary_for

    def check(s) -> list[str]:
        return record_contracts.validate_for(s, record_contract, dictionary_for(s, None))

    return await db.run_sync(check)


# ── 1. GET /api/v1/contracts — list all contracts with latest compliance ─────


@router.get("/contracts", response_model=ContractList, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_contracts(
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)
    tid = str(tenant.id)

    conditions = ["c.tenant_id = :tid"]
    params: dict = {"tid": tid}

    if status:
        conditions.append("c.status = :status")
        params["status"] = status

    where = " AND ".join(conditions)

    result = await db.execute(
        text(f"""
            SELECT c.*,
                   h.overall_compliant AS latest_compliant,
                   h.recorded_at AS last_checked
            FROM contracts c
            LEFT JOIN LATERAL (
                SELECT overall_compliant, recorded_at
                FROM contract_compliance_history
                WHERE contract_id = c.id AND tenant_id = c.tenant_id
                ORDER BY recorded_at DESC
                LIMIT 1
            ) h ON true
            WHERE {where}
            ORDER BY c.created_at DESC
        """),
        params,
    )
    contracts = [_row_to_dict(r) for r in result.fetchall()]
    return {"contracts": contracts, "total": len(contracts)}


# ── 2. POST /api/v1/contracts — create draft contract ────────────────────────


@router.post("/contracts", status_code=201, response_model=ContractStatusOut,
             dependencies=[Depends(require_permission("manage_rules"))])
async def create_contract(
    body: CreateContractBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)
    if body.record_contract is not None and (errors := await _record_contract_errors(db, body.record_contract)):
        raise HTTPException(status_code=422, detail={"detail": "The record contract cannot be saved.", "errors": errors})

    new_id = str(uuid.uuid4())
    await db.execute(
        text("""
            INSERT INTO contracts (id, tenant_id, name, description, producer, consumer,
                schema_contract, quality_contract, freshness_contract, volume_contract, record_contract,
                status, created_by, created_at, enforce, thresholds)
            VALUES (:id, :tid, :name, :desc, :producer, :consumer,
                CAST(:schema_c AS jsonb), CAST(:quality_c AS jsonb),
                CAST(:freshness_c AS jsonb), CAST(:volume_c AS jsonb), CAST(:record_c AS jsonb),
                'draft', CAST(:uid AS uuid), now(), :enforce, CAST(:thresholds AS jsonb))
        """),
        {
            "id": new_id,
            "tid": str(tenant.id),
            "name": body.name,
            "desc": body.description,
            "producer": body.producer,
            "consumer": body.consumer,
            "schema_c": json.dumps(body.schema_contract) if body.schema_contract else None,
            "quality_c": json.dumps(body.quality_contract) if body.quality_contract else None,
            "freshness_c": json.dumps(body.freshness_contract) if body.freshness_contract else None,
            "volume_c": json.dumps(body.volume_contract) if body.volume_contract else None,
            "record_c": json.dumps(body.record_contract) if body.record_contract else None,
            "uid": current_user_id(request),
            "enforce": body.enforce,
            "thresholds": body.thresholds.model_dump_json(exclude_none=True) if body.thresholds else None,
        },
    )
    await db.commit()
    return {"id": new_id, "status": "draft"}


# ── 3. PUT /api/v1/contracts/{id} — update draft contract ────────────────────


@router.put("/contracts/{contract_id}", response_model=ContractOut, dependencies=[Depends(require_permission("manage_rules"))])
async def update_contract(
    contract_id: str,
    body: UpdateContractBody,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)
    tid = str(tenant.id)

    # Verify contract exists and is draft
    check = await db.execute(
        text("SELECT status FROM contracts WHERE id = :cid AND tenant_id = :tid"),
        {"cid": contract_id, "tid": tid},
    )
    row = check.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Contract not found")
    if row[0] not in ("draft", "pending_approval"):
        raise HTTPException(status_code=400, detail="Only draft or pending_approval contracts can be updated")

    updates = []
    params: dict = {"cid": contract_id, "tid": tid}

    for field in ["name", "description", "producer", "consumer", "status"]:
        val = getattr(body, field, None)
        if val is not None:
            updates.append(f"{field} = :{field}")
            params[field] = val

    if body.record_contract is not None and (errors := await _record_contract_errors(db, body.record_contract)):
        raise HTTPException(status_code=422, detail={"detail": "The record contract cannot be saved.", "errors": errors})
    for json_field in ["schema_contract", "quality_contract", "freshness_contract", "volume_contract", "record_contract"]:
        val = getattr(body, json_field, None)
        if val is not None:
            updates.append(f"{json_field} = CAST(:{json_field} AS jsonb)")
            params[json_field] = json.dumps(val)

    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    set_clause = ", ".join(updates)
    result = await db.execute(
        text(f"UPDATE contracts SET {set_clause} WHERE id = :cid AND tenant_id = :tid RETURNING id"),
        params,
    )
    if not result.fetchone():
        raise HTTPException(status_code=404, detail="Contract not found")

    await db.commit()

    # Return updated contract
    updated = await db.execute(
        text("SELECT * FROM contracts WHERE id = :cid AND tenant_id = :tid"),
        {"cid": contract_id, "tid": tid},
    )
    return _row_to_dict(updated.fetchone())


# ── 4. PUT /api/v1/contracts/{id}/activate — activate contract ───────────────


@router.put("/contracts/{contract_id}/activate", response_model=ContractStatusOut, dependencies=[Depends(require_permission("approve"))])
async def activate_contract(
    contract_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)
    tid = str(tenant.id)

    check = await db.execute(
        text("SELECT status, created_by, record_contract FROM contracts WHERE id = :cid AND tenant_id = :tid"),
        {"cid": contract_id, "tid": tid},
    )
    row = check.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Contract not found")
    if row[2] and (errors := await _record_contract_errors(db, row[2])):  # the data dictionary or a rule may have moved
        raise HTTPException(status_code=422, detail={"detail": "The record contract cannot be activated.", "errors": errors})
    uid = current_user_id(request)
    if row[1] is not None and uid is not None and str(row[1]) == uid:
        raise HTTPException(status_code=403, detail="Four-eyes: the contract author cannot activate it.")
    if row[0] != "pending_approval":
        raise HTTPException(
            status_code=400,
            detail=f"Contract must be in pending_approval status to activate (current: {row[0]})",
        )

    await db.execute(
        text("""
            UPDATE contracts SET status = 'active', activated_at = now(), approved_by = CAST(:uid AS uuid)
            WHERE id = :cid AND tenant_id = :tid
        """),
        {"cid": contract_id, "tid": tid, "uid": uid},
    )
    await db.commit()

    return {"id": contract_id, "status": "active"}


# ── 5. GET /api/v1/contracts/{id}/compliance — compliance history ────────────


class ContractComplianceOut(BaseModel):
    contract_id: str
    compliance_history: list[dict[str, Any]]


@router.get("/contracts/{contract_id}/compliance", response_model=ContractComplianceOut, dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_contract_compliance(
    contract_id: str,
    days: int = Query(90, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    await _set_rls(db, tenant.id)
    tid = str(tenant.id)

    # Verify contract exists
    check = await db.execute(
        text("SELECT id FROM contracts WHERE id = :cid AND tenant_id = :tid"),
        {"cid": contract_id, "tid": tid},
    )
    if not check.fetchone():
        raise HTTPException(status_code=404, detail="Contract not found")

    result = await db.execute(
        text("""
            SELECT * FROM contract_compliance_history
            WHERE contract_id = :cid AND tenant_id = :tid
                AND recorded_at > now() - make_interval(days => :days)
            ORDER BY recorded_at DESC
        """),
        {"cid": contract_id, "tid": tid, "days": days},
    )
    history = [_row_to_dict(r) for r in result.fetchall()]
    return {"contract_id": contract_id, "compliance_history": history}


# ── 6. PUT /api/v1/contracts/{id}/enforcement — enforce and thresholds ──────


@router.put("/contracts/{contract_id}/enforcement", response_model=EnforcementOut, dependencies=[Depends(require_permission("manage_rules"))])
async def set_enforcement(
    contract_id: uuid.UUID,
    body: EnforcementBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Turn enforcement on or off and set the per-object thresholds, in any status (audited)."""
    from api.services.rbac import write_audit

    await _set_rls(db, tenant.id)
    before = (await db.execute(text("SELECT enforce, thresholds FROM contracts WHERE id = :c AND tenant_id = :t"),
                               {"c": str(contract_id), "t": str(tenant.id)})).fetchone()
    if before is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    thresholds = body.thresholds.model_dump(exclude_none=True) if body.thresholds else None
    await db.execute(text("UPDATE contracts SET enforce = :e, thresholds = CAST(:th AS jsonb) WHERE id = :c AND tenant_id = :t"),
                     {"e": body.enforce, "th": json.dumps(thresholds) if thresholds else None, "c": str(contract_id),
                      "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, "contract_enforcement", "contract", str(contract_id),
                      {"enforce": before[0], "thresholds": before[1]}, {"enforce": body.enforce, "thresholds": thresholds})
    await db.commit()
    return {"id": str(contract_id), "enforce": body.enforce, "thresholds": thresholds}
