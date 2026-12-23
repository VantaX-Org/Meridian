"""Learned house rules (checks/house_rules.py): review queue. The miner is the maker;
a person with ``approve`` (or ``review_ai_rules``) is the checker, and may approve or reject;
``manage_rules`` may also reject. Approval writes an active rule_versions row
under a new append-only LR- id, run from the next analysis (checks/lifecycle.authored_rules)."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _row, _rls
from api.services import learned_rule_review as lrr
from api.services import rule_gate
from api.services.connectivity_manager import baseline_key
from api.services.rbac import current_user_label, require_any_permission, require_permission, scope_from_path
from api.services.source_design import dictionary_for
from checks import lifecycle
from sap.baseline_config import BASELINE_CONFIG
from sap.ddic import get_dictionary

router = APIRouter(prefix="/api/v1", tags=["learned-rules"])
MINER = "house-rule-miner"


class Approve(BaseModel):
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    note: Optional[str] = Field(None, max_length=2000)


class Reject(BaseModel):
    note: Optional[str] = Field(None, max_length=2000)


class Mine(BaseModel):
    """``source=data`` (the default when a version is named): house-rule mining over that version's datasets, queued.
    ``source=fixes`` (the default without a version): mine the values stewards entered through /work/decide now
    (api/services/fix_mining.py); ``min_records`` overrides the tenant setting for this call."""
    version_id: Optional[uuid.UUID] = None
    source: Optional[Literal["data", "fixes"]] = None
    min_records: Optional[int] = Field(None, ge=2, le=100000)


def next_rule_id(s: Session, tenant_id: str) -> str:
    """Next LR- id for the tenant. Serialised by an advisory lock; ids are never reused —
    they are taken as max + 1 over every id ever handed out, shipped or proposed."""
    s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"{tenant_id}:learned-rule-id"})
    n = s.execute(text("""
        SELECT COALESCE(max(substring(rule_id FROM 4)::int), 0) FROM (
            SELECT rule_id FROM rule_versions WHERE rule_id ~ '^LR-[0-9]{6}$'
            UNION ALL SELECT rule_id FROM learned_rule_proposals WHERE rule_id ~ '^LR-[0-9]{6}$') ids
    """)).scalar()
    return f"LR-{int(n) + 1:06d}"


def _pending_proposal(s: Session, pid: str) -> tuple:
    """(module, body) of a pending proposal, locked for the rest of the transaction."""
    p = s.execute(text("SELECT module, body, status FROM learned_rule_proposals WHERE id = :id FOR UPDATE"),
                 {"id": pid}).one_or_none()
    if p is None or p.status != "pending":
        raise LookupError("not pending")
    return p.module, p.body


def approve_sync(s: Session, tenant_id: str, pid: str, severity: str, note: Optional[str], me: str) -> dict:
    """Approve a proposal: insert its body as an active v1 rule under a fresh LR- id, and mark
    the proposal decided. Raises LookupError if the proposal is missing or already decided.

    Tenant RLS is set by the caller (via ``_rls``) before this runs inside ``db.run_sync`` —
    ``SET ... = :t`` cannot be parametrised over asyncpg's server-side binding, so it must not
    be issued here. See ``_rls`` in api/routes/record_issues.py.
    """
    module, proposal_body = _pending_proposal(s, pid)
    # Phase 2 wave 5: an induced rule goes live only with a passing sample review (GateRequired -> 409 in the route)
    review = rule_gate.require(s, tenant_id, rule_gate.Candidate("learned", pid, module, None,
                                                                 {**proposal_body, "module": module}))
    rid = next_rule_id(s, tenant_id)
    body = {**proposal_body, "module": module, "severity": severity}
    if err := lifecycle.validate_body(rid, body):
        raise ValueError(err)
    s.execute(text("""
        INSERT INTO rule_versions (tenant_id, rule_id, version, body, state, note, created_by, approved_by, approved_at)
        VALUES (:t, :r, 1, CAST(:b AS jsonb), 'active', :n, :maker, :me, now())
    """), {"t": tenant_id, "r": rid, "b": json.dumps(body), "n": note or f"Learned from data (proposal {pid})",
           "maker": MINER, "me": me})
    s.execute(text("UPDATE learned_rule_proposals SET status = 'approved', rule_id = :r, decided_by = :me, "
                   "decided_at = now(), updated_at = now() WHERE id = :id"), {"r": rid, "me": me, "id": pid})
    if review:
        rule_gate.bind_rule(s, tenant_id, review["id"], rid)
    return {"id": pid, "status": "approved", "rule_id": rid}


def reject_sync(s: Session, tenant_id: str, pid: str, note: Optional[str], me: str) -> str:
    """Reject a pending proposal. Raises LookupError if missing or already decided.

    Tenant RLS is set by the caller (via ``_rls``) before this runs inside ``db.run_sync``.
    """
    _pending_proposal(s, pid)
    s.execute(text("UPDATE learned_rule_proposals SET status = 'rejected', decided_by = :me, decided_at = now(), "
                   "updated_at = now() WHERE id = :id"), {"me": me, "id": pid})
    return "rejected"


@router.get("/learned-rules", dependencies=[Depends(require_permission("view"))])
async def list_learned(status: Literal["pending", "approved", "rejected"] = Query("pending"),
                       module: Optional[str] = None, kind: Optional[str] = None,
                       source: Optional[Literal["data", "fixes"]] = None,
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    await _rls(db, tenant)
    rows = (await db.execute(text("""
        SELECT id, version_id, module, kind, table_name, determinant, field, body, confidence, support_rows,
               violations, sample_keys, status, rule_id, decided_by, decided_at, updated_at, source, evidence
          FROM learned_rule_proposals
         WHERE tenant_id = :t AND status = :s AND (CAST(:m AS text) IS NULL OR module = :m)
           AND (CAST(:k AS text) IS NULL OR kind = :k) AND (CAST(:src AS text) IS NULL OR source = :src)
         ORDER BY support_rows DESC, confidence DESC, field LIMIT 1000
    """), {"t": str(tenant.id), "s": status, "m": module, "k": kind, "src": source})).fetchall()
    return {"items": [_row(r) for r in rows]}


class AnchorOut(BaseModel):
    column: str
    known: bool
    table_text: str
    description: str
    data_element: Optional[str] = None
    domain: Optional[str] = None
    check_table: Optional[str] = None
    check_field: Optional[str] = None
    fixed_values: int = 0


class LiftOut(BaseModel):
    lift: Optional[float] = None
    expected: Optional[float] = None   # share of filled dependent rows holding an allowed value anyway
    reason: Optional[str] = None       # why lift is not derivable, when it is None
    sampled: bool = False


class OutOfDictionaryOut(BaseModel):
    values: list[str]
    source: str                        # domain | live | baseline | no_reference | unverified
    checked: int


class ProposalReviewOut(BaseModel):
    id: str
    module: str
    kind: str
    source: str
    status: str
    table_name: str
    determinant: Optional[str] = None
    field: str
    confidence: Optional[float] = None
    support_rows: Optional[int] = None
    violations: Optional[int] = None
    lift: LiftOut
    determinant_anchor: Optional[AnchorOut] = None
    field_anchor: AnchorOut
    out_of_dictionary: Optional[OutOfDictionaryOut] = None
    determinant_out_of_dictionary: Optional[OutOfDictionaryOut] = None
    redundant: bool
    redundant_reason: str
    sample_keys: list[dict]
    precision: Optional[dict] = None   # the proposal's sample review: status, precision, precision_low, ...


class ReviewOut(BaseModel):
    items: list[ProposalReviewOut]


def _json(v):
    return json.loads(v) if isinstance(v, str) else v


@router.get("/learned-rules/review", response_model=ReviewOut)
async def review_learned(status: Literal["pending", "approved", "rejected"] = Query("pending"),
                         module: Optional[str] = None,
                         tenant: Tenant = Depends(get_tenant), db: AsyncSession = Depends(get_db),
                         _role: str = Depends(require_permission("view", scope=scope_from_path))) -> ReviewOut:
    """Each proposal with its lift, the DDIC anchor of both fields, the mined values the dictionary does not
    know (live configuration first, SAP-standard baseline second) and whether the DDIC already enforces it."""
    await _rls(db, tenant)
    tid = str(tenant.id)
    props = [dict(r) for r in (await db.execute(text("""
        SELECT id, version_id, module, kind, source, status, table_name, determinant, field, body, confidence,
               support_rows, violations, sample_keys
          FROM learned_rule_proposals
         WHERE tenant_id = :t AND status = :s AND (CAST(:m AS text) IS NULL OR module = :m)
         ORDER BY support_rows DESC, confidence DESC, field LIMIT 500
    """), {"t": tid, "s": status, "m": module})).mappings().all()]
    vids = sorted({str(p["version_id"]) for p in props if p.get("version_id")})
    system_of: dict[str, str] = {}
    profiles: dict[str, dict] = {}
    if vids:
        for r in (await db.execute(text(
                "SELECT CAST(id AS text) AS id, metadata->>'system_id' AS system_id FROM analysis_versions "
                "WHERE tenant_id = :t AND CAST(id AS text) = ANY(:v)"), {"t": tid, "v": vids})).mappings().all():
            if r["system_id"]:
                system_of[r["id"]] = r["system_id"]
        for r in (await db.execute(text(
                "SELECT CAST(version_id AS text) AS version_id, table_name, field, stats FROM field_profiles "
                "WHERE tenant_id = :t AND CAST(version_id AS text) = ANY(:v)"), {"t": tid, "v": vids})).mappings().all():
            profiles.setdefault(r["version_id"], {})[(r["table_name"], r["field"])] = _json(r["stats"]) or {}
    sids = sorted(set(system_of.values()))
    types: dict[str, str] = {}
    live: dict[str, dict[str, list[dict]]] = {}
    if sids:
        for r in (await db.execute(text(
                "SELECT CAST(id AS text) AS id, system_type FROM sap_systems "
                "WHERE tenant_id = :t AND CAST(id AS text) = ANY(:s)"), {"t": tid, "s": sids})).mappings().all():
            types[r["id"]] = r["system_type"] or ""
        for r in (await db.execute(text(
                "SELECT CAST(system_id AS text) AS system_id, config_table, config_data FROM config_snapshots "
                "WHERE tenant_id = :t AND source = 'live' AND CAST(system_id AS text) = ANY(:s)"),
                {"t": tid, "s": sids})).mappings().all():
            live.setdefault(r["system_id"], {}).setdefault(r["config_table"], []).extend(_json(r["config_data"]) or [])
    gates: dict[str, dict] = {}
    if props:
        for r in (await db.execute(text(
                "SELECT DISTINCT ON (source_ref) id::text AS id, source_ref, status, \"precision\", precision_low, "
                "sample_size, correct, wrong FROM rule_gate_reviews WHERE tenant_id = :t AND source = 'learned' "
                "AND source_ref = ANY(:p) ORDER BY source_ref, created_at DESC"),
                {"t": tid, "p": [str(p["id"]) for p in props]})).mappings().all():
            gates[r["source_ref"]] = {k: (float(v) if isinstance(v, Decimal) else v) for k, v in dict(r).items()}
    dictionaries: dict[str, object] = {}
    items = []
    for p in props:
        p["body"], p["sample_keys"] = _json(p.get("body")) or {}, _json(p.get("sample_keys")) or []
        vid = str(p.get("version_id") or "")
        sid = system_of.get(vid, "")
        if sid not in dictionaries:
            dictionaries[sid] = (await db.run_sync(lambda s: dictionary_for(s, sid))
                                 if sid else get_dictionary("s4hana"))
        baseline: dict[str, list[dict]] = {}
        for tables in BASELINE_CONFIG.get(baseline_key(types.get(sid) or "ecc"), {}).values():
            baseline.update(tables)
        items.append(ProposalReviewOut(**lrr.review(p, dictionaries[sid], profiles.get(vid, {}),
                                                    live.get(sid, {}), baseline, gates.get(str(p["id"])))))
    return ReviewOut(items=items)


@router.post("/learned-rules/mine", status_code=202, dependencies=[Depends(require_permission("manage_rules"))])
async def mine(body: Mine, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> dict:
    """Queue house-rule mining over the version's own module datasets. 409 when the version
    has nothing to mine from (no dataset stored, or no modules), rather than a 202 for a
    job that would dispatch nothing."""
    from workers.tasks.mining.orchestrator import mining_targets, run_mining_for_version

    await _rls(db, tenant)
    if (body.source or ("data" if body.version_id else "fixes")) == "fixes":
        from api.services import fix_mining
        out = await db.run_sync(lambda s: fix_mining.mine(s, str(tenant.id), body.min_records))
        await db.commit()
        return out
    if body.version_id is None:
        raise HTTPException(status_code=422, detail="Name the version to mine its data.")
    row = (await db.execute(text("SELECT metadata FROM analysis_versions WHERE id = :v AND tenant_id = :t"),
                            {"v": body.version_id, "t": tenant.id})).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Version not found")
    targets = mining_targets(row[0])
    if not targets:
        raise HTTPException(status_code=409, detail="This version has no stored module dataset to mine; "
                                                    "run an analysis of an upload or extraction first.")
    modules = sorted({m for m, _ in targets})
    run_mining_for_version.delay(str(tenant.id), str(body.version_id), modules=modules, include=["house_rules"])
    return {"queued": True, "modules": modules}


@router.post("/learned-rules/{pid}/approve",
             dependencies=[Depends(require_any_permission("approve", "review_ai_rules"))])
async def approve(pid: uuid.UUID, body: Approve, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant)) -> dict:
    me = current_user_label()
    await _rls(db, tenant)
    try:
        out = await db.run_sync(lambda s: approve_sync(s, str(tenant.id), str(pid), body.severity, body.note, me))
    except LookupError:
        raise HTTPException(status_code=409, detail="This proposal was already decided or does not exist.")
    except rule_gate.GateRequired as g:
        await db.commit()  # keep the review the gate just opened
        return rule_gate.conflict(g)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    await db.commit()
    return out


@router.post("/learned-rules/{pid}/reject",
             dependencies=[Depends(require_any_permission("manage_rules", "approve", "review_ai_rules"))])
async def reject(pid: uuid.UUID, body: Reject, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant)) -> dict:
    me = current_user_label()
    await _rls(db, tenant)
    try:
        status = await db.run_sync(lambda s: reject_sync(s, str(tenant.id), str(pid), body.note, me))
    except LookupError:
        raise HTTPException(status_code=409, detail="This proposal was already decided or does not exist.")
    await db.commit()
    return {"id": str(pid), "status": status}
