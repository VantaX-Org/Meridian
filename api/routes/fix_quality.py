"""Fix quality: how much of the open work carries a proposed fix, and how often stewards keep what is proposed.

Per object and per rule, read from the tenant's record issues and remediation items:
  * coverage   - open issues with a proposed value in a remediation item, over all open issues (per issue, not per
                 rule: a rule with an auto_fix that proposes for one record in a thousand covers 0.1%).
  * acceptance - kept over decided proposals, decided as api/services/fix_calibration.py defines it.
  * bands      - per object and confidence band (high, medium, low): the share the band promises against the share
                 stewards kept, with a 95% Wilson interval. A band that keeps less than it promises is overconfident.
Aggregates only; no record value leaves the database. Reads need ``view``.
"""

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.services import fix_calibration as fc
from api.services.rbac import require_permission

router = APIRouter(prefix="/api/v1/fix-quality", tags=["remediation"])

COVERAGE_SQL = """
    SELECT ri.module, ri.check_id, count(*) AS open,
           count(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM remediation_items it
                WHERE it.tenant_id = ri.tenant_id AND it.proposed_value IS NOT NULL
                  AND (it.issue_id = ri.id OR (it.check_id = ri.check_id AND it.record_key = ri.record_key)))) AS with_fix
      FROM record_issues ri
     WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.status = 'open' AND (CAST(:m AS text) IS NULL OR ri.module = :m)
     GROUP BY ri.module, ri.check_id"""

DECIDED_SQL = """
    SELECT it.module, it.check_id, it.origin_confidence AS band,
           count(*) AS decided, count(*) FILTER (WHERE it.proposal_source = it.origin_source) AS kept""" + fc.DECIDED + """
       AND (CAST(:m AS text) IS NULL OR it.module = :m)
     GROUP BY it.module, it.check_id, it.origin_confidence"""


class Band(BaseModel):
    band: str
    promised: float
    decided: int
    kept: int
    share: Optional[float] = None
    low: Optional[float] = None
    high: Optional[float] = None


class RuleQuality(BaseModel):
    check_id: str
    open: int
    with_fix: int
    coverage: Optional[float] = None
    decided: int
    kept: int
    acceptance: Optional[float] = None


class ObjectQuality(RuleQuality):
    module: str
    check_id: str = ""
    bands: list[Band]
    rules: list[RuleQuality]


class FixQualityOut(BaseModel):
    min_n: int
    modules: list[ObjectQuality]


def _ratio(k: int, n: int) -> Optional[float]:
    return round(k / n, 4) if n else None


def build(coverage: list[tuple], decided: list[tuple], allowed: Optional[frozenset[str]] = None) -> dict:
    """Roll coverage rows (module, check_id, open, with_fix) and decision rows (module, check_id, band, decided,
    kept) up to objects and rules. ``allowed`` limits the objects to those the caller may read (None: all)."""
    rules: dict[tuple[str, str], dict] = {}
    bands: dict[tuple[str, str], list[int]] = {}

    def rule(m: str, c: str) -> dict:
        return rules.setdefault((m, c), {"check_id": c, "open": 0, "with_fix": 0, "decided": 0, "kept": 0})

    for m, c, n_open, n_fix in coverage:
        r = rule(m, c)
        r["open"], r["with_fix"] = int(n_open), int(n_fix)
    for m, c, band, n, k in decided:
        r = rule(m, c)
        r["decided"] += int(n)
        r["kept"] += int(k)
        b = bands.setdefault((m, str(band)), [0, 0])
        b[0], b[1] = b[0] + int(n), b[1] + int(k)
    out: dict[str, dict] = {}
    for (m, _), r in sorted(rules.items()):
        if allowed is not None and m not in allowed:
            continue
        r.update(coverage=_ratio(r["with_fix"], r["open"]), acceptance=_ratio(r["kept"], r["decided"]))
        o = out.setdefault(m, {"module": m, "open": 0, "with_fix": 0, "decided": 0, "kept": 0, "rules": []})
        for k in ("open", "with_fix", "decided", "kept"):
            o[k] += r[k]
        o["rules"].append(r)
    for m, o in out.items():
        o.update(coverage=_ratio(o["with_fix"], o["open"]), acceptance=_ratio(o["kept"], o["decided"]))
        o["rules"].sort(key=lambda r: (-r["open"], r["check_id"]))
        o["bands"] = []
        for band, promised in fc.SCORE.items():
            n, k = bands.get((m, band), [0, 0])
            lo, hi = fc.wilson(k, n) if n else (None, None)
            o["bands"].append({"band": band, "promised": promised, "decided": n, "kept": k, "share": _ratio(k, n),
                               "low": None if lo is None else round(lo, 4), "high": None if hi is None else round(hi, 4)})
    return {"min_n": fc.MIN_N, "modules": sorted(out.values(), key=lambda o: -o["open"])}


@router.get("", response_model=FixQualityOut, dependencies=[Depends(require_permission("view"))])
async def fix_quality(request: Request, module: Optional[str] = Query(None, max_length=64),
                      db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Fix coverage per open issue, steward acceptance and confidence-band calibration, per object and rule."""
    from api.services.object_access import objects_for_request

    await _rls(db, tenant)
    p = {"t": str(tenant.id), "m": module}
    cov = (await db.execute(text(COVERAGE_SQL), p)).all()
    dec = (await db.execute(text(DECIDED_SQL), p)).all()
    return build([tuple(r) for r in cov], [tuple(r) for r in dec], objects_for_request(request))
