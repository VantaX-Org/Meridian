"""SAP interfaces of one system: the register entries for its type with SAP's state, what its interface policy lets
through, and the calls its recent runs made (sap/interface_register.py, table sap_interface_calls, migration 258).

GET /api/v1/systems/{system_id}/interfaces    register, policy and the last runs' call ledger (view)

The policy itself is changed with PUT /api/v1/systems/{system_id} (interface_policy), like every connection setting.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services.rbac import _as_uuid, require_permission, scope_from_path
from sap import interface_register as ir

router = APIRouter(prefix="/api/v1", tags=["systems"])

class ReleaseSource(BaseModel):
    repository: str
    commit: str
    committed_at: str
    licence: str


class InterfaceEntry(BaseModel):
    id: str
    kind: str
    access: str
    state: str
    allowed: bool                 # under the system's policy in force
    called: bool
    purpose: str
    successors: list[str]
    alternative: str
    prohibited: str
    source: str
    unverified: bool
    authorisation: str
    release_pce: str              # SAP's private-cloud/on-premise release file (RFC entries)
    classification: str           # SAP's classic API classification (RFC entries)


class CallRow(BaseModel):
    interface: str
    kind: str
    method: str
    state: str
    policy: str
    technical_user: str
    calls: int
    refused: int
    errors: int
    first_at: Optional[str] = None
    last_at: Optional[str] = None


class RunCalls(BaseModel):
    run_kind: str
    run_id: str
    recorded_at: str
    calls: int
    refused: int
    errors: int
    rows: list[CallRow]


class SystemInterfaces(BaseModel):
    system_id: str
    system_type: str
    policy: str                   # in force
    policy_setting: Optional[str] = None  # the system's own; None = the deployment default
    deployment_default: str
    source: ReleaseSource
    interfaces: list[InterfaceEntry]
    runs: list[RunCalls]


@router.get("/systems/{system_id}/interfaces", response_model=SystemInterfaces)
async def system_interfaces(
    system_id: str,
    runs: int = Query(5, ge=1, le=50, description="How many of the latest runs to return"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view", scope=scope_from_path)),
) -> SystemInterfaces:
    """The SAP interfaces this system's type uses, SAP's state of each, what its interface policy allows, and the
    call ledger of its latest runs."""
    if _as_uuid(system_id) is None:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(tenant.id)})
    row = (await db.execute(text(
        "SELECT system_type, interface_policy FROM sap_systems WHERE id = CAST(:sid AS uuid) AND tenant_id = :tid"),
        {"sid": system_id, "tid": str(tenant.id)})).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="System not found")
    system_type, setting = row[0] or "ecc", row[1]
    try:
        policy = ir.resolve_policy(setting)
        default = ir.resolve_policy(None)
    except ir.InterfacePolicyError as e:  # a deployment variable outside the three values
        raise HTTPException(status_code=500, detail=str(e)) from None
    src = ir.release_extract()["source"]
    entries = [
        InterfaceEntry(
            id=e.id, kind=e.kind, access=e.access, state=e.state, allowed=ir.allowed(e, policy), called=e.called,
            purpose=e.purpose, successors=list(e.successors), alternative=e.alternative, prohibited=e.prohibited,
            source=e.source, unverified=e.unverified, authorisation=e.authorisation(),
            release_pce=e.sap.pce if e.sap else "", classification=e.sap.classification if e.sap else "")
        for e in ir.register().entries if system_type in e.systems]

    recent = (await db.execute(text("""
        SELECT run_kind, run_id, max(recorded_at) AS at FROM sap_interface_calls
         WHERE tenant_id = :tid AND system_id = CAST(:sid AS uuid)
         GROUP BY run_kind, run_id ORDER BY at DESC LIMIT :n"""),
        {"tid": str(tenant.id), "sid": system_id, "n": runs})).fetchall()
    out: list[RunCalls] = []
    for kind, run_id, at in recent:
        rows = (await db.execute(text("""
            SELECT interface, kind, method, state, policy, technical_user, calls, refused, errors,
                   first_at, last_at
              FROM sap_interface_calls
             WHERE tenant_id = :tid AND system_id = CAST(:sid AS uuid) AND run_kind = :k AND run_id = :r
             ORDER BY refused DESC, calls DESC, interface"""),
            {"tid": str(tenant.id), "sid": system_id, "k": kind, "r": run_id})).fetchall()
        calls = [CallRow(interface=r[0], kind=r[1], method=r[2], state=r[3], policy=r[4], technical_user=r[5],
                         calls=r[6], refused=r[7], errors=r[8],
                         first_at=r[9].isoformat() if r[9] else None, last_at=r[10].isoformat() if r[10] else None)
                 for r in rows]
        out.append(RunCalls(run_kind=kind, run_id=run_id, recorded_at=at.isoformat(),
                            calls=sum(c.calls for c in calls), refused=sum(c.refused for c in calls),
                            errors=sum(c.errors for c in calls), rows=calls))
    return SystemInterfaces(
        system_id=system_id, system_type=system_type, policy=policy, policy_setting=setting,
        deployment_default=default,
        source=ReleaseSource(repository=src["repository"], commit=src["commit"], committed_at=src["committed_at"],
                             licence=src["licence"]),
        interfaces=entries, runs=out)

