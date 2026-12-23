"""Aletheia rule promotion: preview, apply, revert and "promote anyway" for the generated rules.

Classification is deterministic and local (api/services/rule_promotion.py). Reads need ``view``;
every write needs ``manage_rules`` (the permission the rules PATCH uses) and is audited.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.routes.rule_authoring import _dictionary, _latest
from api.services import rule_gate
from api.services import rule_promotion as rp
from api.services.rbac import current_user_id, require_permission

router = APIRouter(prefix="/api/v1/rule-promotion", tags=["rule-promotion"])


class ApplyIn(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    rule_ids: Optional[list[str]] = Field(None, max_length=5000)  # default: the whole promote bucket
    system_id: Optional[str] = None


class RevertIn(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    rule_ids: Optional[list[str]] = Field(None, max_length=5000)  # default: every promotion of the module


class AnywayIn(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    rule_ids: list[str] = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=5, max_length=1000)
    system_id: Optional[str] = None


class ThresholdsIn(BaseModel):
    min_populated_pct: float = Field(ge=0, le=100)
    max_failure_rate: float = Field(ge=0, le=1)
    min_records: int = Field(ge=1)
    drift_delta: float = Field(ge=0, le=1)


class PromotionModuleOut(BaseModel):
    module: str
    generated: int
    promoted: int
    summary: Optional[dict[str, int]] = None  # bucket -> count of the last evaluation
    evaluated_at: Optional[str] = None


class PromotionModulesOut(BaseModel):
    modules: list[PromotionModuleOut]


class PromotionThresholdsOut(BaseModel):
    min_populated_pct: float
    max_failure_rate: float
    min_records: int
    drift_delta: float


class PromotionThresholdsWithDefaultsOut(PromotionThresholdsOut):
    defaults: PromotionThresholdsOut


class PromotionRuleOut(BaseModel):
    id: str
    field: str
    field_text: Optional[str] = None
    check_class: str
    severity: str
    message: str
    reference_key: Optional[str] = None
    bucket: str  # promote | review | skip_unused | needs_value_set
    reason: str
    failing: int
    total: int
    rate: Optional[float] = None
    populated_pct: Optional[float] = None
    sample_keys: list[str]
    promoted: bool
    gate: Optional[dict] = None  # the sample review: review_id, status, precision, precision_low, sample_size


class PromotionDriftOut(BaseModel):
    id: str
    baseline_rate: float
    current_rate: float
    delta: float
    failing: int
    total: int
    sample_keys: list[str]


class PromotionPreviewOut(BaseModel):
    module: str
    version_id: Optional[str] = None
    thresholds: PromotionThresholdsOut
    counts: dict[str, int]
    promoted: int
    drift: list[PromotionDriftOut]
    rules: list[PromotionRuleOut]
    narrative: str


class PromotionApplyOut(BaseModel):
    enabled: list[str]
    counts: dict[str, int]
    needs_review: list[str] = []  # rules held back until a sample review passes (api/services/rule_gate.py)


class PromotionEnabledOut(BaseModel):
    enabled: list[str]


class PromotionRevertOut(BaseModel):
    reverted: list[str]


def _module(m: str) -> str:
    if not rp.valid_module(m):
        raise HTTPException(status_code=404, detail="No generated rules for this module.")
    return m


async def _evaluate(db: AsyncSession, tenant: Tenant, module: str, system_id: Optional[str], only: Optional[set] = None):
    """(rows, version_id, thresholds). Dry-runs the module's generated rules against its latest extraction."""
    await _rls(db, tenant)
    th = await rp.thresholds(db, tenant.id)
    rules = [r for r in rp.generated_rules(module) if only is None or r["id"] in only]
    latest = await _latest(db, tenant, module, system_id)
    meta = (latest[1] or {}) if latest else {}
    d = await _dictionary(db, meta)
    snaps = []
    if meta.get("system_id"):
        snaps = (await db.execute(text("SELECT config_table, config_data FROM config_snapshots "
                                       "WHERE system_id = :s AND source = 'live'"), {"s": meta["system_id"]})).fetchall()
    refs = rp.live_references(snaps)

    def work():
        frames = None
        if meta.get("dataset_path"):
            from checks.runner import rule_columns
            from workers.dataset import load_dataset
            try:
                # ponytail: loads the dataset per request; cache frames per version if screens poll
                frames = load_dataset(meta["dataset_path"], d, [module], {c for r in rules for c in rule_columns(r)})[0]
            except Exception:
                frames = None
        return rp.classify(rules, frames, d, refs, th)

    return await run_in_threadpool(work), (str(latest[0]) if latest else None), th


@router.get("/modules", response_model=PromotionModulesOut, dependencies=[Depends(require_permission("view"))])
async def modules(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Modules with generated rules: pack size, promoted count and the last evaluation's bucket counts."""
    await _rls(db, tenant)
    # One query for every module's state, and only the small fields: the promoted evidence can be large.
    rows = (await db.execute(text(
        "SELECT key, value->'summary', value->>'at', "
        "CASE WHEN jsonb_typeof(value->'promoted') = 'object' "
        "THEN (SELECT count(*) FROM jsonb_object_keys(value->'promoted')) ELSE 0 END "
        "FROM tenant_settings WHERE tenant_id = :t AND key LIKE 'rule_promotion.%'"),
        {"t": str(tenant.id)})).fetchall()
    st = {r[0]: r for r in rows}
    out = []
    for m, path in rp.generated_modules().items():
        r = st.get(rp._key(m))
        out.append({"module": m, "generated": rp.generated_count(path), "promoted": int(r[3]) if r else 0,
                    "summary": r[1] if r else None, "evaluated_at": r[2] if r else None})
    return {"modules": out}


@router.get("/preview", response_model=PromotionPreviewOut, dependencies=[Depends(require_permission("view"))])
async def preview(module: str, system_id: Optional[str] = None, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant), request: Request = None):
    """Classify every generated rule of the module (no writes except the cached bucket counts),
    and flag promoted rules whose failure rate has drifted since promotion."""
    _module(module)
    rows, vid, th = await _evaluate(db, tenant, module, system_id)
    st = await rp.state(db, tenant.id, module)
    promoted = st.get("promoted") or {}
    c = rp.counts([r for r in rows if r["id"] not in promoted])
    flags = rp.drift(promoted, [r for r in rows if r["id"] in promoted], th, vid)
    reviews = {r[0]: {"id": r[1], "status": r[2], "precision": r[3], "precision_low": r[4], "sample_size": r[5]}
               for r in (await db.execute(text(
                   "SELECT source_ref, id::text, status, \"precision\", precision_low, sample_size FROM rule_gate_reviews "
                   "WHERE tenant_id = :t AND source = 'promotion' AND module = :m ORDER BY created_at"),
                   {"t": str(tenant.id), "m": module})).fetchall()}
    for r in rows:
        r["promoted"] = r["id"] in promoted
        r.update(rp.with_gate({}, reviews.get(f"{module}:{r['id']}")))
        if r["gate"]:
            r["gate"] = {k: (float(v) if hasattr(v, "as_tuple") else v) for k, v in r["gate"].items()}
    return {"module": module, "version_id": vid, "thresholds": th, "counts": c, "promoted": len(promoted),
            "drift": flags, "rules": rows, "narrative": rp.narrative(module, c, len(flags))}


async def _save_summary(db, tenant, request, module, st, rows):
    from datetime import datetime, timezone
    st["summary"] = rp.counts([r for r in rows if r["id"] not in (st.get("promoted") or {})])
    st["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    await rp.save_state(db, tenant.id, current_user_id(request), module, st)


async def _gate(db: AsyncSession, tenant: Tenant, module: str, rules: list[dict]):
    """(held, passed): rule id -> the review that is not passing (opened when there is none), rule id -> the passing
    review (None when the gate is off). The gate opens its own reviews; the caller commits."""
    from fastapi.encoders import jsonable_encoder
    held, passed = {}, {}
    for rule in rules:
        cand = rule_gate.Candidate("promotion", f"{module}:{rule['id']}", module, rule["id"], rp.gate_candidate(module, rule))
        try:
            passed[rule["id"]] = await db.run_sync(lambda s, c=cand: rule_gate.require(s, str(tenant.id), c))
        except rule_gate.GateRequired as g:
            held[rule["id"]] = jsonable_encoder(g.review)
    return held, passed


async def _bind(db: AsyncSession, tenant: Tenant, review: Optional[dict], rid: str) -> None:
    if review:  # a provisional review puts the rule on trial (whole-rule suppression)
        await db.run_sync(lambda s: rule_gate.bind_rule(s, str(tenant.id), review["id"], rid))


@router.post("/apply", response_model=PromotionApplyOut)
async def apply(body: ApplyIn, request: Request, db: AsyncSession = Depends(get_db),
                tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Enable the promote bucket (or the named subset of it). Evidence is recomputed here, never trusted from the client."""
    _module(body.module)
    rows, vid, th = await _evaluate(db, tenant, body.module, body.system_id)
    st = await rp.state(db, tenant.id, body.module)
    by_id = {r["id"]: r for r in rp.generated_rules(body.module)}
    pick = [r for r in rows if r["bucket"] == "promote" and r["id"] not in (st.get("promoted") or {})
            and (body.rule_ids is None or r["id"] in body.rule_ids)]
    held, ok = await _gate(db, tenant, body.module, [by_id[r["id"]] for r in pick])
    for r in pick:
        if r["id"] in held:
            continue
        await rp.enable(db, tenant.id, request, body.module, by_id[r["id"]], rp.evidence_of(r, th, vid, "auto", None), st)
        await _bind(db, tenant, ok[r["id"]], r["id"])
    await _save_summary(db, tenant, request, body.module, st, rows)
    await db.commit()
    return {"enabled": [r["id"] for r in pick if r["id"] not in held], "counts": st["summary"],
            "needs_review": sorted(held)}


@router.post("/promote-anyway", response_model=PromotionEnabledOut)
async def promote_anyway(body: AnywayIn, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Manually enable review-bucket rules. Needs a reason, which is stored with the evidence in the audit log.
    Needs-value-set and skipped rules are refused: they would flag every customer value or judge nothing."""
    _module(body.module)
    rows, vid, th = await _evaluate(db, tenant, body.module, body.system_id, set(body.rule_ids))
    ok = {r["id"]: r for r in rows if r["bucket"] == "review"}
    bad = [i for i in body.rule_ids if i not in ok]
    if bad:
        raise HTTPException(status_code=422, detail={"not_in_review": bad})
    st = await rp.state(db, tenant.id, body.module)
    by_id = {r["id"]: r for r in rp.generated_rules(body.module)}
    held, passed = await _gate(db, tenant, body.module, [by_id[i] for i in ok])
    if held:  # nothing is enabled until every named rule has a passing sample review
        await db.commit()
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={"detail": "sample_review_required", "needs_review": sorted(held),
                                                      "review": held[sorted(held)[0]]})
    for rid, r in ok.items():
        await rp.enable(db, tenant.id, request, body.module, by_id[rid],
                        rp.evidence_of(r, th, vid, "manual", body.reason.strip()), st)
        await _bind(db, tenant, passed[rid], rid)
    await rp.save_state(db, tenant.id, current_user_id(request), body.module, st)
    await db.commit()
    return {"enabled": list(ok)}


@router.post("/revert", response_model=PromotionRevertOut)
async def revert(body: RevertIn, request: Request, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    """Revert this promotion: the rules go back to their shipped (disabled) state."""
    _module(body.module)
    await _rls(db, tenant)
    st = await rp.state(db, tenant.id, body.module)
    ids = body.rule_ids if body.rule_ids is not None else list((st.get("promoted") or {}))
    done = await rp.revert(db, tenant.id, request, body.module, ids, st)
    await rp.save_state(db, tenant.id, current_user_id(request), body.module, st)
    await db.commit()
    return {"reverted": done}


@router.get("/thresholds", response_model=PromotionThresholdsWithDefaultsOut, dependencies=[Depends(require_permission("view"))])
async def get_thresholds(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    return {**await rp.thresholds(db, tenant.id), "defaults": rp.DEFAULTS}


@router.put("/thresholds", response_model=PromotionThresholdsOut)
async def put_thresholds(body: ThresholdsIn, request: Request, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant), _perm: str = Depends(require_permission("manage_rules"))):
    from api.services.tenant_settings import put_setting
    await _rls(db, tenant)
    await put_setting(db, tenant.id, rp.SETTING, body.model_dump(), current_user_id(request))
    await db.commit()
    return body.model_dump()
