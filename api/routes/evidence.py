"""Evidence pack endpoints (docs/phase2/W4-programme-spec.md section 9.4). The router is registered by the spine.

GET  /api/v1/evidence/packs                       list (view)
GET  /api/v1/evidence/packs/{id}                  one pack with its manifest (view)
GET  /api/v1/evidence/packs/{id}/download         the zip (export), audited as evidence.download
POST /api/v1/evidence/packs/{id}/verify           recompute every check (view)
POST /api/v1/migration/exports/{export_id}/evidence   queue a pack for a load file (export)
GET  /api/v1/evidence/keys, /keys/{id}/public.pem, POST /keys/rotate (manage_settings, audited)
POST /api/v1/evidence/certification-pack          the signed SAP certification evidence pack of this version
                                                  (manage_settings, audited as certification.pack_built)
"""
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import certification_pack, evidence, signing
from api.services.rbac import current_user_id, current_user_label, require_permission, write_audit

router = APIRouter(prefix="/api/v1", tags=["evidence"], dependencies=[Depends(licensed_module())])


class LastVerified(BaseModel):
    at: str
    ok: bool


class PackSummary(BaseModel):
    id: str
    edition: str
    run_id: str
    export_id: str
    wave_id: Optional[str] = None
    wave: Optional[str] = None
    stage: Optional[str] = None
    filename: Optional[str] = None
    records: int
    objects: int
    manifest_sha256: str
    key_fingerprint: str
    signature: str
    ledger_through_seq: Optional[int] = None
    totals_agree: Optional[bool] = None
    last_verified: Optional[LastVerified] = None
    supersedes: Optional[str] = None
    created_at: str


class PackList(BaseModel):
    items: list[PackSummary]
    next: Optional[str] = None


class Attachment(BaseModel):
    name: str
    sha256: str
    bytes: int


class PackDetail(PackSummary):
    manifest: dict[str, Any]
    attachments: list[Attachment]


class Check(BaseModel):
    name: str
    ok: bool
    detail: str = ""


class VerifyOut(BaseModel):
    ok: bool
    checks: list[Check]


class KeyOut(BaseModel):
    id: str
    fingerprint: str
    algorithm: str
    created_at: Optional[str] = None
    retired_at: Optional[str] = None
    active: bool


class KeyList(BaseModel):
    items: list[KeyOut]


class BuildIn(BaseModel):
    edition: Literal["handover", "landed"]
    reconciliation_id: Optional[uuid.UUID] = None


class JobOut(BaseModel):
    job_id: str


def _uuid(v: str, what: str = "id") -> str:
    try:
        return str(uuid.UUID(v))
    except ValueError:
        raise HTTPException(status_code=404, detail=f"{what} not found") from None


def _actor(request: Request):
    from api.services.purge import Actor

    me = current_user_id(request)
    try:
        me = str(uuid.UUID(str(me))) if me else None
    except ValueError:
        me = None
    return Actor(user_id=me, email=current_user_label(), method=request.method, path=request.url.path)


@router.get("/evidence/packs", response_model=PackList, dependencies=[Depends(require_permission("view"))])
async def list_packs(wave_id: Optional[uuid.UUID] = None, run_id: Optional[uuid.UUID] = None,
                     limit: int = Query(50, ge=1, le=200), after: Optional[uuid.UUID] = None,
                     db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    rows = await db.run_sync(lambda s: evidence.list_packs(
        s, str(tenant.id), wave_id=str(wave_id) if wave_id else None, run_id=str(run_id) if run_id else None,
        limit=limit, after=str(after) if after else None))
    return PackList(items=rows, next=rows[-1]["id"] if len(rows) == limit else None)


@router.get("/evidence/packs/{pack_id}", response_model=PackDetail,
            dependencies=[Depends(require_permission("view"))])
async def get_pack(pack_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    pid = _uuid(pack_id, "pack")
    await _rls(db, tenant)
    try:
        return await db.run_sync(lambda s: evidence.get_pack(s, str(tenant.id), pid))
    except LookupError:
        raise HTTPException(status_code=404, detail="Pack not found.") from None


@router.get("/evidence/packs/{pack_id}/download", response_class=Response, dependencies=[Depends(require_permission("export"))])
async def download_pack(pack_id: str, request: Request, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)):
    pid = _uuid(pack_id, "pack")
    await _rls(db, tenant)
    try:
        data = await db.run_sync(lambda s: evidence.bundle(s, str(tenant.id), pid))
    except LookupError:
        raise HTTPException(status_code=404, detail="Pack not found.") from None
    await write_audit(db, tenant.id, request, "evidence.download", "evidence_pack", pid, None, {"bytes": len(data)})
    await db.commit()
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="evidence_{pid}.zip"'})


@router.post("/evidence/packs/{pack_id}/verify", response_model=VerifyOut,
             dependencies=[Depends(require_permission("view"))])
async def verify_pack(pack_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    pid = _uuid(pack_id, "pack")
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: evidence.verify_pack(s, str(tenant.id), pid))
    except LookupError:
        raise HTTPException(status_code=404, detail="Pack not found.") from None
    await db.commit()
    return out


@router.post("/migration/exports/{export_id}/evidence", status_code=202, response_model=JobOut,
             dependencies=[Depends(require_permission("export"))])
async def build_pack(export_id: str, body: BuildIn, db: AsyncSession = Depends(get_db),
                     tenant: Tenant = Depends(get_tenant)):
    """Queue a pack for a load file. Builds nothing that exists: 409 with the existing pack's id."""
    eid = _uuid(export_id, "export")
    await _rls(db, tenant)
    t = {"t": str(tenant.id), "e": eid}
    run_id = (await db.execute(text("SELECT run_id FROM migration_export_files WHERE id = CAST(:e AS uuid) "
                                    "AND tenant_id = CAST(:t AS uuid)"), t)).scalar()
    if run_id is None:
        raise HTTPException(status_code=404, detail="Export not found.")
    rec = str(body.reconciliation_id) if body.reconciliation_id else None
    if body.edition == "landed" and rec is None:
        rec = (await db.execute(text(
            "SELECT id FROM migration_reconciliations WHERE run_id = :r AND tenant_id = CAST(:t AS uuid) "
            "AND status = 'done' ORDER BY created_at DESC LIMIT 1"), {**t, "r": run_id})).scalar()
        if rec is None:
            raise HTTPException(status_code=409, detail="No finished reconciliation to land this load against.")
        rec = str(rec)
    if body.edition == "handover":
        rec = None
    have = (await db.execute(text(
        "SELECT id FROM evidence_packs WHERE tenant_id = CAST(:t AS uuid) AND export_id = CAST(:e AS uuid) "
        "AND edition = :ed AND reconciliation_id IS NOT DISTINCT FROM CAST(:r AS uuid)"),
        {**t, "ed": body.edition, "r": rec})).scalar()
    if have:
        raise HTTPException(status_code=409, detail={"message": "This pack already exists.", "pack_id": str(have)})
    from workers.celery_app import celery_app

    job = celery_app.send_task("workers.tasks.evidence.build_pack",
                               args=[str(tenant.id), eid, body.edition] + ([rec] if rec else []))
    return JobOut(job_id=str(job.id))


@router.get("/evidence/keys", response_model=KeyList, dependencies=[Depends(require_permission("view"))])
async def list_keys(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    def _keys(s):
        signing.active_key(s, str(tenant.id))  # made on first use, so the first visit shows a fingerprint
        return signing.public_keys(s, str(tenant.id))

    keys = await db.run_sync(_keys)
    await db.commit()
    return KeyList(items=[{k: v for k, v in x.items() if k != "pem"} for x in keys])


@router.get("/evidence/keys/{key_id}/public.pem", response_class=Response, dependencies=[Depends(require_permission("view"))])
async def key_pem(key_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    kid = _uuid(key_id, "key")
    await _rls(db, tenant)
    keys = await db.run_sync(lambda s: signing.public_keys(s, str(tenant.id)))
    key = next((k for k in keys if k["id"] == kid), None)
    if key is None:
        raise HTTPException(status_code=404, detail="Key not found.")
    return Response(key["pem"], media_type="application/x-pem-file",
                    headers={"Content-Disposition": f'attachment; filename="meridian_{key["fingerprint"][:16]}.pem"'})


@router.post("/evidence/keys/rotate", response_model=KeyOut,
             dependencies=[Depends(require_permission("manage_settings"))])
async def rotate_key(request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Retire the active key and make a new one. Packs signed before still verify with the retired key."""
    await _rls(db, tenant)
    actor = _actor(request)
    out = await db.run_sync(lambda s: signing.rotate(s, str(tenant.id), actor))
    await db.commit()
    return out


@router.post("/evidence/certification-pack", response_class=Response,
             dependencies=[Depends(require_permission("manage_settings"))])
async def build_certification_pack(request: Request, db: AsyncSession = Depends(get_db),
                                   tenant: Tenant = Depends(get_tenant)):
    """The signed SAP certification evidence pack of the installed version (api/services/certification_pack.py): the
    interface register with SAP's release states, the clean-core policy, the call ledger summed over every run, the
    authorisation templates, the live-write gate proof, the security summary, SBOMs, licences and the load
    architecture. Counts only: no system, user, run or record. Built now, signed with the tenant's evidence key."""
    await _rls(db, tenant)
    actor = _actor(request)
    try:
        block, data = await db.run_sync(lambda s: certification_pack.build(s, str(tenant.id), actor))
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e)) from None
    await db.commit()
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="meridian_certification_{block["pack_id"]}.zip"',
        "X-Meridian-Manifest-Sha256": block["manifest_sha256"]})
