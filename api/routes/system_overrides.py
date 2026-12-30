"""A system's extract corrections (api/services/source_overrides.py) and its catalogue cache
(api/services/sf_catalogue_cache.py): read them with what the system's own catalogue says of each, change them with
an audit row naming who changed what, and drop the cached catalogue so the next run reads $metadata afresh."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from functools import lru_cache
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.services import source_overrides as so
from api.services.rbac import current_user_label, require_permission, scope_from_path, write_audit

router = APIRouter(prefix="/api/v1", tags=["systems"])

_KEY = re.compile(r"^[A-Z][A-Z0-9_]*\.[A-Z][A-Z0-9_]*$")  # TABLE.FIELD of the canonical dictionary
_SOURCE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\*?\.[A-Za-z][A-Za-z0-9_./]*$")  # Entity.property, Goal_*.id
_SET = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_LOCALE = re.compile(r"^([a-z]{2,3}_[A-Z]{2}|defaultValue)$")


class OverridesBody(BaseModel):
    sources: dict[str, str] = Field(default_factory=dict, description="TABLE.FIELD to Entity.property")
    set_aliases: dict[str, str] = Field(default_factory=dict, description="canonical entity set to the tenant's set")
    excluded_sets: list[str] = Field(default_factory=list, description="entity sets never requested")
    locale: Optional[str] = Field(default=None, description="label locale, e.g. de_DE")
    page_size: Optional[int] = Field(default=None, ge=1, le=1000, description="SF customPageSize")

    @field_validator("sources")
    @classmethod
    def _sources(cls, v: dict[str, str]) -> dict[str, str]:
        known = _canonical()
        for k, src in v.items():
            if not _KEY.match(k) or k not in known:
                raise ValueError(f"{k} is not a TABLE.FIELD of the SuccessFactors dictionary")
            if not _SOURCE.match(src):
                raise ValueError(f"{src} is not Entity.property")
        return v

    @field_validator("set_aliases")
    @classmethod
    def _aliases(cls, v: dict[str, str]) -> dict[str, str]:
        bad = [f"{k}: {s}" for k, s in v.items() if not (_SET.match(k) and _SET.match(s))]
        if bad:
            raise ValueError(f"not entity set names: {', '.join(bad)}")
        return v

    @field_validator("excluded_sets")
    @classmethod
    def _excluded(cls, v: list[str]) -> list[str]:
        bad = [s for s in v if not _SET.match(s)]
        if bad:
            raise ValueError(f"not entity set names: {', '.join(bad)}")
        return sorted(set(v))

    @field_validator("locale")
    @classmethod
    def _locale(cls, v: Optional[str]) -> Optional[str]:
        if v and not _LOCALE.match(v):
            raise ValueError("a locale looks like en_US or de_DE")
        return v or None


class OverrideEntry(BaseModel):
    key: str
    value: str
    found: Optional[bool] = Field(description="on this system's catalogue; null before its catalogue is cached")


class CatalogueStatus(BaseModel):
    metadata_hash: str
    etag: bool
    fetched_at: datetime
    checked_at: datetime
    preflight_at: Optional[datetime] = None


class OverrideChange(BaseModel):
    actor: Optional[str] = None
    at: datetime
    before: Optional[dict] = None
    after: Optional[dict] = None


class OverridesOut(BaseModel):
    system_id: str
    sources: list[OverrideEntry]
    set_aliases: list[OverrideEntry]
    excluded_sets: list[OverrideEntry]
    locale: Optional[str] = None
    page_size: Optional[int] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    builtin: dict[str, str] = Field(description="the shipped SuccessFactors defaults, below a system's own")
    catalogue: Optional[CatalogueStatus] = None
    history: list[OverrideChange]


@lru_cache(maxsize=1)
def _canonical() -> frozenset[str]:
    import yaml

    tables = yaml.safe_load((so.ROOT / "sap" / "dictionaries" / "canonical" / "successfactors.yaml")
                            .read_text(encoding="utf-8"))["tables"]
    return frozenset(f"{t}.{f}" for t, d in tables.items() for f in (d.get("fields") or {}))


def found_in(cat: Optional[dict], name: str) -> Optional[bool]:
    """Whether ``Entity`` or ``Entity.property`` (a family ``Goal_*``, a navigation path) is on the catalogue."""
    if cat is None:
        return None
    ent, _, prop = name.partition(".")
    if ent.endswith("*"):
        members = [s for s in cat["sets"] if s.startswith(ent[:-1])]
        return bool(members) and (not prop or any(found_in(cat, f"{m}.{prop}") for m in members))
    s = cat["sets"].get(ent)
    if s is None:
        return False
    if not prop:
        return True
    t = cat["types"].get(s["type"]) or {}
    head = prop.split(".", 1)[0].split("/", 1)[0]
    return head in (t.get("properties") or {}) or head in (t.get("navigations") or {})


async def _system(db: AsyncSession, tenant: Tenant, system_id: str) -> None:
    try:
        uuid.UUID(system_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="System not found")
    await db.execute(text("SELECT set_config('app.tenant_id', :tid, false)"), {"tid": str(tenant.id)})
    if (await db.execute(text("SELECT 1 FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                         {"s": system_id, "t": str(tenant.id)})).first() is None:
        raise HTTPException(status_code=404, detail="System not found")


async def _read(db: AsyncSession, tenant: Tenant, system_id: str) -> so.SystemOverrides:
    row = (await db.execute(text(f"SELECT {so.COLS} FROM system_overrides WHERE tenant_id = :t AND system_id = :s"),
                            {"t": str(tenant.id), "s": system_id})).first()
    return so.from_row(row)


@router.get("/systems/{system_id}/overrides", response_model=OverridesOut)
async def get_overrides(system_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                        role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The system's corrections, each with whether this system's cached catalogue has it, the shipped defaults,
    the catalogue cache state and the last 20 changes."""
    await _system(db, tenant, system_id)
    p = {"t": str(tenant.id), "s": system_id}
    ov = await _read(db, tenant, system_id)
    row = (await db.execute(text("SELECT metadata_hash, etag, fetched_at, checked_at, preflight_at, edmx "
                                 "FROM system_catalogue_cache WHERE tenant_id = :t AND system_id = :s"), p)).first()
    cat = None
    if row:
        from sap.successfactors import catalogue
        cat = catalogue(row[5])
    history = (await db.execute(text(
        "SELECT actor_email, created_at, before_json, after_json FROM audit_log WHERE tenant_id = :t "
        "AND entity_type = 'system_overrides' AND entity_id = :s ORDER BY created_at DESC LIMIT 20"), p)).fetchall()

    def js(v):
        return json.loads(v) if isinstance(v, str) else v

    return {
        "system_id": system_id,
        "sources": [{"key": k, "value": v, "found": found_in(cat, so.alias(ov, v) or v)} for k, v in sorted(ov.sources.items())],
        "set_aliases": [{"key": k, "value": v, "found": found_in(cat, v)} for k, v in sorted(ov.set_aliases.items())],
        "excluded_sets": [{"key": s, "value": s, "found": found_in(cat, s)} for s in sorted(ov.excluded_sets)],
        "locale": ov.locale, "page_size": ov.page_size, "updated_by": ov.updated_by, "updated_at": ov.updated_at,
        "builtin": dict(so.BUILTIN["successfactors"]["*"]),
        "catalogue": {"metadata_hash": row[0], "etag": bool(row[1]), "fetched_at": row[2], "checked_at": row[3],
                      "preflight_at": row[4]} if row else None,
        "history": [{"actor": h[0], "at": h[1], "before": js(h[2]), "after": js(h[3])} for h in history],
    }


@router.put("/systems/{system_id}/overrides", response_model=OverridesOut)
async def put_overrides(system_id: str, body: OverridesBody, request: Request, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant),
                        role: str = Depends(require_permission("manage_systems", scope=scope_from_path))) -> dict:
    """Replace the system's corrections; the change is audited with before and after. They apply from the next run."""
    await _system(db, tenant, system_id)
    before = await _read(db, tenant, system_id)
    after = so.SystemOverrides(dict(body.sources), dict(body.set_aliases), frozenset(body.excluded_sets),
                               body.locale, body.page_size)
    await db.execute(so.SAVE_SQL, so.save_params(tenant.id, system_id, after, current_user_label()))
    if before.as_dict() != after.as_dict():
        await write_audit(db, tenant.id, request, "system_overrides.update", "system_overrides", system_id,
                          before.as_dict(), after.as_dict())
    await db.commit()
    return await get_overrides(system_id, db, tenant, role)


Refreshed = Literal["cleared"]


@router.delete("/systems/{system_id}/catalogue-cache")
async def clear_catalogue_cache(system_id: str, request: Request, db: AsyncSession = Depends(get_db),
                                tenant: Tenant = Depends(get_tenant),
                                role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                ) -> dict[str, Refreshed]:
    """Drop the cached $metadata and pre-flight: the next run reads both from the system afresh."""
    await _system(db, tenant, system_id)
    await db.execute(text("DELETE FROM system_catalogue_cache WHERE tenant_id = :t AND system_id = :s"),
                     {"t": str(tenant.id), "s": system_id})
    await write_audit(db, tenant.id, request, "catalogue_cache.clear", "system_overrides", system_id, None,
                      {"catalogue_cache": "cleared"})
    await db.commit()
    return {"status": "cleared"}
