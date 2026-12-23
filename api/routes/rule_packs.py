"""Rule layers and signed rule packs (docs/phase2/W5-scale-aletheia-spec.md sections 8 and 9.5). Lane C, feature 21.

GET    /api/v1/rule-layers                          regions and countries of the tenant; view
POST   /api/v1/rule-layers                          add one; manage_rules
PUT    /api/v1/rule-layers/{id}                     rename, change a region's countries; manage_rules
DELETE /api/v1/rule-layers/{id}                     delete it and its entries; manage_rules
GET    /api/v1/rule-layers/overrides                every layer entry, where it came from, changed locally or not; view
GET    /api/v1/rules/{rule_id}/layers               global, region and country values side by side; view
PUT    /api/v1/rules/{rule_id}/layers/{layer_id}    set one entry; manage_rules. 422 without an organisational field;
                                                    409 sample_review_required for a body entry
DELETE /api/v1/rules/{rule_id}/layers/{layer_id}    remove it; manage_rules
POST   /api/v1/rule-packs/export                    a signed pack file (header X-Meridian-Pack-Sha256); manage_settings
POST   /api/v1/rule-packs/import?dry_run=true       the diff, or the import; manage_settings. 403 unverified, 422 guard
GET    /api/v1/rule-packs/history                   exports and imports; view
GET/POST/DELETE /api/v1/rule-packs/keys[/{key_id}]  the tenant's own key and the keys it trusts; manage_settings
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import rule_pack
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1", tags=["rule-packs"], dependencies=[Depends(licensed_module())])


def _actor(request: Request):
    from api.services.purge import Actor
    from api.services.rbac import current_user_id, current_user_label

    return Actor(user_id=current_user_id(request), email=current_user_label(), method=request.method, path=request.url.path)


def _422(e: rule_pack.PackError) -> HTTPException:
    return HTTPException(status_code=422, detail={"detail": str(e), "errors": e.errors})


# ── layers ──────────────────────────────────────────────────────────────────────────────────────────────────────

class LayerIn(BaseModel):
    kind: Literal["region", "country"]
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    countries: list[str] = Field(default_factory=list, max_length=300)


class LayerPut(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    countries: list[str] = Field(default_factory=list, max_length=300)


@router.get("/rule-layers", dependencies=[Depends(require_permission("view"))])
async def layers(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.config import settings
    await _rls(db, tenant)
    unresolved = (await db.execute(text(  # layers the newest run could not place on company codes or plants (its metadata)
        "SELECT metadata->'layers_unresolved' FROM analysis_versions WHERE tenant_id = :t ORDER BY run_at DESC LIMIT 1"),
        {"t": tenant.id})).scalar()
    return {"enabled": bool(settings.rule_layers), "unresolved": unresolved if isinstance(unresolved, list) else [],
            "items": await db.run_sync(lambda s: rule_pack.layers_list(s, str(tenant.id)))}


@router.get("/rule-layers/overrides", dependencies=[Depends(require_permission("view"))])
async def layer_overrides(rule_id: str | None = None, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return {"items": await db.run_sync(lambda s: rule_pack.overrides(s, str(tenant.id), rule_id=rule_id))}


@router.post("/rule-layers", status_code=201, dependencies=[Depends(require_permission("manage_rules"))])
async def layer_add(body: LayerIn, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    actor = _actor(request)
    try:
        out = await db.run_sync(lambda s: rule_pack.layer_save(
            s, str(tenant.id), actor, layer_id=None, kind=body.kind, code=body.code, name=body.name, countries=body.countries))
    except rule_pack.PackError as e:
        raise _422(e) from e
    except Exception as e:  # noqa: BLE001 - the unique (kind, code)
        await db.rollback()
        if "uq_rule_layers_code" in str(e):
            raise HTTPException(status_code=409, detail="That layer exists already.") from e
        raise
    await db.commit()
    return out


@router.put("/rule-layers/{layer_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def layer_put(layer_id: uuid.UUID, body: LayerPut, request: Request, db: AsyncSession = Depends(get_db),
                    tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    actor = _actor(request)

    def work(s):
        row = s.execute(text("SELECT kind, code FROM rule_layers WHERE id = CAST(:i AS uuid)"), {"i": str(layer_id)}).mappings().first()
        if row is None:
            return None
        return rule_pack.layer_save(s, str(tenant.id), actor, layer_id=str(layer_id), kind=row["kind"], code=row["code"],
                                    name=body.name, countries=body.countries)

    try:
        out = await db.run_sync(work)
    except rule_pack.PackError as e:
        raise _422(e) from e
    if out is None:
        raise HTTPException(status_code=404, detail="Layer not found")
    await db.commit()
    return out


@router.delete("/rule-layers/{layer_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def layer_del(layer_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    if not await db.run_sync(lambda s: rule_pack.layer_delete(s, str(tenant.id), str(layer_id))):
        raise HTTPException(status_code=404, detail="Layer not found")
    await db.commit()
    return {"deleted": True}


# ── entries ─────────────────────────────────────────────────────────────────────────────────────────────────────

class EntryIn(BaseModel):
    action: Literal["disable", "severity", "body"]
    severity: Literal["critical", "high", "medium", "low", "info"] | None = None
    body: dict | None = None
    note: str | None = Field(None, max_length=1000)


@router.get("/rules/{rule_id}/layers", dependencies=[Depends(require_permission("view"))])
async def rule_layer_view(rule_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return await db.run_sync(lambda s: rule_pack.rule_layers(s, str(tenant.id), rule_id))


@router.put("/rules/{rule_id}/layers/{layer_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def rule_layer_put(rule_id: str, layer_id: uuid.UUID, body: EntryIn, request: Request,
                         db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    actor = _actor(request)
    if not (await db.execute(text("SELECT 1 FROM rule_layers WHERE id = CAST(:i AS uuid)"), {"i": str(layer_id)})).first():
        raise HTTPException(status_code=404, detail="Layer not found")
    try:
        out = await db.run_sync(lambda s: rule_pack.entry_save(
            s, str(tenant.id), actor, rule_id=rule_id, layer_id=str(layer_id), action=body.action, severity=body.severity,
            body=body.body, note=body.note))
    except rule_pack.PackError as e:
        raise _422(e) from e
    if out.get("review"):
        await db.commit()  # the review the gate opened stays
        raise HTTPException(status_code=409, detail={"detail": "sample_review_required", "review": out["review"]})
    await db.commit()
    return out


@router.delete("/rules/{rule_id}/layers/{layer_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def rule_layer_del(rule_id: str, layer_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    if not await db.run_sync(lambda s: rule_pack.entry_delete(s, str(tenant.id), rule_id, str(layer_id))):
        raise HTTPException(status_code=404, detail="Entry not found")
    await db.commit()
    return {"deleted": True}


# ── packs ───────────────────────────────────────────────────────────────────────────────────────────────────────

class ExportIn(BaseModel):
    pack_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    pack_version: str = Field(min_length=1, max_length=32)
    name: str = Field("", max_length=200)
    description: str = Field("", max_length=2000)
    layers: list[str] = Field(default_factory=lambda: ["global"], max_length=500)
    include: list[str] = Field(default_factory=lambda: list(rule_pack.SECTIONS))


@router.post("/rule-packs/export", response_class=JSONResponse, response_model=dict[str, Any], dependencies=[Depends(require_permission("manage_settings"))])
async def export_pack(body: ExportIn, request: Request, db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> JSONResponse:
    from api.config import settings
    from api.services import policy_packs

    await _rls(db, tenant)
    bad = [s for s in body.include if s not in rule_pack.SECTIONS]
    if bad:
        raise HTTPException(status_code=422, detail=f"Unknown sections: {', '.join(bad)}.")
    actor = _actor(request)
    policy = await policy_packs.export_state(db, str(tenant.id)) if "policy" in body.include else None

    def work(s):
        doc = rule_pack.build(s, str(tenant.id), pack_id=body.pack_id, pack_version=body.pack_version, name=body.name,
                              description=body.description, layers=body.layers, include=body.include)
        doc = rule_pack.with_policy(doc, policy if "global" in body.layers else None)
        signed = rule_pack.sign(s, str(tenant.id), doc)
        data = json.dumps(signed, ensure_ascii=False, indent=1).encode("utf-8")
        sha = rule_pack.sha256_of(signed)
        key = None
        try:
            from api.services.storage import upload_file

            key = f"rule-packs/{tenant.id}/{body.pack_id}-{body.pack_version}.mrp.json"
            upload_file(settings.minio_bucket_reports, key, data, "application/json", suppress=False)
        except Exception:  # noqa: BLE001 - the download is the deliverable; the stored copy is history
            key = None
        s.execute(text(
            "INSERT INTO rule_pack_exports (tenant_id, pack_id, pack_version, name, layers, counts, guard, sha256, key_id, "
            "object_key, created_by_label) VALUES (CAST(:t AS uuid), :p, :v, :n, CAST(:ls AS text[]), CAST(:c AS jsonb), "
            "CAST(:g AS jsonb), :s, :k, :o, :l)"),
            {"t": str(tenant.id), "p": body.pack_id, "v": body.pack_version, "n": body.name, "ls": body.layers,
             "c": json.dumps(rule_pack.counts_of(signed)), "g": json.dumps({k: len(v) for k, v in signed["guard"].items()}),
             "s": sha, "k": signed["signature"]["key_id"], "o": key, "l": actor.email})
        from api.services import purge

        purge.write_audit_row(s, str(tenant.id), actor, "rule_pack.export", "rule_pack", f"{body.pack_id}:{body.pack_version}",
                              {"sha256": sha, "signer": "tenant", "key_id": signed["signature"]["key_id"],
                               "totals": rule_pack.counts_of(signed)})
        return data, sha

    try:
        data, sha = await db.run_sync(work)
    except rule_pack.PackError as e:
        raise _422(e) from e
    await db.commit()
    return JSONResponse(content=json.loads(data), headers={
        "X-Meridian-Pack-Sha256": sha,
        "Content-Disposition": f'attachment; filename="{body.pack_id}-{body.pack_version}.mrp.json"'})


class ImportIn(BaseModel):
    pack: dict
    sections: list[str] | None = None
    take: list[str] = Field(default_factory=list, max_length=5000)


@router.post("/rule-packs/import", dependencies=[Depends(require_permission("manage_settings"))])
async def import_pack(body: ImportIn, request: Request, dry_run: bool = Query(True), db: AsyncSession = Depends(get_db),
                      tenant: Tenant = Depends(get_tenant)) -> dict:
    """Dry run (the default): the signature verdict and the diff, nothing written. Otherwise the chosen sections apply."""
    from api.config import settings
    from api.services import policy_packs
    from sap.ddic import get_dictionary

    await _rls(db, tenant)
    actor = _actor(request)
    t = str(tenant.id)
    if body.sections is not None and (bad := [s for s in body.sections if s not in rule_pack.SECTIONS]):
        raise HTTPException(status_code=422, detail=f"Unknown sections: {', '.join(bad)}.")
    if dry_run:
        def look(s):
            g = rule_pack.guard(body.pack, get_dictionary("s4hana"))
            errs = list(g["errors"])
            if g["stripped"] or g["excluded"]:
                errs.append("The pack holds value lists of sensitive or key fields; it was not made by this export.")
            if errs:
                return {"errors": errs}
            v = rule_pack.verify(s, t, body.pack)
            return {"verdict": v, "diff": rule_pack.diff(s, t, g["doc"]), "guard": body.pack.get("guard") or {}}

        got = await db.run_sync(look)
        if "errors" in got:
            raise HTTPException(status_code=422, detail={"detail": "The pack cannot be used.", "errors": got["errors"]})
        v = got["verdict"]
        pol = (body.pack.get("sections") or {}).get("policy")
        if pol and (body.sections is None or "policy" in body.sections):
            from api.services import config_bundle

            cur = await policy_packs.export_state(db, t)
            pd = config_bundle.diff({"policy": cur}, {"policy": pol}, ("policy",))
            got["diff"]["sections"]["policy"] = {**pd["sections"]["policy"], "state": pol}
            for k in ("add", "change", "same"):
                got["diff"]["totals"][k] += pd["sections"]["policy"][k]
        return {"dry_run": True, **v, "can_apply": bool(v["verified"] or settings.pack_allow_unsigned),
                "unverified_allowed": bool(not v["verified"] and settings.pack_allow_unsigned),
                "diff": got["diff"], "guard": got["guard"], "pack": body.pack.get("pack")}
    try:
        out = await db.run_sync(lambda s: rule_pack.import_with(s, t, body.pack, actor, sections=body.sections, take=body.take))
    except rule_pack.PackError as e:
        raise _422(e) from e
    except rule_pack.PackUntrusted as e:
        await db.rollback()
        raise HTTPException(status_code=403, detail={"detail": str(e), "verdict": e.verdict}) from e
    pol = out.pop("policy", None)
    if pol:
        out["policy_applied"] = await policy_packs.import_state(db, t, pol, actor.user_id, actor.email)
    await db.commit()
    return {"dry_run": False, **out}


@router.get("/rule-packs/history", dependencies=[Depends(require_permission("view"))])
async def history(limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    ex = (await db.execute(text(
        "SELECT id::text AS id, pack_id, pack_version, name, layers, counts, guard, sha256, key_id, created_by_label, created_at "
        "FROM rule_pack_exports ORDER BY created_at DESC LIMIT :n"), {"n": limit})).mappings().all()
    im = (await db.execute(text(
        "SELECT id::text AS id, pack_id, pack_version, name, sha256, signer, key_id, verified, diff, applied, "
        "imported_by_label, created_at FROM rule_pack_imports ORDER BY created_at DESC LIMIT :n"), {"n": limit})).mappings().all()
    return {"exports": [dict(r) for r in ex], "imports": [dict(r) for r in im]}


class KeyIn(BaseModel):
    public_key: str = Field(min_length=40, max_length=64)
    key_id: str = Field(min_length=16, max_length=16)
    label: str = Field(min_length=1, max_length=200)


@router.get("/rule-packs/keys", dependencies=[Depends(require_permission("manage_settings"))])
async def keys(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    return await db.run_sync(lambda s: rule_pack.keys_list(s, str(tenant.id)))


@router.post("/rule-packs/keys", status_code=201, dependencies=[Depends(require_permission("manage_settings"))])
async def key_add(body: KeyIn, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    actor = _actor(request)
    try:
        out = await db.run_sync(lambda s: rule_pack.key_trust(s, str(tenant.id), actor, public_key=body.public_key,
                                                              key_id=body.key_id, label=body.label))
    except rule_pack.PackError as e:
        raise _422(e) from e
    from api.services import purge

    await db.run_sync(lambda s: purge.write_audit_row(s, str(tenant.id), actor, "rule_pack.trust_key", "pack_key", body.key_id,
                                                      {"label": body.label}))
    await db.commit()
    return out


@router.delete("/rule-packs/keys/{key_id}", dependencies=[Depends(require_permission("manage_settings"))])
async def key_del(key_id: str, request: Request, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    actor = _actor(request)
    from api.services import purge

    if not await db.run_sync(lambda s: rule_pack.key_untrust(s, str(tenant.id), key_id)):
        raise HTTPException(status_code=404, detail="Key not found")
    await db.run_sync(lambda s: purge.write_audit_row(s, str(tenant.id), actor, "rule_pack.untrust_key", "pack_key", key_id, {}))
    await db.commit()
    return {"deleted": True}
