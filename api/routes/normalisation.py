"""Normalisation: units, the word list and description templates (docs/phase2/W2-semantic-spec.md section 11.3).

Errors from the service map as ValueError 400, LookupError 404, Conflict 409, Forbidden 403.
"""
from typing import Any, Callable, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.services import normalisation as svc
from api.services.purge import Actor
from api.services.rbac import current_user_id, current_user_label, has_permission, require_any_permission, require_permission

Out = dict[str, Any]  # the service builds these bodies; the keys are listed in the spec section 11.3

router = APIRouter(prefix="/api/v1/normalisation", tags=["normalisation"], dependencies=[Depends(licensed_module())])


class TermIn(BaseModel):
    kind: Literal["synonym", "abbreviation", "noun", "unit", "stopword"]
    language: str = "E"
    material_type: Optional[str] = None
    term: str = Field(min_length=1, max_length=200)
    preferred: Optional[str] = Field(default=None, max_length=200)


class DecideIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    decision: Literal["activate", "reject", "retire"]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    material_type: str = ""
    material_group: Optional[str] = None
    language: str = "E"
    body: dict
    note: Optional[str] = None


class TemplatePatch(BaseModel):
    name: Optional[str] = None
    body: Optional[dict] = None
    note: Optional[str] = None


class TransitionIn(BaseModel):
    to: Literal["draft", "in_review", "active", "retired"]


class PreviewIn(BaseModel):
    body: dict
    material_type: str = ""
    language: str = "E"
    version_id: Optional[str] = None
    sample: int = Field(default=20, ge=1, le=50)


def _actor() -> Actor:
    return Actor(user_id=current_user_id(), email=current_user_label(), method="API", path="/normalisation")


async def _run(db: AsyncSession, tenant: Tenant, fn: Callable[..., Any], *, commit: bool = False):
    """Run a service function on the tenant's session, mapping its errors to HTTP statuses."""
    await db.execute(text(f"SET LOCAL app.tenant_id = '{tenant.id}'"))
    try:
        out = await db.run_sync(lambda s: fn(s, str(tenant.id)))
        if commit:
            await db.commit()
        return out
    except ValueError as e:
        await db.rollback()
        raise HTTPException(400, str(e)) from e
    except LookupError as e:
        await db.rollback()
        raise HTTPException(404, str(e)) from e
    except svc.Conflict as e:
        await db.rollback()
        raise HTTPException(409, str(e)) from e
    except svc.Forbidden as e:
        await db.rollback()
        raise HTTPException(403, str(e)) from e


@router.get("/units", response_model=Out)
async def units(system_id: Optional[str] = None, _r: str = Depends(require_permission("view")),
                db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, lambda s, t: svc.units_view(s, t, system_id))


@router.get("/terms", response_model=Out)
async def terms(kind: Optional[str] = None, status: Optional[str] = None, language: Optional[str] = None,
                q: Optional[str] = None, limit: int = Query(50, ge=1, le=200), after: Optional[str] = None,
                _r: str = Depends(require_permission("view")), db: AsyncSession = Depends(get_db),
                tenant: Tenant = Depends(get_tenant)):
    return await _run(db, tenant, lambda s, t: svc.list_terms(
        s, t, kind=kind, status=status, language=language, q=q, limit=limit, after=after))


@router.post("/terms", status_code=201, response_model=Out)
async def propose(body: TermIn, _r: str = Depends(require_permission("analyse")),
                  db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    actor = _actor()
    out = await _run(db, tenant, lambda s, t: svc.propose_term(s, t, body.model_dump(), actor), commit=True)
    try:
        from workers.celery_app import celery_app
        celery_app.send_task("workers.tasks.normalisation.term_impact", args=[str(tenant.id), out["id"]])
    except Exception:  # the count is a convenience; the word is stored either way
        pass
    return out


@router.post("/terms/decide", response_model=Out)
async def decide(body: DecideIn, _r: str = Depends(require_permission("approve")),
                 db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    actor = _actor()
    return await _run(db, tenant, lambda s, t: svc.decide_terms(s, t, body.ids, body.decision, actor), commit=True)


@router.get("/templates", response_model=Out)
async def templates(state: Optional[str] = None, _r: str = Depends(require_permission("view")),
                    db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    return {"items": await _run(db, tenant, lambda s, t: svc.list_templates(s, t, state))}


@router.post("/templates", status_code=201, response_model=Out)
async def create_template(body: TemplateIn, _r: str = Depends(require_permission("manage_rules")),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    actor = _actor()
    return await _run(db, tenant, lambda s, t: svc.save_template(s, t, body.model_dump(), actor), commit=True)


@router.put("/templates/{template_id}", response_model=Out)
async def update_template(template_id: str, body: TemplatePatch, _r: str = Depends(require_permission("manage_rules")),
                          db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    actor = _actor()
    return await _run(db, tenant, lambda s, t: svc.save_template(
        s, t, body.model_dump(exclude_unset=True), actor, template_id), commit=True)


@router.post("/templates/{template_id}/transition", response_model=Out)
async def transition(template_id: str, body: TransitionIn, role: str = Depends(require_any_permission("manage_rules", "approve", "review_ai_rules")),
                     db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    from checks.lifecycle import may_transition
    actor = _actor()

    def go(s, t):
        cur = s.execute(text("SELECT state FROM description_templates WHERE tenant_id = CAST(:t AS uuid) "
                             "AND id::text = :i"), {"t": t, "i": template_id}).scalar()
        if cur is None:
            raise LookupError("template not found")
        if not may_transition(cur, body.to, lambda a: has_permission(role, a)):
            raise svc.Forbidden(f"your role cannot move a template from {cur} to {body.to}")
        return svc.transition_template(s, t, template_id, body.to, actor)

    return await _run(db, tenant, go, commit=True)


@router.post("/templates/preview", response_model=Out)
async def preview(body: PreviewIn, _r: str = Depends(require_permission("view")),
                  db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    items = await _run(db, tenant, lambda s, t: svc.preview_template(
        s, t, {"body": body.body, "material_type": body.material_type, "language": body.language},
        body.version_id, body.sample))
    return {"items": items, "conforming": sum(1 for i in items if i["status"] == "conforms"),
            "total_sampled": len(items)}


@router.get("/conformance", response_model=Out)
async def conformance(object_type: str, version_id: Optional[str] = None, _r: str = Depends(require_permission("view")),
                      db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    out = await _run(db, tenant, lambda s, t: svc.conformance(s, t, version_id, object_type))
    if out is None:
        raise HTTPException(404, "no normalisation run for this version")
    return out


@router.post("/learn", status_code=202)
async def learn(request: Request, _r: str = Depends(require_permission("manage_settings")), tenant: Tenant = Depends(get_tenant)):
    from workers.celery_app import celery_app
    job = celery_app.send_task("workers.tasks.normalisation.learn", args=[str(tenant.id)])
    return {"job_id": job.id}
