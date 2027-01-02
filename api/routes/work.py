"""Fix work: the steward work list read from work_groups / work_records (api/services/worklist.py).

  GET  /work/summary                       per object: records to fix, issues, by work status
  GET  /work/groups                        what fails, ranked: (check × object) with counts
  GET  /work/records                       failing records, worst first, keyset paged; each with its age and suggestion;
                                           ``wave`` and ``verdict`` narrow it to a migration wave's (no-go) objects
  GET  /work/records/{module}/{key}        one record: every failing check, current and suggested value, status
  GET  /work/search                        a record by key or name, across objects
  GET  /work/exceptions/export             every signed-off record of the filter (not the page), with the count
  POST /work/decide                        accept / edit / not an issue / undo / assign, for records
  POST /work/groups/{check_id}/accept-all  every machine-proposed value of a group, into my draft batch

Every decision is the existing machinery: a value goes into the user's draft fix batch
(remediation_items, four eyes on approval), a sign-off is a record_issues status with its event.
"""
import base64
import json
import logging
import re
import uuid
from functools import lru_cache
from typing import Any, Literal, NamedTuple, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.middleware.cache import cached_json
from api.routes.record_issues import _rls
from api.routes.sync_trigger import module_label
from api.services import app_links
from api.services import sandbox, undo, work_analytics, work_counts, worklist
from api.services.worklist import CLEANING_VALUE_MATCH
from api.services.current_state import current_pairs, pairs_clause, run_ids
from api.services import cost_model_meta
from api.services.rbac import (Scope, _grants_allow, actions_for, current_user_id, current_user_label,
                               dev_role_override, export_scopes, grants_for, has_permission,
                               require_permission, scope_from_path, scopes_where)
from api.services.record_issues import scope_of
from api.services.run_context import latest_run
from api.middleware.licence import licensed_module
from checks import rule_sources

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/work", tags=["work"], dependencies=[Depends(licensed_module())])

Status = Literal["to_fix", "proposed", "approved", "awaiting_load", "sent", "not_an_issue", "fixed"]
OPEN = ("to_fix", "proposed", "approved", "awaiting_load", "sent")
PAGE = 50
COUNT_CAP = 100_000
MAX_ACCEPT = 50_000
SEVERITIES = ("critical", "high", "medium", "low")
_SINCE_DESC = ("a baseline run id: only records failing a check they did not fail in that run (the monitor's new "
               "failing records); needs one run, not scope=current")
_WAVE_DESC = "a migration wave id: only the records of that wave's objects (on its source system when it has one)"
_VERDICT_DESC = ("go, at-risk or no-go: only the objects with that verdict on the landscape (current state); with "
                 "wave, the wave's objects with that verdict (wave=<id>&verdict=no-go: the wave's no-go objects)")
_VERDICT_PATTERN = "^(go|at-risk|at_risk|no-go|no_go)$"


async def _run(db: AsyncSession, tenant: Tenant, version_id: Optional[uuid.UUID]) -> tuple[str, str]:
    """(run id, scope) of the requested run, else the latest; 404 when there is none."""
    vid = str(version_id) if version_id else await latest_run(db, tenant.id)
    if not vid:
        raise HTTPException(status_code=404, detail="No finished run yet.")
    meta = (await db.execute(text("SELECT metadata FROM analysis_versions WHERE id = CAST(:v AS uuid) "
                                  "AND tenant_id = :t"), {"v": vid, "t": str(tenant.id)})).fetchone()
    if not meta:
        raise HTTPException(status_code=404, detail="Run not found.")
    return vid, scope_of(meta[0] or {})


async def _built(db: AsyncSession, vid: str) -> bool:
    """True once the run's work list build finished (api/services/worklist.py build sets the marker last)."""
    return bool((await db.execute(text("SELECT metadata ? 'worklist_built_at' FROM analysis_versions "
                                       "WHERE id = CAST(:v AS uuid)"), {"v": vid})).scalar())


WorkScope = Literal["run", "current"]
_SCOPE = Query("run", description="current: every object at the latest complete run of its lineage (Home's scope), "
                                  "each read from its own run; exclusive with version_id")


class _Rows:
    """Which work rows a read covers: one run (``vid``), or the current state (``pairs``: each object once, with the
    run it is read from; api/services/current_state.py)."""

    def __init__(self, vid: Optional[str], scope: Optional[str], pairs: Optional[list[dict]]):
        self.vid, self.scope, self.pairs = vid, scope, pairs

    @property
    def current(self) -> bool:
        return self.pairs is not None

    @property
    def runs(self) -> list[str]:
        """The runs these rows are read from (one run: ``vid``, which _rows always names)."""
        if self.pairs is not None:
            return run_ids(self.pairs)
        assert self.vid is not None
        return [self.vid]

    def where(self, alias: str, p: dict) -> str:
        if self.pairs is not None:
            return pairs_clause(alias, self.pairs, p)
        p["v"] = self.vid
        return f"{alias}.version_id = CAST(:v AS uuid)"

    def version_of(self, module: str) -> Optional[str]:
        """The run a module is read from (the run itself for one run)."""
        if self.pairs is None:
            return self.vid
        return next((x["version_id"] for x in self.pairs if x["module"] == module), None)


async def _rows(db: AsyncSession, tenant: Tenant, version_id: Optional[uuid.UUID], scope: str) -> _Rows:
    """One run (the requested one, else the latest), or with ``scope=current`` the current state; 404 when the
    tenant has no finished run."""
    if scope == "current":
        if version_id is not None:
            raise HTTPException(status_code=422, detail="version_id and scope=current are exclusive")
        pairs = await current_pairs(db, tenant.id)
        if not pairs:
            raise HTTPException(status_code=404, detail="No finished run yet.")
        return _Rows(None, None, pairs)
    vid, rscope = await _run(db, tenant, version_id)
    return _Rows(vid, rscope, None)


async def _as_of_rows(db: AsyncSession, tenant: Tenant, as_of_run: uuid.UUID, version_id: Optional[uuid.UUID],
                      scope: str) -> _Rows:
    """The current state as it stood at run ``as_of_run`` (api/services/current_state.current_pairs_as_of)."""
    from api.services.current_state import current_pairs_as_of

    if version_id is not None or scope == "current":
        raise HTTPException(status_code=422, detail="as_of_run is exclusive with version_id and scope=current")
    if not (await db.execute(text("SELECT 1 FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = :t"),
                             {"v": str(as_of_run), "t": str(tenant.id)})).scalar():
        raise HTTPException(status_code=404, detail="Run not found.")
    return _Rows(None, None, await current_pairs_as_of(db, tenant.id, str(as_of_run)))


def _auto_runs(sel: _Rows) -> str:
    """Findings of the runs ``sel`` reads (bound by ``sel.where``): the proposed values of a fix sheet."""
    return "f.version_id = ANY(CAST(:cv AS uuid[]))" if sel.current else "f.version_id = CAST(:v AS uuid)"


async def _unbuilt(db: AsyncSession, tenant: Tenant, rows: _Rows) -> list[str]:
    """The runs of ``rows`` whose work list is not built yet, newest first."""
    ids = rows.runs
    return list((await db.execute(text(
        "SELECT id::text FROM analysis_versions WHERE tenant_id = :t AND id = ANY(CAST(:ids AS uuid[])) "
        "AND NOT (COALESCE(metadata, '{}'::jsonb) ? 'worklist_built_at') ORDER BY run_at DESC"),
        {"t": str(tenant.id), "ids": ids})).scalars().all())


# The oldest failing issue of a work record: its age (as _row_extras reports it as first_seen_at).
_FIRST_SEEN = """LEFT JOIN LATERAL (SELECT min(ri.first_seen_at) AS first_seen_at FROM record_issues ri
                    WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.scope = w.scope AND ri.record_key = w.record_key
                      AND ri.check_id = ANY(w.checks)) fs ON true"""
# Sort keys of /work/records as never-null expressions, so one keyset comparison pages any order. Numeric keys are
# ascending expressions (a descending key is the negated expression); "age" descending is the oldest first. A record
# without the value (first-seen time, value at risk, due date, assignee) sorts last either way. Text keys (owner)
# cannot be negated: the descending form orders the same kind of expression DESC (_SORT_DIR) with the unassigned
# prefix flipped so they still come last.
_OWNER_TEXT = ("lower(COALESCE(NULLIF(u.name, ''), u.email, '')) || chr(1) || lower(COALESCE(u.email, ''))")
_SORT_KEYS = {
    ("severity", False): "w.sev_rank",
    ("severity", True): "-w.sev_rank",
    ("age", True): "COALESCE(EXTRACT(EPOCH FROM fs.first_seen_at)::float8, 'Infinity'::float8)",
    ("age", False): "COALESCE(-EXTRACT(EPOCH FROM fs.first_seen_at)::float8, 'Infinity'::float8)",
    ("value", False): "COALESCE(val.v, 'Infinity'::float8)",
    ("value", True): "COALESCE(-val.v, 'Infinity'::float8)",
    ("due", False): "COALESCE(EXTRACT(EPOCH FROM w.due_at)::float8, 'Infinity'::float8)",
    ("due", True): "COALESCE(-EXTRACT(EPOCH FROM w.due_at)::float8, 'Infinity'::float8)",
    ("owner", False): f"(CASE WHEN w.assigned_to IS NULL THEN '1' ELSE '0' || {_OWNER_TEXT} END) COLLATE \"C\"",
    ("owner", True): f"(CASE WHEN w.assigned_to IS NULL THEN '0' ELSE '1' || {_OWNER_TEXT} END) COLLATE \"C\"",
}
_SORT_DIR = {("owner", True): "DESC"}
_SORT_CAST = {"severity": "int", "age": "float8", "value": "float8", "due": "float8", "owner": "text"}
_SORT_NAMES = "severity, age, value, due and owner"
# The value at risk of a record, as the per-object export attributes it: each failing check's cost at risk shared
# over the records the check fails on, summed; null when none of its checks is priced (no cost model).
_VALUE_JOIN = """LEFT JOIN LATERAL (SELECT sum(vf.cost_at_risk::float8 / vf.affected_count)
                                       FILTER (WHERE vf.cost_at_risk IS NOT NULL AND vf.affected_count > 0) AS v
                                  FROM findings vf WHERE vf.tenant_id = w.tenant_id AND vf.version_id = w.version_id
                                   AND vf.check_id = ANY(w.checks)) val ON true"""


def _parse_sort(sort: Optional[str]) -> list[tuple[str, bool]]:
    """``severity,-age`` -> [("severity", False), ("age", True)]; a leading minus is descending. Default: severity."""
    keys: list[tuple[str, bool]] = []
    for part in (sort or "severity").split(","):
        part = part.strip()
        if not part:
            continue
        key = (part.lstrip("-"), part.startswith("-"))
        if key not in _SORT_KEYS:
            raise HTTPException(status_code=422, detail=f"sort takes {_SORT_NAMES}, each optionally with a leading minus; not {part!r}")
        if any(k == key[0] for k, _ in keys):
            continue
        keys.append(key)
    return keys or [("severity", False)]


def _sort_sql(order: list[tuple[str, bool]]) -> tuple[str, str]:
    """(joins, ORDER BY terms) of a parsed sort over ``work_records w``, without the module/record-key tie-break: the
    same order /work/records pages in, for the exports that must list the rows the screen shows in its order."""
    joins = []
    if any(k == "age" for k, _ in order):
        joins.append(_FIRST_SEEN)
    if any(k == "value" for k, _ in order):
        joins.append(_VALUE_JOIN)
    if any(k == "owner" for k, _ in order):
        joins.append("LEFT JOIN users u ON u.id = w.assigned_to")
    return "\n".join(joins), ", ".join(f"{_SORT_KEYS[k]} {_SORT_DIR.get(k, 'ASC')}" for k in order)


def _cursor(sort: list[tuple[str, bool]], row) -> str:
    return base64.urlsafe_b64encode(json.dumps(
        [[f"{'-' if d else ''}{k}" for k, d in sort], [getattr(row, f"s{i}") for i in range(len(sort))],
         row.module, row.record_key]).encode()).decode()


def _uncursor(sort: list[tuple[str, bool]], c: str) -> tuple[list, str, str]:
    cast = {"int": int, "float8": float, "text": str}
    try:
        spec, values, module, key = json.loads(base64.urlsafe_b64decode(c.encode()))
        if spec != [f"{'-' if d else ''}{k}" for k, d in sort] or len(values) != len(sort):
            raise ValueError("cursor of another sort")
        return [cast[_SORT_CAST[k]](v) for (k, _), v in zip(sort, values)], str(module), str(key)
    except Exception:
        raise HTTPException(status_code=422, detail="after is not a cursor from this list")


def _after(order: list[tuple[str, bool]], exprs: list[str]) -> str:
    """The keyset condition: rows after the cursor (:as0.., :am, :ak) in the sort's order. One row comparison when every
    key ascends; else the same lexicographic comparison with each key's own direction."""
    marks = [f"CAST(:as{i} AS {_SORT_CAST[k]})" for i, (k, _) in enumerate(order)]
    dirs = [_SORT_DIR.get(key, "ASC") for key in order]
    if all(d == "ASC" for d in dirs):
        return f"({', '.join(exprs)}, w.module, w.record_key) > ({', '.join(marks)}, :am, :ak)"
    cols = list(zip([*exprs, "w.module", "w.record_key"], [*marks, ":am", ":ak"], [*dirs, "ASC", "ASC"]))
    ors = []
    for i, (e, m, d) in enumerate(cols):
        eq = [f"{x} = {y}" for x, y, _ in cols[:i]]
        ors.append("(" + " AND ".join([*eq, f"{e} {'<' if d == 'DESC' else '>'} {m}"]) + ")")
    return "(" + " OR ".join(ors) + ")"


@router.get("/summary")
async def summary(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$"),
    status: Optional[str] = Query(None, pattern="^(open|all|to_fix|proposed|approved|awaiting_load|sent|not_an_issue|fixed)$"),
    assigned: Optional[str] = Query(None, description="'me', 'unassigned' or a user id"),
    proposed: Optional[bool] = None,
    due: Optional[str] = Query(None, pattern="^(overdue|today|week)$"),
    part: Optional[str] = Query(None, max_length=200),
    system: Optional[str] = Query(None, max_length=100),
    q: Optional[str] = Query(None, max_length=200),
    since: Optional[uuid.UUID] = Query(None, description=_SINCE_DESC),
    wave: Optional[uuid.UUID] = Query(None, description=_WAVE_DESC),
    verdict: Optional[str] = Query(None, pattern=_VERDICT_PATTERN, description=_VERDICT_DESC),
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    """Per object of the run (or, ``scope=current``, of the current state, each object from its own run): records
    and issues to fix, by work status, and its groups' size. ``unbuilt`` lists the runs whose work list is missing;
    ``built`` is false when no run read has one. With any of /work/records' filters, ``totals`` count the records
    that list shows (status defaults to open, as there) so the Fix work tiles follow the filters; ``objects`` follow
    module, check_id, severity and system only (every status), and stay unfiltered when none is passed."""
    await _rls(db, tenant)
    filters = {"version_id": version_id, "module": module, "check_id": check_id, "severity": severity, "status": status,
               "assigned": assigned, "proposed": proposed, "due": due, "part": part, "system": system, "q": q,
               "since": since, "scope": scope, "latest": await latest_run(db, tenant.id), "wave": wave,
               "verdict": verdict,
               # "me" is the caller: their own key
               "me": current_user_id(request) if assigned == "me" else None}

    async def produce() -> dict:
        return jsonable_encoder(await _summary(request, version_id, module, check_id, severity, status, assigned,
                                               proposed, due, part, system, q, since, scope, db, tenant, wave, verdict))

    return await cached_json(SUMMARY_CACHE_PREFIX, "work_summary", tenant.id, filters, SUMMARY_TTL_SECONDS, produce)


SUMMARY_CACHE_PREFIX = "work"  # the landscape's prefix: one invalidation (mark_work_changed) drops both
SUMMARY_TTL_SECONDS = 30


class _SummaryRow(NamedTuple):
    module: str
    version_id: str
    status: str
    records: int
    issues: int
    critical: int
    proposed: int
    overdue: int


async def _summary(request: Request, version_id, module, check_id, severity, status, assigned, proposed, due, part,
                   system, q, since, scope, db: AsyncSession, tenant: Tenant, wave: Optional[uuid.UUID] = None,
                   verdict: Optional[str] = None) -> dict:
    sel = await _rows(db, tenant, version_id, scope)
    wclauses, wp, wave_info = await _wave_filter(db, tenant, wave, verdict)
    # objects follow module, check_id, severity and system when given (status, assignee and the rest stay off: the
    # chips count every status of the objects shown). work_counts (migration 108) answers every filter but check_id;
    # overdue (due_at < now()) is time-dependent, so it is always counted live, on the partial index of due records.
    owhere, p = _records_where(tenant, sel, request, module, check_id, severity, "all", None, None, None, None, None,
                               system)
    owhere += wclauses
    p.update(wp)
    if check_id is None and not wclauses:
        cp: dict = {}
        cwhere = work_counts.where(sel, cp, module, severity, system)
        counted = (await db.execute(text(f"""
            SELECT c.module, c.version_id::text AS version_id, c.status, sum(c.count)::bigint AS records,
                   sum(c.issues_sum)::bigint AS issues,
                   COALESCE(sum(c.count) FILTER (WHERE c.severity = 'critical'), 0)::bigint AS critical,
                   sum(c.proposed_count)::bigint AS proposed
              FROM work_counts c WHERE {' AND '.join(cwhere)}
             GROUP BY c.module, c.version_id, c.status HAVING sum(c.count) <> 0"""),
            {**cp, "t": str(tenant.id)})).fetchall()
        overdue = {(r[0], r[1], r[2]): int(r[3]) for r in (await db.execute(text(f"""
            SELECT w.module, w.version_id::text, w.status, count(*) FROM work_records w
             WHERE {' AND '.join(owhere)} AND w.due_at < now() GROUP BY 1, 2, 3"""), p)).fetchall()}
        rows = [_SummaryRow(r.module, r.version_id, r.status, int(r.records), int(r.issues), int(r.critical),
                            int(r.proposed), overdue.get((r.module, r.version_id, r.status), 0)) for r in counted]
    else:
        rows = (await db.execute(text(f"""
            SELECT w.module, w.version_id::text AS version_id, w.status, count(*) AS records, sum(w.issues) AS issues,
                   count(*) FILTER (WHERE w.sev_rank = 0) AS critical, count(*) FILTER (WHERE w.proposed > 0) AS proposed,
                   count(*) FILTER (WHERE w.due_at < now()) AS overdue
              FROM work_records w WHERE {' AND '.join(owhere)}
             GROUP BY w.module, w.version_id, w.status"""), p)).fetchall()
    objects: dict[str, dict] = {}
    for r in rows:
        o = objects.setdefault(r.module, {"module": r.module, "version_id": r.version_id, "records": 0, "open": 0,
                                          "issues": 0, "critical": 0, "proposed": 0, "overdue": 0, "statuses": {}})
        o["records"] += r.records
        o["statuses"][r.status] = r.records
        if r.status in OPEN:
            o["open"] += r.records
            o["issues"] += int(r.issues or 0)
            o["critical"] += r.critical
            o["proposed"] += r.proposed
            o["overdue"] += r.overdue
    out = sorted(objects.values(), key=lambda o: (-o["critical"], -o["open"], o["module"]))
    unbuilt = await _unbuilt(db, tenant, sel)
    ids = sel.runs
    totals = {k: sum(o[k] for o in out) for k in ("records", "open", "issues", "critical", "proposed", "overdue")}
    filters = (module, check_id, severity, status, assigned, proposed, due, part, system, q, since, wave, verdict)
    if any(f is not None for f in filters):
        where, fp = _records_where(tenant, sel, request, module, check_id, severity, status or "open", assigned,
                                   proposed, q, due, part, system)
        where += wclauses
        fp.update(wp)
        await _since(db, tenant, sel, since, module, where, fp)
        if all(f is None for f in (check_id, assigned, proposed, due, part, q, since, wave, verdict)):
            # module, severity, system and status only: work_counts, plus the live overdue count
            cp = {}
            cwhere = work_counts.where(sel, cp, module, severity, system, status or "open")
            c = (await db.execute(text(f"""
                SELECT COALESCE(sum(c.count), 0)::bigint AS records, COALESCE(sum(c.issues_sum), 0)::bigint AS issues,
                       COALESCE(sum(c.count) FILTER (WHERE c.severity = 'critical'), 0)::bigint AS critical,
                       COALESCE(sum(c.proposed_count), 0)::bigint AS proposed
                  FROM work_counts c WHERE {' AND '.join(cwhere)}"""), {**cp, "t": str(tenant.id)})).mappings().one()
            late = (await db.execute(text(f"SELECT count(*) FROM work_records w WHERE {' AND '.join(where)} "
                                          "AND w.due_at < now()"), fp)).scalar()
            f = {**c, "overdue": int(late or 0)}
        else:
            f = (await db.execute(text(f"""
                SELECT count(*) AS records, COALESCE(sum(w.issues), 0) AS issues,
                       count(*) FILTER (WHERE w.sev_rank = 0) AS critical, count(*) FILTER (WHERE w.proposed > 0) AS proposed,
                       count(*) FILTER (WHERE w.due_at < now()) AS overdue
                  FROM work_records w WHERE {' AND '.join(where)}"""), fp)).mappings().one()
        totals = {"records": int(f["records"]), "open": int(f["records"]), "issues": int(f["issues"]),
                  "critical": int(f["critical"]), "proposed": int(f["proposed"]), "overdue": int(f["overdue"])}
    return {"version_id": sel.vid, "scope": sel.scope, "mode": "current" if sel.current else "run",
            "version_ids": ids, "unbuilt": unbuilt, "built": len(unbuilt) < len(ids), "objects": out,
            "totals": totals, "wave": wave_info}


_ADVISORY_DESC = ("rules below the agreed precision floor run and stay reviewable but do not count: exclude (default), "
                  "include or only")


async def _advisory(db: AsyncSession, tenant: Tenant) -> list[str]:
    """The checks with a live advisory demotion; empty unless MERIDIAN_RULE_TUNING is ``on``."""
    from api.services import rule_tuning
    return sorted(await db.run_sync(lambda s: rule_tuning.advisory_ids(s, str(tenant.id))))


def _advisory_where(mode: str, adv: list[str], p: dict, col: str, many: bool = False) -> Optional[str]:
    """The clause for the advisory filter, or None when it leaves every row in. ``many``: ``col`` is an array of checks
    (a record's), advisory only when every one of them is."""
    if mode == "include" or (mode == "exclude" and not adv):
        return None
    p["adv"] = adv
    inside = f"{col} <@ CAST(:adv AS text[])" if many else f"{col} = ANY(CAST(:adv AS text[]))"
    return inside if mode == "only" else f"NOT ({inside})"


@router.get("/groups")
async def groups(
    version_id: Optional[uuid.UUID] = None,
    module: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$", description="blocking = critical or high"),
    proposed: Optional[bool] = Query(None, description="only groups with machine-proposed values"),
    q: Optional[str] = Query(None, max_length=200),
    limit: int = Query(200, ge=1, le=1000),
    advisory: Literal["only", "include", "exclude"] = Query("exclude", description=_ADVISORY_DESC),
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    """What fails in the run (or the current state), worst first: one row per check, with its records by work
    status and the run it was found in."""
    await _rls(db, tenant)
    sel = await _rows(db, tenant, version_id, scope)
    p: dict = {"t": str(tenant.id), "limit": limit}
    where = ["work_groups.tenant_id = :t", sel.where("work_groups", p)]
    if module:
        where.append("module = :m")
        p["m"] = module
    if severity == "blocking":
        where.append("sev_rank <= 1")
    elif severity:
        where.append("severity = :s")
        p["s"] = severity
    if proposed:
        where.append("proposed > 0")
    if q:
        where.append("(check_id ILIKE :q OR message ILIKE :q OR field ILIKE :q)")
        p["q"] = f"%{q}%"
    adv = await _advisory(db, tenant)
    if clause := _advisory_where(advisory, adv, p, "check_id"):
        where.append(clause)
    p.setdefault("adv", adv)
    rows = (await db.execute(text(f"""
        SELECT check_id, module, version_id::text AS version_id, severity, dimension, message, field, records,
               population, proposed, truncated, statuses,
               check_id = ANY(CAST(:adv AS text[])) AS advisory, f.rule_revision, f.snapshot_id::text AS snapshot_id
          FROM work_groups
          LEFT JOIN LATERAL (SELECT rule_revision, snapshot_id FROM findings f WHERE f.version_id = work_groups.version_id
                                AND f.module = work_groups.module AND f.check_id = work_groups.check_id LIMIT 1) f ON true
         WHERE {' AND '.join(where)}
         ORDER BY sev_rank, records DESC, check_id LIMIT :limit"""), p)).mappings().all()
    total = (await db.execute(text(f"SELECT count(*) FROM work_groups WHERE {' AND '.join(where)}"),
                              {k: v for k, v in p.items() if k != "limit"})).scalar()
    if sel.current:  # as /work/summary: built once any run read has its work list
        built = len(await _unbuilt(db, tenant, sel)) < len(sel.runs)
    else:
        built = await _built(db, sel.runs[0])
    sug = await _group_suggestions(db, tenant, rows)
    none = {"suggested_value": None, "suggestion_basis": None, "suggestion_share": None}
    return {"version_id": sel.vid, "built": built, "total": int(total or 0),
            "groups": [{**dict(r), "open": sum(int((r["statuses"] or {}).get(s, 0)) for s in OPEN),
                        "with_proposal": int(r["proposed"] or 0),
                        **sug.get((r["version_id"], r["module"], r["check_id"]), none)} for r in rows]}


async def _group_suggestions(db: AsyncSession, tenant: Tenant, rows) -> dict[tuple[str, str, str], dict]:
    """Per group (version_id, module, check_id) with a proposal: the value most of its records are proposed, from the
    same sources in the same order as one record (the rule's own fix for the record, else the rule's fix for its
    current value, else a pending cleaning proposal), the source most of those records got it from, and the share of
    the group's records that get it. Groups with no proposal are left out: nothing is invented."""
    keys = [(r["version_id"], r["module"], r["check_id"], int(r["records"] or 0)) for r in rows if (r["proposed"] or 0) > 0]
    if not keys:
        return {}
    p = {"t": str(tenant.id), "kv": [k[0] for k in keys], "km": [k[1] for k in keys], "kc": [k[2] for k in keys]}
    out = (await db.execute(text(f"""
        WITH g AS (SELECT * FROM unnest(CAST(:kv AS uuid[]), CAST(:km AS text[]), CAST(:kc AS text[]))
                                 AS g(version_id, module, check_id)),
             auto AS (SELECT DISTINCT ON (f.version_id, f.check_id, e->>'record_key')
                             f.version_id, f.check_id, e->>'record_key' AS record_key, e->>'proposed_value' AS value
                        FROM findings f JOIN g ON g.version_id = f.version_id AND g.check_id = f.check_id,
                             jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                       THEN f.record_fixes ELSE '[]'::jsonb END) e
                       WHERE e->>'proposed_value' IS NOT NULL),
             s AS (SELECT g.version_id, g.module, g.check_id,
                          COALESCE(a.value, vm.value, cl.value) AS value,
                          CASE WHEN a.value IS NOT NULL THEN 'rule' WHEN vm.value IS NOT NULL THEN 'value_map'
                               ELSE 'cleaning' END AS source
                     FROM g
                     JOIN findings f ON f.version_id = g.version_id AND f.check_id = g.check_id
                     JOIN finding_records fr ON fr.tenant_id = CAST(:t AS uuid) AND fr.version_id = g.version_id
                                            AND fr.check_id = g.check_id AND fr.module = g.module
                     LEFT JOIN auto a ON a.version_id = g.version_id AND a.check_id = g.check_id
                                     AND a.record_key = fr.record_key
                     CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(f.value_fix_map) = 'object' THEN
                                f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked'))
                                ->> 'suggested_value' END AS value) vm
                     LEFT JOIN LATERAL (SELECT COALESCE(cq.record_data_after ->> (f.details->>'field_checked'),
                                               cq.record_data_after ->> substring(f.details->>'field_checked' from '[^.]*$')) AS value
                                          FROM cleaning_queue cq
                                         WHERE a.value IS NULL AND vm.value IS NULL AND {CLEANING_VALUE_MATCH}
                                         ORDER BY cq.detected_at DESC LIMIT 1) cl ON true),
             n AS (SELECT version_id, module, check_id, value, count(*) AS n,
                          mode() WITHIN GROUP (ORDER BY source) AS basis
                     FROM s WHERE value IS NOT NULL GROUP BY version_id, module, check_id, value)
        SELECT DISTINCT ON (version_id, module, check_id) version_id::text AS version_id, module, check_id, value, n, basis
          FROM n ORDER BY version_id, module, check_id, n DESC, value"""), p)).fetchall()
    size = {(k[0], k[1], k[2]): k[3] for k in keys}
    res = {}
    for r in out:
        total = size.get((r.version_id, r.module, r.check_id)) or 0
        res[(r.version_id, r.module, r.check_id)] = {
            "suggested_value": r.value, "suggestion_basis": r.basis,
            "suggestion_share": round(min(1.0, int(r.n) / total), 4) if total else None}
    return res




async def _wave_filter(db: AsyncSession, tenant: Tenant, wave: Optional[uuid.UUID],
                       verdict: Optional[str]) -> tuple[list[str], dict, Optional[dict]]:
    """(where clauses over work_records ``w``, their parameters, the wave and objects as the screen names them) for
    the ``wave`` and ``verdict`` filters (F14). The verdict is the landscape's (GET /landscape, current state), so
    "the 3 no-go objects of Wave 1" here are the ones the landscape counts; 404 for an unknown wave."""
    if wave is None and verdict is None:
        return [], {}, None
    w = None
    if wave is not None:
        w = (await db.execute(text(
            "SELECT id::text AS id, name, modules, source_system_id::text AS source FROM migration_waves "
            "WHERE id = :w AND tenant_id = CAST(:t AS uuid)"), {"w": wave, "t": str(tenant.id)})).mappings().first()
        if w is None:
            raise HTTPException(status_code=404, detail="Wave not found.")
    mods = list(w["modules"] or []) if w else None
    v = verdict.replace("_", "-") if verdict else None
    p: dict = {}
    if v is None:  # the wave's objects, whatever their verdict
        assert w is not None and mods is not None  # no verdict, so a wave was given (else the early return)
        clauses = ["w.module = ANY(CAST(:wv_mods AS text[]))"]
        p["wv_mods"] = mods
        if w["source"]:
            clauses.append("w.scope = :wv_src")
            p["wv_src"] = w["source"]
        objects = [{"system_id": w["source"], "module": m} for m in mods]
    else:
        from api.routes.landscape import _landscape
        cells = (await _landscape("current", None, db, tenant))["cells"]
        pairs = sorted({(str(c["system_id"]), c["module"]) for c in cells if c.get("verdict") == v
                        and (mods is None or c["module"] in mods)
                        and (w is None or not w["source"] or str(c["system_id"]) == w["source"])})
        clauses = ["(w.scope, w.module) IN (SELECT * FROM unnest(CAST(:wv_s AS text[]), CAST(:wv_m AS text[])))"
                   if pairs else "FALSE"]
        p.update(wv_s=[a for a, _ in pairs], wv_m=[b for _, b in pairs])
        objects = [{"system_id": a, "module": b} for a, b in pairs]
    info = {"id": w["id"] if w else None, "name": w["name"] if w else None, "verdict": v, "objects": objects}
    return clauses, p, info


def _records_where(tenant: Tenant, sel: "_Rows | str", request: Request, module, check_id, severity, status, assigned,
                   proposed, q, due=None, part=None, system=None, batch_id=None,
                   policy: Optional[str] = None, dimension: Optional[str] = None, field: Optional[str] = None,
                   source: Optional[str] = None, min_confidence: Optional[float] = None) -> tuple[list[str], dict]:
    """``sel``: the rows read (one run or the current state), or one run's id. ``policy``: a policy pack id or
    ``pack:class`` (sap/policy_packs.yaml): the records failing a rule that evidences it."""
    if isinstance(sel, str):
        sel = _Rows(sel, None, None)
    p: dict = {"t": str(tenant.id)}
    where = ["w.tenant_id = :t", sel.where("w", p)]
    if module:
        where.append("w.module = :m")
        p["m"] = module
    if check_id:
        where.append("w.checks @> ARRAY[CAST(:c AS text)]")
        p["c"] = check_id
    if severity == "blocking":  # critical or high: what blocks SAP processes and the load
        where.append("w.sev_rank <= 1")
    elif severity:
        where.append("w.sev_rank = :sr")
        p["sr"] = SEVERITIES.index(severity)
    if system:
        where.append("w.scope = :sys")
        p["sys"] = system
    if batch_id:  # the records with an item in this fix batch, in any state of the batch
        where.append("EXISTS (SELECT 1 FROM remediation_items bi WHERE bi.tenant_id = w.tenant_id "
                     "AND bi.batch_id = CAST(:bid AS uuid) AND bi.scope = w.scope AND bi.module = w.module "
                     "AND bi.record_key = w.record_key AND bi.check_id = ANY(w.checks))")
        p["bid"] = str(batch_id)
    if status == "all":
        pass
    elif status == "open":
        where.append("w.status = ANY(:st)")
        p["st"] = list(OPEN)
    elif status:
        where.append("w.status = :st")
        p["st"] = status
    if assigned == "me":
        where.append("w.assigned_to = CAST(:a AS uuid)")
        p["a"] = current_user_id(request)
    elif assigned == "unassigned":
        where.append("w.assigned_to IS NULL")
    elif assigned:
        where.append("w.assigned_to = CAST(:a AS uuid)")
        p["a"] = assigned
    if proposed:
        where.append("w.proposed > 0")
    if policy:
        where.append("w.checks && CAST(:pol AS text[])")
        p["pol"] = _policy_rules(policy)
    if dimension or field:  # a record fails a rule of this dimension / on this field (any of its checks)
        cond = []
        if dimension:
            cond.append("g2.dimension = :dim")
            p["dim"] = dimension
        if field:
            cond.append("(upper(g2.field) = :fld OR upper(g2.field) LIKE '%.' || :fld)")
            p["fld"] = field.strip().upper()
        where.append("EXISTS (SELECT 1 FROM work_groups g2 WHERE g2.tenant_id = w.tenant_id AND g2.version_id = w.version_id "
                     f"AND g2.check_id = ANY(w.checks) AND {' AND '.join(cond)})")
    if source or min_confidence is not None:  # the record's suggestion (the one the row shows) by source / confidence
        where.append("w.proposed > 0")
        sg = _suggestion_sql(_AUTO_ANY)
        if source:
            where.append(f"{sg} ->> 'source' = :sg_src")
            p["sg_src"] = source
        if min_confidence is not None:
            where.append(f"COALESCE(({sg} ->> 'conf_num')::numeric, -1) >= :sg_min")
            p["sg_min"] = min_confidence
    if part:  # one part of the key, e.g. BUKRS=1000: the records of one company code, plant, sales org
        field, _, value = part.partition("=")
        if not field or not value or not field.replace("_", "").isalnum():
            raise HTTPException(status_code=422, detail="part must look like FIELD=VALUE, e.g. BUKRS=1000")
        where.append("w.record_key ~ :part")
        p["part"] = rf"(^|\|){field.upper()}=0*{re.escape(value.lstrip('0') or '0')}($|\|)"
    if due == "overdue":
        where.append("w.due_at < now()")
    elif due == "today":
        where.append("w.due_at < now() + interval '1 day'")
    elif due == "week":
        where.append("w.due_at < now() + interval '7 days'")
    if q:
        term = q.strip()
        if "=" in term:  # a key as the record shows it: LIFNR=0000100234
            where.append("w.record_key LIKE :qk")
            p["qk"] = term.replace("%", r"\%").replace("_", r"\_") + "%"
        else:  # a name, or a key value with or without its leading zeros
            where.append("(lower(w.name) LIKE :qn OR w.record_key ~ :qr)")
            p["qn"] = term.lower().replace("%", r"\%").replace("_", r"\_") + "%"
            p["qr"] = r"(^|\|)[A-Z0-9_]+=0*" + "".join("\\" + ch if not ch.isalnum() else ch for ch in term.lstrip("0")) + r"($|\|)"
    return where, p


def _policy_rules(policy: str) -> list[str]:
    """The rules evidencing a policy pack (``sox``) or one of its classes (``sox:vendor_bank``); 422 when unknown."""
    from api.services import policy_packs

    pack_id, _, class_id = policy.partition(":")
    pk = policy_packs.pack(pack_id)
    cls = next((c for c in pk["classes"] if c["id"] == class_id), None) if pk and class_id else None
    if pk is None or (class_id and cls is None):
        raise HTTPException(status_code=422, detail="policy must be a policy pack id or pack:class, e.g. sox:vendor_bank")
    return list(cls["rules"]) if cls else policy_packs.pack_rules(pk)


# The checks both runs evaluated in full: the ones the run compare (DIFF_SQL) counts, so "new" here is "new" there.
_COMPARABLE_SQL = """
    SELECT f2.check_id FROM findings f2
      JOIN findings f1 ON f1.version_id = CAST(:since AS uuid) AND f1.check_id = f2.check_id
     WHERE f2.version_id = CAST(:v AS uuid) AND f2.tenant_id = CAST(:t AS uuid) AND f1.tenant_id = f2.tenant_id
       AND f1.details->>'error' IS NULL AND f2.details->>'error' IS NULL
       AND NOT COALESCE((f1.details->>'failing_keys_truncated')::boolean, false)
       AND NOT COALESCE((f2.details->>'failing_keys_truncated')::boolean, false)
       AND (CAST(:m AS text) IS NULL OR f2.module = CAST(:m AS text))
"""


async def _since(db: AsyncSession, tenant: Tenant, sel: _Rows, since: Optional[uuid.UUID], module: Optional[str],
                 where: list[str], p: dict) -> None:
    """Narrow ``where`` to the records of the run that fail a check they did not fail in run ``since``.

    Read from ``finding_records`` of both runs, whose primary key (version_id, check_id, record_key) makes each probe
    an index lookup: the failing keys of the run's comparable checks, minus the baseline's. It never reads
    ``work_records`` beyond the rows the other filters leave, and never the findings' payloads."""
    if since is None:
        return
    if sel.current or not sel.vid:
        raise HTTPException(status_code=422, detail="since compares one run: pass version_id, not scope=current")
    known = (await db.execute(text("SELECT 1 FROM analysis_versions WHERE id = :s AND tenant_id = :t"),
                              {"s": since, "t": str(tenant.id)})).scalar()
    if not known:
        raise HTTPException(status_code=404, detail="Baseline run not found.")
    checks = list((await db.execute(text(_COMPARABLE_SQL), {"since": str(since), "v": sel.vid, "t": str(tenant.id),
                                                            "m": module})).scalars().all())
    if str(since) == sel.vid or not checks:
        where.append("FALSE")
        return
    where.append("""EXISTS (SELECT 1 FROM finding_records fr
                     WHERE fr.version_id = w.version_id AND fr.check_id = ANY(CAST(:since_checks AS text[]))
                       AND fr.record_key = w.record_key AND fr.module = w.module
                       AND NOT EXISTS (SELECT 1 FROM finding_records b WHERE b.version_id = CAST(:since AS uuid)
                                         AND b.check_id = fr.check_id AND b.record_key = fr.record_key))""")
    p.update(since=str(since), since_checks=checks)


@router.get("/records")
async def records(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$", description="blocking = critical or high"),
    status: Optional[str] = Query("open", pattern="^(open|all|to_fix|proposed|approved|awaiting_load|sent|not_an_issue|fixed)$"),
    assigned: Optional[str] = Query(None, description="'me', 'unassigned' or a user id"),
    proposed: Optional[bool] = None,
    due: Optional[str] = Query(None, pattern="^(overdue|today|week)$", description="SLA: past due, due within a day, or due within seven days"),
    part: Optional[str] = Query(None, max_length=200, description="a key part, FIELD=VALUE (BUKRS=1000)"),
    system: Optional[str] = Query(None, max_length=100, description="source system id, or 'upload'"),
    batch_id: Optional[uuid.UUID] = Query(None, description="only the records with an item in this fix batch, in any state"),
    policy: Optional[str] = Query(None, max_length=100, description="a policy pack or pack:class (sox:vendor_bank): "
                                                                    "records failing a rule that evidences it"),
    q: Optional[str] = Query(None, max_length=200),
    wave: Optional[uuid.UUID] = Query(None, description=_WAVE_DESC),
    verdict: Optional[str] = Query(None, pattern=_VERDICT_PATTERN, description=_VERDICT_DESC),
    after: Optional[str] = Query(None, description="cursor from the previous page"),
    limit: int = Query(PAGE, ge=1, le=500),
    sort: Optional[str] = Query(None, max_length=80, description="severity, age, value (value at risk), due and/or owner, comma "
                                                                 "separated, a leading minus for descending (-age: the oldest first, "
                                                                 "-value: the most at risk first); default severity"),
    since: Optional[uuid.UUID] = Query(None, description=_SINCE_DESC),
    dimension: Optional[str] = Query(None, max_length=60, description="only records failing a rule of this quality dimension"),
    field: Optional[str] = Query(None, max_length=120, description="only records failing a rule on this field (TABLE.FIELD or FIELD)"),
    source: Optional[str] = Query(None, pattern="^(rule|value_map|cleaning)$",
                                  description="only records whose suggestion comes from this source"),
    min_confidence: Optional[float] = Query(None, ge=0, le=1, description="only records whose suggestion has at least this "
                                                                          "confidence (0..1; high = 0.85, medium = 0.5)"),
    group_by: Optional[str] = Query(None, pattern="^(dimension|field|source|module|severity|check_id)$",
                                    description="also return groups: [{key, label, count}] of the filtered records"),
    advisory: Literal["only", "include", "exclude"] = Query("exclude", description=_ADVISORY_DESC + "; a record counts as "
                                                            "advisory when every rule it fails is"),
    scope: WorkScope = _SCOPE,
    as_of_run: Optional[uuid.UUID] = Query(None, description="time travel: the current state as it stood when this run "
                                                              "finished (each object at its newest run at or before "
                                                              "it); exclusive with version_id and scope"),
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    """Failing records of the run (or the current state), worst first unless ``sort`` says otherwise, a page at a time
    (keyset over the sort, then module and record key: no deep OFFSET at millions, and no page reorders the ones before
    it). Each record names the run it was found in (``version_id``): the run its decisions go to. ``as_of_run`` reads
    the ledger as it stood at that run: the failing records of every object at its newest run up to then (their work
    status is today's)."""
    await _rls(db, tenant)
    if as_of_run is not None:
        sel = await _as_of_rows(db, tenant, as_of_run, version_id, scope)
    else:
        sel = await _rows(db, tenant, version_id, scope)
    order = _parse_sort(sort)
    where, p = _records_where(tenant, sel, request, module, check_id, severity, status, assigned, proposed, q, due, part,
                              system, batch_id, policy, dimension, field, source, min_confidence)
    wclauses, wp, wave_info = await _wave_filter(db, tenant, wave, verdict)
    where += wclauses
    p.update(wp)
    adv = await _advisory(db, tenant)
    if clause := _advisory_where(advisory, adv, p, "w.checks", many=True):
        where.append(clause)
    await _since(db, tenant, sel, since, module, where, p)
    exprs = [_SORT_KEYS[k] for k in order]
    page_where = list(where)
    if after:
        values, mod, key = _uncursor(order, after)
        page_where.append(_after(order, exprs))
        p.update({f"as{i}": v for i, v in enumerate(values)}, am=mod, ak=key)
    rows = (await db.execute(text(f"""
        SELECT w.module, w.version_id::text AS version_id, w.record_key, w.name, w.issues, w.sev_rank, w.checks,
               w.proposed, w.status, w.due_at, w.assigned_to, u.email AS assignee_email, g.message AS top_message, g.field AS top_field,
               (w.checks <@ CAST(:adv_all AS text[])) AS advisory,
               {', '.join(f"{e} AS s{i}" for i, e in enumerate(exprs))}
          FROM work_records w
          {_FIRST_SEEN if any(k == "age" for k, _ in order) else ""}
          {_VALUE_JOIN if any(k == "value" for k, _ in order) else ""}
          LEFT JOIN users u ON u.id = w.assigned_to
          LEFT JOIN work_groups g ON g.version_id = w.version_id AND g.check_id = w.checks[1]
         WHERE {' AND '.join(page_where)}
         ORDER BY {', '.join(f"{e} {_SORT_DIR.get(k, 'ASC')}" for e, k in zip(exprs, order))}, w.module, w.record_key
         LIMIT :lim"""), {**p, "adv_all": adv, "lim": limit + 1})).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    extra = await _row_extras(db, tenant, rows)
    fields = await _row_fields(db, tenant, request, rows, {k: v["suggested_value"] for k, v in extra.items()})
    total = (await db.execute(text(f"SELECT count(*) FROM (SELECT 1 FROM work_records w WHERE {' AND '.join(where)} "
                                   f"LIMIT {COUNT_CAP + 1}) x"), p)).scalar() or 0
    suggestions = await _suggestions(db, tenant, rows, extra)
    groups = await _record_groups(db, group_by, where, p) if group_by else None
    return {
        "version_id": sel.vid, "total": min(total, COUNT_CAP), "total_capped": total > COUNT_CAP,
        **({"group_by": group_by, "groups": groups} if group_by else {}),
        "next": _cursor(order, rows[-1]) if more and rows else None,
        "wave": wave_info,  # with wave or verdict: the wave and the objects the filter kept, else None
        "cost_model": await cost_model_meta.for_tenant(db, tenant.id),  # what each value_at_risk is priced by
        "items": [{"module": r.module, "version_id": r.version_id, "record_key": r.record_key, "name": r.name, "issues": r.issues,
                   "severity": SEVERITIES[r.sev_rank] if r.sev_rank < 4 else "info", "checks": list(r.checks),
                   "proposed": r.proposed, "status": r.status, "advisory": bool(r.advisory and adv),
                   "due_at": r.due_at.isoformat() if r.due_at else None,
                   "assigned_to": str(r.assigned_to) if r.assigned_to else None, "assignee_email": r.assignee_email,
                   "top_message": r.top_message, "top_field": r.top_field,
                   **{k: v for k, v in extra.get((r.version_id, r.module, r.record_key),
                                                 {"first_seen_at": None, "suggested_value": None}).items()
                      if not k.startswith("_")},
                   **fields.get((r.version_id, r.module, r.record_key), _NO_FIELDS),
                   "suggestion": suggestions.get((r.version_id, r.module, r.record_key))}
                  for r in rows],
    }


_GROUP_SQL = {  # group_by -> (FROM tail after work_records w, key expression)
    "module": ("", "w.module"),
    "severity": ("", "w.sev_rank::text"),
    "check_id": ("CROSS JOIN LATERAL unnest(w.checks) AS k(v)", "k.v"),
    "dimension": ("CROSS JOIN LATERAL (SELECT DISTINCT g.dimension AS v FROM work_groups g WHERE g.tenant_id = w.tenant_id "
                  "AND g.version_id = w.version_id AND g.check_id = ANY(w.checks)) k", "k.v"),
    "field": ("CROSS JOIN LATERAL (SELECT DISTINCT g.field AS v FROM work_groups g WHERE g.tenant_id = w.tenant_id "
              "AND g.version_id = w.version_id AND g.check_id = ANY(w.checks)) k", "k.v"),
}


async def _record_groups(db: AsyncSession, group_by: str, where: list[str], p: dict) -> list[dict]:
    """[{key, label, count}] of the filtered records by ``group_by`` (a record counts once per key; records of a
    run with no such value are left out), biggest first, 200 at most."""
    if group_by == "source":
        frm, key, extra = "", _suggestion_sql(_AUTO_ANY) + " ->> 'source'", " AND w.proposed > 0"
    else:
        (frm, key), extra = _GROUP_SQL[group_by], ""
    rows = (await db.execute(text(f"""
        SELECT key, count(*) AS n FROM (SELECT {key} AS key FROM work_records w {frm}
                                         WHERE {' AND '.join(where)}{extra}) x
         WHERE key IS NOT NULL GROUP BY key ORDER BY n DESC, key LIMIT 200"""), p)).fetchall()
    out = []
    for r in rows:
        k = str(r.key)
        label = (module_label(k) if group_by == "module"
                 else SEVERITIES[int(k)] if group_by == "severity" and int(k) < 4
                 else "info" if group_by == "severity" else SOURCE_LABELS.get(k, k) if group_by == "source" else k)
        out.append({"key": SEVERITIES[int(k)] if group_by == "severity" and int(k) < 4 else k, "label": label, "count": int(r.n)})
    return out


SOURCE_LABELS = {"rule": "Rule fix", "value_map": "Value map", "cleaning": "Cleaning engine"}

# rule-fix confidence labels as a number, so min_confidence compares them with a cleaning proposal's own 0..1 value
# (high is the same 0.85 cut the record panel uses); a value-map suggestion carries none and never passes the filter
_CONF_NUM = "CASE a.conf WHEN 'high' THEN 0.85 WHEN 'medium' THEN 0.5 WHEN 'low' THEN 0.25 END"
_AUTO_PAGE = ("LEFT JOIN auto a ON a.version_id = w.version_id AND a.check_id = c.check_id "
              "AND a.record_key = w.record_key")
_AUTO_ANY = """LEFT JOIN LATERAL (SELECT e->>'proposed_value' AS value, e->>'confidence' AS conf, e->>'fix_instruction' AS why
                                  FROM jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                                 THEN f.record_fixes ELSE '[]'::jsonb END) e
                                 WHERE e->>'record_key' = w.record_key AND e->>'proposed_value' IS NOT NULL LIMIT 1) a ON true"""


def _suggestion_sql(auto_join: str) -> str:
    """SQL (over work_records ``w``) for the one suggestion of a record: the first of its checks, in check order, that
    has a value: the rule's own fix for the record, else the rule's fix for its current value, else a pending
    cleaning proposal. A jsonb {value, source, confidence, conf_num, why, check_id, field}, null when none."""
    return f"""(SELECT jsonb_build_object('value', x.value, 'source', x.source, 'confidence', x.conf, 'conf_num', x.conf_num,
                                         'why', x.why, 'check_id', c.check_id, 'field', f.details->>'field_checked')
   FROM unnest(w.checks) WITH ORDINALITY c(check_id, n)
   JOIN findings f ON f.version_id = w.version_id AND f.check_id = c.check_id
   LEFT JOIN finding_records fr ON fr.version_id = w.version_id AND fr.check_id = c.check_id
                               AND fr.module = w.module AND fr.record_key = w.record_key
   {auto_join}
   LEFT JOIN LATERAL (SELECT COALESCE(cq.record_data_after ->> (f.details->>'field_checked'),
                                      cq.record_data_after ->> substring(f.details->>'field_checked' from '[^.]*$')) AS value,
                             (CASE WHEN cq.confidence > 1 THEN cq.confidence / 100.0 ELSE cq.confidence END) AS conf_n
                        FROM cleaning_queue cq
                       WHERE {CLEANING_VALUE_MATCH} ORDER BY cq.detected_at DESC LIMIT 1) cl ON true
   CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(f.value_fix_map) = 'object'
                                   THEN f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked')) END AS vm) v
   CROSS JOIN LATERAL (SELECT
        CASE WHEN a.value IS NOT NULL THEN a.value WHEN v.vm->>'suggested_value' IS NOT NULL THEN v.vm->>'suggested_value'
             ELSE cl.value END AS value,
        CASE WHEN a.value IS NOT NULL THEN 'rule' WHEN v.vm->>'suggested_value' IS NOT NULL THEN 'value_map'
             ELSE 'cleaning' END AS source,
        CASE WHEN a.value IS NOT NULL THEN a.conf WHEN v.vm->>'suggested_value' IS NOT NULL THEN NULL
             WHEN cl.value IS NULL THEN NULL WHEN cl.conf_n >= 0.85 THEN 'high' ELSE 'medium' END AS conf,
        CASE WHEN a.value IS NOT NULL THEN {_CONF_NUM} WHEN v.vm->>'suggested_value' IS NOT NULL THEN NULL
             ELSE cl.conf_n END AS conf_num,
        CASE WHEN a.value IS NOT NULL THEN a.why WHEN v.vm->>'suggested_value' IS NOT NULL THEN v.vm->>'fix_instruction'
             ELSE 'Proposed by the cleaning engine' END AS why) x
  WHERE x.value IS NOT NULL
  ORDER BY c.n LIMIT 1)"""


async def _row_extras(db: AsyncSession, tenant: Tenant, rows) -> dict[tuple[str, str, str], dict]:
    """Per row of one page, keyed (version_id, module, record_key): when the oldest of its failing issues was first seen (the
    record's age) and the first suggested value of its checks in check order (the rule's own fix for the record,
    else the rule's fix for its current value: the values ``proposed`` counts), with where it came from (``_sg``,
    see _suggestion_sql). Read for the page only."""
    if not rows:
        return {}
    keys = {"t": str(tenant.id), "kv": [r.version_id for r in rows], "km": [r.module for r in rows],
            "kk": [r.record_key for r in rows]}
    out = (await db.execute(text("""
        WITH k AS (SELECT * FROM unnest(CAST(:kv AS uuid[]), CAST(:km AS text[]), CAST(:kk AS text[]))
                                 AS k(version_id, module, record_key)),
             pw AS (SELECT w.* FROM work_records w JOIN k USING (version_id, module, record_key)),
             auto AS (SELECT f.version_id, f.check_id, e->>'record_key' AS record_key, e->>'proposed_value' AS value,
                             e->>'confidence' AS conf, e->>'fix_instruction' AS why
                        FROM findings f, jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                                   THEN f.record_fixes ELSE '[]'::jsonb END) e
                       WHERE (f.version_id, f.check_id) IN (SELECT version_id, unnest(checks) FROM pw WHERE proposed > 0)
                         AND e->>'proposed_value' IS NOT NULL AND e->>'record_key' = ANY(CAST(:kk AS text[])))
        SELECT w.version_id::text AS version_id, w.module, w.record_key, w.scope,
               (SELECT min(ri.first_seen_at) FROM record_issues ri
                 WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.scope = w.scope AND ri.record_key = w.record_key
                   AND ri.check_id = ANY(w.checks)) AS first_seen_at,
               (SELECT max(ri.snoozed_until) FROM record_issues ri
                 WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.scope = w.scope AND ri.record_key = w.record_key
                   AND ri.check_id = ANY(w.checks) AND ri.snoozed_until > now()) AS held_until,
               CASE WHEN w.proposed > 0 THEN """ + _suggestion_sql(_AUTO_PAGE) + """ END AS sg
          FROM pw w"""), keys)).fetchall()
    return {(r.version_id, r.module, r.record_key): {
        "first_seen_at": r.first_seen_at.isoformat() if r.first_seen_at else None,
        "held_until": r.held_until.isoformat() if r.held_until else None,
        "suggested_value": r.sg["value"] if r.sg else None, "_sg": r.sg, "_scope": r.scope} for r in out}


async def _suggestions(db: AsyncSession, tenant: Tenant, rows, extra: dict) -> dict[tuple[str, str, str], Optional[dict]]:
    """The ``suggestion`` {value, source, confidence, why, safety} of each row of a page, None where the row has none.
    ``safety`` is ddic_value_check's verdict on the value for the field (safe, reject or unknown, with its reasons)
    against the row's SAP system; None when the check names no field."""
    from api.routes.cleaning import resolve_field
    from api.services import ddic_value_check as dvc
    from sap.ddic import dictionary_for_system
    ctx: dict = {}
    out: dict[tuple[str, str, str], Optional[dict]] = {}
    for r in rows:
        key = (r.version_id, r.module, r.record_key)
        x = extra.get(key) or {}
        sg = x.get("_sg")
        if not sg:
            out[key] = None
            continue
        safety = None
        q = resolve_field(sg["field"], sg["field"], sg["check_id"], r.module) if sg.get("field") else None
        if q:
            scope = x.get("_scope")
            if scope not in ctx:
                _s, st, live = await dvc.load_live(db, str(tenant.id), scope)
                ctx[scope] = (dictionary_for_system(st), live, dvc.baseline_values(st))
            d, live, base = ctx[scope]
            ev = dvc.check_value(d, q, sg["value"], live, base)
            safety = {"verdict": ev["verdict"], "reasons": ev["reasons"], "source": ev.get("source")}
        out[key] = {"value": sg["value"], "source": sg["source"], "confidence": sg.get("confidence"),
                    "why": sg.get("why"), "safety": safety}
    return out


async def _sap_options(db: AsyncSession, tenant: Tenant, check, module: str, ctx: dict, with_source: bool = False):
    """When the rule lists no values: the values SAP accepts for the failing field (its domain's fixed values, else its
    check table from the system's live snapshot, else the SAP baseline), read once per scope. None when unknown.
    ``with_source`` returns (values, source) with source as ddic_value_check.options_source gives it."""
    if with_source:
        values = await _sap_options(db, tenant, check, module, ctx)
        if values is None:
            return None, None
        from api.routes.cleaning import resolve_field
        from api.services import ddic_value_check as dvc
        d, live, base = ctx[check["scope"]]
        q = resolve_field(check["field"], check["field"], check["check_id"], module)
        return values, (dvc.options_source(d, q, live, base) if q else None)
    from api.routes.cleaning import resolve_field
    from api.services import ddic_value_check as dvc
    from sap.ddic import dictionary_for_system
    q = resolve_field(check["field"], check["field"], check["check_id"], module)
    if not q:
        return None
    scope = check["scope"]
    if scope not in ctx:
        try:
            _s, st, live = await dvc.load_live(db, str(tenant.id), scope)
            ctx[scope] = (dictionary_for_system(st), live, dvc.baseline_values(st))
        except Exception:  # a missing system design only loses the pick list, never the grid or the export
            logger.warning("no SAP value list for scope %s", scope, exc_info=True)
            ctx[scope] = None
    if ctx[scope] is None:
        return None
    d, live, base = ctx[scope]
    try:
        return dvc.field_options(d, q, live, base)
    except Exception:
        logger.warning("no SAP value list for %s", q, exc_info=True)
        return None


def _field_value(check) -> Optional[str]:
    """A failing check's field value in the record: stored under TABLE.FIELD or the bare field name."""
    if not check:
        return None
    fv = check["field_values"] or {}
    field = check["field"]
    value = fv[field] if field in fv else fv.get(field.rpartition(".")[2])
    return None if value is None else str(value)


_NO_FIELDS = {"value_at_risk": None, "current_value": None, "current_label": None, "suggested_label": None, "field_description": None, "possible_values": None,
              "possible_values_total": None, "new_value": None, "resolution": None, "batch_id": None, "batch_name": None,
              "resolution_note": None, "resolved_by": None, "resolved_at": None}


def _meaning(value: Optional[str], allowed: Optional[list[dict]]) -> Optional[str]:
    """What a value means in the rule's value list (EA: "each"), None when the list does not say."""
    return next((a["label"] for a in allowed or [] if value is not None and a["value"] == str(value) and a["label"]), None)


async def _row_fields(db: AsyncSession, tenant: Tenant, request: Request, rows,
                      suggested: Optional[dict] = None) -> dict[tuple[str, str, str], dict]:
    """The readable fields of one page of rows, keyed (version_id, module, record_key), from one batched read of the
    page's failing checks (no query per row): the value at risk (each check's cost at risk shared over the records it
    fails on, summed, as the per-object export attributes it; None when no check is priced), the first failing field's
    current value, description and the rule's possible values (api/services/fix_sheet.py, as the fix sheet writes
    them), the meaning of the current and the suggested value where the rule's value list gives one (current_label,
    suggested_label: "each" for EA; None otherwise, never invented), the value waiting in the user's draft batch for a
    proposed record, and the sign-off's resolution."""
    if not rows:
        return {}
    from api.services import fix_sheet as fs
    suggested = suggested or {}

    keys = {"t": str(tenant.id), "kv": [r.version_id for r in rows], "km": [r.module for r in rows],
            "kk": [r.record_key for r in rows]}
    checks = (await db.execute(text("""
        WITH k AS (SELECT * FROM unnest(CAST(:kv AS uuid[]), CAST(:km AS text[]), CAST(:kk AS text[]))
                                 AS k(version_id, module, record_key))
        SELECT w.version_id::text AS version_id, w.module, w.record_key, w.scope, c.check_id,
               f.details->>'field_checked' AS field, fr.field_values, f.module AS rule_module,
               COALESCE(NULLIF(f.rule_context->'valid_values_with_labels', 'null'::jsonb),
                        NULLIF(f.rule_context->'valid_values', 'null'::jsonb)) AS valid_values,
               f.affected_count, f.cost_at_risk
          FROM work_records w JOIN k USING (version_id, module, record_key)
          CROSS JOIN LATERAL unnest(w.checks) WITH ORDINALITY c(check_id, n)
          JOIN findings f ON f.tenant_id = w.tenant_id AND f.version_id = w.version_id AND f.check_id = c.check_id
          LEFT JOIN finding_records fr ON fr.version_id = w.version_id AND fr.check_id = c.check_id
                                      AND fr.module = w.module AND fr.record_key = w.record_key
         WHERE w.tenant_id = CAST(:t AS uuid)
         ORDER BY w.version_id, w.module, w.record_key, c.n"""), keys)).mappings().all()
    by_row: dict[tuple[str, str, str], list] = {}
    for c in checks:
        by_row.setdefault((c["version_id"], c["module"], c["record_key"]), []).append(c)

    uid = current_user_id(request)
    drafts: dict[tuple[str, str, str], str] = {}
    proposed = [r for r in rows if r.status == "proposed"]
    if proposed and uid:
        for d in (await db.execute(text("""
            SELECT DISTINCT ON (w.version_id, w.module, w.record_key) w.version_id::text AS version_id, w.module,
                   w.record_key, i.proposed_value
              FROM work_records w
              JOIN remediation_items i ON i.tenant_id = w.tenant_id AND i.scope = w.scope AND i.module = w.module
                                      AND i.record_key = w.record_key AND i.check_id = ANY(w.checks)
              JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
             WHERE w.tenant_id = CAST(:t AS uuid) AND b.status = 'draft' AND b.created_by = CAST(:u AS uuid)
               AND i.proposed_value IS NOT NULL
               AND (w.version_id, w.module, w.record_key) IN (SELECT * FROM unnest(CAST(:kv AS uuid[]),
                       CAST(:km AS text[]), CAST(:kk AS text[])))
             ORDER BY w.version_id, w.module, w.record_key, i.updated_at DESC"""), {**keys, "u": uid})).mappings().all():
            drafts[(d["version_id"], d["module"], d["record_key"])] = d["proposed_value"]
    resolutions: dict[tuple[str, str, str], dict] = {}
    signed = [r for r in rows if r.status == "not_an_issue"]
    if signed:
        for d in (await db.execute(text("""
            SELECT DISTINCT ON (w.version_id, w.module, w.record_key) w.version_id::text AS version_id, w.module,
                   w.record_key, ri.resolution, ri.resolved_at, e.note, COALESCE(NULLIF(u.name, ''), e.user_label) AS by
              FROM work_records w
              JOIN record_issues ri ON ri.tenant_id = w.tenant_id AND ri.scope = w.scope AND ri.record_key = w.record_key
                                   AND ri.check_id = ANY(w.checks) AND ri.resolution IN ('false_positive', 'accepted_risk')
              LEFT JOIN LATERAL (SELECT ev.note, ev.user_id, ev.user_label FROM record_issue_events ev
                                  WHERE ev.issue_id = ri.id AND ev.tenant_id = ri.tenant_id AND ev.action = 'status'
                                    AND ev.to_value = 'accepted' ORDER BY ev.created_at DESC LIMIT 1) e ON true
              LEFT JOIN users u ON u.id = e.user_id AND u.tenant_id = ri.tenant_id
             WHERE w.tenant_id = CAST(:t AS uuid) AND w.status = 'not_an_issue'
               AND (w.version_id, w.module, w.record_key) IN (SELECT * FROM unnest(CAST(:kv AS uuid[]),
                       CAST(:km AS text[]), CAST(:kk AS text[])))
             ORDER BY w.version_id, w.module, w.record_key, ri.updated_at DESC NULLS LAST"""), keys)).mappings().all():
            resolutions[(d["version_id"], d["module"], d["record_key"])] = dict(d)

    # the fix batch a record's proposed value sits in: one read of the page, the item changed last
    batches: dict[tuple[str, str, str], dict] = {}
    for d in (await db.execute(text("""
        SELECT DISTINCT ON (w.version_id, w.module, w.record_key) w.version_id::text AS version_id, w.module, w.record_key,
               b.id::text AS batch_id, b.name AS batch_name
          FROM work_records w
          JOIN remediation_items i ON i.tenant_id = w.tenant_id AND i.scope = w.scope AND i.module = w.module
                                  AND i.record_key = w.record_key AND i.check_id = ANY(w.checks)
          JOIN remediation_batches b ON b.id = i.batch_id AND b.tenant_id = i.tenant_id
         WHERE w.tenant_id = CAST(:t AS uuid)
           AND (w.version_id, w.module, w.record_key) IN (SELECT * FROM unnest(CAST(:kv AS uuid[]),
                   CAST(:km AS text[]), CAST(:kk AS text[])))
         ORDER BY w.version_id, w.module, w.record_key, (i.proposed_value IS NOT NULL) DESC, i.updated_at DESC, b.id"""), keys)).mappings().all():
        batches[(d["version_id"], d["module"], d["record_key"])] = dict(d)

    sap_ctx: dict = {}
    out: dict[tuple[str, str, str], dict] = {}
    for r in rows:
        key = (r.version_id, r.module, r.record_key)
        mine = by_row.get(key, [])
        sign = resolutions.get(key) if r.status == "not_an_issue" else None
        priced = [float(c["cost_at_risk"]) / c["affected_count"] for c in mine
                  if c["cost_at_risk"] is not None and (c["affected_count"] or 0) > 0]
        first = next((c for c in mine if c["field"]), None)  # the only failing field, else the first in check order
        allowed = _allowed_values(first["valid_values"], first["rule_module"], first["check_id"], limit=None) if first else None
        if first and not allowed:
            allowed = await _sap_options(db, tenant, first, r.module, sap_ctx)
        out[key] = {
            "value_at_risk": round(sum(priced), 2) if priced else None,
            "current_value": _field_value(first),
            "current_label": _meaning(_field_value(first), allowed),
            "suggested_label": _meaning(suggested.get(key), allowed),
            "field_description": fs.field_label(first["field"]) if first else None,
            "possible_values": allowed[:fs.OPTIONS_SHOWN] if allowed else None,
            "possible_values_total": len(allowed) if allowed else None,
            "new_value": drafts.get(key) if r.status == "proposed" else None,
            "resolution": sign["resolution"] if sign else None,
            "batch_id": batches[key]["batch_id"] if key in batches else None,
            "batch_name": batches[key]["batch_name"] if key in batches else None,
            "resolution_note": sign["note"] if sign else None,
            "resolved_by": sign["by"] if sign else None,
            "resolved_at": sign["resolved_at"].isoformat() if sign and sign["resolved_at"] else None,
        }
    return out


@router.get("/search")
async def search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200),
    version_id: Optional[uuid.UUID] = None,
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view")),
):
    """A failing record by key or name across every object of the run or the current state (the top bar's search)."""
    await _rls(db, tenant)
    sel = await _rows(db, tenant, version_id, scope)
    where, p = _records_where(tenant, sel, request, None, None, None, None, None, None, q)
    rows = (await db.execute(text(f"""
        SELECT w.module, w.version_id::text AS version_id, w.record_key, w.name, w.issues, w.sev_rank, w.status
          FROM work_records w
         WHERE {' AND '.join(where)} ORDER BY w.sev_rank, w.module, w.record_key LIMIT 20"""), p)).fetchall()
    return {"version_id": sel.vid, "items": [{"module": r.module, "version_id": r.version_id,
                                              "record_key": r.record_key, "name": r.name,
                                          "issues": r.issues, "status": r.status,
                                          "severity": SEVERITIES[r.sev_rank] if r.sev_rank < 4 else "info"}
                                         for r in rows]}


async def _cleaning_rows(db: AsyncSession, p: dict) -> list:
    """The record's open cleaning-engine proposals (p: t, m, k)."""
    return (await db.execute(text("""
        SELECT record_data_after, confidence, check_id, field FROM cleaning_queue
         WHERE tenant_id = :t AND object_type = :m AND record_key = :k AND status IN ('detected', 'pending', 'approved')
           AND record_data_after IS NOT NULL AND record_data_after <> '{}'::jsonb
           AND COALESCE(NULLIF(merge_preview, 'null'::jsonb), '{}'::jsonb) = '{}'::jsonb  -- duplicate proposals are not values
         ORDER BY detected_at DESC LIMIT 5"""), p)).mappings().all()


def _cleaning_value(cleaning: list, field: Optional[str], check_id: str) -> Optional[tuple[str, str]]:
    """(value, confidence) a cleaning proposal gives ``field`` for this check, the record panel's and decide's one
    rule: the full TABLE.FIELD or the bare field, from a proposal for this check or for none."""
    bare = field.split(".")[-1] if field else None
    for c in cleaning:
        after = c["record_data_after"] or {}
        hit = after.get(field) if field in after else after.get(bare) if bare else None
        if hit is not None and c["check_id"] in (None, check_id):
            conf = float(c["confidence"] or 0)
            return str(hit), "high" if conf >= 85 or 0.85 <= conf <= 1 else "medium"
    return None


def _value_fix(vfm: Optional[dict], current: Optional[str]) -> Optional[dict]:
    if not vfm or current is None:
        return None
    hit = vfm.get(current)
    return hit if isinstance(hit, dict) else None


@router.get("/records/{module}/{record_key:path}")
async def record(
    module: str,
    record_key: str,
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("view", scope=scope_from_path)),
):
    """One record: every check it fails in the run, the field, its current value, the suggested value and
    where it comes from, the issue's status and history, and what the user may do."""
    await _rls(db, tenant)
    vid, scope = await _run(db, tenant, version_id)
    p = {"t": str(tenant.id), "v": vid, "m": module, "k": record_key, "scope": scope}
    head = (await db.execute(text("""
        SELECT w.name, w.issues, w.sev_rank, w.status, w.assigned_to, u.email AS assignee_email
          FROM work_records w LEFT JOIN users u ON u.id = w.assigned_to
         WHERE w.tenant_id = :t AND w.version_id = CAST(:v AS uuid) AND w.module = :m AND w.record_key = :k"""),
        p)).fetchone()
    rows = (await db.execute(text("""
        SELECT fr.check_id, fr.field_values, fr.grain, fr.context, f.severity, f.dimension, f.details->>'message' AS message,
               f.details->>'field_checked' AS field, f.remediation_text, f.value_fix_map,
               f.rule_context->>'why_it_matters' AS why, f.rule_context->>'sap_impact' AS impact,
               (SELECT e FROM jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array' THEN f.record_fixes ELSE '[]'::jsonb END) e
                 WHERE e->>'record_key' = fr.record_key LIMIT 1) AS record_fix,
               ri.id AS issue_id, ri.status AS issue_status, ri.resolution, ri.steward_verdict, ri.first_seen_at,
               ri.reopened_count, ri.due_at, ri.sla_state,
               f.affected_count, f.total_count, f.pass_rate, f.cost_at_risk, f.module AS rule_module,
               f.rule_context->'valid_values_with_labels' AS valid_values, f.rule_context->>'rule_authority' AS authority,
               (SELECT g.records FROM work_groups g WHERE g.version_id = fr.version_id AND g.check_id = fr.check_id)
                 AS group_records,
               rem.batch_id, rem.batch_status, rem.batch_name, rem.proposed_value AS decided_value,
               rem.proposal_source AS decided_source, rem.updated_at AS decided_at, rem.recon_status
          FROM finding_records fr
          JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
          LEFT JOIN record_issues ri ON ri.tenant_id = fr.tenant_id AND ri.scope = :scope
                                    AND ri.check_id = fr.check_id AND ri.record_key = fr.record_key
          LEFT JOIN LATERAL (
                SELECT i.batch_id, b.status AS batch_status, b.name AS batch_name, i.proposed_value,
                       i.proposal_source, i.updated_at, i.recon_status
                  FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id
                 WHERE i.tenant_id = fr.tenant_id AND i.scope = :scope AND i.check_id = fr.check_id
                   AND i.record_key = fr.record_key
                 ORDER BY i.updated_at DESC LIMIT 1) rem ON true
         WHERE fr.version_id = CAST(:v AS uuid) AND fr.module = :m AND fr.record_key = :k
         ORDER BY CASE f.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                  fr.check_id"""), p)).mappings().all()
    if not rows:
        from api.services.not_found import record_known, require_object, unknown_record

        await require_object(db, tenant.id, module)
        if not await record_known(db, tenant.id, module, record_key):
            raise unknown_record(module, record_key)
        raise HTTPException(status_code=404, detail="This record does not fail any check in this run.")
    cleaning = await _cleaning_rows(db, p)

    rule_rows = await _tenant_rules(db, tenant, module, sorted({r["check_id"] for r in rows}))
    values: dict = {}
    issues = []
    described: dict[str, str] = {}  # TABLE.FIELD -> the field's description
    context: dict = {}  # the record's context codes (checks/record_context.py), same on every row
    for r in rows:
        context.update(r["context"] if isinstance(r["context"], dict) else {})
        fv = r["field_values"] or {}
        for name in [*fv, r["field"]]:
            if name:
                full = name if "." in name else f"{r['grain']}.{name}" if r["grain"] else name
                described.setdefault(full, fs_field_label(full))
        values.update({k: v for k, v in fv.items() if k not in values})
        field = r["field"]
        current = fv.get(field) if field else None
        current = None if current is None else str(current)
        rf = r["record_fix"] or {}
        vf = _value_fix(r["value_fix_map"], current)
        suggestion = None
        if rf.get("proposed_value") is not None:
            suggestion = {"value": rf["proposed_value"], "source": "rule", "confidence": rf.get("confidence"),
                          "why": rf.get("fix_instruction")}
        elif vf and vf.get("suggested_value") is not None:
            suggestion = {"value": vf["suggested_value"], "source": "value_map", "confidence": None,
                          "why": vf.get("fix_instruction")}
        elif (hit := _cleaning_value(cleaning, field, r["check_id"])) is not None:
            suggestion = {"value": hit[0], "source": "cleaning", "confidence": hit[1],
                          "why": "Proposed by the cleaning engine"}
        status = ("fixed" if r["issue_status"] == "resolved" else "not_an_issue" if r["issue_status"] == "accepted"
                  else "to_fix" if r["recon_status"] == "still_failing"
                  else "sent" if r["batch_status"] == "exported"
                  else "awaiting_load" if r["batch_status"] == "awaiting_load" else "approved" if r["batch_status"] == "approved"
                  else "proposed" if r["batch_status"] == "draft" and r["decided_value"] is not None else "to_fix")
        failing = r["group_records"] if r["group_records"] is not None else (r["affected_count"] or 0)
        population = r["total_count"] or None
        issues.append({
            "rule": _rule_meta(r, rule_rows.get(r["check_id"])),
            "others_failing": max(int(failing) - 1, 0),
            "failing": int(failing), "population": population,
            "pass_rate": _pass_rate(r["pass_rate"], failing, population),
            "allowed_values": _allowed_values(r["valid_values"], r["rule_module"], r["check_id"]),
            "check_id": r["check_id"], "severity": r["severity"], "dimension": r["dimension"],
            "message": r["message"] or r["check_id"], "field": field, "current_value": current,
            "instruction": (rf.get("fix_instruction") or (vf or {}).get("fix_instruction") or r["remediation_text"]
                            or _sheet_detail({"check_id": r["check_id"], "current_value": current})["how_to_fix"]),
            "why_it_matters": r["why"] or _rule_yaml(r["check_id"]).get("why_it_matters"),
            "sap_impact": r["impact"] or _rule_yaml(r["check_id"]).get("sap_impact"),
            "suggestion": suggestion, "status": status,
            "issue_id": str(r["issue_id"]) if r["issue_id"] else None, "resolution": r["resolution"],
            "first_seen_at": r["first_seen_at"].isoformat() if r["first_seen_at"] else None,
            "reopened_count": r["reopened_count"] or 0,
            "due_at": r["due_at"].isoformat() if r["due_at"] else None, "sla_state": r["sla_state"],
            "decision": None if r["batch_id"] is None else {
                "batch_id": str(r["batch_id"]), "batch_status": r["batch_status"], "batch_name": r["batch_name"],
                "value": r["decided_value"], "source": r["decided_source"], "still_failing": r["recon_status"] == "still_failing",
                "at": r["decided_at"].isoformat() if r["decided_at"] else None},
        })
    events = []
    ids = [i["issue_id"] for i in issues if i["issue_id"]]
    if ids:
        events = [dict(e) for e in (await db.execute(text("""
            SELECT e.action, e.from_value, e.to_value, e.note, e.user_label, e.created_at, ri.check_id
              FROM record_issue_events e JOIN record_issues ri ON ri.id = e.issue_id
             WHERE e.issue_id = ANY(CAST(:ids AS uuid[])) ORDER BY e.created_at DESC LIMIT 50"""),
            {"ids": ids})).mappings().all()]
        for e in events:
            e["created_at"] = e["created_at"].isoformat() if e["created_at"] else None
    role = _perm
    return {
        "version_id": vid, "module": module, "record_key": record_key,
        "name": head.name if head else None,
        "status": head.status if head else issues[0]["status"],
        "assigned_to": str(head.assigned_to) if head and head.assigned_to else None,
        "assignee_email": head.assignee_email if head else None,
        "values": {k: (None if v is None else str(v)) for k, v in values.items()},
        "field_descriptions": described,
        # codes that say which country, company and pay scale the record sits in, so the fix can be picked right
        "context": [{"field": k, "label": fs_field_label(k), "value": str(v)} for k, v in context.items() if v not in (None, "")],
        "country": _record_context(context)[1],
        "issues": issues, "events": events,
        "other_runs": await _previous_run(db, tenant, vid, scope, module, record_key, [i["check_id"] for i in issues]),
        **(await _mdm_links(db, tenant, module, record_key)),
        "currency": await _currency(db, tenant) if any(i["rule"]["cost_at_risk"] is not None for i in issues) else None,
        # the tenant's own cost model or the shipped defaults: default-priced money is an estimate
        "cost_model": await cost_model_meta.for_tenant(db, tenant.id),
        "can": {k: await _allowed(db, tenant, request, role, a)
                for k, a in (("fix", "apply"), ("sign_off", "approve"), ("assign", "assign"), ("comment", "analyse"))},
    }


MAX_ALLOWED = 60


def fs_field_label(field: str) -> str:
    from api.services.fix_sheet import field_label
    return field_label(field) or field


def _pass_rate(stored, failing, population) -> Optional[float]:
    """The check's pass rate in the run, in percent (0 to 100): from the counts, else the stored one."""
    if population:
        return round(max(population - failing, 0) * 100 / population, 1)
    return None if stored is None else round(float(stored), 1)


async def _tenant_rules(db: AsyncSession, tenant: Tenant, module: str, checks: list[str]) -> dict[str, dict]:
    """check id -> the tenant's rules row (id, name) for it: the rule library page opens /rules/<id>."""
    if not checks:
        return {}
    rows = (await db.execute(text("""
        SELECT DISTINCT ON (split_part(name, ':', 1)) split_part(name, ':', 1) AS check_id, id, name FROM rules
         WHERE tenant_id = :t AND module = :m AND split_part(name, ':', 1) = ANY(:c)
         ORDER BY split_part(name, ':', 1), updated_at DESC NULLS LAST"""),
        {"t": str(tenant.id), "m": module, "c": checks})).mappings().all()
    return {r["check_id"]: {"id": str(r["id"]), "name": r["name"]} for r in rows}


def _shipped_rule(module: Optional[str], check_id: str) -> dict:
    from api.services.rule_coverage import shipped
    return shipped().get((check_id, module or ""), {}) or {}


def _rule_meta(r, row: Optional[dict]) -> dict:
    """The rule behind an issue: its library id and name, dimension, authority and the money it puts at risk."""
    y = _shipped_rule(r["rule_module"], r["check_id"])
    name = row["name"].split(":", 1)[1].strip() if row and ":" in row["name"] else (row or {}).get("name")
    failing = r["group_records"] if r["group_records"] is not None else (r["affected_count"] or 0)
    cost = float(r["cost_at_risk"]) if r["cost_at_risk"] is not None else None
    return {
        "id": row["id"] if row else None,
        "name": name or y.get("label") or y.get("message"),
        "dimension": r["dimension"] or y.get("dimension"),
        "authority": r["authority"] or y.get("rule_authority"),
        "cost_at_risk": cost,
        "cost_per_record": round(cost / failing, 2) if cost is not None and failing else None,
    }


def _allowed_values(stored, module: Optional[str], check_id: str, limit: Optional[int] = MAX_ALLOWED) -> Optional[list[dict]]:
    """The values the rule accepts, with their meaning where the rule gives one; None for a rule without a list.
    ``limit`` caps the list (None: every value)."""
    src = stored if isinstance(stored, (dict, list)) and stored else None
    if src is None:
        y = _shipped_rule(module, check_id)
        src = y.get("valid_values_with_labels") or y.get("allowed_values") or y.get("domain_values")
    if isinstance(src, dict):
        out = [{"value": str(k), "label": None if v is None else str(v)} for k, v in src.items()]
    elif isinstance(src, (list, tuple)):
        out = [{"value": "" if v is None else str(v), "label": None} for v in src]
    else:
        return None
    return (out if limit is None else out[:limit]) or None


async def _previous_run(db: AsyncSession, tenant: Tenant, vid: str, scope: str, module: str, record_key: str,
                        checks_now: list[str]) -> Optional[dict]:
    """The record in the system's previous kept run (one with a work list): its issues then against now."""
    prev = (await db.execute(text("""
        SELECT av.id::text AS version_id, av.run_at FROM analysis_versions av
         WHERE av.tenant_id = :t AND av.id <> CAST(:v AS uuid)
           AND av.run_at < (SELECT run_at FROM analysis_versions WHERE id = CAST(:v AS uuid))
           AND EXISTS (SELECT 1 FROM work_records w WHERE w.tenant_id = :t AND w.version_id = av.id AND w.scope = :scope)
         ORDER BY av.run_at DESC LIMIT 1"""), {"t": str(tenant.id), "v": vid, "scope": scope})).mappings().first()
    if not prev:
        return None
    then = (await db.execute(text("""
        SELECT issues, checks, status FROM work_records
         WHERE tenant_id = :t AND version_id = CAST(:v AS uuid) AND module = :m AND record_key = :k"""),
        {"t": str(tenant.id), "v": prev["version_id"], "m": module, "k": record_key})).mappings().first()
    before = list(then["checks"]) if then else []
    return {
        "version_id": prev["version_id"], "run_at": prev["run_at"].isoformat() if prev["run_at"] else None,
        "on_list": then is not None, "issues": then["issues"] if then else 0, "status": then["status"] if then else None,
        "checks": before, "fixed_since": [c for c in before if c not in checks_now],
        "new_since": [c for c in checks_now if c not in before],
    }


async def _currency(db: AsyncSession, tenant: Tenant) -> str:
    """The currency findings.cost_at_risk is priced in (checks/cost.py: the tenant's cost model, else the default)."""
    from checks.cost import effective
    model = (await db.execute(text("SELECT cost_model FROM tenants WHERE id = :t"), {"t": str(tenant.id)})).scalar()
    return str(effective(model if isinstance(model, dict) else None)["currency"])


def _key_candidates(record_key: str) -> list[str]:
    """The record key as the MDM tables may hold it: whole, and the bare value of its first part (MATNR=1 -> 1)."""
    out = [record_key]
    first = record_key.split("|", 1)[0]
    if "=" in first:
        bare = first.split("=", 1)[1]
        if bare and bare not in out:
            out.append(bare)
    return out


async def _mdm_links(db: AsyncSession, tenant: Tenant, module: str, record_key: str) -> dict:
    """The golden record that keys this record and its open duplicate candidates. Best effort under a short
    statement timeout: a slow MDM table never holds the panel up (the fields are None then)."""
    import logging

    from sqlalchemy.exc import SQLAlchemyError

    out: dict = {"golden_record": None, "duplicates": None}
    p = {"t": str(tenant.id), "m": module, "keys": _key_candidates(record_key)}
    try:
        async with db.begin_nested():
            await db.execute(text("SET LOCAL statement_timeout = '1500ms'"))
            g = (await db.execute(text("""
                SELECT id::text AS id, status, sap_object_key FROM master_records
                 WHERE tenant_id = :t AND domain = :m AND sap_object_key = ANY(:keys) AND merged_into IS NULL
                 ORDER BY (status = 'golden') DESC, updated_at DESC LIMIT 1"""), p)).mappings().first()
            if g:
                out["golden_record"] = {"id": g["id"], "status": g["status"], "key": g["sap_object_key"],
                                        "href": app_links.opened(app_links.object_page(module, "golden"), "golden", g["id"])}
            n = (await db.execute(text("""
                SELECT count(*) FROM dedup_candidates
                 WHERE tenant_id = :t AND object_type = :m AND status = 'pending'
                   AND (record_key_a = ANY(:keys) OR record_key_b = ANY(:keys))"""), p)).scalar() or 0
            # Match review, filtered to this record's pairs from the cleaning engine (the source counted here).
            out["duplicates"] = {"open": int(n), "href": app_links.object_page(module, "golden")}
            await db.execute(text("SET LOCAL statement_timeout = DEFAULT"))
    except SQLAlchemyError as e:  # a timeout or a missing MDM table: the panel shows the record without these links
        logging.getLogger(__name__).info("work record: MDM links skipped for %s: %s", module, type(e).__name__)
    return out


class Decision(BaseModel):
    module: str = Field(min_length=1, max_length=64)
    record_key: str = Field(min_length=1, max_length=2000)
    check_id: Optional[str] = Field(None, max_length=200, description="None: every failing check of the record")
    action: Literal["accept", "edit", "not_an_issue", "accept_risk", "undo", "assign", "comment", "hold", "release"]
    value: Optional[str] = Field(None, max_length=4000)
    note: Optional[str] = Field(None, max_length=4000)
    assignee: Optional[str] = Field(None, description="user id, '' to unassign, 'me'")


class DecideBody(BaseModel):
    version_id: Optional[uuid.UUID] = None
    items: list[Decision] = Field(min_length=1, max_length=5000)


_NEEDS = {"accept": "propose", "edit": "propose", "undo": "propose", "not_an_issue": "approve", "accept_risk": "approve",
          "assign": "assign", "comment": "analyse", "hold": "propose", "release": "propose"}
HOLD_DAYS = 30  # a held fix stays out of the clean flow's apply until it is released or this lapses


async def _allowed(db: AsyncSession, tenant: Tenant, request: Request, role: str, action: str) -> bool:
    """The caller may do ``action`` tenant-wide, resolved as require_permission resolves it: the role (built-in or
    custom), then the user's unscoped grants."""
    if has_permission(role, action) or action in await actions_for(role, tenant.id, db):
        return True
    uid = getattr(request.state, "local_user_id", None)
    if not uid or dev_role_override(request) is not None:
        return False
    grants = [g for g in await grants_for(db, uid, tenant.id) if g[1] == Scope()]
    return await _grants_allow(grants, action, Scope(), tenant.id, db)


async def _my_draft(db: AsyncSession, tenant: Tenant, request: Request) -> str:
    """The user's open work-list draft batch, created on first use."""
    uid = current_user_id(request)
    found = (await db.execute(text("""
        SELECT id::text FROM remediation_batches
         WHERE tenant_id = :t AND status = 'draft' AND filter->>'source' = 'worklist'
           AND created_by IS NOT DISTINCT FROM CAST(:u AS uuid)
         ORDER BY created_at DESC LIMIT 1"""), {"t": str(tenant.id), "u": uid})).scalar()
    if found:
        return found
    bid = str(uuid.uuid4())
    label = current_user_label()
    await db.execute(text("""
        INSERT INTO remediation_batches (id, tenant_id, name, filter, created_by, created_by_label)
        VALUES (CAST(:id AS uuid), :t, :name, CAST('{"source": "worklist"}' AS jsonb), CAST(:u AS uuid), :label)"""),
        {"id": bid, "t": str(tenant.id), "name": f"Fixes by {label}", "u": uid, "label": label})
    return bid


async def _tell_owners(db: AsyncSession, tenant: Tenant, draft: Optional[str]) -> list:
    """Values went into a draft batch: the owners of its objects (and their deputies) are told it waits, once per
    batch and round (api/services/handoff_notices.py). Returns the emails to queue after the commit."""
    if not draft:
        return []
    from api.services import handoff_notices
    return await db.run_sync(lambda s: handoff_notices.batch_waiting(s, str(tenant.id), draft))


def _dispatch(mails: list) -> None:
    from api.services import handoff_notices
    handoff_notices.dispatch(mails)


async def _event(db, tenant: Tenant, request: Request, issue_ids: list[str], action: str, frm, to, note) -> None:
    if issue_ids:
        await db.execute(text("""
            INSERT INTO record_issue_events (tenant_id, issue_id, user_id, user_label, action, from_value, to_value, note)
            SELECT :t, id, CAST(:u AS uuid), :label, :a, :f, :to, :note FROM record_issues WHERE id = ANY(CAST(:ids AS uuid[]))"""),
            {"t": str(tenant.id), "u": current_user_id(request), "label": current_user_label(), "a": action,
             "f": frm, "to": to, "note": note, "ids": issue_ids})


@router.post("/decide")
async def decide(
    body: DecideBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("view")),
):
    """Apply decisions to failing records. Values go to the user's draft fix batch (a second person approves it);
    "not an issue" and "accept the risk" sign the issues off; undo takes a value back out of the draft."""
    rec = undo.Recorder()
    out = await _apply_decisions(body, request, db, tenant, role, rec)
    out["action_id"] = await rec.save(db, tenant, request, "decide", {
        "version_id": str(body.version_id) if body.version_id else None,
        "items": [{"module": d.module, "record_key": d.record_key, "check_id": d.check_id, "action": d.action,
                   "value": d.value, "assignee": d.assignee} for d in body.items]})
    mails = await _tell_owners(db, tenant, out["draft_batch_id"])
    await db.commit()
    _dispatch(mails)
    work_analytics.forget(tenant.id)
    return out


async def _inactive_hr(db: AsyncSession, tenant: Tenant, vid, items) -> set[tuple[str, str]]:
    """(module, record_key) of fix decisions on a Terminated/Retired/Inactive employee's HR record: fixes apply to
    active employees only (fix_sheet.active_only)."""
    from api.services import fix_sheet as fs
    from sap.extraction_plan import MODULES_BY_SYSTEM

    items = [i for i in items if i.module in MODULES_BY_SYSTEM["successfactors"]]
    if not items:
        return set()
    ctx = await fs.record_contexts(db, tenant.id, str(vid), [i.record_key for i in items])
    rows = [{"module": i.module, "record_key": i.record_key, "context": ctx.get(i.record_key)} for i in items]
    kept = {(r["module"], r["record_key"]) for r in fs.active_only(rows)}
    return {(i.module, i.record_key) for i in items} - kept


async def _apply_decisions(body: DecideBody, request: Request, db: AsyncSession, tenant: Tenant, role: str,
                           rec: Optional[undo.Recorder] = None) -> dict:
    """decide's work without the commit: the caller commits once, so several runs' decisions (a fix sheet of the
    current state) land together or not at all. Raises HTTPException before or while writing; the caller rolls back.
    ``rec`` snapshots what each decision changes, so POST /actions/undo can put it back (api/services/undo.py)."""
    missing = sorted({a for a in {_NEEDS[d.action] for d in body.items} if not await _allowed(db, tenant, request, role, a)})
    if missing:
        raise HTTPException(status_code=403, detail=f"Your role cannot {', '.join(missing)}.")
    for d in body.items:
        if d.action == "edit" and (d.value is None or not d.value.strip()):
            raise HTTPException(status_code=400, detail="Give the value to use.")
        if d.action in ("not_an_issue", "accept_risk") and not (d.note or "").strip():
            raise HTTPException(status_code=400, detail="Say why: a sign-off needs a reason.")
        if d.action == "comment" and not (d.note or "").strip():
            raise HTTPException(status_code=400, detail="Write the comment.")
    await _rls(db, tenant)
    vid, scope = await _run(db, tenant, body.version_id)
    await sandbox.guard_scope(db, tenant.id, scope)  # sandbox mode: decisions land on sandbox rows only (115)
    uid = current_user_id(request)
    draft: Optional[str] = None
    touched: list[tuple[str, str]] = []
    done = 0
    inactive = await _inactive_hr(db, tenant, vid, [d for d in body.items if d.action in ("accept", "edit")])
    for d in body.items:
        if d.action in ("accept", "edit") and (d.module, d.record_key) in inactive:
            continue  # inactive employee: no fix proposed
        p = {"t": str(tenant.id), "v": vid, "m": d.module, "k": d.record_key, "scope": scope, "c": d.check_id}
        rows = (await db.execute(text("""
            SELECT fr.check_id, fr.grain, fr.field_values ->> (f.details->>'field_checked') AS current_value,
                   f.details->>'field_checked' AS field, f.value_fix_map,
                   (SELECT e FROM jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array' THEN f.record_fixes ELSE '[]'::jsonb END) e
                     WHERE e->>'record_key' = fr.record_key AND e->>'proposed_value' IS NOT NULL LIMIT 1) AS record_fix,
                   ri.id::text AS issue_id, ri.status AS issue_status
              FROM finding_records fr
              JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
              LEFT JOIN record_issues ri ON ri.tenant_id = fr.tenant_id AND ri.scope = :scope
                                        AND ri.check_id = fr.check_id AND ri.record_key = fr.record_key
             WHERE fr.version_id = CAST(:v AS uuid) AND fr.module = :m AND fr.record_key = :k
               AND (CAST(:c AS text) IS NULL OR fr.check_id = :c)"""), p)).mappings().all()
        if not rows:
            raise HTTPException(status_code=404, detail=f"{d.record_key} does not fail {d.check_id or 'any check'} in this run.")
        issue_ids = [r["issue_id"] for r in rows if r["issue_id"]]
        if rec is not None and d.action != "comment":
            rec.scope = scope
            await rec.issue_rows(db, tenant, issue_ids)
            await rec.item_rows(db, tenant, scope, d.module, d.record_key, d.check_id)
        if d.action in ("accept", "edit"):
            draft = draft or await _my_draft(db, tenant, request)
            for r in rows:
                if d.action == "edit":
                    value, source, conf = d.value, "steward", None
                else:
                    rf, vf = r["record_fix"] or {}, _value_fix(r["value_fix_map"], r["current_value"]) or {}
                    if rf.get("proposed_value") is not None:
                        value, source, conf = rf["proposed_value"], "rule", rf.get("confidence")
                    elif vf.get("suggested_value") is not None:
                        value, source, conf = vf["suggested_value"], "rule", None
                    elif (hit := _cleaning_value(await _cleaning_rows(db, p), r["field"], r["check_id"])) is not None:
                        value, source, conf = hit[0], "cleaning", hit[1]
                    else:
                        if d.check_id:
                            raise HTTPException(status_code=409, detail="No proposed value to accept: enter one.")
                        continue
                await db.execute(text("""
                    INSERT INTO remediation_items (tenant_id, batch_id, issue_id, scope, module, check_id, record_key,
                                                   grain, field, current_value, proposed_value, proposal_source, confidence)
                    VALUES (:t, CAST(:b AS uuid), CAST(:i AS uuid), :scope, :m, :c, :k, :g, :f, :cur, :val, :src, :conf)
                    ON CONFLICT (batch_id, check_id, record_key) DO UPDATE
                       SET proposed_value = EXCLUDED.proposed_value, proposal_source = EXCLUDED.proposal_source,
                           confidence = EXCLUDED.confidence, accepted = false, updated_at = now()"""),
                    {"t": str(tenant.id), "b": draft, "i": r["issue_id"], "scope": scope, "m": d.module,
                     "c": r["check_id"], "k": d.record_key, "g": r["grain"], "f": r["field"],
                     "cur": r["current_value"], "val": value, "src": source, "conf": conf})
                touched.append((r["check_id"], d.record_key))
                if rec is not None:
                    rec.wrote(draft, r["check_id"], d.record_key)
                done += 1
            open_ids = [r["issue_id"] for r in rows if r["issue_id"] and r["issue_status"] == "open"]
            if open_ids:
                await db.execute(text("UPDATE record_issues SET status = 'in_progress', updated_at = now(), "
                                      "acknowledged_at = COALESCE(acknowledged_at, now()) WHERE id = ANY(CAST(:ids AS uuid[]))"),
                                 {"ids": open_ids})
                await _event(db, tenant, request, open_ids, "status", "open", "in_progress", d.note or "Fix proposed")
        elif d.action == "undo":
            res = await db.execute(text("""
                DELETE FROM remediation_items i USING remediation_batches b
                 WHERE b.id = i.batch_id AND b.status = 'draft' AND b.created_by IS NOT DISTINCT FROM CAST(:u AS uuid)
                   AND i.tenant_id = :t AND i.scope = :scope AND i.module = :m AND i.record_key = :k
                   AND (CAST(:c AS text) IS NULL OR i.check_id = :c)
                RETURNING i.check_id, i.batch_id"""), {**p, "u": uid})
            removed = res.fetchall()
            gone = [c for c, _b in removed]
            if rec is not None:
                for c, b in removed:
                    rec.deleted(str(b), c, d.record_key)
            back = [r["issue_id"] for r in rows if r["issue_id"] and r["issue_status"] in ("in_progress", "accepted")]
            if back:
                await db.execute(text("UPDATE record_issues SET status = 'open', resolution = NULL, resolved_at = NULL, "
                                      "steward_verdict = NULL, updated_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"),
                                 {"ids": back})
                for prev in ("in_progress", "accepted"):  # the from-value tells analytics a sign-off was withdrawn
                    ids = [r["issue_id"] for r in rows if r["issue_id"] in back and r["issue_status"] == prev]
                    await _event(db, tenant, request, ids, "status", prev, "open", d.note or "Decision undone")
            touched += [(c, d.record_key) for c in gone] + [(r["check_id"], d.record_key) for r in rows]
            done += len(gone) + len(back)
        elif d.action in ("not_an_issue", "accept_risk"):
            res = "false_positive" if d.action == "not_an_issue" else "accepted_risk"
            if issue_ids:
                await db.execute(text("""
                    UPDATE record_issues SET status = 'accepted', resolution = :res, resolved_at = now(), updated_at = now(),
                           steward_verdict = CASE WHEN :res = 'false_positive' THEN 'false_positive' ELSE 'real' END
                     WHERE id = ANY(CAST(:ids AS uuid[]))"""), {"res": res, "ids": issue_ids})
                await _event(db, tenant, request, issue_ids, "status", None, "accepted", d.note)
            touched += [(r["check_id"], d.record_key) for r in rows]
            done += len(issue_ids)
        elif d.action == "assign":
            assignee = uid if d.assignee == "me" else (d.assignee or None)
            if assignee and not (await db.execute(text("SELECT 1 FROM users WHERE id = CAST(:u AS uuid)"),
                                                  {"u": assignee})).scalar():
                raise HTTPException(status_code=404, detail="Assignee not found.")
            if issue_ids:
                await db.execute(text("UPDATE record_issues SET assigned_to = CAST(:a AS uuid), assigned_at = now(), "
                                      "updated_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"),
                                 {"a": assignee, "ids": issue_ids})
                await _event(db, tenant, request, issue_ids, "assign", None, assignee, d.note)
            touched += [(r["check_id"], d.record_key) for r in rows]
            done += len(issue_ids)
        elif d.action in ("hold", "release"):
            # A hold is the triage snooze (record_issues.snoozed_until): it persists, and the triage queue honours it too.
            if issue_ids:
                if d.action == "hold":
                    await db.execute(text(
                        "UPDATE record_issues SET snoozed_until = now() + make_interval(days => :days), "
                        "snooze_reason = :why, updated_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"),
                        {"days": HOLD_DAYS, "why": (d.note or "").strip() or "Held in the clean flow", "ids": issue_ids})
                else:
                    await db.execute(text("UPDATE record_issues SET snoozed_until = NULL, snooze_reason = NULL, "
                                          "updated_at = now() WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": issue_ids})
                await _event(db, tenant, request, issue_ids, "snooze" if d.action == "hold" else "unsnooze", None, None, d.note)
            done += len(issue_ids)
        elif d.action == "comment":
            await _event(db, tenant, request, issue_ids, "comment", None, None, d.note)
            done += len(issue_ids)
    if touched:
        await db.run_sync(lambda s: worklist.refresh(s, str(tenant.id), scope, touched))
    return {"updated": done, "draft_batch_id": draft}


def _record_group(rec: undo.Recorder, draft: str, check_id: str, rows) -> None:
    """Note the items a set-based group write created or replaced (``rows``: record key, issue id, the item's
    previous row as json or None) so the write can be inverted."""
    for key, _issue, before in rows:
        if before:
            rec.items_before[(str(draft), check_id, key)] = before
        rec.wrote(draft, check_id, key)


@router.post("/groups/{check_id}/accept-all")
async def accept_all(
    check_id: str,
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("propose")),
):
    """Every machine-proposed value of one group (still to fix) into the user's draft batch, set-based."""
    await _rls(db, tenant)
    vid, scope = await _run(db, tenant, version_id)
    await sandbox.guard_scope(db, tenant.id, scope)  # sandbox mode: decisions land on sandbox rows only (115)
    draft = await _my_draft(db, tenant, request)
    p = {"t": str(tenant.id), "v": vid, "c": check_id, "scope": scope, "b": draft, "cap": MAX_ACCEPT}
    res = await db.execute(text("""
        WITH f AS (SELECT * FROM findings WHERE version_id = CAST(:v AS uuid) AND check_id = :c),
             auto AS (SELECT e->>'record_key' AS record_key, e->>'proposed_value' AS value, e->>'confidence' AS conf
                        FROM f, jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array' THEN f.record_fixes ELSE '[]'::jsonb END) e
                       WHERE e->>'proposed_value' IS NOT NULL),
             cand AS (
                SELECT fr.module, fr.record_key, fr.grain, f.details->>'field_checked' AS field,
                       fr.field_values ->> (f.details->>'field_checked') AS current_value,
                       COALESCE(a.value, f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked'))
                                                         ->> 'suggested_value') AS value,
                       a.conf, ri.id AS issue_id, ri.status AS issue_status
                  FROM finding_records fr JOIN f ON f.check_id = fr.check_id
                  LEFT JOIN auto a ON a.record_key = fr.record_key
                  LEFT JOIN record_issues ri ON ri.tenant_id = fr.tenant_id AND ri.scope = :scope
                                            AND ri.check_id = fr.check_id AND ri.record_key = fr.record_key
                 WHERE fr.version_id = CAST(:v AS uuid) AND fr.check_id = :c
                   AND COALESCE(ri.status, 'open') IN ('open', 'in_progress')
                   AND NOT EXISTS (SELECT 1 FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id
                                    WHERE i.tenant_id = fr.tenant_id AND i.scope = :scope AND i.check_id = fr.check_id
                                      AND i.record_key = fr.record_key AND b.status IN ('approved', 'awaiting_load', 'exported'))
                 LIMIT :cap),
             old AS (SELECT record_key, to_jsonb(r) AS j FROM remediation_items r
                      WHERE r.batch_id = CAST(:b AS uuid) AND r.check_id = :c),
             ins AS (
                INSERT INTO remediation_items (tenant_id, batch_id, issue_id, scope, module, check_id, record_key, grain,
                                               field, current_value, proposed_value, proposal_source, confidence)
                SELECT :t, CAST(:b AS uuid), issue_id, :scope, module, :c, record_key, grain, field, current_value,
                       value, 'rule', conf FROM cand WHERE value IS NOT NULL
                ON CONFLICT (batch_id, check_id, record_key) DO UPDATE
                   SET proposed_value = EXCLUDED.proposed_value, proposal_source = 'rule',
                       confidence = EXCLUDED.confidence, updated_at = now()
                 -- a value the steward entered stays: accept-all only fills undecided records
                 WHERE remediation_items.proposal_source IS DISTINCT FROM 'steward'
                RETURNING record_key, issue_id)
        SELECT ins.record_key, ins.issue_id::text, old.j FROM ins LEFT JOIN old ON old.record_key = ins.record_key"""), p)
    rows = res.fetchall()
    rec = undo.Recorder()
    rec.scope = scope
    _record_group(rec, draft, check_id, rows)
    open_ids = [i for _, i, _j in rows if i]
    await rec.issue_rows(db, tenant, open_ids)
    if open_ids:
        await db.execute(text("UPDATE record_issues SET status = 'in_progress', updated_at = now(), "
                              "acknowledged_at = COALESCE(acknowledged_at, now()) "
                              "WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'open'"), {"ids": open_ids})
        await _event(db, tenant, request, open_ids, "status", "open", "in_progress", "Proposed values accepted for the group")
    if rows:
        await db.run_sync(lambda s: worklist.refresh(s, str(tenant.id), scope, [(check_id, k) for k, _i, _j in rows]))
    action_id = await rec.save(db, tenant, request, "accept_all", {"check_id": check_id, "version_id": vid,
                                                                   "records": len(rows)})
    mails = await _tell_owners(db, tenant, draft if rows else None)
    await db.commit()
    _dispatch(mails)
    work_analytics.forget(tenant.id)
    return {"accepted": len(rows), "draft_batch_id": draft, "action_id": action_id}


@router.post("/build")
async def build_now(
    version_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("analyse")),
):
    """Queue a work-list build for a run that has none (runs from before the work list, or a failed build)."""
    await _rls(db, tenant)
    vid, _ = await _run(db, tenant, version_id)
    from workers.tasks.build_worklist import build_worklist
    build_worklist.delay(vid, str(tenant.id))
    return {"version_id": vid, "queued": True}


class SetValue(BaseModel):
    value: str = Field(min_length=1, max_length=4000)
    only_blank: bool = Field(False, description="only records whose current value is blank")


@router.post("/groups/{check_id}/set-value")
async def set_value(
    check_id: str,
    body: SetValue,
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    _perm: str = Depends(require_permission("propose")),
):
    """One value for every open record of a group (mass edit), into the user's draft batch, set-based."""
    await _rls(db, tenant)
    vid, scope = await _run(db, tenant, version_id)
    await sandbox.guard_scope(db, tenant.id, scope)  # sandbox mode: decisions land on sandbox rows only (115)
    draft = await _my_draft(db, tenant, request)
    blank = "AND COALESCE(btrim(fr.field_values ->> (f.details->>'field_checked')), '') = ''" if body.only_blank else ""
    rows = (await db.execute(text(f"""
        WITH old AS (SELECT record_key, to_jsonb(r) AS j FROM remediation_items r
                      WHERE r.batch_id = CAST(:b AS uuid) AND r.check_id = :c),
        ins AS (
            INSERT INTO remediation_items (tenant_id, batch_id, issue_id, scope, module, check_id, record_key, grain,
                                           field, current_value, proposed_value, proposal_source)
            SELECT :t, CAST(:b AS uuid), ri.id, :scope, fr.module, fr.check_id, fr.record_key, fr.grain,
                   f.details->>'field_checked', fr.field_values ->> (f.details->>'field_checked'), :val, 'steward'
              FROM finding_records fr
              JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
              LEFT JOIN record_issues ri ON ri.tenant_id = fr.tenant_id AND ri.scope = :scope
                                        AND ri.check_id = fr.check_id AND ri.record_key = fr.record_key
             WHERE fr.version_id = CAST(:v AS uuid) AND fr.check_id = :c {blank}
               AND COALESCE(ri.status, 'open') IN ('open', 'in_progress')
             LIMIT :cap
            ON CONFLICT (batch_id, check_id, record_key) DO UPDATE
               SET proposed_value = EXCLUDED.proposed_value, proposal_source = 'steward', confidence = NULL,
                   accepted = false, updated_at = now()
            RETURNING record_key, issue_id)
        SELECT ins.record_key, ins.issue_id::text, old.j FROM ins LEFT JOIN old ON old.record_key = ins.record_key"""),
        {"t": str(tenant.id), "b": draft, "scope": scope, "v": vid, "c": check_id, "val": body.value,
         "cap": MAX_ACCEPT})).fetchall()
    rec = undo.Recorder()
    rec.scope = scope
    _record_group(rec, draft, check_id, rows)
    open_ids = [i for _, i, _j in rows if i]
    await rec.issue_rows(db, tenant, open_ids)
    if open_ids:
        await db.execute(text("UPDATE record_issues SET status = 'in_progress', updated_at = now(), "
                              "acknowledged_at = COALESCE(acknowledged_at, now()) "
                              "WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'open'"), {"ids": open_ids})
        await _event(db, tenant, request, open_ids, "status", "open", "in_progress", f"Value set for the group: {body.value}")
    if rows:
        await db.run_sync(lambda s: worklist.refresh(s, str(tenant.id), scope, [(check_id, k) for k, _i, _j in rows]))
    action_id = await rec.save(db, tenant, request, "set_value", {"check_id": check_id, "version_id": vid,
                                                                  "value": body.value, "records": len(rows)})
    mails = await _tell_owners(db, tenant, draft if rows else None)
    await db.commit()
    _dispatch(mails)
    work_analytics.forget(tenant.id)
    return {"updated": len(rows), "draft_batch_id": draft, "action_id": action_id}


# ── spreadsheet round trip ───────────────────────────────────────────────────

SHEET = "Fix sheet"
_SHEET_COLUMNS = [
    ("module", "Object"), ("record_key", "Record"), ("name", "Name"), ("check_id", "Check"),
    ("severity", "Severity"), ("message", "Issue"), ("field", "Field"), ("current_value", "Current value"),
    ("suggested_value", "Suggested value"), ("new_value", "New value"), ("decision", "Decision"),
    ("reason", "Reason"),
]
DECISIONS = {"fix": "accept", "not an issue": "not_an_issue", "accept risk": "accept_risk"}
MAX_IMPORT = 5000
MAX_IMPORT_BYTES = 25 * 1024 * 1024


# What a steward needs beside the value to clean a row correctly: the record's own context codes (country, company,
# pay scale: checks/record_context.py), how to fix it, why it matters, and where the suggestion came from.
_SHEET_DETAIL_SQL = """fr.context AS context, fr.version_id AS context_version, fr.grain AS grain,
               f.rule_context->>'why_it_matters' AS why_it_matters, f.rule_context->>'sap_impact' AS sap_impact,
               f.rule_context->>'rule_authority' AS rule_authority, f.rule_context->>'fix_instruction' AS rule_fix,
               f.remediation_text AS remediation_text, a.conf AS confidence, a.fix_instruction AS record_fix,
               CASE WHEN jsonb_typeof(f.value_fix_map) = 'object' THEN
                    f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked')) ->> 'fix_instruction' END
                 AS value_fix,
               CASE WHEN a.value IS NOT NULL THEN 'rule'
                    WHEN jsonb_typeof(f.value_fix_map) = 'object' AND f.value_fix_map -> (fr.field_values ->>
                         (f.details->>'field_checked')) ->> 'suggested_value' IS NOT NULL THEN 'value_map' END
                 AS suggestion_source"""


@router.get("/export")
async def export_sheet(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$", description="blocking = critical or high"),
    status: Optional[str] = Query("open", pattern="^(open|all|to_fix|proposed|approved|awaiting_load|sent|not_an_issue|fixed)$"),
    assigned: Optional[str] = None,
    proposed: Optional[bool] = None,
    due: Optional[str] = Query(None, pattern="^(overdue|today|week)$"),
    part: Optional[str] = Query(None, max_length=200),
    system: Optional[str] = Query(None, max_length=100),
    batch_id: Optional[uuid.UUID] = Query(None, description="only the records with an item in this fix batch, in any state"),
    policy: Optional[str] = Query(None, max_length=100, description="a policy pack or pack:class (sox:vendor_bank)"),
    q: Optional[str] = Query(None, max_length=200),
    sort: Optional[str] = Query(None, max_length=80, description="the order of /work/records: severity, age, value, due "
                                                                 "and/or owner, a leading minus for descending"),
    since: Optional[uuid.UUID] = Query(None, description=_SINCE_DESC),
    wave: Optional[uuid.UUID] = Query(None, description=_WAVE_DESC),
    verdict: Optional[str] = Query(None, pattern=_VERDICT_PATTERN, description=_VERDICT_DESC),
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    export_to: list[Scope] = Depends(export_scopes),
):
    """The filtered work list (one run, or ``scope=current``) as a fix sheet: one row per record and failing check, with its current and
    suggested value and blank New value / Decision / Reason columns to fill in and import back. Takes the filters and
    the ``sort`` of /work/records (batch_id and policy included), so the sheet holds the rows the screen shows."""
    from api.services.branded_xlsx import build_workbook, xlsx_filename, xlsx_response

    await _rls(db, tenant)
    sel = await _rows(db, tenant, version_id, scope)
    vid = sel.vid or "current"
    order_joins, order_by = _sort_sql(_parse_sort(sort))
    where, p = _records_where(tenant, sel, request, module, check_id, severity, status, assigned, proposed, q, due, part,
                              system, batch_id, policy)
    wclauses, wp, _wave = await _wave_filter(db, tenant, wave, verdict)
    where += wclauses
    p.update(wp)
    if xw := scopes_where(export_to, "w.scope", "w.module", p):  # a scoped caller exports only its objects
        where.append(xw)
    await _since(db, tenant, sel, since, module, where, p)
    check_filter = "AND fr.check_id = :c" if check_id else ""
    rows = (await db.execute(text(f"""
        WITH auto AS (
            SELECT f.version_id, f.check_id, e->>'record_key' AS record_key, e->>'proposed_value' AS value,
                   e->>'confidence' AS conf, e->>'fix_instruction' AS fix_instruction
              FROM findings f, jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                         THEN f.record_fixes ELSE '[]'::jsonb END) e
             WHERE {_auto_runs(sel)} AND e->>'proposed_value' IS NOT NULL)
        SELECT w.module, w.record_key, w.scope, w.name, fr.check_id, f.severity, f.details->>'message' AS message,
               f.details->>'field_checked' AS field, f.module AS rule_module,
               f.rule_context->'valid_values_with_labels' AS valid_values,
               fr.field_values ->> (f.details->>'field_checked') AS current_value,
               COALESCE(a.value, CASE WHEN jsonb_typeof(f.value_fix_map) = 'object' THEN
                        f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked')) ->> 'suggested_value' END)
                 AS suggested_value,
               {_SHEET_DETAIL_SQL}
          FROM work_records w
          JOIN finding_records fr ON fr.version_id = w.version_id AND fr.module = w.module AND fr.record_key = w.record_key
          JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
          LEFT JOIN auto a ON a.version_id = fr.version_id AND a.check_id = fr.check_id AND a.record_key = fr.record_key
          {order_joins}
         WHERE {' AND '.join(where)} {check_filter}
         ORDER BY {order_by}, w.module, w.record_key, fr.check_id"""), p)).mappings().all()
    from api.services import fix_sheet as fs

    key = await _sheet_key(db, tenant)
    columns, items = _readable(_merge_duplicates(fs.active_only(await _with_context(db, tenant, rows)), key), key=key)
    data = build_workbook(
        tenant_name=tenant.name, run_label=None, run_id=vid, title="Fix sheet",
        sheets=[_fix_sheet_spec(SHEET, columns, items), _rule_summary(items), _stamp_sheet(key, items, columns, vid)],
        instructions=_CLEAN_STEPS,
    )
    return xlsx_response(data, xlsx_filename("fix-sheet", vid))


_EXCEPTIONS_SQL = """
    SELECT w.module, w.record_key, w.name, w.version_id AS context_version, ri.check_id, ri.resolution, e.note,
           COALESCE(NULLIF(u.name, ''), e.user_label) AS signed_by, ri.resolved_at
      FROM work_records w
      JOIN record_issues ri ON ri.tenant_id = w.tenant_id AND ri.scope = w.scope AND ri.record_key = w.record_key
                           AND ri.check_id = ANY(w.checks) AND ri.status = 'accepted'
                           AND ri.resolution IN ('false_positive', 'accepted_risk')
      LEFT JOIN LATERAL (SELECT ev.note, ev.user_id, ev.user_label FROM record_issue_events ev
                          WHERE ev.issue_id = ri.id AND ev.tenant_id = ri.tenant_id AND ev.action = 'status'
                            AND ev.to_value = 'accepted' ORDER BY ev.created_at DESC LIMIT 1) e ON true
      LEFT JOIN users u ON u.id = e.user_id AND u.tenant_id = ri.tenant_id
     WHERE {where}
     ORDER BY w.module, w.record_key, ri.check_id"""

_RESOLUTION = {"false_positive": "Not an issue", "accepted_risk": "Accepted risk"}


@router.get("/exceptions/export")
async def export_exceptions(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    module: Optional[str] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$"),
    assigned: Optional[str] = None,
    part: Optional[str] = Query(None, max_length=200),
    system: Optional[str] = Query(None, max_length=100),
    policy: Optional[str] = Query(None, max_length=100, description="a policy pack or pack:class (sox:vendor_bank)"),
    q: Optional[str] = Query(None, max_length=200),
    wave: Optional[uuid.UUID] = Query(None, description=_WAVE_DESC),
    verdict: Optional[str] = Query(None, pattern=_VERDICT_PATTERN, description=_VERDICT_DESC),
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    export_to: list[Scope] = Depends(export_scopes),
):
    """Every record signed off as not an issue or an accepted risk under the filter of /work/records (status
    not_an_issue), not the page on screen: one row per record and rule with the decision, the reason, who signed it
    off and when. The record count is on the cover and in ``X-Record-Count``, the row count in ``X-Row-Count``
    (``X-Row-Cap`` is set when the sheet was cut at the workbook's row cap). Audited."""
    from api.services import fix_sheet as fs
    from api.services.branded_xlsx import ColumnSpec, SheetSpec, build_workbook, xlsx_filename
    from api.services.rbac import write_audit

    await _rls(db, tenant)
    sel = await _rows(db, tenant, version_id, scope)
    where, p = _records_where(tenant, sel, request, module, check_id, severity, "not_an_issue", assigned, None, q,
                              None, part, system, None, policy)
    wclauses, wp, _wave = await _wave_filter(db, tenant, wave, verdict)
    where += wclauses
    p.update(wp)
    if xw := scopes_where(export_to, "w.scope", "w.module", p):  # a scoped caller exports only its objects
        where.append(xw)
    records = int((await db.execute(text(f"SELECT count(*) FROM work_records w WHERE {' AND '.join(where)}"), p)).scalar()
                  or 0)
    rows = [dict(r) for r in (await db.execute(text(_EXCEPTIONS_SQL.format(where=" AND ".join(where))),
                                               p)).mappings().all()]
    rows = await _with_context(db, tenant, rows)
    for r in rows:
        r.update(object_name=module_label(r["module"]), record_text=fs.readable_key(r["record_key"]),
                 decision=_RESOLUTION.get(r["resolution"], r["resolution"]), **fs.context_fields(r.get("context")))
    cols = [ColumnSpec(key="object_name", header="Object name"), ColumnSpec(key="record_text", header="Record"),
            ColumnSpec(key="name", header="Name"), *fs.context_specs(),
            ColumnSpec(key="check_id", header="Rule", kind="mono"),
            ColumnSpec(key="decision", header="Decision"), ColumnSpec(key="note", header="Reason"),
            ColumnSpec(key="signed_by", header="Signed off by"),
            ColumnSpec(key="resolved_at", header="Signed off at", kind="datetime"),
            ColumnSpec(key="record_key", header="Record key", kind="mono", muted=True), *fs.record_specs(rows)]
    note = (f"{records} {'record is' if records == 1 else 'records are'} signed off under this filter; this sheet "
            f"holds all of them, {len(rows)} {'row' if len(rows) == 1 else 'rows'} (one per record and rule).")
    vid = sel.vid or "current"
    data = build_workbook(tenant_name=tenant.name, run_label=None, run_id=vid, title="Signed-off records",
                          sheets=[SheetSpec(title="Signed off", rows=rows, columns=cols, note=note)])
    await write_audit(db, tenant.id, request, "export.exceptions", "work", vid, None,
                      {"records": records, "rows": len(rows), "capped": False})
    await db.commit()
    headers = {"Content-Disposition": f'attachment; filename="{xlsx_filename("signed-off-records", vid)}"',
               "X-Record-Count": str(records), "X-Row-Count": str(len(rows)),
               "Access-Control-Expose-Headers": "X-Record-Count, X-Row-Count, X-Row-Cap"}
    from fastapi.responses import Response
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=headers)


_FILL_NOTE = ("Read Record context, Country, How to fix and Why it matters first. Then fill in New value (one of the "
              "Possible values, its code only), or pick a Decision (fix, not an issue, accept risk) with a Reason, then "
              "import the workbook back. Keep the grey columns as they are.")

# The step-by-step clean on the Instructions sheet, after the generic how-to-use steps.
_CLEAN_STEPS = [
    "Each row is one record and one failing rule. A record that fails several rules has several rows.",
    "Read Problem and How to fix first: How to fix is the rule's own instruction for this record or value.",
    "Use Record context and Country to pick the right value for this record. Example: a missing currency on a "
    "legal entity in country ZAF is ZAR. The context holds the record's own codes as the source system had them.",
    "Possible values lists the codes the rule accepts, with their meaning. Type the code only, not the meaning.",
    "Suggested value is Meridian's proposal. Suggestion basis says where it came from (the rule's fix for this "
    "record, or the value map for this current value) and how sure the rule is. Check it before you use it.",
    "To take the suggestion, copy it into New value (code only). To use another value, type it in New value.",
    "If the value is right as it is, set Decision to not an issue and write why in Reason. If you cannot fix it "
    "now and the business accepts it, set Decision to accept risk with a Reason.",
    "Why it matters and SAP impact say what breaks in SAP when the row stays wrong; fix critical and high first.",
    "Import the sheet back on the Clean screen. Meridian checks every New value against the rule before it is "
    "queued for approval and load; rows it refuses are listed with the reason.",
]

def _record_context(context: object) -> tuple[Optional[str], Optional[str]]:
    """The record's context codes as "Field description: code" lines, and its country (checks.record_context.resolve:
    its country field, its employee's company country, else its pay scale prefix). Nothing guessed."""
    from api.services import fix_sheet as fs

    if not isinstance(context, dict) or not context:
        return None, None
    lines = [f"{fs.field_label(k) or k}: {v}" for k, v in context.items()
             if v not in (None, "") and not k.startswith("employee.")]
    return ("; ".join(lines) or None), fs.context_fields(context)["country"]


@lru_cache(maxsize=4096)
def _rule_yaml(check_id: str) -> dict:
    """The rule's own YAML entry, for findings stored without the rule's text (older runs, SF modules)."""
    from checks.rule_files import files_with, rules_in_file

    return next((r for p in files_with(check_id) for r in rules_in_file(p, check_id)), {})


def _sheet_detail(r: dict) -> dict:
    """How to fix, why, and the suggestion's basis for one fix-sheet row (see _SHEET_DETAIL_SQL). Text missing
    on the finding comes from the rule's YAML: its fix for this value (fix_map), why it matters, SAP impact."""
    from checks.fix_generator import FixGenerator

    ctx = _record_context(r.get("context"))[0]
    rule = _rule_yaml(str(r.get("check_id") or "")) if r.get("check_id") else {}
    how = r.get("record_fix") or r.get("value_fix") or r.get("rule_fix") or r.get("remediation_text")
    if not how and rule.get("fix_map"):
        how = FixGenerator().get_fix_instruction(str(r.get("current_value") or ""), rule["fix_map"])
        if how.endswith("Refer to rule documentation."):  # no entry for this value: the rule's one fix, if it has one
            how = (str(next(iter(rule["fix_map"].values()))).replace("{invalid_value}", str(r.get("current_value") or ""))
                   if len(rule["fix_map"]) == 1 else None)
    why_text = r.get("why_it_matters") or rule.get("why_it_matters")
    impact = r.get("sap_impact") or rule.get("sap_impact")
    why = " ".join(x for x in (why_text, impact and f"SAP impact: {impact}") if x)
    basis = None
    if r.get("suggested_value") not in (None, "") and r.get("suggestion_source"):
        basis = SOURCE_LABELS.get(r["suggestion_source"], r["suggestion_source"])
        if r.get("confidence"):
            basis += f", {r['confidence']} confidence"
    from api.services import fix_sheet as fs

    return {"record_context": ctx, **fs.context_fields(r.get("context")), "how_to_fix": how, "why": why or None,
            "authority": rule_sources.describe(rule_sources.source_of(r.get("check_id")), why_text),
            "suggestion_basis": basis}


async def _with_context(db: AsyncSession, tenant: Tenant, rows, version_key: str = "context_version") -> list[dict]:
    """Rows as dicts with each record's context filled (api.services.fix_sheet.record_contexts), so the sheet's
    Country and Employee status columns hold values for runs stored before records carried them, and with the
    record's full extracted row (api.services.fix_sheet.full_records)."""
    from api.services import fix_sheet as fs

    rows = [dict(r) for r in rows]
    by_run: dict[str, list[dict]] = {}
    for r in rows:
        by_run.setdefault(str(r.get(version_key) or ""), []).append(r)
    for vid, rs in by_run.items():
        if not vid:
            continue
        known = {r["record_key"]: r["context"] for r in rs if isinstance(r.get("context"), dict)}
        ctx = await fs.record_contexts(db, tenant.id, vid, [r["record_key"] for r in rs], known)
        for r in rs:
            r["context"] = ctx.get(r["record_key"]) or r.get("context")
            fs.derived_suggestion(r)
    await fs.full_records(db, tenant.id, rows, version_key)  # every field of the record, not only the failing one
    # the values a sheet's New value drop-down offers: the rule's, else what SAP accepts for the field
    sap_ctx: dict = {}
    for r in rows:
        allowed = _allowed_values(r.get("valid_values"), r.get("rule_module"), r["check_id"], limit=None)
        if not allowed and r.get("field") and r.get("scope"):
            allowed = await _sap_options(db, tenant, r, r["module"], sap_ctx)
        r["allowed"] = allowed
    return rows


async def _sheet_key(db: AsyncSession, tenant: Tenant) -> bytes:
    """The key that signs a fix sheet's stamp and row checks: the tenant's own secret, so a sheet from another
    tenant never matches. A rotated secret makes older sheets stale (export a fresh one)."""
    from api.services.crypto import tenant_jwt_secret

    secret = await tenant_jwt_secret(db, tenant.id)
    # ponytail: a tenant without a jwt_secret signs with its id, which catches edits by mistake but not a forger who
    # knows the id; give every tenant a secret (local auth already does) to close it.
    return str(secret or tenant.id).encode()


def _rule_text(check_id: object) -> Optional[str]:
    """``MM001: Base unit of measure is missing``: the rule id and its own words from the rule's YAML."""
    y = _rule_yaml(str(check_id or "")) if check_id else {}
    words = y.get("name") or y.get("description") or y.get("message")
    return f"{check_id}: {words}" if words else (str(check_id) if check_id else None)


def _fix_sheet_spec(title: str, columns: list, rows: list[dict]):
    """A fix sheet: only New value, Decision and Reason open for typing, a changed New value highlighted, and a short
    drop-down refusing a value off its list (the import checks every value either way)."""
    from api.services import fix_sheet as fs
    from api.services.branded_xlsx import ConditionalRule, SheetSpec

    return SheetSpec(title=title, rows=rows, columns=columns, note=_FILL_NOTE, protect=True,
                     strict_below=fs.OPTIONS_SHOWN,
                     rules=[ConditionalRule(column_key="new_value", kind="changed", against="current_code")])


def _rule_summary(rows: list[dict]):
    """The By rule sheet: rows to fix per rule and severity, most first."""
    from api.services.branded_xlsx import ColumnSpec, SheetSpec

    counts: dict[tuple, int] = {}
    for r in rows:
        k = (r["check_id"], r.get("rule_text"), r.get("severity"))
        counts[k] = counts.get(k, 0) + 1
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    return SheetSpec(
        title="By rule", note="Rows to fix per rule, by severity. Fix critical and high first.",
        columns=[ColumnSpec(key="check_id", header="Rule", kind="mono"), ColumnSpec(key="rule_text", header="Rule text"),
                 ColumnSpec(key="severity", header="Severity"), ColumnSpec(key="rows", header="Rows", kind="int")],
        rows=[{"check_id": c, "rule_text": t, "severity": sev, "rows": n}
              for (c, t, sev), n in sorted(counts.items(), key=lambda kv: (order.get(kv[0][2], 9), -kv[1], kv[0][0]))])


def _stamp_sheet(key: bytes, rows: list[dict], columns: list, export_id: str):
    """The hidden stamp sheet (api.services.fix_sheet.stamp): the run each object was exported from, the systems,
    the export time and the import columns' hash, signed, so the import can refuse a sheet from another run."""
    from datetime import datetime, timezone

    from api.services import fix_sheet as fs
    from api.services.branded_xlsx import ColumnSpec, SheetSpec

    meta = {"format": fs.META_FORMAT, "export": export_id,
            "runs": {r["module"]: str(r.get("context_version") or "") for r in rows},
            "systems": sorted({str(r.get("scope")) for r in rows if r.get("scope")}),
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "schema": fs.schema_hash(c.header for c in columns)}
    return SheetSpec(title=fs.META_SHEET, hidden=True, protect=True, rows=fs.stamp(key, meta),
                     columns=[ColumnSpec(key="key", header="Key", kind="raw"),
                              ColumnSpec(key="value", header="Value", kind="raw")])


# Rule keys that only describe a rule; two rules equal on every other key test the same thing.
_DESCRIPTIVE = frozenset({"id", "name", "description", "severity", "dimension", "message", "why_it_matters",
                          "rule_authority", "sap_impact", "fix_map", "record_fix_template", "s4_area", "s4_impact",
                          "simplification_item", "enabled", "auto_fix", "baseline", "family"})
_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


@lru_cache(maxsize=4096)
def _logic_sig(check_id: str) -> Optional[str]:
    """The rule's logic without its words, or None when the rule's YAML is not found (never merged)."""
    y = _rule_yaml(check_id)
    logic = {k: v for k, v in y.items() if k not in _DESCRIPTIVE}
    return json.dumps(logic, sort_keys=True, default=str) if logic else None


def _merge_duplicates(rows, key: bytes = b"") -> list[dict]:
    """One fix-sheet row per record, field and rule logic: rules in two objects (or two packs) that test the same
    field the same way show once, under the most severe, with the others named in Also flagged by and signed in
    the hidden Also fixes cell so one decision on the sheet closes every one of them on import. record_issues keeps
    a row per rule, so each object's score is unchanged."""
    from api.services import fix_sheet as fs

    out: list[dict] = []
    seen: dict[tuple, dict] = {}
    sibs: dict[int, list[dict]] = {}
    for r in rows:
        r = dict(r)
        sig = _logic_sig(str(r["check_id"])) if r.get("field") else None
        k = (r["record_key"], r["field"], sig)
        win = seen.get(k) if sig else None
        if win is None:
            if sig:
                seen[k] = r
            out.append(r)
            continue
        if _SEVERITY_RANK.get(str(r.get("severity")), 9) < _SEVERITY_RANK.get(str(win.get("severity")), 9):
            out[out.index(win)] = r
            seen[k] = r
            sibs[id(r)] = sibs.pop(id(win), []) + [win]
        else:
            sibs.setdefault(id(win), []).append(r)
    for r in out:
        others = sibs.get(id(r))
        if not others:
            continue
        r["also_flagged_by"] = "; ".join(t for t in (_rule_text(o["check_id"]) for o in others) if t)
        sig = fs.row_check(key, r.get("context_version"), r["module"], r["record_key"], r["check_id"])
        r["also_fixes"] = fs.also_fixes(key, sig, [(o["module"], o["check_id"]) for o in others])
    return out


def _readable(rows, value_at_risk: bool = False, key: bytes = b"") -> tuple[list, list[dict]]:
    """Fix-sheet rows in business words (api/services/fix_sheet.py): the key split into SAP-named columns, the
    record's name under its object's heading, the field's description and the rule's possible values. The ids the
    import reads stay at the end in grey under their old headers (_SHEET_COLUMNS), so old and new sheets import,
    with a hidden Row check signed with ``key`` (fix_sheet.row_check) that catches an edited id."""
    from api.services import fix_sheet as fs
    from api.services.branded_xlsx import ColumnSpec

    rows = [dict(r) for r in rows]
    keys = fs.key_columns(rows)
    for r in rows:
        allowed = r["allowed"] if "allowed" in r else _allowed_values(r.get("valid_values"), r.get("rule_module"), r["check_id"])
        parts = dict(fs.split_key(r["record_key"]))
        r.update({f"key:{k}": parts.get(k) for k in keys})
        r.update(object_name=module_label(r["module"]), record_text=fs.readable_key(r["record_key"]),
                 field_name=fs.field_label(r["field"]), sap_field=fs.sap_field(r["field"]), sf_location=fs.sf_location(r["field"]), sap_location=fs.customer_location(r["field"], r.get("module")) or fs.mm_location(r["field"]), current_text=fs.with_meaning(r["current_value"], allowed),
                 suggested_text=fs.with_meaning(r["suggested_value"], allowed), possible=fs.possible_values(allowed),
                 options=fs.options(r.get("suggested_value"), allowed), rule_text=_rule_text(r["check_id"]),
                 current_code=r["current_value"],
                 row_check=fs.row_check(key, r.get("context_version"), r["module"], r["record_key"], r["check_id"]),
                 **_sheet_detail(r))
    first = [f for f, _ in fs.split_key(rows[0]["record_key"])] if rows else []
    cols = [ColumnSpec(key="object_name", header="Object name")] if len({r["module"] for r in rows}) > 1 else []
    cols += ([ColumnSpec(key=f"key:{k}", header=fs.key_header(k), kind="mono") for k in keys] if keys
             else [ColumnSpec(key="record_text", header="Key")])
    cols += [
        ColumnSpec(key="name", header=fs.name_header(keys or first)),
        *fs.context_specs(),
        ColumnSpec(key="record_context", header="Record context",
                   help="The record's own codes (company, country, status, type) to pick the right value."),
        ColumnSpec(key="field_name", header="Field description"),
        ColumnSpec(key="sap_field", header="SAP field", kind="mono"),
        *([ColumnSpec(key="sf_location", header="Where to fix in SuccessFactors",
                      help="The standard Employee Central screen that holds the field. Your tenant may name it differently.")]
          if any(r.get("sf_location") for r in rows) else []),
        *([ColumnSpec(key="sap_location", header="Where to fix in SAP",
                      help="The standard SAP transaction and screen tab (or material master view) that holds the field, with "
                           "the S/4 equivalent. Your system's screen layout may move a field.")]
          if any(r.get("sap_location") for r in rows) else []),
        ColumnSpec(key="rule_text", header="Rule", help="The rule's id and its own words."),
        ColumnSpec(key="message", header="Problem", help="Why this record fails the rule."),
        ColumnSpec(key="severity", header="Severity"),
        ColumnSpec(key="how_to_fix", header="How to fix", help="The rule's instruction for this record or value."),
        ColumnSpec(key="why", header="Why it matters", help="What breaks in SAP while the value stays wrong."),
        ColumnSpec(key="authority", header="Rule source",
                   help="Where the rule comes from: the SAP citation it carries, the SAP dictionary object that proves "
                        "it (check table, domain, key), or Meridian practice with its reason."),
        ColumnSpec(key="current_text", header="Current value"),
        ColumnSpec(key="possible", header="Possible values"),
        ColumnSpec(key="suggested_text", header="Suggested value"),
        ColumnSpec(key="suggestion_basis", header="Suggestion basis",
                   help="Where the suggestion came from and how sure the rule is."),
    ]
    if value_at_risk:
        cols.append(ColumnSpec(key="value_at_risk", header="Value at risk", kind="money"))
    if any(r.get("also_flagged_by") for r in rows):
        cols.append(ColumnSpec(key="also_flagged_by", header="Also flagged by",
                               help="Other rules that test this field the same way; your decision closes them too."))
    cols += [
        ColumnSpec(key="new_value", header="New value", kind="raw", row_choices_key="options", editable=True,
                   help="Pick from the drop-down (suggested value first) or type the code. A changed value turns amber. A value typed into the failing field's own column to the right is read too."),
        ColumnSpec(key="decision", header="Decision", choices=tuple(DECISIONS), editable=True,
                   help="fix takes the suggested value; not an issue and accept risk need a Reason."),
        ColumnSpec(key="reason", header="Reason", editable=True),
    ]
    cols += [ColumnSpec(key=k, header=h, kind="mono", muted=True) for k, h in _SHEET_COLUMNS
             if k in ("module", "record_key", "check_id")]
    cols += [ColumnSpec(key="row_check", header=fs.ROW_CHECK, kind="raw", muted=True, hidden=True),
             ColumnSpec(key="current_code", header="Current code", kind="raw", muted=True, hidden=True),
             ColumnSpec(key="also_fixes", header=fs.ALSO_FIXES, kind="raw", muted=True, hidden=True)]
    # then every field of the record as extracted, the failing one included (after the import columns, so a filled
    # sheet imports as before)
    return cols + fs.record_specs(rows), rows




@router.get("/export/per-object")
async def export_per_object(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    check_id: Optional[str] = None,
    severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|blocking)$", description="blocking = critical or high"),
    status: Optional[str] = Query("open", pattern="^(open|all|to_fix|proposed|approved|awaiting_load|sent|not_an_issue|fixed)$"),
    assigned: Optional[str] = None,
    proposed: Optional[bool] = None,
    due: Optional[str] = Query(None, pattern="^(overdue|today|week)$"),
    part: Optional[str] = Query(None, max_length=200),
    system: Optional[str] = Query(None, max_length=100),
    batch_id: Optional[uuid.UUID] = Query(None, description="only the records with an item in this fix batch, in any state"),
    policy: Optional[str] = Query(None, max_length=100, description="a policy pack or pack:class (sox:vendor_bank)"),
    q: Optional[str] = Query(None, max_length=200),
    sort: Optional[str] = Query(None, max_length=80, description="the order of /work/records: severity, age, value, due "
                                                                 "and/or owner, a leading minus for descending"),
    since: Optional[uuid.UUID] = Query(None, description=_SINCE_DESC),
    wave: Optional[uuid.UUID] = Query(None, description=_WAVE_DESC),
    verdict: Optional[str] = Query(None, pattern=_VERDICT_PATTERN, description=_VERDICT_DESC),
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    export_to: list[Scope] = Depends(export_scopes),
):
    """One workbook, a sheet per object: the records to fix and what each is worth.

    Built for a steward working one object at a time: the Summary sheet ranks objects by value at
    risk, and each object's sheet carries its records with the same New value / Decision / Reason
    columns as /work/export, so it can be filled in and imported straight back.

    Value at risk is the check's cost at risk shared across its failing records. It is an
    attribution, not a saving: the same value is reported by every record the check fails on, so
    per-object totals are meaningful but must not be summed across objects for the same check.
    """
    from api.services.branded_xlsx import ColumnSpec, SheetSpec, build_workbook, xlsx_filename, xlsx_response

    await _rls(db, tenant)
    sel = await _rows(db, tenant, version_id, scope)
    vid = sel.vid or "current"
    order_joins, order_by = _sort_sql(_parse_sort(sort))
    where, p = _records_where(tenant, sel, request, None, check_id, severity, status, assigned, proposed, q, due, part,
                              system, batch_id, policy)
    wclauses, wp, _wave = await _wave_filter(db, tenant, wave, verdict)
    where += wclauses
    p.update(wp)
    if xw := scopes_where(export_to, "w.scope", "w.module", p):  # a scoped caller exports only its objects
        where.append(xw)
    await _since(db, tenant, sel, since, None, where, p)
    check_filter = "AND fr.check_id = :c" if check_id else ""
    rows = (await db.execute(text(f"""
        WITH auto AS (
            SELECT f.version_id, f.check_id, e->>'record_key' AS record_key, e->>'proposed_value' AS value,
                   e->>'confidence' AS conf, e->>'fix_instruction' AS fix_instruction
              FROM findings f, jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                         THEN f.record_fixes ELSE '[]'::jsonb END) e
             WHERE {_auto_runs(sel)} AND e->>'proposed_value' IS NOT NULL)
        SELECT w.module, w.record_key, w.scope, w.name, fr.check_id, f.severity, f.details->>'message' AS message,
               f.details->>'field_checked' AS field, f.module AS rule_module,
               f.rule_context->'valid_values_with_labels' AS valid_values,
               fr.field_values ->> (f.details->>'field_checked') AS current_value,
               COALESCE(a.value, CASE WHEN jsonb_typeof(f.value_fix_map) = 'object' THEN
                        f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked')) ->> 'suggested_value' END)
                 AS suggested_value,
               {_SHEET_DETAIL_SQL},
               CASE WHEN COALESCE(f.affected_count, 0) > 0
                    THEN ROUND(COALESCE(f.cost_at_risk, 0)::numeric / f.affected_count, 2) ELSE 0 END
                 AS value_at_risk
          FROM work_records w
          JOIN finding_records fr ON fr.version_id = w.version_id AND fr.module = w.module AND fr.record_key = w.record_key
          JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
          LEFT JOIN auto a ON a.version_id = fr.version_id AND a.check_id = fr.check_id AND a.record_key = fr.record_key
          {order_joins}
         WHERE {' AND '.join(where)} {check_filter}
         ORDER BY w.module, {order_by}, w.record_key, fr.check_id"""), p)).mappings().all()

    from api.services import fix_sheet as fs

    by_object: dict[str, list[dict]] = {}
    key = await _sheet_key(db, tenant)
    for r in _merge_duplicates(fs.active_only(await _with_context(db, tenant, rows)), key):
        by_object.setdefault(r["module"], []).append(r)

    sheets = [SheetSpec(
        title="Summary",
        note="Records to fix per object, ranked by value at risk. Value at risk is an attribution of "
             "each check's cost across its failing records, not a saving.",
        columns=[ColumnSpec(key="module", header="Object", kind="text"),
                 ColumnSpec(key="records", header="Records", kind="int"),
                 ColumnSpec(key="checks", header="Checks", kind="int"),
                 ColumnSpec(key="critical", header="Critical", kind="int"),
                 ColumnSpec(key="value_at_risk", header="Value at risk", kind="money")],
        rows=[{"module": module_label(m),
               "records": len(v),
               "checks": len({x["check_id"] for x in v}),
               "critical": sum(1 for x in v if x["severity"] == "critical"),
               "value_at_risk": round(sum(float(x["value_at_risk"] or 0) for x in v), 2)}
              for m, v in sorted(by_object.items(), key=lambda kv: -sum(float(x["value_at_risk"] or 0) for x in kv[1]))],
    )]
    every: list = []
    columns: list = []
    for mod, items in sorted(by_object.items()):
        columns, readable = _readable(items, value_at_risk=True, key=key)
        sheets.append(_fix_sheet_spec(module_label(mod), columns, readable))
        every += readable
    if every:
        sheets += [_rule_summary(every), _stamp_sheet(key, every, columns, vid)]
    data = build_workbook(tenant_name=tenant.name, run_label=None, run_id=vid,
                          title="Records to fix by object", sheets=sheets, instructions=_CLEAN_STEPS)
    return xlsx_response(data, xlsx_filename("records-to-fix-by-object", vid))


@router.post("/import")
async def import_sheet(
    request: Request,
    version_id: Optional[uuid.UUID] = None,
    scope: WorkScope = _SCOPE,
    db: AsyncSession = Depends(get_db),
    tenant: Tenant = Depends(get_tenant),
    role: str = Depends(require_permission("propose")),
):
    """Read a filled-in fix sheet (from /work/export) back as decisions: a New value is an edit, a Decision of
    fix accepts the suggested value, not an issue / accept risk sign the issue off with the Reason. With
    ``scope=current`` each row goes to the run its object is read from in the current state.

    A sheet carrying Meridian's stamp (api.services.fix_sheet.stamp) must come from this tenant, from the run each
    object is read from now, with its import columns in place and every row's grey ids unchanged; a typed New value
    must be one the rule, the field's domain or the live system lists. A value outside only the SAP-standard baseline
    list is applied with a warning. ``counts`` gives applied, skipped, rejected and warned rows, each with its reason."""
    import io

    from openpyxl import load_workbook

    from api.services import fix_sheet as fs

    form = await request.form()
    upload = form.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(status_code=400, detail="Attach the fix sheet as 'file'.")
    content = await upload.read()
    if len(content) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 25 MB.")
    if content[:4] != b"PK\x03\x04":
        raise HTTPException(status_code=422, detail="This is not an .xlsx file.")
    from api.services import zip_guard

    try:
        zip_guard.check(content)
    except zip_guard.ZipRejected as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise HTTPException(status_code=422, detail="The workbook could not be read.")
    await _rls(db, tenant)
    key = await _sheet_key(db, tenant)
    meta, bad_stamp = fs.read_stamp(key, wb)
    if bad_stamp:
        raise HTTPException(status_code=422, detail=bad_stamp + " Export a fresh sheet.")
    # Any sheet with the required columns is importable: the per-object workbook has one sheet per
    # object, and a steward fills those in directly rather than a single combined sheet.
    required = {"module", "record_key", "check_id", "new_value", "decision"}
    sheets = []
    for name in wb.sheetnames:
        it = wb[name].iter_rows(values_only=True)
        header = [str(h or "").strip() for h in next(it, ())]
        col: dict[str, Any] = {key: header.index(h) for key, h in _SHEET_COLUMNS if h in header}
        if required <= set(col):
            if meta and fs.schema_hash(header) != meta.get("schema"):
                raise HTTPException(status_code=422, detail=f"Sheet '{name}': the import columns were moved, renamed "
                                                            "or deleted. Export a fresh sheet.")
            col["row_check"] = header.index(fs.ROW_CHECK) if fs.ROW_CHECK in header else len(header) + 1
            if fs.ALSO_FIXES in header:
                col["also_fixes"] = header.index(fs.ALSO_FIXES)
            # The record's own fields (fix_sheet.record_specs) sit after the import columns; a steward who types the
            # new value into the failing field's own column (COMPINFO.CURRENCY) means it as the New value.
            col["rec"] = {i: f for i, h in enumerate(header) if (f := fs.record_field_of(h))}
            sheets.append((name, it, col))
    if not sheets:
        raise HTTPException(
            status_code=422,
            detail=f"No sheet has the fix-sheet columns: export one from Meridian first "
                   f"(expected headers incl. {', '.join(sorted(required))}).")
    items: list = []
    skipped: list = []
    rejected: list = []
    warnings: list = []
    label: dict = {}
    sibling: set = set()  # ids of decisions copied from a merged row's "Also fixes"; skipped quietly when moot
    in_record: dict = {}  # id -> the row's record-field cells, for rows edited in the failing field's own column
    runs = (meta or {}).get("runs") or {}
    for sheet_name, it, col in sheets:
        for n, row in enumerate(it, start=2):
            cell = lambda k: (None if k not in col or col[k] >= len(row) or row[col[k]] is None
                              else str(row[col[k]]).strip())
            new, decision, reason = cell("new_value"), (cell("decision") or "").lower(), cell("reason")
            rec = {f: ("" if row[i] is None else str(row[i]).strip()) for i, f in col["rec"].items() if i < len(row)}
            if not new and not decision:
                if not rec:
                    continue
                # no New value or Decision: an edit typed into the failing field's own column, resolved once the
                # run says which field the row fails on and what it held (below)
                module, record_key, check = cell("module") or "", cell("record_key") or "", cell("check_id")
                if meta and (module not in runs or cell("row_check") != fs.row_check(key, runs[module], module, record_key, check)):
                    continue
                items.append(Decision(module=module, record_key=record_key, check_id=check, action="edit", value=None,
                                      note=reason))
                label[id(items[-1])] = f"{sheet_name} row {n}"
                in_record[id(items[-1])] = rec
                continue
            action = "edit" if new else DECISIONS.get(decision)
            if action is None:
                skipped.append(f"{sheet_name} row {n}: decision '{decision}' is not fix, not an issue or accept risk")
                continue
            if action in ("not_an_issue", "accept_risk") and not reason:
                skipped.append(f"{sheet_name} row {n}: a sign-off needs a reason")
                continue
            module, record_key, check = cell("module") or "", cell("record_key") or "", cell("check_id")
            if meta and (module not in runs or cell("row_check") != fs.row_check(key, runs[module], module, record_key, check)):
                rejected.append(f"{sheet_name} row {n}: the grey key columns (Object, Record, Check) were changed; "
                                "export a fresh sheet")
                continue
            also = fs.read_also_fixes(key, cell("row_check") or "", cell("also_fixes")) if meta else []
            if also is None:
                rejected.append(f"{sheet_name} row {n}: the Also fixes column was changed; export a fresh sheet")
                continue
            items.append(Decision(module=module, record_key=record_key, check_id=check, action=action, value=new,
                                  note=reason))
            label[id(items[-1])] = f"{sheet_name} row {n}"
            # One merged row stands for the same fix under other checks with identical logic: apply it to each.
            for s_module, s_check in also:
                items.append(Decision(module=s_module, record_key=record_key, check_id=s_check, action=action,
                                      value=new, note=reason))
                label[id(items[-1])] = f"{sheet_name} row {n} (also fixes {s_check})"
                sibling.add(id(items[-1]))

    def result(updated: int = 0, rows_n: int = 0, draft: Optional[str] = None) -> dict:
        return {"updated": updated, "draft_batch_id": draft, "rows": rows_n, "skipped": skipped[:50],
                "rejected": rejected[:50], "warnings": warnings[:50],
                "counts": {"applied": rows_n, "skipped": len(skipped), "rejected": len(rejected), "warned": len(warnings)}}

    if not items:
        return result()
    if len(items) - len(in_record) > MAX_IMPORT:
        raise HTTPException(status_code=400, detail=f"More than {MAX_IMPORT} decisions in one file; split it.")
    sel = await _rows(db, tenant, version_id, scope)
    moved = sorted({i.module for i in items if meta and id(i) not in sibling
                    and str(runs.get(i.module)) != str(sel.version_of(i.module))})
    if moved:
        raise HTTPException(status_code=409, detail=f"The sheet was exported from another run of "
                                                    f"{', '.join(module_label(m) for m in moved)} than the one shown "
                                                    "now. Export a fresh sheet and copy your entries over.")
    by_run: dict[str, list[Decision]] = {}
    for i in items:
        run = sel.version_of(i.module)
        if run is None or (id(i) in sibling and str(runs.get(i.module)) != str(run)):
            if id(i) in sibling:
                continue
            skipped.append(f"{i.record_key} {i.check_id}: {i.module} is not in the current state")
            continue
        by_run.setdefault(run, []).append(i)
    updated, rows_n, draft = 0, 0, None
    sap_ctx: dict = {}
    # One transaction for every run: a group that fails (409, 403, ...) leaves no earlier run's decisions behind.
    try:
        for run, group in by_run.items():
            failing = {(r["module"], r["record_key"], r["check_id"]): r for r in (await db.execute(text("""
                WITH auto AS (
                    SELECT f.check_id, e->>'record_key' AS record_key, e->>'proposed_value' AS value
                      FROM findings f, jsonb_array_elements(CASE WHEN jsonb_typeof(f.record_fixes) = 'array'
                                                                 THEN f.record_fixes ELSE '[]'::jsonb END) e
                     WHERE f.version_id = CAST(:v AS uuid) AND e->>'proposed_value' IS NOT NULL)
                SELECT fr.module, fr.record_key, fr.check_id, f.module AS rule_module, w.scope,
                       f.details->>'field_checked' AS field, f.rule_context->'valid_values_with_labels' AS valid_values,
                       fr.field_values ->> (f.details->>'field_checked') AS current_value,
                       COALESCE(a.value, CASE WHEN jsonb_typeof(f.value_fix_map) = 'object' THEN
                                f.value_fix_map -> (fr.field_values ->> (f.details->>'field_checked')) ->> 'suggested_value' END)
                         AS suggested_value
                  FROM finding_records fr
                  JOIN unnest(CAST(:m AS text[]), CAST(:k AS text[]), CAST(:c AS text[])) AS x(module, record_key, check_id)
                    ON fr.module = x.module AND fr.record_key = x.record_key AND fr.check_id = x.check_id
                  JOIN findings f ON f.version_id = fr.version_id AND f.check_id = fr.check_id
                  LEFT JOIN work_records w ON w.version_id = fr.version_id AND w.module = fr.module AND w.record_key = fr.record_key
                  LEFT JOIN auto a ON a.check_id = fr.check_id AND a.record_key = fr.record_key
                 WHERE fr.version_id = CAST(:v AS uuid)"""),
                {"v": run, "m": [i.module for i in group], "k": [i.record_key for i in group],
                 "c": [i.check_id or "" for i in group]})).mappings().all()}
            kept = []
            inactive = await _inactive_hr(db, tenant, run, [i for i in group if i.action in ("accept", "edit")])
            for i in group:
                if (i.module, i.record_key) in inactive:
                    skipped.append(f"{label[id(i)]}: {i.record_key} is an inactive employee; fixes apply to active employees only")
                    continue
                found = failing.get((i.module, i.record_key, i.check_id))
                if id(i) in in_record:
                    typed = fs.typed_in_record(in_record[id(i)], found and found["field"], found and found["current_value"])
                    if typed is None:
                        continue  # the row's own field column is unchanged: nothing was entered for it
                    i.value = typed
                    warnings.append(f"{label[id(i)]}: '{typed}' read from the {(found or {}).get('field')} column; next time put "
                                    "it in New value")
                if found is None:
                    if id(i) in sibling:
                        continue
                    skipped.append(f"{label[id(i)]}: {i.record_key} {i.check_id} does not fail this check in the run")
                    continue
                if i.action == "edit":
                    allowed = _allowed_values(found["valid_values"], found["rule_module"], found["check_id"], limit=None)
                    source = "rule"
                    if not allowed and found["field"] and found["scope"]:
                        allowed, source = await _sap_options(db, tenant, dict(found), i.module, sap_ctx, with_source=True)
                    field = fs.field_label(found["field"]) or found["field"]
                    verdict = fs.value_check(str(i.value), allowed, found["suggested_value"], source != "baseline")
                    if verdict == "reject":
                        rejected.append(f"{label[id(i)]}: '{i.value}' is not an allowed value for {field}")
                        continue
                    if verdict == "warn":
                        warnings.append(f"{label[id(i)]}: '{i.value}'. Not in the standard SAP list for {field}; "
                                        "check it exists in the target system")
                kept.append(i)
            if not kept:
                continue
            out = await _apply_decisions(DecideBody(version_id=uuid.UUID(run), items=kept), request, db, tenant, role)
            updated += out["updated"]
            rows_n += len(kept)
            draft = out["draft_batch_id"] or draft
        mails = await _tell_owners(db, tenant, draft)
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    _dispatch(mails)
    work_analytics.forget(tenant.id)
    return result(updated, rows_n, draft)
