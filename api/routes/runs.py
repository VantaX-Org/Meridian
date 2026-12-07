"""Run step history — api/routes/runs.py.

GET /api/v1/runs/{id}/steps returns the durable step-by-step history of one
analysis or sync run, written by workers/tasks/run_checks.py and
workers/tasks/run_sync.py via api/services/run_steps.py. Tenant-isolated via
RLS plus an explicit tenant_id filter.
"""
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.record_issues import _rls
from api.routes.versions import list_versions
from api.services.branded_xlsx import ColumnSpec, SheetSpec, build_workbook, xlsx_filename, xlsx_response
from api.services.rbac import Scope, export_scopes, require_permission, scopes_cover

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


def run_covered(scopes: list[Scope], metadata: Optional[dict], dqs_summary: Optional[dict]) -> bool:
    """A run exports to a scoped caller when their grants cover any object it carries at its system
    (objects: metadata.modules, else the dqs_summary keys, as api/services/run_lineage.py reads them)."""
    if Scope() in scopes:
        return True
    md = metadata or {}
    raw = md.get("modules")
    mods: list = raw if isinstance(raw, list) else []
    if not mods and isinstance(dqs_summary, dict):
        mods = list(dqs_summary)
    return any(scopes_cover(scopes, md.get("system_id"), m) for m in mods)


_RUNS_EXPORT_COLUMNS = [
    ColumnSpec("id", "Run ID", kind="mono"),
    ColumnSpec("run_at", "Run at"),
    ColumnSpec("label", "Label"),
    ColumnSpec("status", "Status"),
    ColumnSpec("system", "System"),
    ColumnSpec("finished_at", "Finished"),
    ColumnSpec("duration_ms", "Duration (ms)", kind="int"),
    ColumnSpec("baseline", "Baseline"),
]


@router.get("/export")
async def export_runs(
    limit: int = Query(1000, ge=1, le=1000),
    module: Optional[str] = None,
    system_id: Optional[str] = None,
    include_archived: bool = False,
    status: Optional[Literal["failed", "complete", "active"]] = None,
    format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    scopes: list[Scope] = Depends(export_scopes),
):
    """Every run matching the same filters as GET /versions, as CSV or XLSX. A caller who may export only
    some objects gets only the runs carrying one of them.

    ponytail: capped at 1,000 rows, the page-size ceiling list_versions
    enforces; add real pagination here if a tenant needs more in one file.
    A cover note flags the cap, with the filtered total, when hit.
    """
    body = await list_versions(limit=limit, offset=0, module=module, system_id=system_id,
                               include_archived=include_archived, status=status, db=db, tenant=tenant)
    versions = [v for v in body["versions"] if run_covered(scopes, v.metadata, getattr(v, "dqs_summary", None))]
    version_ids = [v.id for v in versions]
    agg: dict[str, dict] = {}
    if version_ids:
        agg_rows = (await db.execute(text(
            "SELECT version_id, MAX(finished_at) AS finished_at, SUM(duration_ms) AS duration_ms "
            "FROM analysis_run_steps WHERE version_id = ANY(CAST(:ids AS uuid[])) AND tenant_id = :t "
            "GROUP BY version_id"
        ), {"ids": version_ids, "t": str(tenant.id)})).fetchall()
        agg = {str(r[0]): {"finished_at": r[1], "duration_ms": r[2]} for r in agg_rows}
    rows = []
    for v in versions:
        meta = v.metadata or {}
        a = agg.get(v.id, {})
        rows.append({
            "id": v.id,
            "run_at": v.run_at,
            "label": v.label,
            "status": v.status,
            "system": meta.get("system_id") or "upload",
            "finished_at": a.get("finished_at").isoformat() if a.get("finished_at") else None,
            "duration_ms": a.get("duration_ms"),
            "baseline": bool(meta.get("baseline")),
        })
    # the filtered total counts runs a scoped caller may not export: the cap note uses it only tenant-wide
    total = body.get("total", len(rows)) if Scope() in scopes else len(rows)
    note = f"{len(rows):,} of {total:,} runs; narrow the filter to export the rest." if total > len(rows) else None
    if format == "csv":
        from api.services.branded_xlsx import csv_response
        return csv_response(rows, _RUNS_EXPORT_COLUMNS, "runs", None)
    data = build_workbook(
        tenant_name=tenant.name,
        run_label=None,
        run_id=None,
        title="Runs export",
        sheets=[SheetSpec(title="Runs", columns=_RUNS_EXPORT_COLUMNS, rows=rows, note=note)],
    )
    return xlsx_response(data, xlsx_filename("runs", None))


class RunStepOut(BaseModel):
    step_number: int
    step_name: str
    status: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error_detail: Optional[str] = None


class RunStepsOut(BaseModel):
    version_id: str
    steps: list[RunStepOut]


@router.get("/{version_id}/steps", response_model=RunStepsOut,
            dependencies=[Depends(require_permission("view"))])
async def get_run_steps(version_id: uuid.UUID, db: AsyncSession = Depends(get_db),
                        tenant: Tenant = Depends(get_tenant)):
    await _rls(db, tenant)
    exists = (await db.execute(text(
        "SELECT 1 FROM analysis_versions WHERE id = :v AND tenant_id = :t"
    ), {"v": str(version_id), "t": str(tenant.id)})).fetchone()
    if not exists:
        raise HTTPException(404, "Run not found")
    rows = (await db.execute(text(
        "SELECT step_number, step_name, status, started_at, finished_at, "
        "duration_ms, error_detail FROM analysis_run_steps "
        "WHERE version_id = :v AND tenant_id = :t ORDER BY step_number"
    ), {"v": str(version_id), "t": str(tenant.id)})).fetchall()
    return {
        "version_id": str(version_id),
        "steps": [
            {"step_number": r[0], "step_name": r[1], "status": r[2], "started_at": r[3],
             "finished_at": r[4], "duration_ms": r[5], "error_detail": r[6]}
            for r in rows
        ],
    }


CLUSTER_RECORD_CAP = 200_000  # ponytail: newest failing rows only past this; page by module if runs grow


class Basis(BaseModel):
    text: str
    basis: str


class CauseCluster(BaseModel):
    size: int
    rule_ids: list[str]
    shared_records: int
    jaccard: float
    shared_cause: Optional[Basis] = None
    suggested_fix: Optional[Basis] = None
    sample_record_keys: list[str]


class CauseClustersOut(BaseModel):
    version_id: str
    records_read: int
    truncated: bool
    clusters: list[CauseCluster]


@router.get("/{version_id}/cause-clusters", response_model=CauseClustersOut,
            dependencies=[Depends(require_permission("view"))])
async def get_cause_clusters(version_id: uuid.UUID, threshold: float = Query(0.8, ge=0.5, le=1.0),
                             db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)):
    """Rules whose failing records overlap (checks/cause_clusters.rule_clusters), each with the attribute value
    most of its records share (from finding_records.context) and the run's own remediation text for its largest
    rule. Counts, rule ids and a few record keys only: no field values leave the server."""
    from collections import Counter

    from checks.cause_clusters import SEGMENT_COLUMNS, rule_clusters

    await _rls(db, tenant)
    p = {"v": str(version_id), "t": str(tenant.id)}
    if not (await db.execute(text("SELECT 1 FROM analysis_versions WHERE id = :v AND tenant_id = :t"), p)).fetchone():
        raise HTTPException(404, "Run not found")
    rows = (await db.execute(text(
        "SELECT check_id, record_key, context FROM finding_records WHERE version_id = :v AND tenant_id = :t "
        "LIMIT :n"), {**p, "n": CLUSTER_RECORD_CAP + 1})).fetchall()
    truncated = len(rows) > CLUSTER_RECORD_CAP
    rows = rows[:CLUSTER_RECORD_CAP]
    failing: dict[str, set] = {}
    attrs: dict[str, dict] = {}
    for check_id, key, ctx in rows:
        failing.setdefault(check_id, set()).add(key)
        if isinstance(ctx, dict) and key not in attrs:
            attrs[key] = {k.rpartition(".")[2]: v for k, v in ctx.items()
                          if k.rpartition(".")[2] in SEGMENT_COLUMNS and v not in (None, "")}
    clusters = rule_clusters(failing, threshold=threshold)
    fixes = dict((await db.execute(text(
        "SELECT check_id, remediation_text FROM findings WHERE version_id = :v AND tenant_id = :t "
        "AND check_id = ANY(CAST(:c AS text[])) AND remediation_text IS NOT NULL"),
        {**p, "c": sorted({r for c in clusters for r in c["rules"]})})).fetchall()) if clusters else {}
    out = []
    for c in clusters:
        records = set().union(*(failing[r] for r in c["rules"]))
        votes = Counter((col, str(v)) for k in records for col, v in attrs.get(k, {}).items())
        cause = None
        if votes:
            (col, val), n = votes.most_common(1)[0]
            if n * 2 > len(records):  # only a value most of the cluster shares is a cause
                cause = Basis(text=f"{col} = {val}", basis=f"{n} of {len(records)} failing records share {col} = {val}")
        top = max(c["rules"], key=lambda r: (len(failing[r]), r))
        fix = Basis(text=fixes[top], basis=f"Remediation of rule {top} in this run") if fixes.get(top) else None
        out.append(CauseCluster(size=c["records"], rule_ids=c["rules"], shared_records=c["shared_records"],
                                jaccard=c["jaccard"], shared_cause=cause, suggested_fix=fix,
                                sample_record_keys=sorted(records)[:5]))
    return CauseClustersOut(version_id=str(version_id), records_read=len(rows), truncated=truncated, clusters=out)


_RUN_STEPS_EXPORT_COLUMNS = [
    ColumnSpec("step_number", "Step", kind="int"),
    ColumnSpec("step_name", "Step name"),
    ColumnSpec("status", "Status"),
    ColumnSpec("started_at", "Started", kind="datetime"),
    ColumnSpec("finished_at", "Finished", kind="datetime"),
    ColumnSpec("duration_ms", "Duration (ms)", kind="int"),
    ColumnSpec("error_detail", "Error"),
]


@router.get("/{version_id}/steps/export")
async def export_run_steps(version_id: uuid.UUID, format: str = Query("xlsx", pattern="^(csv|xlsx)$"),
                           db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant),
                           scopes: list[Scope] = Depends(export_scopes)):
    """The step-by-step history of one run, as CSV or XLSX; empty for a scoped caller whose grants miss the run."""
    body = await get_run_steps(version_id=version_id, db=db, tenant=tenant)
    rows = body["steps"]
    if Scope() not in scopes:
        run = (await db.execute(text(
            "SELECT metadata, dqs_summary FROM analysis_versions WHERE id = :v AND tenant_id = :t"
        ), {"v": str(version_id), "t": str(tenant.id)})).fetchone()
        if not run or not run_covered(scopes, run[0], run[1]):
            rows = []
    if format == "csv":
        from api.services.branded_xlsx import csv_response
        return csv_response(rows, _RUN_STEPS_EXPORT_COLUMNS, "run-steps", str(version_id))
    data = build_workbook(
        tenant_name=tenant.name,
        run_label=str(version_id),
        run_id=str(version_id),
        title="Run steps export",
        sheets=[SheetSpec(title="Steps", columns=_RUN_STEPS_EXPORT_COLUMNS, rows=rows)],
    )
    return xlsx_response(data, xlsx_filename("run-steps", str(version_id)))
