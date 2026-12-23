"""Data contract breaches (api/services/contract_enforcement.py).

GET /api/v1/contracts/{contract_id}/breaches   the contract's breaches on the current state (each object at its newest
                                                finished run, per system) and the breaches recorded after each run
GET /api/v1/objects/{module}/contracts          the contracts covering one object and their breaches on its run

Record contracts (api/services/record_contracts.py; docs/phase2/W5-scale-aletheia-spec.md section 9.4)
GET  /api/v1/contracts/{id}/records            violations of changed records; status, clause, limit, after
GET  /api/v1/contracts/{id}/records/summary    open count, by clause, the last run, tables not compared
GET  /api/v1/contracts/{id}/records/runs       what each delta extraction did to the contract
POST /api/v1/contracts/{id}/records/resolve    waive (with a note) or reopen violations; approve
POST /api/v1/contracts/{id}/records/backfill   judge every record of one version once; admin; 202
POST /api/v1/contracts/records/validate        check a term and read its clauses back in words; manage_rules
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.services import contract_enforcement as ce
from api.services.contract_compliance import scope_modules
from api.services.rbac import require_permission, scope_from_path
from api.middleware.licence import licensed_module

router = APIRouter(prefix="/api/v1", tags=["contract-enforcement"], dependencies=[Depends(licensed_module())])


@router.get("/contracts/{contract_id}/breaches", dependencies=[Depends(require_permission("view"))])
async def contract_breaches(contract_id: uuid.UUID, limit: int = Query(200, ge=1, le=2000),
                            db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.routes.landscape import _CELL_RUNS_SQL

    await _rls(db, tenant)
    t = str(tenant.id)
    c = (await db.execute(text("SELECT * FROM contracts WHERE id = :c AND tenant_id = :t"),
                          {"c": str(contract_id), "t": t})).mappings().first()
    if c is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    contract = dict(c)
    triples = (await db.execute(text(_CELL_RUNS_SQL), {"t": t})).mappings().all()
    summaries: dict[str, dict] = {}
    current = []
    for r in triples:
        if not scope_modules(contract, [r["module"]]):
            continue
        if r["run_id"] not in summaries:
            summaries[r["run_id"]] = await ce.summary_of(db, t, r["run_id"])
        for b in ce.object_breaches(contract, r["module"], summaries[r["run_id"]].get(r["module"])):
            current.append({**b, "run_id": r["run_id"], "system_id": r["sid"]})
    history = (await db.execute(text("""
        SELECT b.version_id::text AS run_id, v.run_at, b.module, b.metric, b.threshold, b.actual, b.enforced, b.created_at
          FROM contract_breaches b JOIN analysis_versions v ON v.id = b.version_id AND v.tenant_id = b.tenant_id
         WHERE b.tenant_id = :t AND b.contract_id = :c ORDER BY v.run_at DESC, b.module, b.metric LIMIT :n"""),
        {"t": t, "c": str(contract_id), "n": limit})).mappings().all()
    return {"contract_id": str(contract_id), "name": contract["name"], "status": contract["status"],
            "enforce": bool(contract.get("enforce")), "thresholds": ce.effective_thresholds(contract),
            "current": current, "history": [dict(h) for h in history]}


@router.get("/objects/{module}/contracts", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def object_contracts(module: str, run: uuid.UUID | None = Query(None), db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> dict:
    """The active contracts covering the object and their breaches on run ``run`` (default: the object's latest)."""
    from api.services.not_found import require_object
    from api.services.run_context import latest_run

    await _rls(db, tenant)
    await require_object(db, tenant.id, module)
    t = str(tenant.id)
    run_id = str(run) if run else await latest_run(db, tenant.id, module=module)
    summary = await ce.summary_of(db, t, run_id) if run_id else {}
    contracts = [c for c in await ce.active(db, t) if scope_modules(c, [module])]
    out = []
    for c in contracts:
        breaches = ce.object_breaches(c, module, summary.get(module)) if module in summary else []
        out.append({"contract_id": str(c["id"]), "name": c["name"], "producer": c["producer"], "consumer": c["consumer"],
                    "enforce": bool(c.get("enforce")), "thresholds": ce.effective_thresholds(c),
                    "breaches": [{k: b[k] for k in ("metric", "threshold", "actual")} for b in breaches]})
    return {"module": module, "run_id": run_id, "contracts": out,
            "breached": sum(1 for c in out if c["breaches"]),
            "enforced_breached": sum(1 for c in out if c["breaches"] and c["enforce"])}


# ── record contracts ──────────────────────────────────────────────────────────────────────────────────────────────

async def _own(db: AsyncSession, tenant: Tenant, contract_id: uuid.UUID) -> dict:
    await _rls(db, tenant)
    row = (await db.execute(text("SELECT id, name, record_contract FROM contracts WHERE id = :c AND tenant_id = :t"),
                            {"c": str(contract_id), "t": str(tenant.id)})).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    return dict(row)


@router.get("/contracts/{contract_id}/records", dependencies=[Depends(require_permission("view"))])
async def contract_records(contract_id: uuid.UUID, status: Literal["open", "resolved", "waived", "all"] = "open",
                           clause: str | None = None, limit: int = Query(50, ge=1, le=500),
                           after: uuid.UUID | None = None, db: AsyncSession = Depends(get_db),
                           tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services import record_contracts

    await _own(db, tenant, contract_id)
    return await db.run_sync(lambda s: record_contracts.list_violations(
        s, str(tenant.id), str(contract_id), status=None if status == "all" else status, clause=clause, limit=limit,
        after=str(after) if after else None))


@router.get("/contracts/{contract_id}/records/summary", dependencies=[Depends(require_permission("view"))])
async def contract_records_summary(contract_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                                   tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services import record_contracts

    await _own(db, tenant, contract_id)
    return await db.run_sync(lambda s: record_contracts.summary(s, str(tenant.id), str(contract_id)))


@router.get("/contracts/{contract_id}/records/runs", dependencies=[Depends(require_permission("view"))])
async def contract_records_runs(contract_id: uuid.UUID, limit: int = Query(20, ge=1, le=200),
                                db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services import record_contracts

    await _own(db, tenant, contract_id)
    return {"items": await db.run_sync(lambda s: record_contracts.runs(s, str(tenant.id), str(contract_id), limit))}


class ResolveBody(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=500)
    action: Literal["waive", "reopen"]
    note: str = Field("", max_length=1000)


def _actor(request: Request):
    from api.services.purge import Actor
    from api.services.rbac import current_user_id, current_user_label

    return Actor(user_id=current_user_id(request), email=current_user_label(), method=request.method, path=request.url.path)


@router.post("/contracts/{contract_id}/records/resolve", dependencies=[Depends(require_permission("approve"))])
async def contract_records_resolve(contract_id: uuid.UUID, body: ResolveBody, request: Request,
                                   db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services import record_contracts

    await _own(db, tenant, contract_id)
    if body.action == "waive" and not body.note.strip():
        raise HTTPException(status_code=422, detail="A waiver needs a note saying why.")
    actor = _actor(request)
    out = await db.run_sync(lambda s: record_contracts.resolve(s, str(tenant.id), [str(i) for i in body.ids], body.action,
                                                               body.note, actor))
    await db.commit()
    return out


class BackfillBody(BaseModel):
    version_id: uuid.UUID


@router.post("/contracts/{contract_id}/records/backfill", status_code=202, dependencies=[Depends(require_permission("admin"))])
async def contract_records_backfill(contract_id: uuid.UUID, body: BackfillBody, db: AsyncSession = Depends(get_db),
                                    tenant: Tenant = Depends(get_tenant)) -> dict:
    from workers.celery_app import celery_app

    c = await _own(db, tenant, contract_id)
    if not c["record_contract"]:
        raise HTTPException(status_code=422, detail="The contract has no record contract.")
    ok = (await db.execute(text("SELECT 1 FROM analysis_versions WHERE id = :v AND tenant_id = :t"),
                           {"v": str(body.version_id), "t": str(tenant.id)})).fetchone()
    if not ok:
        raise HTTPException(status_code=404, detail="Version not found")
    job = celery_app.send_task("workers.tasks.record_contracts.backfill",
                               args=[str(tenant.id), str(contract_id), str(body.version_id)])
    return {"job_id": job.id}


class ValidateBody(BaseModel):
    record_contract: dict
    system_id: uuid.UUID | None = None


@router.post("/contracts/records/validate", dependencies=[Depends(require_permission("manage_rules"))])
async def validate_record_contract(body: ValidateBody, db: AsyncSession = Depends(get_db),
                                   tenant: Tenant = Depends(get_tenant)) -> dict:
    from api.services import record_contracts
    from api.services.source_design import dictionary_for

    await _rls(db, tenant)

    def work(s) -> dict:
        d = dictionary_for(s, str(body.system_id) if body.system_id else None)
        errors = record_contracts.validate_for(s, body.record_contract, d)
        clauses = []
        if not errors:
            own = {rid: {"body": r} for rid, r in record_contracts.tenant_rules(s).items()}
            for c in record_contracts.compile_clauses({"record_contract": body.record_contract}, d, own):
                cl = c["_clause"]
                src = next(x for x in body.record_contract["clauses"] if x["id"] == cl["id"])
                clauses.append({"id": cl["id"], "rule_id": cl.get("rule") or cl.get("rule_id"),
                                "check_class": c.get("check_class"), "reading": record_contracts.reading(src, c, d)})
        return {"errors": errors, "clauses": clauses}

    return await db.run_sync(work)
