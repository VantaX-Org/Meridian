"""Target rules of a load destination: generate them from the system's catalogue, read them with their counts, and
run them on target-shaped records before a load. A SuccessFactors destination's rules come from its cached $metadata
and live values (sap/sf_target_rules.py); an ABAP destination's (ECC, S/4HANA on-prem, EWM) from its DDIC, the bundle
overlaid with its latest discovery snapshot, and its live configuration rows (sap/ddic_target_rules.py). No route
calls the destination: the catalogue and values come from what a pre-flight, discovery or run stored."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.system_overrides import _system
from api.services import sf_target_rules_store as store
from api.services.rbac import require_permission, scope_from_path, write_audit

router = APIRouter(prefix="/api/v1", tags=["systems"])
MAX_RECORDS = 50_000  # per dry-run call; a load's own dry run calls sap.sf_target_rules directly


class StagingField(BaseModel):
    name: str
    key: bool = False
    type: Optional[str] = None
    length: int = 0
    decimals: int = 0


class TargetRulesBody(BaseModel):
    first_record: dict[str, list[str]] = Field(
        default_factory=dict, description="picklist id to the values a person's first record may hold (project data)")
    cockpit_mandatory: dict[str, list[str]] = Field(
        default_factory=dict, description="ABAP: Migration Cockpit staging table to the non-key fields its object's "
                                          "template marks mandatory (project data, KBA 2700145)")
    staging: dict[str, list[StagingField]] = Field(
        default_factory=dict, description="ABAP: the staging tables' fields as GET /runs/{id}/staging discovered them")


class DryRunBody(BaseModel):
    records: dict[str, list[dict[str, Any]]] = Field(description="entity set to target-shaped payloads")


class TargetRulesOut(BaseModel):
    summary: dict
    gaps: list[str]
    params: dict
    metadata_hash: Optional[str] = None
    generated_at: Optional[Any] = None
    rules: list[dict] = Field(default_factory=list, description="the rules of ``set`` when asked for")


async def _cache(db: AsyncSession, tenant: Tenant, system_id: str):
    row = (await db.execute(store.CACHE_SQL, {"t": str(tenant.id), "s": system_id})).first()
    if not row or not row[0]:
        raise HTTPException(status_code=409, detail="The system's catalogue is not cached yet: run its pre-flight")
    return row


async def _system_type(db: AsyncSession, system_id: str) -> Optional[str]:
    row = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s"), {"s": system_id})).first()
    return row[0] if row else None


async def _ddic_hash(db: AsyncSession, system_id: str) -> str:
    """What an ABAP destination's rules were generated from: its latest DDIC snapshot, or the bundle alone."""
    from api.services.source_design import latest_snapshot_id
    return f"ddic:{await db.run_sync(lambda s: latest_snapshot_id(s, system_id)) or 'bundle'}"


async def _stored(db: AsyncSession, tenant: Tenant, system_id: str) -> dict:
    return store.read((await db.execute(store.SELECT_SQL, {"t": str(tenant.id), "s": system_id})).fetchall())


@router.get("/systems/{system_id}/target-rules", response_model=TargetRulesOut)
async def get_target_rules(system_id: str, set: Optional[str] = None, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant),
                           role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """The stored target rules' counts by family and module, the gaps, and the rules of one set when asked."""
    from sap.sf_target_rules import summary
    await _system(db, tenant, system_id)
    got = await _stored(db, tenant, system_id)
    return {**{k: got[k] for k in ("gaps", "params", "metadata_hash", "generated_at")}, "summary": summary(got),
            "rules": [r for r in got["rules"] if r["set"] == set] if set else []}


@router.post("/systems/{system_id}/target-rules", response_model=TargetRulesOut)
async def generate_target_rules(system_id: str, body: TargetRulesBody, request: Request,
                                db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                                role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                ) -> dict:
    """Generate the system's target rules from its cached catalogue and replace the stored ones."""
    from sap import ddic_target_rules
    from sap.sf_target_rules import generate, summary
    from sap.successfactors import catalogue
    await _system(db, tenant, system_id)
    params = body.model_dump(exclude={"staging"})
    st = await _system_type(db, system_id)
    if st and ddic_target_rules.is_abap(st):
        from api.services.source_design import dictionary_for
        dictionary = await db.run_sync(lambda s: dictionary_for(s, system_id, st))
        h = await _ddic_hash(db, system_id)
        staging = {t: [f.model_dump() for f in fs] for t, fs in body.staging.items()}
        got = await run_in_threadpool(lambda: ddic_target_rules.generate(
            dictionary, ddic_target_rules.scope(dictionary, st), staging, params))
    else:
        edmx, h, _ = await _cache(db, tenant, system_id)
        got = generate(catalogue(edmx), params)
    p = {"t": str(tenant.id), "s": system_id}
    await db.execute(store.DELETE_SQL, p)
    for row in store.rows(got, h, params):
        await db.execute(store.INSERT_SQL, {**p, **row})
    await write_audit(db, tenant.id, request, "target_rules.generate", "sf_target_rules", system_id, None,
                      {"rules": len(got["rules"]), "params": params})
    await db.commit()
    return {"summary": summary(got), "gaps": got["gaps"], "params": params, "metadata_hash": h, "rules": []}


@router.post("/systems/{system_id}/target-rules/dry-run")
async def dry_run_target_rules(system_id: str, body: DryRunBody, db: AsyncSession = Depends(get_db),
                               tenant: Tenant = Depends(get_tenant),
                               role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """Run the stored target rules on target-shaped records; results per record, keyed by the set's key
    properties. Nothing is sent to the destination."""
    from sap.sf_target_rules import dry_run
    from sap.successfactors import catalogue
    await _system(db, tenant, system_id)
    if sum(len(v) for v in body.records.values()) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call")
    from sap import ddic_target_rules
    got = await _stored(db, tenant, system_id)
    if not got["rules"]:
        raise HTTPException(status_code=409, detail="No target rules yet: generate them first")
    st = await _system_type(db, system_id)
    cat: Optional[dict] = None
    if ddic_target_rules.is_abap(st):
        h = await _ddic_hash(db, system_id)
        rows = await db.run_sync(lambda s: ddic_target_rules.config_rows(s, system_id))
        values: Optional[dict] = ddic_target_rules.values_from_config(rows, got["rules"])
        uniq = {r["set"]: [f.split(".", 1)[1] for f in r["fields"]] for r in got["rules"] if r["family"] == "key_unique"}
        key_of = {s: uniq.get(s, []) for s in body.records}
    else:
        edmx, h, cached = await _cache(db, tenant, system_id)
        cat = catalogue(edmx)
        values = store.values_of(cached, h)
        key_of = {s: (cat["sets"].get(s) or {}).get("keys") or [] for s in body.records}
    recs = {s: [("|".join(f"{k}={p.get(k)}" for k in key_of[s]) if key_of[s] else f"row:{i}", p)
                for i, p in enumerate(payloads)] for s, payloads in body.records.items()}
    out = dry_run(cat, got["rules"], recs, values)
    if got["metadata_hash"] != h:
        out["stale"] = "the rules were generated from an older catalogue: generate them again"
    return out
