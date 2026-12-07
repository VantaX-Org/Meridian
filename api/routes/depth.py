"""Depth for the object screens: GET /api/v1/depth/{module}/rule-heatmap, /country-stack and /paired.

All three read stored run results (finding_records, work_groups, work_records, system_comparisons). Read-only."""
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.licence import licensed_module
from api.routes.record_issues import _rls
from api.services import depth as d
from api.services.rbac import Scope, require_permission, require_scope

router = APIRouter(prefix="/api/v1/depth", tags=["depth"], dependencies=[Depends(licensed_module())])
_SAMPLE = 60000  # rows of finding_records read per request when a country has to be resolved from context


class HeatColumn(BaseModel):
    key: str = Field(description="Plant (WERKS) or country.")
    label: str = Field(description="Readable name of the column.")
    records: int = Field(description="Failing records in this column, all shown rules.")


class HeatWorst(BaseModel):
    key: str
    records: int


class HeatRow(BaseModel):
    check_id: str
    severity: str | None = None
    field: str | None = None
    failing: int = Field(description="Failing records of the rule in the run.")
    worst: HeatWorst | None = Field(None, description="The column where the rule fails most.")
    cells: dict[str, int] = Field(description="Failing records per column key.")


class RuleHeatmapOut(BaseModel):
    by: str
    run_id: str
    sampled: bool = Field(description="True when the country split was read from a capped sample of the run's records.")
    truncated: bool = Field(description="True when more rules or columns exist than are shown.")
    columns: list[HeatColumn]
    rows: list[HeatRow]
    reason: str | None = Field(None, description="Why the map is empty, when it is.")


class StackCountry(BaseModel):
    country: str
    auto: int = Field(description="Failing records Meridian proposes a fix for.")
    manual: int = Field(description="Failing records that need a person.")


class CountryStackOut(BaseModel):
    countries: list[StackCountry]
    auto: int
    manual: int
    sampled: bool
    reason: str | None = None


async def _rules(db: AsyncSession, tenant: Tenant, run: uuid.UUID, module: str) -> dict[str, dict[str, Any]]:
    rows = (await db.execute(text("SELECT check_id, severity, field, records FROM work_groups WHERE tenant_id = :t "
                                  "AND version_id = :v AND module = :m"), {"t": str(tenant.id), "v": str(run), "m": module})).mappings().all()
    return {r["check_id"]: dict(r) for r in rows}


@router.get("/{module}/rule-heatmap", response_model=RuleHeatmapOut)
async def rule_heatmap(module: str, request: Request, run_id: uuid.UUID, by: Literal["plant", "country"] = "plant",
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                       _p: str = Depends(require_permission("view"))) -> dict[str, Any]:
    """Failing records of each rule, by plant (the WERKS in the record key) or by country (resolved from the record's
    stored context). The screen draws the largest rules and columns; `worst` is the column each rule fails most in."""
    await _rls(db, tenant)
    await require_scope(request, db, tenant, "view", Scope(None, module))
    rules = await _rules(db, tenant, run_id, module)
    p = {"t": str(tenant.id), "v": str(run_id), "m": module}
    if by == "plant":
        rows = (await db.execute(text("""
            SELECT check_id, substr(kv.p, 7) AS plant, count(*) AS n
              FROM finding_records fr, LATERAL unnest(string_to_array(fr.record_key, '|')) AS kv(p)
             WHERE fr.tenant_id = :t AND fr.version_id = :v AND fr.module = :m AND kv.p LIKE 'WERKS=_%'
             GROUP BY check_id, plant"""), p)).all()
        plants = [r[1] for r in rows]
        names: dict[str, str] = {}
        if plants:
            got = (await db.execute(text("""
                SELECT DISTINCT ON (field_values->>'WERKS') field_values->>'WERKS', field_values->>'NAME1'
                  FROM finding_records WHERE tenant_id = :t AND version_id = :v AND module = :m
                   AND field_values ? 'NAME1' AND field_values ? 'WERKS' LIMIT 200"""), p)).all()
            names = {k: f"{k} {v}" for k, v in got if k and v}
        return d.shape_heatmap("plant", str(run_id), [(r[0], r[1], r[2]) for r in rows], rules, names)
    rows = (await db.execute(text("SELECT check_id, context FROM finding_records WHERE tenant_id = :t AND version_id = :v "
                                  "AND module = :m LIMIT :cap"), {**p, "cap": _SAMPLE + 1})).all()
    sampled = len(rows) > _SAMPLE
    counts: dict[tuple[str, str], int] = {}
    for check, ctx in rows[:_SAMPLE]:
        k = (check, d.country_of(ctx))
        counts[k] = counts.get(k, 0) + 1
    known = [(c, k, n) for (c, k), n in counts.items() if k != d.UNKNOWN_COUNTRY]
    return d.shape_heatmap("country", str(run_id), known, rules, sampled=sampled)


@router.get("/{module}/country-stack", response_model=CountryStackOut)
async def country_stack(module: str, request: Request, run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant), _p: str = Depends(require_permission("view"))) -> dict[str, Any]:
    """Failing records of the run by country, split into those Meridian proposes a fix for (work_records.proposed > 0)
    and those that need a person. The country is resolved from each record's stored context, never defaulted."""
    await _rls(db, tenant)
    await require_scope(request, db, tenant, "view", Scope(None, module))
    rows = (await db.execute(text("""
        SELECT w.proposed > 0 AS auto, c.context
          FROM (SELECT record_key, proposed FROM work_records WHERE tenant_id = :t AND version_id = :v AND module = :m LIMIT :cap) w
          LEFT JOIN LATERAL (SELECT context FROM finding_records f WHERE f.tenant_id = :t AND f.version_id = :v
                              AND f.record_key = w.record_key AND f.context IS NOT NULL LIMIT 1) c ON true"""),
        {"t": str(tenant.id), "v": str(run_id), "m": module, "cap": _SAMPLE + 1})).all()
    sampled = len(rows) > _SAMPLE
    acc: dict[str, list[int]] = {}
    for auto, ctx in rows[:_SAMPLE]:
        a = acc.setdefault(d.country_of(ctx), [0, 0])
        a[0 if auto else 1] += 1
    return d.shape_stack(((k, v[0], v[1]) for k, v in acc.items()), sampled)


class WaterfallStep(BaseModel):
    kind: Literal["total", "delta"]
    label: str
    value: float


class PlantDim(BaseModel):
    plant: str
    label: str
    dimensions: dict[str, int] = Field(description="Failing records per DAMA dimension.")
    total: int


class PairedOut(BaseModel):
    comparison_id: str | None = None
    source: float | None = None
    projected: float | None = None
    actual: float | None = None
    actual_reason: str | None = Field(None, description="Why there is no actual score yet.")
    projected_reason: str | None = None
    reasons: list[dict[str, Any]] = Field(default_factory=list, description="Rules whose pass rate differs in the target.")
    waterfall: list[WaterfallStep] = Field(default_factory=list, description="Net steps from source to projected to actual.")
    plants: list[PlantDim] = Field(default_factory=list, description="Failing records of the source run by plant and dimension.")
    reason: str | None = Field(None, description="Why the section is empty, when it is.")


@router.get("/{module}/paired", response_model=PairedOut)
async def paired(module: str, request: Request, run_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant), _p: str = Depends(require_permission("view"))) -> dict[str, Any]:
    """Source, projected and actual scores of the object's newest finished system comparison that read this run, the
    net waterfall between them and the run's failing records by plant and dimension."""
    await _rls(db, tenant)
    await require_scope(request, db, tenant, "view", Scope(None, module))
    p = {"t": str(tenant.id), "v": str(run_id), "m": module}
    c = (await db.execute(text("""
        SELECT id, scores FROM system_comparisons WHERE tenant_id = :t AND status = 'done'
           AND (source_version_id = :v OR target_version_id = :v) AND scores->>'module' = :m
         ORDER BY created_at DESC LIMIT 1"""), p)).first()
    out: dict[str, Any] = {"plants": [], "waterfall": [], "reasons": []}
    if not c:
        out["reason"] = "No source and target comparison of this object has finished, so there is no projected or actual score."
    else:
        s = c[1] or {}
        sc, pr, ac = s.get("source"), s.get("projected"), s.get("actual")
        out.update(comparison_id=str(c[0]), source=sc, projected=pr, actual=ac, actual_reason=s.get("actual_reason"),
                   projected_reason=s.get("projected_reason"), reasons=(s.get("reasons") or [])[:12],
                   waterfall=d.shape_waterfall(sc, pr, ac, s.get("reasons") or []))
    rows = (await db.execute(text("""
        SELECT substr(kv.p, 7) AS plant, g.dimension, count(*) AS n
          FROM finding_records fr
          JOIN work_groups g ON g.version_id = fr.version_id AND g.check_id = fr.check_id,
               LATERAL unnest(string_to_array(fr.record_key, '|')) AS kv(p)
         WHERE fr.tenant_id = :t AND fr.version_id = :v AND fr.module = :m AND kv.p LIKE 'WERKS=_%' AND g.dimension IS NOT NULL
         GROUP BY plant, g.dimension"""), p)).all()
    by: dict[str, dict[str, int]] = {}
    for plant, dim, n in rows:
        by.setdefault(plant, {})[dim] = n
    out["plants"] = [{"plant": k, "label": k, "dimensions": v, "total": sum(v.values())}
                     for k, v in sorted(by.items(), key=lambda kv: -sum(kv[1].values()))[:d.MAX_COLUMNS]]
    if not out["plants"] and not out.get("reason"):
        out["reason"] = "No failing record of this run carries a plant in its key."
    return out
