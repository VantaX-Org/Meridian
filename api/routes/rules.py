"""Rules API — read-only list/detail endpoints for the customer-side rules viewer.

Rules are managed centrally in Meridian HQ and pushed via the licence manifest.
Customer admins can view rules but cannot create, edit, or delete them.

One exception: the `enabled` flag is mutable per-tenant so a steward can
silence a noisy rule without waiting for the next HQ push. The toggle
writes to the tenant's own rules row; the next HQ sync may overwrite it.

Second exception: a steward can accept a dependency mined from profiled data
("A determines B", field_dependencies) as a check. It is stored with
source='mined', which HQ sync does not own.

Third exception: a steward can author a check from an existing check type
(null, domain value, regex, cross-field, dependency, uniqueness), dry-run it
against a version's stored extract and save it with source='custom'. Fields
are validated against the data dictionary; HQ sync does not own these rows.
"""

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from api.services.run_lineage import lineage_sql
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from api.deps import Tenant, get_db, get_tenant
from api.services.branded_xlsx import (
    ColumnSpec,
    SheetSpec,
    build_workbook,
    csv_response,
    xlsx_filename,
    xlsx_response,
)
from api.services.pilot_scorecard import TARGET_PRECISION
from api.services.rule_text import rule_messages
from api.services.rbac import current_user_label, has_permission, require_permission
from checks import lifecycle, self_tune
from api.services.rbac import scope_from_path

router = APIRouter(prefix="/api/v1", tags=["rules"])


def _row_to_dict(row) -> dict:
    return dict(row._mapping) if row else {}


async def _set_rls(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.execute(text(f"SET app.tenant_id = '{str(tenant_id)}'"))


# ── GET /api/v1/rules ─────────────────────────────────────────────────────────


@router.get("/rules", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def list_rules(
    category: Optional[str] = Query(None, description="Filter by category: ecc, successfactors, warehouse"),
    module: Optional[str] = Query(None, description="Filter by module name"),
    severity: Optional[str] = Query(None, description="Filter by severity: critical, high, medium, low, info"),
    enabled: Optional[bool] = Query(None, description="Filter by enabled status"),
    search: Optional[str] = Query(None, description="Text search across name and description"),
    source: Optional[str] = Query(None, description="Filter by source: yaml, hq, mined, custom"),
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """List all rules for this tenant. Admin role required."""
    await _set_rls(db, tenant.id)

    conditions = ["tenant_id = :tid"]
    params: dict = {"tid": str(tenant.id)}

    if category:
        conditions.append("category = :category")
        params["category"] = category

    if module:
        conditions.append("module = :module")
        params["module"] = module

    if severity:
        conditions.append("severity = :severity")
        params["severity"] = severity

    if enabled is not None:
        conditions.append("enabled = :enabled")
        params["enabled"] = enabled

    if source:
        conditions.append("source = :source")
        params["source"] = source

    if search:
        conditions.append("(name ILIKE :search OR description ILIKE :search)")
        params["search"] = f"%{search}%"

    where_clause = " AND ".join(conditions)

    count_result = await db.execute(
        text(f"SELECT COUNT(*) FROM rules WHERE {where_clause}"),
        params,
    )
    total = count_result.scalar() or 0

    params["limit"] = limit
    params["offset"] = offset
    # last_pass_rate / last_affected_count: the rule's most recent finding (findings.check_id = rule id before the ':');
    # the count ranks the rules list by records affected, not by pass rate (a tie of 0.0 across the top 40 rules)
    result = await db.execute(
        text(f"""
            SELECT r.id, r.name, r.description, r.module, r.category, r.severity,
                   r.enabled, r.conditions, r.thresholds, r.tags, r.source_yaml, r.source,
                   r.created_at, r.updated_at, f.pass_rate AS last_pass_rate, f.created_at AS last_run_at,
                   f.affected_count AS last_affected_count
            FROM (SELECT * FROM rules WHERE {where_clause}
                  ORDER BY category, module, name LIMIT :limit OFFSET :offset) r
            LEFT JOIN (
                SELECT DISTINCT ON (check_id, module) check_id, module, pass_rate, affected_count, created_at
                FROM findings WHERE tenant_id = :tid
                ORDER BY check_id, module, created_at DESC
            ) f ON f.check_id = split_part(r.name, ':', 1) AND f.module = r.module
            ORDER BY r.category, r.module, r.name
        """),
        params,
    )
    rules = [_row_to_dict(r) for r in result.fetchall()]

    # Serialise UUIDs and datetimes for JSON response
    for rule in rules:
        if rule.get("id"):
            rule["id"] = str(rule["id"])
        if rule.get("last_pass_rate") is not None:
            rule["last_pass_rate"] = float(rule["last_pass_rate"])
        for dt_field in ("created_at", "updated_at", "last_run_at"):
            if rule.get(dt_field):
                rule[dt_field] = rule[dt_field].isoformat()

    return {"rules": rules, "total": total, "limit": limit, "offset": offset}


_RULES_EXPORT_COLUMNS = [
    ColumnSpec("id", "ID", kind="mono"),
    ColumnSpec("name", "Name"),
    ColumnSpec("module", "Module"),
    ColumnSpec("category", "Category"),
    ColumnSpec("severity", "Severity"),
    ColumnSpec("enabled", "Enabled"),
    ColumnSpec("source", "Source"),
    ColumnSpec("last_pass_rate", "Last pass rate", kind="pct", scale=1.0),
    ColumnSpec("last_run_at", "Last run"),
    ColumnSpec("description", "Description"),
]


@router.get("/rules/export", dependencies=[Depends(require_permission("export"))])
async def export_rules(
    category: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    search: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Every rule matching the same filters as GET /rules, as CSV or XLSX (no pagination)."""
    # list_rules caps at 1000 (its own Query(le=1000)); the rule catalog this
    # tenant can see is bounded by that same limit, so the source query itself
    # is the cap — flag it on the cover note if the catalog ever reaches it.
    _RULES_QUERY_LIMIT = 1000
    body = await list_rules(category=category, module=module, severity=severity, enabled=enabled,
                            search=search, source=source, limit=_RULES_QUERY_LIMIT, offset=0,
                            db=db, tenant=tenant)
    rows = body["rules"]
    note = (f"Truncated to {_RULES_QUERY_LIMIT:,} rules; narrow the filter to export the rest."
            if len(rows) >= _RULES_QUERY_LIMIT else None)
    if format == "csv":
        return csv_response(rows, _RULES_EXPORT_COLUMNS, "rules", None)
    data = build_workbook(
        tenant_name=tenant.name,
        run_label=None,
        run_id=None,
        title="Rules export",
        sheets=[SheetSpec(title="Rules", columns=_RULES_EXPORT_COLUMNS, rows=rows, note=note)],
    )
    return xlsx_response(data, xlsx_filename("rules", None))


# ── GET /api/v1/rules/summary ─────────────────────────────────────────────────


@router.get("/rules/summary", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def rules_summary(
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Return rule counts grouped by category and severity."""
    await _set_rls(db, tenant.id)

    result = await db.execute(
        text("""
            SELECT category, severity, enabled, source,
                   COUNT(*) AS count
            FROM rules
            WHERE tenant_id = :tid
            GROUP BY category, severity, enabled, source
            ORDER BY category, severity
        """),
        {"tid": str(tenant.id)},
    )
    rows = [_row_to_dict(r) for r in result.fetchall()]
    return {"summary": rows}


@router.get("/rules/history", dependencies=[Depends(require_permission("view"))])
async def rules_history_batch(
    version_id: str = Query(...),
    module: str = Query(...),
    limit_runs: int = Query(8, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Hit-rate history for every check in one module, newest-run-first: the last
    ``limit_runs`` runs of the same system lineage as ``version_id``. One windowed
    query for the whole module, not one query per check_id."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(f"""
        WITH lineage AS (
            SELECT {lineage_sql()} AS key, run_at
              FROM analysis_versions WHERE id = CAST(:vid AS uuid) AND tenant_id = :tid
        ), runs AS (
            SELECT av.id AS version_id, av.run_at
              FROM analysis_versions av, lineage l
             WHERE av.tenant_id = :tid AND {lineage_sql('av')} = l.key
               AND av.run_at <= l.run_at
             ORDER BY av.run_at DESC LIMIT :n
        )
        SELECT f.check_id, runs.version_id, runs.run_at, f.severity, f.affected_count, f.total_count,
               f.pass_rate, COALESCE((f.details->>'suppressed')::boolean, false) AS suppressed
          FROM runs JOIN findings f ON f.version_id = runs.version_id
         WHERE f.module = :mod AND f.details->>'error' IS NULL
         ORDER BY f.check_id, runs.run_at DESC
    """), {"vid": version_id, "tid": str(tenant.id), "mod": module, "n": limit_runs})).mappings().all()
    if not rows:
        known = (await db.execute(text(
            "SELECT 1 FROM analysis_versions WHERE id = CAST(:vid AS uuid) AND tenant_id = :tid"),
            {"vid": version_id, "tid": str(tenant.id)})).scalar()
        if not known:
            raise HTTPException(404, "Unknown version")
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["check_id"], []).append({
            "version_id": r["version_id"], "run_at": r["run_at"], "severity": r["severity"],
            "affected_count": r["affected_count"], "total_count": r["total_count"],
            "pass_rate": r["pass_rate"], "suppressed": r["suppressed"],
            "hit_rate": round(r["affected_count"] / r["total_count"] * 100, 2) if r["total_count"] else 0.0,
        })
    return {"version_id": version_id, "module": module, "history": out}


# ── GET /api/v1/rules/names ───────────────────────────────────────────────────

_MAX_NAME_IDS = 500


def generated_rule_name(check_id: str) -> Optional[str]:
    """The words the check engine gives a generated check (no catalogue rule), from the same deterministic source
    that writes its finding message: value placement (VP-, PH-, DT-, DO-, VT-, ND-, FZ-, SW-, ST-; the SAP-standard
    dictionary), country rules (CF-, CR-, PX-, BK-, BX-) and DDIC conformance (DDIC-). None for any other id."""
    from checks import country_rules, ddic_conformance, field_fitness, value_placement
    from sap.ddic import get_dictionary

    return (ddic_conformance.rule_name(check_id) or country_rules.rule_name(check_id)
            or value_placement.rule_name(check_id, get_dictionary("s4hana"))
            or field_fitness.rule_name(check_id, get_dictionary("s4hana")))


@router.get("/rules/names", dependencies=[Depends(require_permission("view"))])
async def rule_names(
    check_ids: list[str] = Query(..., description="Check ids (repeat the parameter, or comma-separate)"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
) -> dict[str, dict[str, str]]:
    """Plain rule names by check id for this tenant:
    ``{"names": {"MM045": "Material type missing"}, "generated": {"DT-MARA-ERSDA": "Creation date (…) is …"}}``.

    ``names`` is the tenant's rule catalogue: a rule's catalogue name is ``"<check id>: <words>"``; the check id is the
    part before the ':' (the key findings use). Only the words are returned.
    ``generated`` names the ids the catalogue does not: generated checks by their deterministic source
    (``generated_rule_name``), else the message of this tenant's latest finding for the id (config-driven families
    such as KS-, TC-, FS- whose words depend on the system's configuration). The caller ranks them: catalogue name,
    then a finding's own message, then the generated words (frontend/lib/rule-name.ts). Ids nothing names are left
    out (the caller falls back to the id). Same read access as the rules list: any role that can view."""
    ids = sorted({part.strip() for raw in check_ids for part in raw.split(",") if part.strip()})
    if len(ids) > _MAX_NAME_IDS:
        raise HTTPException(422, f"At most {_MAX_NAME_IDS} check ids per request")
    if not ids:
        return {"names": {}, "generated": {}}
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text("""
        SELECT DISTINCT ON (split_part(name, ':', 1)) split_part(name, ':', 1) AS check_id,
               trim(substr(name, strpos(name, ':') + 1)) AS name
          FROM rules
         WHERE tenant_id = :tid AND strpos(name, ':') > 0 AND split_part(name, ':', 1) = ANY(:ids)
         ORDER BY split_part(name, ':', 1), updated_at DESC NULLS LAST, module
    """), {"tid": str(tenant.id), "ids": ids})).all()
    names = {r.check_id: r.name for r in rows if r.name}
    generated: dict[str, str] = {}
    for cid in ids:
        if cid not in names and (words := generated_rule_name(cid)):
            generated[cid] = words
    rest = [cid for cid in ids if cid not in names and cid not in generated]
    if rest:
        found = (await db.execute(text("""
            SELECT DISTINCT ON (check_id) check_id, rule_context->>'message' AS message
              FROM findings
             WHERE tenant_id = :tid AND check_id = ANY(:ids) AND coalesce(rule_context->>'message', '') <> ''
             ORDER BY check_id, created_at DESC
        """), {"tid": str(tenant.id), "ids": rest})).all()
        for r in found:
            words = r.message.split(":", 1)[1].strip() if r.message.startswith(f"{r.check_id}:") else r.message.strip()
            if words and words != r.check_id:
                generated[r.check_id] = words
    return {"names": names, "generated": generated}


# ── GET /api/v1/rules/{rule_id} ───────────────────────────────────────────────


@router.get("/rules/{rule_id}", dependencies=[Depends(require_permission("view", scope=scope_from_path))])
async def get_rule(
    rule_id: str,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Return a single rule by ID."""
    await _set_rls(db, tenant.id)

    try:
        uid = uuid.UUID(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid rule ID")

    result = await db.execute(
        text("""
            SELECT id, name, description, module, category, severity,
                   enabled, conditions, thresholds, tags, source_yaml, source,
                   created_at, updated_at
            FROM rules
            WHERE id = :rid AND tenant_id = :tid
        """),
        {"rid": str(uid), "tid": str(tenant.id)},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Rule not found")

    rule = _row_to_dict(row)
    rule["id"] = str(rule["id"])
    for dt_field in ("created_at", "updated_at"):
        if rule.get(dt_field):
            rule[dt_field] = rule[dt_field].isoformat()

    return rule


# ── PATCH /api/v1/rules/{rule_id} ─────────────────────────────────────────────


class RulePatch(BaseModel):
    enabled: Optional[bool] = None


@router.patch("/rules/{rule_id}", dependencies=[Depends(require_permission("manage_rules"))])
async def patch_rule(
    rule_id: str,
    body: RulePatch,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Tenant-level rule override: toggle `enabled` only.

    Everything else on the rule (conditions, reference_values, applies_when,
    severity, etc.) is HQ-managed and immutable from the customer side.
    A future HQ push may overwrite the `enabled` flag; that's a product
    choice — the toggle is meant for immediate relief on a noisy rule
    between syncs, not permanent configuration.
    """
    await _set_rls(db, tenant.id)

    try:
        uid = uuid.UUID(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid rule ID")

    if body.enabled is None:
        raise HTTPException(
            status_code=400,
            detail="Provide `enabled` — it is the only mutable field",
        )

    result = await db.execute(
        text(
            """
            UPDATE rules
            SET enabled = :enabled, updated_at = now()
            WHERE id = :rid AND tenant_id = :tid
            RETURNING id, name, description, module, category, severity,
                      enabled, conditions, thresholds, tags, source_yaml, source,
                      created_at, updated_at
            """
        ),
        {"rid": str(uid), "tid": str(tenant.id), "enabled": body.enabled},
    )
    row = result.fetchone()
    if not row:
        await db.rollback()
        raise HTTPException(status_code=404, detail="Rule not found")
    await db.commit()

    rule = _row_to_dict(row)
    rule["id"] = str(rule["id"])
    for dt_field in ("created_at", "updated_at"):
        if rule.get(dt_field):
            rule[dt_field] = rule[dt_field].isoformat()
    return rule


# ── Rule lifecycle ────────────────────────────────────────────────────────────
# Keyed by check id (e.g. "BP-001"), not the rules-table uuid above.


class VersionCreate(BaseModel):
    body: dict = Field(description="Partial override for a shipped rule, or a whole rule for a new id")
    note: Optional[str] = Field(None, max_length=2000)


class VersionTransition(BaseModel):
    to: Literal["draft", "in_review", "active", "retired"]
    note: Optional[str] = Field(None, max_length=2000)


_VERSION_COLS = "rule_id, version, body, state, note, created_by, approved_by, approved_at, created_at, updated_at"


@router.get("/rules/{rule_id}/versions", dependencies=[Depends(require_permission("view"))])
async def list_versions(rule_id: str, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Shipped identity (git-versioned YAML: source file, content hash, app version) + tenant versions."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(f"SELECT {_VERSION_COLS} FROM rule_versions WHERE rule_id = :r "
                                  "ORDER BY version DESC"), {"r": rule_id})).mappings().all()
    return {"rule_id": rule_id, "shipped": lifecycle.shipped_info(rule_id), "versions": [dict(r) for r in rows]}


@router.post("/rules/{rule_id}/versions", status_code=201, dependencies=[Depends(require_permission("manage_rules"))])
async def create_version(rule_id: str, body: VersionCreate, db: AsyncSession = Depends(get_db),
                         tenant: Tenant = Depends(get_tenant)):
    """New draft. Versions are immutable once submitted; change = a new draft."""
    return await _insert_version(db, tenant, rule_id, body.body, body.note, current_user_label())


async def _insert_version(db: AsyncSession, tenant: Tenant, rule_id: str, body: dict, note: Optional[str],
                          author: str) -> dict:
    """Validate and insert a draft rule version by ``author`` (POST /rules/{id}/versions, the self-tune draft)."""
    if err := lifecycle.validate_body(rule_id, body):
        raise HTTPException(status_code=400, detail=err)
    # fail_when / condition reach DataFrame.eval in cross_field_check once the version is active.
    for key in ("fail_when", "condition"):
        expr = body.get(key)
        if expr is not None and not (isinstance(expr, str) and _safe_expression(expr)):
            raise HTTPException(status_code=422, detail=_EXPR_ERROR)
    await _set_rls(db, tenant.id)
    row = (await db.execute(text(f"""
        INSERT INTO rule_versions (tenant_id, rule_id, version, body, state, note, created_by)
        SELECT :tid, :r, COALESCE(max(version), 0) + 1, CAST(:b AS jsonb), 'draft', :n, :u
          FROM rule_versions WHERE rule_id = :r
        RETURNING {_VERSION_COLS}
    """), {"tid": str(tenant.id), "r": rule_id, "b": json.dumps(body), "n": note, "u": author})).mappings().one()
    await db.commit()
    return dict(row)


@router.get("/rules/{rule_id}/versions/{version}/diff", dependencies=[Depends(require_permission("view"))])
async def version_diff(rule_id: str, version: int, db: AsyncSession = Depends(get_db),
                       tenant: Tenant = Depends(get_tenant)):
    """Unified diff of the effective rule against the previous version (or the shipped rule)."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text("SELECT version, body FROM rule_versions WHERE rule_id = :r AND version <= :v "
                                  "ORDER BY version DESC LIMIT 2"), {"r": rule_id, "v": version})).all()
    if not rows or rows[0][0] != version:
        raise HTTPException(status_code=404, detail="Version not found")
    shipped = lifecycle.shipped_info(rule_id)
    if len(rows) > 1:
        old, label = rows[1][1], f"v{rows[1][0]}"
    else:
        old, label = ({}, f"shipped@{shipped['hash']}") if shipped else (None, "(new rule)")
    return {"rule_id": rule_id, "from": label, "to": f"v{version}",
            "diff": lifecycle.diff(rule_id, old, rows[0][1], label, f"v{version}")}


async def _transition_gate(db: AsyncSession, tenant: Tenant, rule_id: str, version: int, row, to: str):
    """Phase 2 wave 5. A tenant-authored rule (id not shipped) moving to ``active`` needs a passing sample review
    (api/services/rule_gate.py, source ``lifecycle``); a version that has bound intent tests is replayed on them
    before it moves to ``in_review``. Returns (409 response or None, the passing review or None)."""
    from fastapi.responses import JSONResponse

    from api.services import rule_gate, rule_tests
    vbody = row[2] if isinstance(row[2], dict) else {}
    tid = str(tenant.id)
    if to == "in_review":
        out = await db.run_sync(lambda s: rule_tests.replay(s, tid, rule_id, vbody))
        if out["changed"]:
            return (JSONResponse(status_code=409, content={"detail": "rule_tests_changed", "tests": out["changed"],
                                                           "stale": out["stale"]}), None)
    review = None
    if to == "active" and rule_id not in lifecycle.shipped_rules():
        cand = rule_gate.Candidate("lifecycle", f"{rule_id}:{version}", vbody.get("module") or "", rule_id, vbody,
                                   {"user_id": None, "label": row[1]})
        try:
            review = await db.run_sync(lambda s: rule_gate.require(s, tid, cand))
        except rule_gate.GateRequired as g:
            await db.commit()
            return rule_gate.conflict(g), None
    return None, review


@router.post("/rules/{rule_id}/versions/{version}/transition")
async def transition_version(rule_id: str, version: int, body: VersionTransition,
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                             role: str = Depends(require_permission("view"))):
    """draft → in_review → active (approver recorded, previous active retired) → retired;
    a reviewer can send in_review back to draft. Applies from the next analysis run."""
    await _set_rls(db, tenant.id)
    row = (await db.execute(text("SELECT state, created_by, body FROM rule_versions WHERE rule_id = :r "
                                 "AND version = :v FOR UPDATE"), {"r": rule_id, "v": version})).one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="Version not found")
    need = lifecycle.TRANSITIONS.get((row[0], body.to))
    if need is None:
        raise HTTPException(status_code=409, detail=f"Cannot move a {row[0]} version to {body.to}.")
    if not lifecycle.may_transition(row[0], body.to, lambda a: has_permission(role, a)):
        raise HTTPException(status_code=403, detail=f"Role '{role}' does not have '{' or '.join(need)}' permission")
    me = current_user_label()
    if body.to == "active" and me == row[1] and me != "system":
        raise HTTPException(status_code=403, detail="The author cannot approve their own version.")
    gated, review = await _transition_gate(db, tenant, rule_id, version, row, body.to)
    if gated is not None:
        return gated
    if body.to == "active":
        await db.execute(text("UPDATE rule_versions SET state = 'retired', updated_at = now() "
                              "WHERE rule_id = :r AND state = 'active'"), {"r": rule_id})
    out = (await db.execute(text(f"""
        UPDATE rule_versions SET state = :s, updated_at = now(), note = COALESCE(:n, note),
               approved_by = CASE WHEN :s = 'active' THEN :u ELSE approved_by END,
               approved_at = CASE WHEN :s = 'active' THEN now() ELSE approved_at END
         WHERE rule_id = :r AND version = :v
        RETURNING {_VERSION_COLS}
    """), {"s": body.to, "n": body.note, "u": me, "r": rule_id, "v": version})).mappings().one()
    if review and review["status"] == "provisional":  # runs, but on trial: out of the score
        from api.services import rule_gate
        await db.run_sync(lambda s: rule_gate.bind_rule(s, str(tenant.id), review["id"], rule_id))
    await db.commit()
    return dict(out)


@router.get("/rules/{rule_id}/history", dependencies=[Depends(require_permission("view"))])
async def rule_history(rule_id: str, limit: int = Query(50, ge=1, le=500),
                       db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Hit rate of one rule per analysis run, newest first. `rule_id` is the check id findings are stored under
    (what the glossary reads); a rule's row id is accepted too and resolved to its check id."""
    await _set_rls(db, tenant.id)
    try:
        row_id = uuid.UUID(rule_id)
    except ValueError:
        row_id = None
    if row_id is not None:
        name = (await db.execute(text("SELECT name FROM rules WHERE id = :r AND tenant_id = :t"),
                                 {"r": str(row_id), "t": str(tenant.id)})).scalar()
        if name:
            rule_id = name.split(":", 1)[0].strip()
    rows = (await db.execute(text("""
        SELECT av.id AS version_id, av.run_at, f.module, f.severity, f.affected_count, f.total_count,
               f.pass_rate, COALESCE((f.details->>'suppressed')::boolean, false) AS suppressed
          FROM findings f JOIN analysis_versions av ON av.id = f.version_id
         WHERE f.check_id = :r AND f.details->>'error' IS NULL
         ORDER BY av.run_at DESC LIMIT :n
    """), {"r": rule_id, "n": limit})).mappings().all()
    return {"rule_id": rule_id, "runs": [
        {**r, "hit_rate": round(r["affected_count"] / r["total_count"] * 100, 2) if r["total_count"] else 0.0}
        for r in rows]}


@router.get("/rules/{rule_id}/failures-by", dependencies=[Depends(require_permission("view"))])
async def rule_failures_by(rule_id: str, version_id: Optional[uuid.UUID] = None,
                           db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Failing records of one rule in one run (default: the newest run that stored any), counted by each part of the
    record key past the first: a plant-level key MATNR=1|WERKS=1000 groups by WERKS. Each group lists its 12 largest
    values; `part` is the FIELD=VALUE the records ledger takes to list just those records."""
    await _set_rls(db, tenant.id)
    if version_id is None:
        version_id = (await db.execute(text("""
            SELECT fr.version_id FROM finding_records fr JOIN analysis_versions av ON av.id = fr.version_id
             WHERE fr.check_id = :r AND fr.tenant_id = :t ORDER BY av.run_at DESC LIMIT 1
        """), {"r": rule_id, "t": str(tenant.id)})).scalar()
    if version_id is None:
        return {"rule_id": rule_id, "version_id": None, "total": 0, "groups": []}
    total = (await db.execute(text("SELECT count(*) FROM finding_records WHERE version_id = :v AND check_id = :r "
                                   "AND tenant_id = :t"), {"v": str(version_id), "r": rule_id, "t": str(tenant.id)})).scalar() or 0
    rows = (await db.execute(text("""
        WITH parts AS (
            SELECT split_part(kv.p, '=', 1) AS field, substr(kv.p, position('=' IN kv.p) + 1) AS value
              FROM finding_records fr, unnest(string_to_array(fr.record_key, '|')) WITH ORDINALITY AS kv(p, n)
             WHERE fr.version_id = :v AND fr.check_id = :r AND fr.tenant_id = :t AND kv.n > 1 AND kv.p LIKE '%=%')
        SELECT field, value, count(*) AS records FROM parts GROUP BY field, value
         ORDER BY field, records DESC, value
    """), {"v": str(version_id), "r": rule_id, "t": str(tenant.id)})).mappings().all()
    groups: dict[str, list[dict]] = {}
    for r in rows:
        g = groups.setdefault(r["field"], [])
        if len(g) < 12:
            g.append({"value": r["value"], "records": r["records"], "part": f"{r['field']}={r['value']}"})
    return {"rule_id": rule_id, "version_id": str(version_id), "total": total,
            "groups": [{"field": f, "values": v} for f, v in groups.items()]}


_RULE_HISTORY_EXPORT_COLUMNS = [
    ColumnSpec("version_id", "Version ID", kind="mono"),
    ColumnSpec("run_at", "Run at", kind="datetime"),
    ColumnSpec("module", "Module"),
    ColumnSpec("severity", "Severity"),
    ColumnSpec("affected_count", "Affected", kind="int"),
    ColumnSpec("total_count", "Total", kind="int"),
    ColumnSpec("pass_rate", "Pass rate", kind="pct", scale=1.0),
    ColumnSpec("hit_rate", "Hit rate (%)"),
    ColumnSpec("suppressed", "Suppressed"),
]


@router.get("/rules/{rule_id}/history/export", dependencies=[Depends(require_permission("export"))])
async def export_rule_history(rule_id: str, limit: int = Query(500, ge=1, le=5000),
                              format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
                              db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Hit rate of one rule per analysis run, newest first, as CSV or XLSX."""
    body = await rule_history(rule_id=rule_id, limit=limit, db=db, tenant=tenant)
    rows = [{**r, "version_id": str(r["version_id"])} for r in body["runs"]]
    note = (f"Truncated to {limit:,} runs; raise the limit to export the rest."
            if len(rows) >= limit else None)
    if format == "csv":
        return csv_response(rows, _RULE_HISTORY_EXPORT_COLUMNS, f"rule-history-{rule_id}", None)
    data = build_workbook(
        tenant_name=tenant.name,
        run_label=rule_id,
        run_id=None,
        title=f"{rule_id} history export",
        sheets=[SheetSpec(title="History", columns=_RULE_HISTORY_EXPORT_COLUMNS, rows=rows, note=note)],
    )
    return xlsx_response(data, xlsx_filename(f"rule-history-{rule_id}", None))


@router.get("/rule-feedback", dependencies=[Depends(require_permission("view"))])
async def rule_feedback(check_id: Optional[str] = Query(None), db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)):
    """Steward verdicts per rule (record_issues.steward_verdict); with check_id, also the stated reasons."""
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(f"""
        SELECT check_id, count(*) AS flagged,
               count(*) FILTER (WHERE steward_verdict = 'false_positive') AS false_positive,
               count(*) FILTER (WHERE steward_verdict = 'real') AS real
          FROM record_issues {"WHERE check_id = :c" if check_id else ""}
         GROUP BY check_id ORDER BY false_positive DESC, check_id
    """), {"c": check_id})).mappings().all()
    rules = [{**r, "false_positive_rate": round(r["false_positive"] / (r["false_positive"] + r["real"]), 4)
              if r["false_positive"] + r["real"] else None} for r in rows]
    if not check_id:
        return {"rules": rules}
    reasons = (await db.execute(text("""
        SELECT e.note AS reason, count(*) AS records, max(e.created_at) AS last_at
          FROM record_issue_events e JOIN record_issues ri ON ri.id = e.issue_id
         WHERE ri.check_id = :c AND e.action = 'status' AND ri.steward_verdict = 'false_positive'
           AND e.to_value = 'accepted' AND COALESCE(e.note, '') <> ''
         GROUP BY e.note ORDER BY records DESC LIMIT 20
    """), {"c": check_id})).mappings().all()
    return {"rules": rules, "reasons": [dict(r) for r in reasons]}


# ── Self-tuning (checks/self_tune.py) ─────────────────────────────────────────

SELF_TUNE_AUTHOR = "self-tune"


async def _tuning(db: AsyncSession, tenant: Tenant, rule_id: Optional[str] = None) -> list[dict]:
    """Self-tune proposals from the steward verdicts, each with the rule's pending (draft / in review)
    version, if any, and the diff from the rule as it runs now."""
    await _set_rls(db, tenant.id)
    issues: dict[str, list[tuple[str, str, Optional[dict]]]] = {}
    for check_id, key, verdict, context in (await db.execute(text(
            "SELECT check_id, record_key, steward_verdict, context FROM record_issues "
            "WHERE steward_verdict IN ('false_positive', 'real')" + (" AND check_id = :c" if rule_id else "")),
            {"c": rule_id})).all():
        issues.setdefault(check_id, []).append((key, verdict, context if isinstance(context, dict) else None))
    active: dict[str, dict] = {}
    pending: dict[str, dict] = {}
    for rid, version, state, body in (await db.execute(text(
            "SELECT rule_id, version, state, body FROM rule_versions "
            "WHERE state IN ('active', 'draft', 'in_review')" + (" AND rule_id = :c" if rule_id else "")
            + " ORDER BY version"), {"c": rule_id})).all():
        if state == "active":
            active[rid] = body or {}
        else:
            pending[rid] = {"version": version, "state": state}
    out = []
    for rid in sorted(issues):
        body = active.get(rid, {})
        rule = lifecycle.effective(rid, body)
        if p := self_tune.propose(rid, rule, body, issues[rid]):
            out.append({**p, "message": rule.get("message"), "module": rule.get("module"),
                        "pending": pending.get(rid),
                        "diff": lifecycle.diff(rid, body, p["body"], "current", "proposed")})
    return out


@router.get("/rule-tuning", dependencies=[Depends(require_permission("view"))])
async def rule_tuning(db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Rules whose steward-judged precision is below target, each with a deterministic tuned version to draft."""
    return {"target_precision": TARGET_PRECISION, "proposals": await _tuning(db, tenant)}


@router.post("/rule-tuning/{rule_id}/draft", status_code=201,
             dependencies=[Depends(require_permission("manage_rules"))])
async def draft_tuned_version(rule_id: str, db: AsyncSession = Depends(get_db),
                              tenant: Tenant = Depends(get_tenant)):
    """Draft the rule's proposal as a version by 'self-tune'; a person submits and approves it as any other."""
    proposal = next(iter(await _tuning(db, tenant, rule_id)), None)
    if proposal is None:
        raise HTTPException(status_code=404, detail="No tuning proposal for this rule")
    if pending := proposal["pending"]:
        raise HTTPException(status_code=409, detail=f"Version {pending['version']} is already {pending['state']}")
    note = (f"Self-tune from {proposal['reviewed']} reviewed issues: precision {proposal['precision_before']:.0%} "
            f"to {proposal['precision_after']:.0%}, {proposal['fp_removed']} false positives removed, "
            f"{proposal['real_lost']} real issues lost. {proposal['rationale']}")
    return await _insert_version(db, tenant, rule_id, proposal["body"], note[:2000], SELF_TUNE_AUTHOR)


# ── Suppressions ──────────────────────────────────────────────────────────────

MAX_SUPPRESSION_DAYS = 365


class SuppressionCreate(BaseModel):
    check_id: str = Field(min_length=1, max_length=200)
    record_key: Optional[str] = Field(None, max_length=500, description="Omit to suppress the whole rule")
    reason: str = Field(min_length=3, max_length=2000)
    expires_at: datetime


@router.get("/rule-suppressions", dependencies=[Depends(require_permission("view"))])
async def list_suppressions(include_expired: bool = False, db: AsyncSession = Depends(get_db),
                            tenant: Tenant = Depends(get_tenant)):
    await _set_rls(db, tenant.id)
    rows = (await db.execute(text(
        "SELECT id, check_id, record_key, reason, expires_at, created_by, created_at, expires_at > now() AS active "
        f"FROM rule_suppressions {'' if include_expired else 'WHERE expires_at > now()'} ORDER BY expires_at"
    ))).mappings().all()
    said = await rule_messages(db, tenant.id, (r["check_id"] for r in rows))
    return {"suppressions": [{**r, "message": said.get(r["check_id"])} for r in rows]}


@router.post("/rule-suppressions", status_code=201, dependencies=[Depends(require_permission("approve"))])
async def create_suppression(body: SuppressionCreate, db: AsyncSession = Depends(get_db),
                             tenant: Tenant = Depends(get_tenant)):
    """Keep a rule (or one record of it) out of the score until expires_at. Takes effect next run."""
    exp = body.expires_at if body.expires_at.tzinfo else body.expires_at.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if not now < exp <= now + timedelta(days=MAX_SUPPRESSION_DAYS):
        raise HTTPException(status_code=400, detail=f"expires_at must be in the next {MAX_SUPPRESSION_DAYS} days.")
    await _set_rls(db, tenant.id)
    row = (await db.execute(text("""
        INSERT INTO rule_suppressions (tenant_id, check_id, record_key, reason, expires_at, created_by)
        VALUES (:tid, :c, :k, :r, :e, :u)
        RETURNING id, check_id, record_key, reason, expires_at, created_by, created_at
    """), {"tid": str(tenant.id), "c": body.check_id, "k": body.record_key, "r": body.reason.strip(),
           "e": exp, "u": current_user_label()})).mappings().one()
    await db.commit()
    return dict(row)


@router.delete("/rule-suppressions/{suppression_id}", status_code=204,
               dependencies=[Depends(require_permission("approve"))])
async def end_suppression(suppression_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                          tenant: Tenant = Depends(get_tenant)):
    """End a suppression now (kept for audit with expires_at = now)."""
    await _set_rls(db, tenant.id)
    res = await db.execute(text("UPDATE rule_suppressions SET expires_at = now() "
                                "WHERE id = :id AND expires_at > now()"), {"id": str(suppression_id)})
    if not res.rowcount:
        raise HTTPException(status_code=404, detail="No active suppression with that id")
    await db.commit()


# ── POST /api/v1/rules/mined ─────────────────────────────────────────────────


class MinedRuleIn(BaseModel):
    module: str
    determinant: str
    dependent: str
    severity: Literal["critical", "high", "medium", "low"] = "medium"


@router.post("/rules/mined", status_code=201, dependencies=[Depends(require_permission("manage_rules"))])
async def accept_mined_rule(
    body: MinedRuleIn,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """Turn a mined dependency into a check run on every later analysis."""
    await _set_rls(db, tenant.id)
    dep = (await db.execute(text(
        "SELECT table_name FROM field_dependencies WHERE tenant_id = :tid AND module = :m "
        "AND determinant = :a AND dependent = :b LIMIT 1"),
        {"tid": str(tenant.id), "m": body.module, "a": body.determinant, "b": body.dependent})).fetchone()
    if not dep:
        raise HTTPException(status_code=404, detail="No such mined dependency")
    rid = "HR-" + hashlib.sha1(f"{body.module}|{body.determinant}|{body.dependent}".encode()).hexdigest()[:8].upper()
    row = (await db.execute(text(
        """
        INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source)
        VALUES (:tid, :name, :desc, :m, 'consistency', :sev, true, CAST(:cond AS jsonb), 'mined')
        ON CONFLICT (tenant_id, name, module) DO UPDATE SET enabled = true, severity = EXCLUDED.severity,
                                                            updated_at = now()
        RETURNING id, name, module, severity, enabled
        """),
        {"tid": str(tenant.id), "name": f"{rid}: {body.determinant} determines {body.dependent}",
         "desc": f"{body.dependent} differs from the value {body.determinant} decides on the other records",
         "m": body.module, "sev": body.severity,
         "cond": json.dumps({"check_class": "dependency_check", "determinant": body.determinant,
                             "field": body.dependent, "grain": dep.table_name})})).fetchone()
    await db.commit()
    return {**_row_to_dict(row), "id": str(row.id)}


# ── POST /api/v1/rules/custom, /rules/dry-run ───────────────────────────────

_CHECK_CLASSES = Literal["null_check", "domain_value_check", "regex_check",
                         "cross_field_check", "dependency_check", "uniqueness_check"]
_REQUIRED = {
    "null_check": ["field"], "domain_value_check": ["field", "allowed_values"],
    "regex_check": ["field", "pattern"], "cross_field_check": ["fail_when"],
    "dependency_check": ["determinant", "field"], "uniqueness_check": ["fields"],
}
_BACKTICKED = re.compile(r"`[^`]*`")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
_EXPR_WORDS = re.compile(r"\b(isna|notna|and|or|not|True|False)\b")
_EXPR_REST = re.compile(r"[\s\d.()<>=!&|~+\-*/,]*")
_EXPR_ERROR = ("Expression may use only `TABLE.FIELD` columns, "
               "quoted values, numbers, comparisons, & | ~ and isna()/notna()")


class CustomRuleIn(BaseModel):
    module: str
    check_class: _CHECK_CLASSES
    message: str
    severity: Literal["critical", "high", "medium", "low"] = "medium"
    dimension: Optional[Literal["completeness", "accuracy", "consistency",
                                "timeliness", "uniqueness", "validity"]] = None
    field: Optional[str] = None
    allowed_values: Optional[list[str]] = None
    pattern: Optional[str] = None
    fail_when: Optional[str] = None
    determinant: Optional[str] = None
    fields: Optional[list[str]] = None
    grain: Optional[str] = None
    version_id: Optional[str] = None  # DDIC of this version's system; dry-run data source


def _safe_expression(expr: str) -> bool:
    """Only backticked columns, quoted literals, numbers, comparison/boolean operators and isna/notna.

    The expression runs through ``DataFrame.eval(engine="python")`` in the worker,
    so anything else (attribute access, calls, names) is refused here.
    """
    rest = _EXPR_WORDS.sub(" ", _QUOTED.sub(" ", _BACKTICKED.sub(" ", expr)))
    return bool(_BACKTICKED.search(expr)) and _EXPR_REST.fullmatch(rest) is not None


def _build_rule(body: CustomRuleIn) -> dict:
    """Check-engine rule dict for a draft, or 422 naming what is wrong."""
    from checks.runner import REGISTRY, _find_module_yaml

    try:
        _find_module_yaml(body.module)
    except FileNotFoundError:
        raise HTTPException(status_code=422, detail=f"Unknown module {body.module}")
    if not body.message.strip():
        raise HTTPException(status_code=422, detail="Message is required")
    required = _REQUIRED[body.check_class]
    missing = [k for k in required if not getattr(body, k)]
    if missing:
        raise HTTPException(status_code=422, detail=f"{body.check_class} needs {', '.join(missing)}")
    if "pattern" in required:
        try:
            re.compile(body.pattern or "")
        except re.error as e:
            raise HTTPException(status_code=422, detail=f"Pattern does not compile: {e}")
    if "fail_when" in required and not _safe_expression(body.fail_when or ""):
        raise HTTPException(status_code=422, detail=_EXPR_ERROR)
    cond = {k: getattr(body, k) for k in [*required, "grain"] if getattr(body, k)}
    cond["check_class"] = body.check_class
    cond["dimension"] = body.dimension or REGISTRY[body.check_class].default_dimension
    digest = hashlib.sha1(f"{body.module}|{json.dumps(cond, sort_keys=True)}".encode()).hexdigest()
    return {"id": "CR-" + digest[:8].upper(), "module": body.module, "severity": body.severity,
            "message": body.message.strip(), **cond}


def _missing_fields(rule: dict, dictionaries: list) -> list[str]:
    """Columns the rule reads that no candidate dictionary knows."""
    from checks.runner import rule_columns

    return [c for c in rule_columns(rule)
            if "." not in c or not any(d.resolve(c) for d in dictionaries)]


def _version_context(tenant_id: uuid.UUID, version_id: Optional[str]) -> tuple[dict, list]:
    """(version metadata, dictionaries to validate against). Sync — run in a threadpool."""
    from sqlalchemy.orm import Session

    from api.services.source_design import dictionary_for
    from sap.ddic import get_dictionary
    from workers.db import get_sync_engine

    if not version_id:
        return {}, [get_dictionary("s4hana"), get_dictionary("ecc6")]
    with Session(get_sync_engine()) as s:
        s.execute(text("SET app.tenant_id = :tid"), {"tid": str(tenant_id)})
        row = s.execute(text("SELECT metadata FROM analysis_versions WHERE id = :vid AND tenant_id = :tid"),
                        {"vid": version_id, "tid": str(tenant_id)}).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Version not found")
        meta = row[0] or {}
        return meta, [dictionary_for(s, meta.get("system_id"))]


async def _validated(body: CustomRuleIn, tenant: Tenant) -> tuple[dict, dict, list]:
    rule = _build_rule(body)
    if body.version_id:
        try:
            uuid.UUID(body.version_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid version ID")
    meta, dictionaries = await run_in_threadpool(_version_context, tenant.id, body.version_id)
    missing = _missing_fields(rule, dictionaries)
    if missing:
        raise HTTPException(status_code=422, detail=f"Not in the data dictionary: {', '.join(missing)}")
    return rule, meta, dictionaries


@router.post("/rules/custom", status_code=201, dependencies=[Depends(require_permission("manage_rules"))])
async def create_custom_rule(
    body: CustomRuleIn,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
):
    """A steward's own check, built from an existing check type. Runs on every later analysis."""
    rule, _, _ = await _validated(body, tenant)
    await _set_rls(db, tenant.id)
    cond = {k: v for k, v in rule.items() if k not in ("id", "module", "severity", "message")}
    row = (await db.execute(text(
        """
        INSERT INTO rules (tenant_id, name, description, module, category, severity, enabled, conditions, source)
        VALUES (:tid, :name, :desc, :m, 'custom', :sev, true, CAST(:cond AS jsonb), 'custom')
        ON CONFLICT (tenant_id, name, module) DO UPDATE SET enabled = true, severity = EXCLUDED.severity,
                                                            updated_at = now()
        RETURNING id, name, module, severity, enabled
        """),
        {"tid": str(tenant.id), "name": f"{rule['id']}: {rule['message']}", "desc": rule["message"],
         "m": body.module, "sev": body.severity, "cond": json.dumps(cond)})).fetchone()
    await db.commit()
    return {**_row_to_dict(row), "id": str(row.id)}


def _dry_run(rule: dict, meta: dict, dictionary) -> dict:
    from checks.runner import rule_columns
    from workers.dataset import load_dataset

    cols = rule_columns(rule)
    frames, _, _, _ = load_dataset(meta["dataset_path"], dictionary, [rule["module"]], extra=set(cols))
    return evaluate_rule(rule, frames)


def evaluate_rule(rule: dict, frames) -> dict:
    """Population, failing count and up to 20 failing keys of one rule over loaded frames."""
    from checks.runner import REGISTRY, rule_columns

    built = frames.frame_for(rule_columns(rule), grain=rule.get("grain"))
    result = REGISTRY[rule["check_class"]](rule).run(built[0], key_cols=built[2], grain=built[1]) if built else None
    if result is None:
        raise HTTPException(status_code=422, detail="This version's extract does not hold every field the rule reads")
    return {"population": result.total_count, "failing": result.affected_count, "pass_rate": result.pass_rate,
            "grain": built[1], "sample_keys": (result.failing_record_keys or [])[:20], "error": result.error}


@router.post("/rules/dry-run", dependencies=[Depends(require_permission("manage_rules"))])
async def dry_run_rule(body: CustomRuleIn, tenant: Tenant = Depends(get_tenant)):
    """Evaluate a draft rule against a version's stored extract. Writes nothing."""
    if not body.version_id:
        raise HTTPException(status_code=422, detail="Choose a version to run against")
    rule, meta, dictionaries = await _validated(body, tenant)
    if not meta.get("dataset_path"):
        raise HTTPException(status_code=409, detail="This version has no stored extract")
    try:
        return await run_in_threadpool(_dry_run, rule, meta, dictionaries[0])
    except (ValueError, OSError) as e:
        raise HTTPException(status_code=409, detail=f"Could not read the extract ({type(e).__name__})")
