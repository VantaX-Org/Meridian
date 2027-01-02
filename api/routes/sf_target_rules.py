"""Target rules of a load destination: generate them from the system's catalogue, read them with their counts, and
run them on target-shaped records before a load. A SuccessFactors destination's rules come from its cached $metadata
and live values (sap/sf_target_rules.py); an ABAP destination's (ECC, S/4HANA on-prem, EWM) from its DDIC, the bundle
overlaid with its latest discovery snapshot, and its live configuration rows (sap/ddic_target_rules.py); an S/4HANA
Cloud destination's from the $metadata of its released OData services, one per communication scenario, stored with
the system (sap/s4_catalogue.py, sap/s4_target_rules.py, table s4_service_documents); an SAP Ariba or SAP Concur
destination's from the import file and API layouts SAP documents (sap/ariba_load.py, sap/concur_load.py, slice P4).
No route calls the destination:
the catalogue and values come from what a pre-flight, discovery, run or service-document refresh stored."""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.system_overrides import _system
from api.services import s4_service_documents as s4docs
from api.services import sf_target_rules_store as store
from api.services.migration.destinations import REGISTRY, rules_for
from api.services.rbac import require_permission, scope_from_path, write_audit

router = APIRouter(prefix="/api/v1", tags=["systems"])


def _layouts(name: str) -> Any:
    return lambda: REGISTRY[name].module()  # type: ignore[attr-defined]


# Ariba and Concur take documented import files and APIs: their rules come from SAP's documented layouts
# (sap/ariba_load.py, sap/concur_load.py), the same for every tenant; the hash names the layouts' version. Both are
# read from the load-contract registry (api/services/migration/destinations.py).
FILE_LAYOUTS = {d.name: _layouts(d.name) for d in REGISTRY.values() if d.rules_source == "layouts"}
LAYOUT_HASH = {d.name: d.layout_hash for d in REGISTRY.values() if d.rules_source == "layouts"}  # type: ignore[attr-defined]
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


SERVICE_PATH = r"^/sap/opu/odata4?/[A-Za-z0-9_/]+$"  # relative to the system's base URL: no host can be named


class ServiceDocumentBody(BaseModel):
    scenario: Optional[str] = Field(default=None, max_length=40,
                                    description="the communication scenario the service belongs to (SAP_COM_0008)")
    service_path: Optional[str] = Field(default=None, pattern=SERVICE_PATH, max_length=300,
                                        description="the service's path, for a refresh from the system")
    edmx: Optional[str] = Field(default=None, max_length=30_000_000,
                                description="the service's $metadata document; left out keeps the stored one")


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


async def _s4_documents(db: AsyncSession, tenant: Tenant, system_id: str) -> list[dict]:
    rows = (await db.execute(s4docs.SELECT_SQL, {"t": str(tenant.id), "s": system_id})).fetchall()
    return [d for d in s4docs.documents(rows) if d["edmx"]]


async def _s4_catalogue(db: AsyncSession, tenant: Tenant, system_id: str) -> tuple[dict, str]:
    from sap.s4_catalogue import merge
    docs = await _s4_documents(db, tenant, system_id)
    if not docs:
        raise HTTPException(status_code=409, detail="No service document is stored yet: add one or refresh them")
    return merge(docs), s4docs.catalogue_hash(docs)


async def _s4_values(db: AsyncSession, tenant: Tenant, system_id: str) -> dict:
    """The value lists read for the system's value_list rules, each against its service's current document."""
    from sap.s4_load import merged_values
    return merged_values([tuple(r) for r in (await db.execute(s4docs.VALUES_SQL, {"t": str(tenant.id),
                                                                                   "s": system_id})).fetchall()])


async def _stored(db: AsyncSession, tenant: Tenant, system_id: str) -> dict:
    return store.read((await db.execute(store.SELECT_SQL, {"t": str(tenant.id), "s": system_id})).fetchall())


def _source(system_type: Optional[str]) -> str:
    """The rule source of the system's destination in the load-contract registry (not an if/elif on system type)."""
    return str(rules_for(system_type).rules_source)


def _keyed(key_of: dict[str, list[str]], records: dict) -> dict:
    return {s: [("|".join(f"{k}={p.get(k)}" for k in key_of[s]) if key_of[s] else f"row:{i}", p)
                for i, p in enumerate(payloads)] for s, payloads in records.items()}


def _stale(out: dict, stored: dict, h: str, what: str = "an older catalogue") -> dict:
    if stored["metadata_hash"] != h:
        out["stale"] = f"the rules were generated from {what}: generate them again"
    return out


async def _gen_layouts(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], body: TargetRulesBody,
                       params: dict) -> tuple[dict, str]:
    return FILE_LAYOUTS[str(st)]().generate(), LAYOUT_HASH[str(st)]


async def _gen_odata(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], body: TargetRulesBody,
                     params: dict) -> tuple[dict, str]:
    from sap import s4_target_rules
    cat, h = await _s4_catalogue(db, tenant, system_id)
    return await run_in_threadpool(lambda: s4_target_rules.generate(cat)), h


async def _gen_abap(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], body: TargetRulesBody,
                    params: dict) -> tuple[dict, str]:
    from api.services.source_design import dictionary_for
    from sap import ddic_target_rules
    dictionary = await db.run_sync(lambda s: dictionary_for(s, system_id, st))
    h = await _ddic_hash(db, system_id)
    staging = {t: [f.model_dump() for f in fs] for t, fs in body.staging.items()}
    return await run_in_threadpool(lambda: ddic_target_rules.generate(
        dictionary, ddic_target_rules.scope(dictionary, str(st)), staging, params)), h


async def _gen_sf(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], body: TargetRulesBody,
                  params: dict) -> tuple[dict, str]:
    from sap.sf_target_rules import generate
    from sap.successfactors import catalogue
    edmx, h, _ = await _cache(db, tenant, system_id)
    return generate(catalogue(edmx), params), h


async def _fieldglass(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], *_a: Any) -> Any:
    raise HTTPException(status_code=409, detail="A Fieldglass system's rules come from its connectors: use "
                                                "POST /systems/{id}/fieldglass/target-rules and the run's dry run")


async def _check_layouts(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], got: dict,
                         records: dict) -> dict:
    from sap.cloud_layouts import dry_run as layout_run
    return _stale(layout_run(FILE_LAYOUTS[str(st)]().LAYOUTS, got["rules"], records), got, LAYOUT_HASH[str(st)],
                  "older layouts")


async def _check_odata(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], got: dict,
                       records: dict) -> dict:
    from sap.sf_target_rules import dry_run
    cat, h = await _s4_catalogue(db, tenant, system_id)
    values = await _s4_values(db, tenant, system_id)  # read by POST .../service-documents/value-lists
    key_of = {s: (cat["sets"].get(s) or {}).get("keys") or [] for s in records}
    return _stale(dry_run(cat, got["rules"], _keyed(key_of, records), values), got, h)


async def _check_abap(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], got: dict,
                      records: dict) -> dict:
    from sap import ddic_target_rules
    from sap.sf_target_rules import dry_run
    h = await _ddic_hash(db, system_id)
    rows = await db.run_sync(lambda s: ddic_target_rules.config_rows(s, system_id))
    values = ddic_target_rules.values_from_config(rows, got["rules"])
    uniq = {r["set"]: [f.split(".", 1)[1] for f in r["fields"]] for r in got["rules"] if r["family"] == "key_unique"}
    return _stale(dry_run(None, got["rules"], _keyed({s: uniq.get(s, []) for s in records}, records), values), got, h)


async def _check_sf(db: AsyncSession, tenant: Tenant, system_id: str, st: Optional[str], got: dict,
                    records: dict) -> dict:
    from sap.sf_target_rules import dry_run
    from sap.successfactors import catalogue
    edmx, h, cached = await _cache(db, tenant, system_id)
    cat = catalogue(edmx)
    key_of = {s: (cat["sets"].get(s) or {}).get("keys") or [] for s in records}
    return _stale(dry_run(cat, got["rules"], _keyed(key_of, records), store.values_of(cached, h)), got, h)


# rule source (destinations.Destination.rules_source) to its generator and its dry run
GENERATORS: dict[str, Callable[..., Awaitable[tuple[dict, str]]]] = {"layouts": _gen_layouts, "odata": _gen_odata, "abap": _gen_abap, "sf": _gen_sf,
              "fieldglass": _fieldglass}
CHECKS: dict[str, Callable[..., Awaitable[dict]]] = {"layouts": _check_layouts, "odata": _check_odata, "abap": _check_abap, "sf": _check_sf,
          "fieldglass": _fieldglass}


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
    from sap.sf_target_rules import summary
    await _system(db, tenant, system_id)
    params = body.model_dump(exclude={"staging"})
    st = await _system_type(db, system_id)
    got, h = await GENERATORS[_source(st)](db, tenant, system_id, st, body, params)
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
    await _system(db, tenant, system_id)
    if sum(len(v) for v in body.records.values()) > MAX_RECORDS:
        raise HTTPException(status_code=413, detail=f"At most {MAX_RECORDS} records per call")
    got = await _stored(db, tenant, system_id)
    if not got["rules"]:
        raise HTTPException(status_code=409, detail="No target rules yet: generate them first")
    st = await _system_type(db, system_id)
    return await CHECKS[_source(st)](db, tenant, system_id, st, got, body.records)


class ServiceDocumentOut(BaseModel):
    service: str
    scenario: Optional[str] = None
    service_path: Optional[str] = None
    metadata_hash: Optional[str] = None
    fetched_at: Optional[Any] = None
    version: Optional[str] = None
    sets: int = 0
    loadable_sets: int = Field(default=0, description="sets that take inserts or updates")
    value_lists_read: Optional[int] = Field(default=None, description="value lists read for this service's "
                                                                      "document; None: not read, or read for an "
                                                                      "older document")
    value_list_errors: dict[str, str] = Field(default_factory=dict, description="Collection.Property: why not read")


class QueuedOut(BaseModel):
    """A task accepted onto the queue."""
    task_id: str
    status: str


def _doc_out(d: dict) -> dict:
    from sap.s4_catalogue import catalogue
    cat = catalogue(d.get("edmx") or "")
    return {**{k: d.get(k) for k in ("service", "scenario", "service_path", "metadata_hash", "fetched_at")},
            "version": cat["version"] if d.get("edmx") else None, "sets": len(cat["sets"]),
            "loadable_sets": sum(1 for m in cat["sets"].values() if m["creatable"] or m["updatable"])}


async def _s4_system(db: AsyncSession, tenant: Tenant, system_id: str) -> None:
    await _system(db, tenant, system_id)
    from sap.s4_target_rules import is_s4_cloud
    if not is_s4_cloud(await _system_type(db, system_id)):
        raise HTTPException(status_code=422, detail="Service documents are for S/4HANA Cloud and SAP BTP systems")


@router.get("/systems/{system_id}/service-documents", response_model=list[ServiceDocumentOut])
async def list_service_documents(system_id: str, db: AsyncSession = Depends(get_db),
                                 tenant: Tenant = Depends(get_tenant),
                                 role: str = Depends(require_permission("view", scope=scope_from_path))) -> list:
    """The released OData services stored for an S/4HANA Cloud system, with their scenario and set counts."""
    await _s4_system(db, tenant, system_id)
    import json
    p = {"t": str(tenant.id), "s": system_id}
    rows = (await db.execute(s4docs.SELECT_SQL, p)).fetchall()
    read = {r[0]: json.loads(r[2]) for r in (await db.execute(s4docs.VALUES_SQL, p)).fetchall() if r[2]}
    out = []
    for d in s4docs.documents(rows):
        got = read.get(d["service"]) or {}
        current = got.get("metadata_hash") == d["metadata_hash"] and d["metadata_hash"]
        vals = got.get("values") or {} if current else {}
        out.append({**_doc_out(d), "value_lists_read": len(vals.get("codes") or {}) if current else None,
                    "value_list_errors": dict(vals.get("errors") or {})})
    return out


@router.put("/systems/{system_id}/service-documents/{service}", response_model=ServiceDocumentOut)
async def put_service_document(system_id: str, service: str, body: ServiceDocumentBody, request: Request,
                               db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                               role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                               ) -> dict:
    """Register a released OData service of an S/4HANA Cloud system: its scenario, its path (for a refresh) and,
    when given, its $metadata document."""
    import re

    from sap.s4_catalogue import catalogue
    await _s4_system(db, tenant, system_id)
    if not re.fullmatch(r"[A-Za-z0-9_]{1,60}", service):
        raise HTTPException(status_code=422, detail="A service name is letters, digits and underscores")
    if body.edmx is not None and not catalogue(body.edmx)["sets"]:
        raise HTTPException(status_code=422, detail="The document is no OData $metadata with entity sets")
    if body.edmx is None and not body.service_path:
        raise HTTPException(status_code=422, detail="Give the service's $metadata or its path")
    p = s4docs.upsert_params(tenant.id, system_id, service, body.scenario, body.service_path, body.edmx)
    await db.execute(s4docs.UPSERT_SQL, p)
    await write_audit(db, tenant.id, request, "s4_service_document.put", "s4_service_documents", system_id, None,
                      {"service": service, "scenario": body.scenario, "metadata_hash": p["h"]})
    await db.commit()
    rows = (await db.execute(s4docs.SELECT_SQL, {"t": str(tenant.id), "s": system_id})).fetchall()
    return _doc_out(next(d for d in s4docs.documents(rows) if d["service"] == service))


@router.delete("/systems/{system_id}/service-documents/{service}", status_code=204)
async def delete_service_document(system_id: str, service: str, request: Request, db: AsyncSession = Depends(get_db),
                                  tenant: Tenant = Depends(get_tenant),
                                  role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                  ) -> None:
    """Drop a service from an S/4HANA Cloud system's catalogue."""
    await _s4_system(db, tenant, system_id)
    await db.execute(s4docs.DELETE_SQL, {"t": str(tenant.id), "s": system_id, "service": service})
    await write_audit(db, tenant.id, request, "s4_service_document.delete", "s4_service_documents", system_id, None,
                      {"service": service})
    await db.commit()


@router.post("/systems/{system_id}/service-documents/refresh", status_code=202, response_model=QueuedOut)
async def refresh_service_documents(system_id: str, db: AsyncSession = Depends(get_db),
                                    tenant: Tenant = Depends(get_tenant),
                                    role: str = Depends(require_permission("manage_systems", scope=scope_from_path))
                                    ) -> dict:
    """Queue a read of every registered service's $metadata from the system (GET only)."""
    await _s4_system(db, tenant, system_id)
    from workers.tasks.run_s4_catalogue import run_s4_catalogue
    return {"task_id": run_s4_catalogue.delay(str(tenant.id), system_id).id, "status": "queued"}


@router.post("/systems/{system_id}/service-documents/value-lists", status_code=202, response_model=QueuedOut)
async def read_value_lists(system_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                           role: str = Depends(require_permission("manage_systems", scope=scope_from_path))) -> dict:
    """Queue a read of the value-help collections the stored value_list target rules name (GET only), so those
    rules run in the dry run (sap/s4_load.read_value_lists)."""
    await _s4_system(db, tenant, system_id)
    from workers.tasks.run_s4_catalogue import run_s4_value_lists
    return {"task_id": run_s4_value_lists.delay(str(tenant.id), system_id).id, "status": "queued"}


@router.get("/systems/{system_id}/s4-catalogue")
async def get_s4_catalogue(system_id: str, set: Optional[str] = None, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant),
                           role: str = Depends(require_permission("view", scope=scope_from_path))) -> dict:
    """Loadability of an S/4HANA Cloud system's entity sets (insert, update, delete, service, scenario) from its
    stored service documents; with ``set``, per property: may it be sent on insert and update, must it on insert."""
    from sap.s4_catalogue import loadability
    await _s4_system(db, tenant, system_id)
    cat, h = await _s4_catalogue(db, tenant, system_id)
    out: dict = {"metadata_hash": h, "services": cat["services"], "conflicts": cat["conflicts"],
                 "sets": {s: {k: m[k] for k in ("service", "scenario", "creatable", "updatable", "deletable", "keys")}
                          for s, m in sorted(cat["sets"].items())}}
    if set is not None:
        if set not in cat["sets"]:
            raise HTTPException(status_code=404, detail="No such entity set in the stored service documents")
        out["properties"] = loadability(cat, set)
    return out
