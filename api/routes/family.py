"""NXT family link: NXT Jidoku (SAP implementation lifecycle) and NXT Meridian (data quality and migration).

Each product runs on its own. When a project uses both, NXT_FAMILY_ENABLED=1 turns this link on:

- Jidoku sends a target package (the target system's fields, types, mandatory flags and picklists per object).
  Meridian adds each field as an unmapped field mapping, so the migration workbook and rules see the target shape.
  Existing mappings are never overwritten.
- Jidoku reads a DQ result per object: the latest finished run's score, whether it is load ready, and the
  critical and high findings that block the load.
- Design talk, both ways. Jidoku sends design requirements (mandatory flags, allowed values, value mappings, each
  with its basis). Meridian keeps them as a draft data contract per object, reconciles them against the golden
  records and turns every conflict into a design question with options, a recommendation and the evidence behind
  it. Jidoku raises those as decision points; Meridian reads the decisions back from Jidoku.
- Jidoku can ask Meridian to extract objects and read the job, then pull the DQ result. Cleaned records stay here.

With the flag off every route answers 404, as if the link did not exist. Contract: docs/nxt-family-contract.md.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.field_mappings import _set_rls
from api.services import jobs
from api.services.contract_compliance import evaluate_schema
from api.services.rbac import current_user_id, require_permission, write_audit
from api.services.version_status import finished_sql

router = APIRouter(prefix="/api/v1/family", tags=["nxt-family"], dependencies=[Depends(licensed_module())])


class BlockingIssue(BaseModel):
    check_id: str
    severity: str
    affected_count: int


class DqResult(BaseModel):
    contract_version: str
    engagement_id: Optional[str] = None
    object: str
    run_id: str
    run_at: Optional[str] = None
    source_dqs: Optional[float] = None
    load_ready: bool
    blocking_issues: list[BlockingIssue]


class DesignQuestion(BaseModel):
    field: str
    value: str
    records: int
    share: Optional[float] = None
    options: list[str]
    recommendation: str
    method: str
    confidence: float
    basis: list[str]


class DesignQuestions(BaseModel):
    contract_version: str
    engagement_id: str
    object: str
    golden_records: int
    owner: str
    questions: list[DesignQuestion]
    source: dict[str, Any]


class DesignDecisions(BaseModel):
    """Jidoku's answer, passed through as it arrives."""
    model_config = {"extra": "allow"}

CONTRACT_VERSION = "1"
# Jidoku types are SF / S/4 metadata types; field_mappings knows four.
_TYPE_MAP = {"date": "date", "datetime": "date", "boolean": "boolean", "bool": "boolean",
             "number": "number", "int": "number", "integer": "number", "decimal": "number", "double": "number"}


def _enabled() -> None:
    if os.getenv("NXT_FAMILY_ENABLED", "").lower() not in {"1", "true", "yes"}:
        raise HTTPException(status_code=404, detail="Not found")


class TargetField(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    label: Optional[str] = Field(None, max_length=255)
    type: str = "string"
    required: bool = False
    picklist: Optional[str] = Field(None, max_length=255)


class TargetObject(BaseModel):
    entity: str = Field(min_length=1, max_length=255)
    module: str = Field(min_length=1, max_length=100)
    fields: list[TargetField] = Field(default_factory=list, max_length=5000)


class TargetPackage(BaseModel):
    contract_version: str
    engagement_id: str = Field(min_length=1, max_length=200)
    product: str = Field(min_length=1, max_length=100)
    objects: list[TargetObject] = Field(max_length=500)
    source: dict = Field(default_factory=dict)


@router.post("/jidoku/target-package", dependencies=[Depends(_enabled)])
async def receive_target_package(
    body: TargetPackage,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("manage_field_mappings")),
) -> dict:
    """Add the target package's fields as unmapped field mappings. Returns how many were added and how many were
    already there (kept as they are)."""
    if body.contract_version != CONTRACT_VERSION:
        raise HTTPException(status_code=422, detail=f"Unsupported contract_version; this Meridian speaks {CONTRACT_VERSION}")
    await _set_rls(db, tenant.id)
    added = kept = 0
    for obj in body.objects:
        for f in obj.fields:
            dtype = _TYPE_MAP.get(f.type.lower(), "string")
            notes = "; ".join(filter(None, [
                f"Target {obj.entity} ({body.product}) from NXT Jidoku engagement {body.engagement_id}",
                "mandatory in target" if f.required else None,
                f"picklist {f.picklist}" if f.picklist else None,
            ]))
            row = (await db.execute(text("""
                INSERT INTO field_mappings (tenant_id, module, standard_field, standard_label, customer_field,
                                            customer_label, data_type, is_mapped, notes)
                VALUES (:tid, :module, :field, :label, NULL, NULL, :dtype, false, :notes)
                ON CONFLICT (tenant_id, module, standard_field) DO NOTHING
                RETURNING id"""), {"tid": str(tenant.id), "module": obj.module, "field": f.name,
                                   "label": f.label or f.name, "dtype": dtype, "notes": notes})).fetchone()
            if row is None:
                kept += 1
            else:
                added += 1
    await write_audit(db, tenant.id, request, "family.target_package", "engagement", body.engagement_id, None,
                      {"product": body.product, "objects": len(body.objects), "added": added, "kept": kept,
                       "source": body.source})
    await db.commit()
    return {"contract_version": CONTRACT_VERSION, "added": added, "kept": kept}


@router.get("/jidoku/dq-result/{module}", dependencies=[Depends(_enabled)], response_model=DqResult)
async def dq_result(
    module: str,
    engagement_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
) -> dict:
    """The latest finished run's result for one object, in the family contract's dq_result shape."""
    await _set_rls(db, tenant.id)
    t = str(tenant.id)
    run = (await db.execute(text(f"""
        SELECT id::text AS v, run_at, dqs_summary->:m AS summ FROM analysis_versions
         WHERE tenant_id = CAST(:t AS uuid) AND {finished_sql()} AND dqs_summary ? :m
           AND COALESCE(metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
         ORDER BY run_at DESC, id DESC LIMIT 1"""), {"t": t, "m": module})).mappings().first()
    if run is None or not isinstance(run["summ"], dict):
        raise HTTPException(status_code=404, detail="The object has no finished run")
    blocking = (await db.execute(text(
        "SELECT check_id, severity, affected_count FROM findings WHERE version_id = CAST(:v AS uuid) "
        "AND tenant_id = CAST(:t AS uuid) AND module = :m AND severity IN ('critical','high') AND affected_count > 0 "
        "ORDER BY affected_count DESC, check_id LIMIT 200"), {"v": run["v"], "t": t, "m": module})).mappings().all()
    score = run["summ"].get("composite_score")
    return {
        "contract_version": CONTRACT_VERSION,
        "engagement_id": engagement_id,
        "object": module,
        "run_id": run["v"],
        "run_at": run["run_at"].isoformat() if run["run_at"] else None,
        "source_dqs": round(float(score), 2) if score is not None else None,
        "load_ready": not blocking,
        "blocking_issues": [dict(b) for b in blocking],
    }


# --- Design talk -------------------------------------------------------------------------------------------------

class FieldRequirement(BaseModel):
    mandatory: bool = False
    allowed_values: Optional[list[str]] = Field(None, max_length=5000)
    mappings: dict[str, str] = Field(default_factory=dict)
    basis: list[str] = Field(default_factory=list)


class DesignObject(BaseModel):
    entity: str = Field(min_length=1, max_length=255)
    module: str = Field(min_length=1, max_length=100)
    fields: dict[str, FieldRequirement] = Field(default_factory=dict)


class DesignRequirements(BaseModel):
    contract_version: str
    engagement_id: str = Field(min_length=1, max_length=200)
    objects: list[DesignObject] = Field(max_length=500)
    source: dict = Field(default_factory=dict)


def _contract_name(engagement_id: str, module: str) -> str:
    return f"NXT Jidoku {engagement_id} {module}"


async def _source_keys(db: AsyncSession, tid: str, module: str) -> dict[str, str]:
    """Target field -> the source field name golden records are keyed by (its mapped customer field, if any)."""
    rows = await db.execute(text("SELECT standard_field, customer_field FROM field_mappings WHERE tenant_id = "
                                 "CAST(:t AS uuid) AND module = :m AND is_mapped AND customer_field IS NOT NULL"),
                            {"t": tid, "m": module})
    return {r[0]: r[1] for r in rows}


async def _conflicts(db: AsyncSession, module: str, schema: dict) -> tuple[dict[str, Counter], dict[str, int], int]:
    """Reconcile a design schema against the object's golden records. Returns, per target field, how often each
    offending value occurs ('' = empty while mandatory), how many records carry the field at all, and the number of
    golden records read."""
    rules = {f: r for f, r in schema.items() if isinstance(r, dict)}
    golden = (await db.execute(text("SELECT sap_object_key, golden_fields FROM master_records "
                                    "WHERE status = 'golden' AND domain = :m"), {"m": module})).fetchall()
    golden = [(k, f or {}) for k, f in golden]
    by_key = dict(golden)
    # A value the requirement maps to an allowed value is not a conflict: it is cleaned on the way out.
    check = {r["source_field"]: {**r, "allowed_values": (r.get("allowed_values") or []) + list(r.get("mappings") or {})
                                 if r.get("allowed_values") else None} for r in rules.values()}
    by_source = {r["source_field"]: f for f, r in rules.items()}
    out: dict[str, Counter] = {f: Counter() for f in rules}
    for v in evaluate_schema(check, golden):
        val = "" if v["reason"] == "mandatory field empty" else str(by_key[v["record"]].get(v["field"]))
        out[by_source[v["field"]]][val] += 1
    carried = {f: sum(1 for _, g in golden if g.get(r["source_field"]) not in (None, "")) for f, r in rules.items()}
    return out, carried, len(golden)


@router.post("/jidoku/design-requirements", dependencies=[Depends(_enabled)])
async def receive_design_requirements(
    body: DesignRequirements,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("manage_rules")),
) -> dict:
    """Keep Jidoku's design requirements as one draft data contract per object (never activated here: a person
    activates it on the Contracts screen) and report, per field, how many golden records conflict with them."""
    if body.contract_version != CONTRACT_VERSION:
        raise HTTPException(status_code=422, detail=f"Unsupported contract_version; this Meridian speaks {CONTRACT_VERSION}")
    await _set_rls(db, tenant.id)
    t = str(tenant.id)
    out = []
    for obj in body.objects:
        keys = await _source_keys(db, t, obj.module)
        schema: dict = {"modules": [obj.module]}
        for name, req in obj.fields.items():
            schema[name] = {**req.model_dump(), "source_field": keys.get(name, name)}
        name = _contract_name(body.engagement_id, obj.module)
        row = (await db.execute(text("SELECT id, status FROM contracts WHERE tenant_id = CAST(:t AS uuid) AND name = :n"),
                                {"t": t, "n": name})).first()
        if row is None:
            cid = str(uuid.uuid4())
            await db.execute(text("""
                INSERT INTO contracts (id, tenant_id, name, description, producer, consumer, schema_contract, status,
                                       created_by, created_at)
                VALUES (:id, :t, :n, :d, 'NXT Jidoku', 'NXT Meridian', CAST(:s AS jsonb), 'draft',
                        CAST(:u AS uuid), now())"""),
                {"id": cid, "t": t, "n": name, "s": json.dumps(schema), "u": current_user_id(request),
                 "d": f"Design requirements for {obj.entity} from NXT Jidoku engagement {body.engagement_id}"})
        else:
            cid = str(row[0])
            await db.execute(text("UPDATE contracts SET schema_contract = CAST(:s AS jsonb), version = version + 1 "
                                  "WHERE id = :id AND tenant_id = CAST(:t AS uuid)"),
                             {"s": json.dumps(schema), "id": cid, "t": t})
        conflicts, _, records = await _conflicts(db, obj.module, schema)
        out.append({"object": obj.module, "entity": obj.entity, "contract_id": cid, "golden_records": records,
                    "status": row[1] if row else "draft",
                    "conflicts": {f: sum(c.values()) for f, c in conflicts.items() if c}})
    await write_audit(db, tenant.id, request, "family.design_requirements", "engagement", body.engagement_id, None,
                      {"objects": [o["object"] for o in out], "source": body.source})
    await db.commit()
    return {"contract_version": CONTRACT_VERSION, "objects": out}


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s).casefold()


def _match(value: str, allowed: list[str], prior: dict[str, str]) -> tuple[Optional[str], str, float]:
    """Best allowed value for an offending value: (target, method, confidence), strongest evidence first."""
    v = _norm(value)
    for a in allowed:
        if v and _norm(a) == v:
            return a, "same value after case, space and punctuation", 0.95
    if prior.get(value) in allowed:
        return prior[value], "mapped the same way on another object of this engagement", 0.9
    pref = [a for a in allowed if len(v) >= 2 and (_norm(a).startswith(v) or v.startswith(_norm(a)))]
    if len(pref) == 1:
        return pref[0], "abbreviation or prefix of exactly one allowed value", 0.75
    close = difflib.get_close_matches(value, allowed, n=1, cutoff=0.6)
    if close:
        return close[0], "close spelling", round(difflib.SequenceMatcher(None, value, close[0]).ratio() * 0.8, 2)
    return None, "", 0.0


def _question(field: str, value: str, n: int, carried: int, rule: dict, records: int = 0,
              prior: Optional[dict[str, str]] = None) -> dict:
    """One design question for one offending value, with options and an evidence-based recommendation.

    Order of evidence: the same value written differently, a mapping already decided on this engagement, a common
    value (5% or more of the records that carry the field), an abbreviation, a close spelling, then clean at source.
    An empty mandatory field on half or more of the golden records is a design question, not a cleaning job."""
    share = round(n / carried, 4) if carried else None
    allowed = rule.get("allowed_values") or []
    if value == "":
        options = ["clean:fill at source", "design:make optional in target"]
        if records and n / records >= 0.5:
            rec, method, conf = options[1], "empty on most records", 0.7
            why = f"{n} of {records} golden records have no {field}; filling that many at source is unlikely"
        else:
            rec, method, conf = options[0], "empty on few records", 0.8
            why = f"{n} golden records have no {field}; the target marks it mandatory"
    else:
        target, how, mconf = _match(value, allowed, prior or {})
        options = [f"add:{value}"] + ([f"map:{value}->{target}"] if target else []) + [f"clean:{value}"]
        if target and mconf >= 0.9:
            rec, method, conf, why = f"map:{value}->{target}", how, mconf, f"'{value}' is '{target}': {how}"
        elif share is not None and share >= 0.05:
            rec, method, conf = f"add:{value}", "common value", round(min(0.95, 0.6 + share), 2)
            why = f"'{value}' is on {n} of {carried} records ({share:.0%}); a real value in use"
        elif target:
            rec, method, conf = f"map:{value}->{target}", how, mconf
            why = f"'{value}' is rare ({n} records); {how} of allowed value '{target}'"
        else:
            rec, method, conf = f"clean:{value}", "rare and near no allowed value", 0.6
            why = f"'{value}' is rare ({n} records) and near no allowed value"
    return {"field": field, "value": value, "records": n, "share": share, "options": options,
            "recommendation": rec, "method": method, "confidence": conf,
            "basis": [why] + list(rule.get("basis") or [])}


async def _engagement_mappings(db: AsyncSession, t: str, engagement_id: str) -> dict[str, dict[str, str]]:
    """Mappings already decided on every object of this engagement, per target field."""
    rows = await db.execute(text("SELECT schema_contract FROM contracts WHERE tenant_id = CAST(:t AS uuid) "
                                 "AND name LIKE :n"), {"t": t, "n": _contract_name(engagement_id, "%")})
    out: dict[str, dict[str, str]] = {}
    for (sc,) in rows.fetchall():
        for f, r in (sc or {}).items():
            if isinstance(r, dict) and r.get("mappings"):
                out.setdefault(f, {}).update(r["mappings"])
    return out


async def _contract(db: AsyncSession, t: str, engagement_id: str, module: str) -> dict:
    row = (await db.execute(text("SELECT schema_contract FROM contracts WHERE tenant_id = CAST(:t AS uuid) AND name = :n"),
                            {"t": t, "n": _contract_name(engagement_id, module)})).first()
    if row is None or not row[0]:
        raise HTTPException(status_code=404, detail="No design requirements from this engagement for the object")
    return row[0]


@router.get("/jidoku/design-questions/{module}", dependencies=[Depends(_enabled)], response_model=DesignQuestions)
async def design_questions(
    module: str,
    engagement_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
) -> dict:
    """Every conflict between the design requirements and the golden records, as a design question for Jidoku."""
    await _set_rls(db, tenant.id)
    schema = await _contract(db, str(tenant.id), engagement_id, module)
    conflicts, carried, records = await _conflicts(db, module, schema)
    prior = await _engagement_mappings(db, str(tenant.id), engagement_id)
    qs = [_question(f, v, n, carried[f], schema[f], records, prior.get(f))
          for f, c in conflicts.items() for v, n in c.most_common(50)]
    qs.sort(key=lambda q: -q["records"])
    return {"contract_version": CONTRACT_VERSION, "engagement_id": engagement_id, "object": module,
            "golden_records": records, "owner": "client", "questions": qs,
            "source": {"from": "NXT Meridian"}}


def _jidoku(path: str) -> dict:
    base = os.getenv("NXT_FAMILY_JIDOKU_URL", "").rstrip("/")
    if not base:
        raise HTTPException(status_code=409, detail="NXT_FAMILY_JIDOKU_URL is not set")
    headers = {"Accept": "application/json"}
    if tok := os.getenv("NXT_FAMILY_JIDOKU_TOKEN"):
        headers["Authorization"] = f"Bearer {tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=30) as r:
            return json.loads(r.read())
    except OSError:
        raise HTTPException(status_code=502, detail="NXT Jidoku did not answer")


@router.get("/jidoku/design-decisions/{module}", dependencies=[Depends(_enabled)], response_model=DesignDecisions)
async def design_decisions(
    module: str,
    engagement_id: str,
    _role: str = Depends(require_permission("view")),
) -> dict:
    """Ask Jidoku how the design questions on one object were decided (and which are still open)."""
    q = urllib.parse.quote(engagement_id, safe="")
    return _jidoku(f"/engagements/{q}/family/design-decisions?object={urllib.parse.quote(module, safe='')}")


# --- Extraction on Jidoku's behalf -------------------------------------------------------------------------------

class FamilyExtract(BaseModel):
    engagement_id: str = Field(min_length=1, max_length=200)
    system_id: str
    modules: list[str] = Field(min_length=1, max_length=50)
    delta: bool = False


@router.post("/jidoku/extract", dependencies=[Depends(_enabled)])
async def family_extract(
    body: FamilyExtract,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("trigger_sync")),
) -> dict:
    """Start an extraction (which scores and feeds cleaning) the same way the Systems screen does."""
    from api.routes.connectivity import ExtractModuleRequest, extract_modules

    job = await extract_modules(ExtractModuleRequest(system_id=body.system_id, modules=body.modules, delta=body.delta),
                                request, db, tenant)
    job = job if isinstance(job, dict) else job.model_dump()
    await write_audit(db, tenant.id, request, "family.extract", "engagement", body.engagement_id, None,
                      {"job_id": job.get("job_id"), "modules": body.modules})
    await db.commit()
    return job


@router.get("/jidoku/job/{job_id}", dependencies=[Depends(_enabled)])
async def family_job(
    job_id: str,
    tenant: Tenant = Depends(get_tenant),
    _role: str = Depends(require_permission("view")),
) -> dict:
    """The job's status. Cleaned records stay in Meridian: the export link needs a Meridian user with export."""
    job = jobs.get_job(str(tenant.id), job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="No such job")
    return {"job_id": job_id, "status": job.get("status"), "stage": job.get("stage"), "percent": job.get("percent"),
            "error": job.get("error"), "cleaned_export": "/api/v1/cleaning/export/xlsx?status=approved"}
