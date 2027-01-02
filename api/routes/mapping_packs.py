"""Mapping packs (api/services/migration/mapping_packs.py): list them, read one with its saved versions, save an
edit as a new version (audited), and validate one against a source and a destination.

Validation reads only what Meridian already holds: the SAP DDIC bundle for an SAP source, and the $metadata each
SF system's catalogue cache keeps (api/services/sf_catalogue_cache.py, filled by the pre-flight). No call goes to
any system from here.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services.migration import mapping_packs as mp
from api.services.rbac import current_user_label, require_permission, write_audit

router = APIRouter(prefix="/api/v1/migration/mapping-packs", tags=["migration"],
                   dependencies=[Depends(licensed_module())])


class PackSave(BaseModel):
    body: dict[str, Any] = Field(description="The whole pack (the YAML as JSON)")
    note: Optional[str] = Field(default=None, max_length=500, description="Why it changed")


class ValidateBody(BaseModel):
    version: Optional[int] = Field(default=None, ge=1, description="A saved version; none: the latest")
    target_system_id: Optional[uuid.UUID] = Field(default=None, description="The destination (its cached catalogue)")
    source_system_id: Optional[uuid.UUID] = Field(default=None, description="An SF or SAP source system")
    columns: Optional[dict[str, list[str]]] = Field(default=None, description="A file source's profile: "
                                                                              "{sheet: headers}")


class PackObjectOut(BaseModel):
    key: str
    name: str
    entities: list[str]


class PackGapOut(BaseModel):
    key: str
    text: str


class PackEntryOut(BaseModel):
    pack: str
    title: Optional[str] = None
    shipped: bool
    source_type: Optional[str] = None
    latest_version: Optional[int] = None
    canonical: str = Field(description="The canonical model the pack maps into (hr, material, finance, ...)")
    target: Optional[str] = Field(default=None, description="Its target map (targets/<target>.yaml)")
    slice: Optional[str] = Field(default=None, description="The SAP move slice (M1-M5) of the target map")
    objects: list[PackObjectOut] = Field(default_factory=list, description="The Migration Cockpit objects of the "
                                                                           "target map and their entities")
    gaps: list[PackGapOut] = Field(default_factory=list, description="The slice's written gaps")


class PackListOut(BaseModel):
    packs: list[PackEntryOut]
    canonical: list[str] = Field(description="The HR model's tables (kept for older clients)")
    models: dict[str, list[str]] = Field(description="{canonical model: its tables} of every model a pack uses")


class PackVersionOut(BaseModel):
    version: int
    sha256: Optional[str] = None
    note: Optional[str] = None
    saved_by: Optional[str] = None
    saved_at: str


class PackOut(BaseModel):
    pack: str
    version: Optional[int] = None
    body: dict[str, Any]
    sha256: str
    versions: list[PackVersionOut]
    canonical: str
    canonical_tables: list[str]


def _entry(pack_id: str, body: dict, saved: Optional[int], shipped: bool) -> dict:
    from api.services.migration import move_join as mj

    target = mj.target_of(body) if body else None
    return {"pack": pack_id, "title": body.get("title"), "shipped": shipped,
            "source_type": (body.get("source") or {}).get("type"), "latest_version": saved,
            "canonical": mp.model_of(body), "target": target, "slice": mj.SLICE.get(target or ""),
            "objects": [{"key": k, "name": o["name"], "entities": o["entities"]}
                        for k, o in mj.objects(target or "").items()],
            "gaps": [{"key": k, "text": v} for k, v in mj.gaps(body).items()] if body else []}


async def _rls(db: AsyncSession, tenant: Tenant) -> None:
    await db.execute(text(f"SET app.tenant_id = '{tenant.id}'"))


async def _pack(db: AsyncSession, tenant: Tenant, pack_id: str, version: Optional[int] = None) -> tuple[dict, Optional[int]]:
    row = (await db.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": pack_id, "v": version})).first()
    try:
        return mp.pick(row, pack_id)
    except mp.PackError:
        raise HTTPException(status_code=404, detail="No such mapping pack") from None


async def _catalogue(db: AsyncSession, tenant: Tenant, system_id: uuid.UUID) -> Optional[dict]:
    row = (await db.execute(text("SELECT edmx FROM system_catalogue_cache WHERE tenant_id = :t AND system_id = :s"),
                            {"t": str(tenant.id), "s": str(system_id)})).first()
    if not row:
        return None
    from sap.successfactors import catalogue
    return catalogue(row[0])


@router.get("", response_model=PackListOut, dependencies=[Depends(require_permission("view"))])
async def list_packs(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Every pack: the shipped ones and the tenant's own, with the latest saved version of each, the canonical model
    it maps into, its target map, the target's Migration Cockpit objects and the slice's written gaps (a saved pack
    of a shipped id is described by the shipped body; a tenant's own pack by its latest version)."""
    await _rls(db, tenant)
    saved = {r[0]: int(r[1]) for r in (await db.execute(text(mp.LATEST_SQL), {"t": str(tenant.id)})).all()}
    ship = mp.shipped()
    own: dict[str, dict] = {}
    for p in sorted(set(saved) - set(ship)):
        row = (await db.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": p, "v": None})).first()
        own[p] = mp.pick(row, p)[0] if row else {}
    packs = [_entry(p, ship.get(p) or own.get(p) or {}, saved.get(p), p in ship) for p in sorted(set(ship) | set(saved))]
    models = {}
    for m in sorted({e["canonical"] for e in packs} | {"hr"}):
        try:
            models[m] = sorted(mp.canonical(m)["tables"])
        except OSError:  # a tenant pack naming a model Meridian does not ship
            continue
    return {"packs": packs, "canonical": models["hr"], "models": models}


@router.get("/{pack_id}", response_model=PackOut, dependencies=[Depends(require_permission("view"))])
async def get_pack(pack_id: str, version: Optional[int] = None, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant)) -> dict:
    """The pack (a saved version, else the latest, else the shipped one), its version history and its canonical
    model's tables."""
    await _rls(db, tenant)
    body, v = await _pack(db, tenant, pack_id, version)
    hist = (await db.execute(text(mp.VERSIONS_SQL), {"t": str(tenant.id), "p": pack_id})).mappings().all()
    model = mp.model_of(body)
    try:
        tables = sorted(mp.canonical(model)["tables"])
    except OSError:
        tables = []
    return {"pack": pack_id, "version": v, "body": body, "sha256": mp.sha256_of(body),
            "versions": [{**dict(h), "saved_at": str(h["saved_at"])} for h in hist],
            "canonical": model, "canonical_tables": tables}


@router.put("/{pack_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def save_pack(pack_id: str, body: PackSave, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> dict:
    """Save an edit as the next version. The pack must parse and name canonical tables and fields that exist; the
    names against a source and a destination are checked by validate."""
    await _rls(db, tenant)
    try:
        pack = mp.parse(json.dumps({**body.body, "pack": pack_id}))
    except mp.PackError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    shape = mp.validate(pack)
    if shape["errors"]:
        raise HTTPException(status_code=422, detail={"message": "The pack names what the canonical model lacks.",
                                                     "errors": shape["errors"]})
    row = (await db.execute(text(mp.BODY_SQL), {"t": str(tenant.id), "p": pack_id, "v": None})).first()
    before = json.loads(row[1]) if row else mp.shipped().get(pack_id) or {}
    version = (int(row[0]) if row else 0) + 1
    sha = mp.sha256_of(pack)
    await db.execute(text(mp.SAVE_SQL), {"t": str(tenant.id), "p": pack_id, "v": version,
                                         "b": json.dumps(pack), "h": sha, "n": body.note, "u": current_user_label()})
    await write_audit(db, tenant.id, request, "mapping_pack.save", "mapping_packs", f"{pack_id}@{version}",
                      {"sha256": mp.sha256_of(before) if before else None},
                      {"sha256": sha, "version": version, "note": body.note})
    await db.commit()
    return {"pack": pack_id, "version": version, "sha256": sha}


@router.post("/{pack_id}/validate", dependencies=[Depends(require_permission("view"))])
async def validate_pack(pack_id: str, body: ValidateBody, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)) -> dict:
    """Every name the pack uses, checked against the source (DDIC, source catalogue or file profile) and the
    destination's cached catalogue. A side with nothing to check against is reported as not checked."""
    await _rls(db, tenant)
    pack, version = await _pack(db, tenant, pack_id, body.version)
    cat = await _catalogue(db, tenant, body.target_system_id) if body.target_system_id else None
    kind = (pack.get("source") or {}).get("type")
    fields = None
    if body.columns is not None:
        fields = {k: set(v) for k, v in body.columns.items()}
    elif kind == "sap":
        from sap.ddic import get_dictionary
        release = (pack.get("source") or {}).get("dictionary", "ecc6")
        if body.source_system_id:
            row = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"),
                                    {"s": str(body.source_system_id)})).first()
            release = row[0] if row else release
        fields = mp.source_fields_sap(get_dictionary(release), mp.source_tables(pack))
    elif kind == "sf" and body.source_system_id:
        src = await _catalogue(db, tenant, body.source_system_id)
        fields = mp.source_fields_sf(src) if src else None
    if cat is None:  # an ABAP or Ariba target map: its DDIC bundle or documented layouts (slice M1), no call
        release = "ecc6"
        if body.target_system_id:
            row = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                                    {"s": str(body.target_system_id), "t": str(tenant.id)})).first()
            release = row[0] if row else release
        cat = mp.offline_catalogue(pack, release)
    out = mp.validate(pack, fields, cat)
    if body.target_system_id and cat is None:
        out["target_note"] = "The destination has no cached catalogue yet: run its pre-flight first."
    return {"pack": pack_id, "version": version, **out}
