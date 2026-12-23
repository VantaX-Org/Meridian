"""Learned monitors: breaks from the baseline Meridian learns from its own run history (api/services/learned_monitors.py).

GET lists the latest run's breaks with the baseline each used and, per object, how many earlier runs it has (an object
under the minimum is "learning" and raises nothing). Stewards acknowledge, mark expected (exclude the run from later
baselines, or accept it as the new normal) or snooze a break; each is audited. A break outside the usual range but below a raised learned minimum is listed apart
(``below_minimum``): it raises nothing, and confirming it (acknowledge) lowers the minimum. Explain asks the model for a wording of
the figures; only sentences whose numbers are in the figures are kept, else the deterministic text stands.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import Tenant, get_db, get_tenant
from api.routes.mining import field_text
from api.routes.record_issues import _rls
from api.services import learned_monitors as lm
from api.services.learned_monitors_interim import interim_sentence
from api.services.receipt_math import rule_names
from api.services.version_status import finished_sql
from api.services.rbac import current_user_label, require_permission, write_audit

FIELD_METRICS = ("blank_pct", "distinct_pct", "pattern_pct", "unparse_pct", *lm.RANGE)  # metrics of one TABLE.FIELD

router = APIRouter(prefix="/api/v1/aletheia/monitors", tags=["aletheia"])

COLS = """b.id::text, b.version_id::text, v.run_number, b.module, b.kind, b.metric, b.subject_code, b.severity,
          b.expected_low, b.expected_high, b.median, b.observed, b.baseline_runs, b.baseline_run_ids, b.method,
          b.status, b.baseline_effect, b.snoozed_until, b.decided_by, b.decided_at, b.note, b.explanation,
          b.detected_at, v.run_at, b.source"""


class Citation(BaseModel):
    run_id: str
    run_number: Optional[int] = None
    run_at: Optional[str] = None
    role: Literal["baseline", "current"]


class Explanation(BaseModel):
    source: Literal["ai", "template"]
    sentences: list[str]
    dropped: int = 0


class BreakOut(BaseModel):
    id: str
    version_id: str
    run_number: Optional[int] = None
    module: str
    kind: Literal["volume_drop", "volume_spike", "fail_rate_jump", "score_drop", "field_emptied", "cardinality_shift",
                  "pattern_shift", "format_break", "range_shift"]
    metric: Literal["records", "score", "fail_rate", "blank_pct", "distinct_pct", "pattern_pct", "unparse_pct", "num_mean", "num_max",
                    "num_min", "date_max", "date_min"]
    subject_code: str
    subject_description: Optional[str] = None
    severity: Literal["critical", "high", "medium", "low"]
    expected_low: Optional[float] = None
    expected_high: Optional[float] = None
    median: Optional[float] = None
    observed: float
    baseline_runs: int
    method: str
    status: Literal["open", "acknowledged", "expected", "snoozed", "below_minimum"]
    baseline_effect: Optional[Literal["exclude", "accept"]] = None
    snoozed_until: Optional[str] = None
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None
    note: Optional[str] = None
    explanation: Explanation
    citations: list[Citation]
    detected_at: str
    source: Literal["run", "interim"] = "run"


class Coverage(BaseModel):
    module: str
    run_id: str
    run_number: Optional[int] = None
    baseline_runs: int
    min_runs: int
    state: Literal["learning", "active"]
    breaks: int


class ThresholdMove(BaseModel):
    break_id: str
    run_number: Optional[int] = None
    decision: Literal["expected", "confirmed"]
    effect: float
    result: Literal["raised", "lowered", "kept"]
    min_effect_after: float
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None


class Threshold(BaseModel):
    """One monitor's minimum effect: what it is now, the fixed floor and ceiling, and the decisions that moved it."""
    module: str
    metric: Literal["records", "score", "fail_rate", "blank_pct", "distinct_pct", "pattern_pct", "unparse_pct", "num_mean", "num_max",
                    "num_min", "date_max", "date_min"]
    subject_code: str
    subject_description: Optional[str] = None
    min_effect: float
    floor: float
    ceiling: float
    window_days: int
    moves: list[ThresholdMove]


class MonitorsOut(BaseModel):
    min_runs: int
    history: int
    coverage: list[Coverage]
    breaks: list[BreakOut]
    thresholds: list[Threshold] = []
    below_minimum: list[BreakOut] = []  # outside the usual range, below a raised minimum: no alert, confirm to lower it
    interim: list[BreakOut] = []  # found between full runs: extraction landed, analysis not finished


def _iso(x) -> Optional[str]:
    return x.isoformat() if x else None


async def _shape(db: AsyncSession, tenant: Tenant, rows) -> list[BreakOut]:
    """Rows of COLS as BreakOut: rule and field text, the explanation (cached or deterministic), the run citations."""
    if not rows:
        return []
    ids = {r[1] for r in rows} | {i for r in rows for i in (r[13] or [])}
    runs = {r[0]: (r[1], r[2]) for r in (await db.execute(text(
        "SELECT id::text, run_number, run_at FROM analysis_versions WHERE tenant_id = :t "
        "AND id = ANY(CAST(:ids AS uuid[]))"), {"t": str(tenant.id), "ids": sorted(ids)})).fetchall()}
    names = await rule_names(db, tenant, sorted({r[6] for r in rows if r[5] == "fail_rate"}))
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        desc = names.get(r[6]) if r[5] == "fail_rate" else field_text(r[6], r[3]) if r[5] in FIELD_METRICS else None
        b = {"kind": r[4], "metric": r[5], "subject_code": r[6], "expected_low": r[8], "expected_high": r[9],
             "median": r[10], "observed": r[11], "baseline_runs": r[12], "method": r[14]}
        exp = r[21] or lm.explanation(lm.facts(b, desc), None)
        if r[24] == "interim":
            exp = {**exp, "sentences": [interim_sentence(r[11]), *exp["sentences"]]}
        cites = [Citation(run_id=i, run_number=runs.get(i, (None, None))[0], run_at=_iso(runs.get(i, (None, None))[1]),
                          role="baseline") for i in (r[13] or [])]
        cites.append(Citation(run_id=r[1], run_number=r[2], run_at=_iso(r[23]), role="current"))
        status = "open" if r[15] == "snoozed" and r[17] and r[17] <= now else r[15]
        out.append(BreakOut(id=r[0], version_id=r[1], run_number=r[2], module=r[3], kind=r[4], metric=r[5],
                            subject_code=r[6], subject_description=desc, severity=r[7], expected_low=r[8],
                            expected_high=r[9], median=r[10], observed=r[11], baseline_runs=r[12], method=r[14],
                            status=status, baseline_effect=r[16], snoozed_until=_iso(r[17]), decided_by=r[18],
                            decided_at=_iso(r[19]), note=r[20], explanation=Explanation(**exp), citations=cites,
                            detected_at=_iso(r[22]) or "", source=r[24]))
    return out


async def _thresholds(db: AsyncSession, tenant: Tenant, modules: list[str]) -> list[Threshold]:
    """Learned minimum effects of the monitors that stewards' decisions touched in the window, with those decisions."""
    since = datetime.now(timezone.utc) - timedelta(days=lm.LEARN_DAYS)
    ev = lm.monitor_events((await db.execute(text(lm.EVENTS_SQL), {"tid": str(tenant.id), "m": None, "since": since})).fetchall())
    keys = sorted(k for k in ev if k[0] in modules)
    names = await rule_names(db, tenant, sorted({k[2] for k in keys if k[1] == "fail_rate"}))
    out = []
    for module, metric, subject in keys:
        L = lm.learn(metric, ev[(module, metric, subject)])
        out.append(Threshold(
            module=module, metric=metric, subject_code=subject, min_effect=L["min_effect"], floor=L["floor"],
            ceiling=L["ceiling"], window_days=lm.LEARN_DAYS,
            subject_description=names.get(subject) if metric == "fail_rate" else field_text(subject, module) if metric in FIELD_METRICS else None,
            moves=[ThresholdMove(break_id=m["id"], run_number=m["run_number"], decision=m["decision"], effect=m["effect"],
                                 result=m["result"], min_effect_after=m["min_effect"], decided_by=m["decided_by"],
                                 decided_at=_iso(m["decided_at"])) for m in reversed(L["moves"])]))
    return out


@router.get("", response_model=MonitorsOut, dependencies=[Depends(require_permission("view"))])
async def monitors(version_id: Optional[uuid.UUID] = None, limit: int = Query(300, ge=1, le=1000),
                   db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> MonitorsOut:
    """The latest finished run's breaks (or ``version_id``'s), and per object the earlier runs its baseline has."""
    await _rls(db, tenant)
    t = str(tenant.id)
    run = (await db.execute(text(f"""
        SELECT id::text, run_number, run_at, metadata->>'system_id' FROM analysis_versions
         WHERE tenant_id = :t AND {finished_sql()} AND COALESCE(metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
           AND metadata->>'archived' IS DISTINCT FROM 'true'
           AND (CAST(:vid AS uuid) IS NULL OR id = CAST(:vid AS uuid))
         ORDER BY run_at DESC LIMIT 1"""), {"t": t, "vid": str(version_id) if version_id else None})).fetchone()
    if not run:
        return MonitorsOut(min_runs=lm.MIN_RUNS, history=lm.HISTORY, coverage=[], breaks=[])
    mods = [r[0] for r in (await db.execute(text(
        "SELECT jsonb_object_keys(dqs_summary) FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = :t "
        "AND jsonb_typeof(dqs_summary) = 'object'"), {"v": run[0], "t": t})).fetchall()]
    cov = []
    for m in sorted(mods):
        n = (await db.execute(text(f"""
            SELECT count(*) FROM analysis_versions WHERE tenant_id = :t AND {finished_sql()} AND run_at < :at
               AND COALESCE(metadata->>'purpose', '') NOT IN ('process_discovery', 'process_evidence')
               AND metadata->>'archived' IS DISTINCT FROM 'true'
               AND metadata->>'system_id' IS NOT DISTINCT FROM CAST(:sid AS text) AND dqs_summary ? :m"""),
            {"t": t, "at": run[2], "sid": run[3], "m": m})).scalar() or 0
        k = (await db.execute(text("SELECT count(*) FROM learned_monitor_breaks WHERE tenant_id = :t "
                                   "AND version_id = CAST(:v AS uuid) AND module = :m AND status <> 'below_minimum'"), {"t": t, "v": run[0], "m": m})).scalar() or 0
        n = min(int(n), lm.HISTORY)
        cov.append(Coverage(module=m, run_id=run[0], run_number=run[1], baseline_runs=n, min_runs=lm.MIN_RUNS,
                            state="active" if n >= lm.MIN_RUNS else "learning", breaks=int(k)))
    rows = (await db.execute(text(f"""
        SELECT {COLS} FROM learned_monitor_breaks b JOIN analysis_versions v ON v.id = b.version_id
         WHERE b.tenant_id = :t AND b.version_id = CAST(:v AS uuid) AND b.status <> 'below_minimum'
         ORDER BY CASE b.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                  b.module, b.kind, b.subject_code LIMIT :n"""), {"t": t, "v": run[0], "n": limit})).fetchall()
    quiet = (await db.execute(text(f"""
        SELECT {COLS} FROM learned_monitor_breaks b JOIN analysis_versions v ON v.id = b.version_id
         WHERE b.tenant_id = :t AND b.version_id = CAST(:v AS uuid) AND b.status = 'below_minimum'
         ORDER BY b.module, b.kind, b.subject_code LIMIT :n"""), {"t": t, "v": run[0], "n": limit})).fetchall()
    interim = []
    if not version_id:  # the latest state only: open breaks of syncs whose analysis is newer than this run and unfinished
        irows = (await db.execute(text(f"""
            SELECT {COLS} FROM learned_monitor_breaks b JOIN analysis_versions v ON v.id = b.version_id
             WHERE b.tenant_id = :t AND b.source = 'interim' AND b.status IN ('open', 'snoozed')
               AND NOT ({finished_sql('v.status')}) AND v.run_at > :at
             ORDER BY CASE b.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                      b.module, b.kind LIMIT :n"""), {"t": t, "at": run[2], "n": limit})).fetchall()
        interim = await _shape(db, tenant, irows)
    return MonitorsOut(min_runs=lm.MIN_RUNS, history=lm.HISTORY, coverage=cov, breaks=await _shape(db, tenant, rows),
                       below_minimum=await _shape(db, tenant, quiet), thresholds=await _thresholds(db, tenant, sorted(mods)), interim=interim)


async def _get(db: AsyncSession, tenant: Tenant, bid: uuid.UUID):
    await _rls(db, tenant)
    r = (await db.execute(text(f"""
        SELECT {COLS} FROM learned_monitor_breaks b JOIN analysis_versions v ON v.id = b.version_id
         WHERE b.id = CAST(:id AS uuid) AND b.tenant_id = :t"""), {"id": str(bid), "t": str(tenant.id)})).fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Break not found")
    return r


async def _decide(db: AsyncSession, tenant: Tenant, request: Request, bid: uuid.UUID, action: str, status: str,
                  effect: Optional[str], until: Optional[datetime], note: Optional[str]) -> BreakOut:
    r = await _get(db, tenant, bid)
    if r[15] == "below_minimum" and action != "acknowledge":
        raise HTTPException(status_code=409, detail="A break below the minimum can only be confirmed")
    await db.execute(text("""
        UPDATE learned_monitor_breaks SET status = :s, baseline_effect = :e, snoozed_until = :u, decided_by = :by,
               decided_at = now(), note = :n WHERE id = CAST(:id AS uuid) AND tenant_id = :t"""),
                     {"s": status, "e": effect, "u": until, "by": current_user_label(), "n": note, "id": str(bid),
                      "t": str(tenant.id)})
    await write_audit(db, tenant.id, request, f"learned_monitor.{action}", "learned_monitor_break", str(bid),
                      {"status": r[15], "baseline_effect": r[16]},
                      {"status": status, "baseline_effect": effect, "snoozed_until": _iso(until), "note": note,
                       "kind": r[4], "module": r[3], "subject": r[6]})
    await db.commit()
    return (await _shape(db, tenant, [await _get(db, tenant, bid)]))[0]


class NoteIn(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


class ExpectedIn(NoteIn):
    effect: Literal["exclude", "accept"] = "exclude"


class SnoozeIn(NoteIn):
    days: int = Field(7, ge=1, le=90)


@router.post("/{break_id}/acknowledge", response_model=BreakOut, dependencies=[Depends(require_permission("mdm.write"))])
async def acknowledge(break_id: uuid.UUID, request: Request, body: Optional[NoteIn] = None,
                      db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> BreakOut:
    return await _decide(db, tenant, request, break_id, "acknowledge", "acknowledged", None, None, body.note if body else None)


@router.post("/{break_id}/expected", response_model=BreakOut, dependencies=[Depends(require_permission("mdm.write"))])
async def expected(break_id: uuid.UUID, body: ExpectedIn, request: Request, db: AsyncSession = Depends(get_db),
                   tenant: Tenant = Depends(get_tenant)) -> BreakOut:
    """Mark the break expected. ``exclude``: this run is left out of later baselines. ``accept``: the baseline restarts
    at this run (older runs are dropped; the object relearns)."""
    return await _decide(db, tenant, request, break_id, "expected", "expected", body.effect, None, body.note)


@router.post("/{break_id}/snooze", response_model=BreakOut, dependencies=[Depends(require_permission("mdm.write"))])
async def snooze(break_id: uuid.UUID, body: SnoozeIn, request: Request, db: AsyncSession = Depends(get_db),
                 tenant: Tenant = Depends(get_tenant)) -> BreakOut:
    """Hide the break, and the same break in later runs, for ``days`` days."""
    until = datetime.now(timezone.utc) + timedelta(days=body.days)
    return await _decide(db, tenant, request, break_id, "snooze", "snoozed", None, until, body.note)


@router.post("/{break_id}/explain", response_model=BreakOut, dependencies=[Depends(require_permission("view"))])
async def explain(break_id: uuid.UUID, request: Request, db: AsyncSession = Depends(get_db),
                  tenant: Tenant = Depends(get_tenant)) -> BreakOut:
    """Aletheia's wording of the break. The model gets the break's kind, the rule or field code and its text, and the
    aggregate figures: never a record or a value. Its sentences are kept only when every number is one of the figures;
    otherwise (or with no model) the deterministic explanation is stored and shown."""
    import json
    r = await _get(db, tenant, break_id)
    shaped = (await _shape(db, tenant, [r]))[0]
    b = {"kind": r[4], "metric": r[5], "subject_code": r[6], "expected_low": r[8], "expected_high": r[9],
         "median": r[10], "observed": r[11], "baseline_runs": r[12], "method": r[14]}
    f = lm.facts(b, shaped.subject_description)
    exp = lm.explanation(f, await run_in_threadpool(lm.ai_sentences, f, lm.label_of(r[3], r[6])))
    await db.execute(text("UPDATE learned_monitor_breaks SET explanation = CAST(:e AS jsonb) "
                          "WHERE id = CAST(:id AS uuid) AND tenant_id = :t"),
                     {"e": json.dumps(exp), "id": str(break_id), "t": str(tenant.id)})
    await db.commit()
    shaped.explanation = Explanation(**exp)
    return shaped


# -- why this is a break ----------------------------------------------------------------------------------------------

VALUE_METRICS = ("distinct_pct", "pattern_pct")  # cardinality and shape shifts: which codes came and went


class EvidenceRun(BaseModel):
    run_id: str
    run_number: Optional[int] = None
    run_at: Optional[str] = None
    value: float


class FixedValueOut(BaseModel):
    low: str
    high: Optional[str] = None
    text: str


class FieldContext(BaseModel):
    """The DDIC definition of the break's TABLE.FIELD: the system's live dictionary over the SAP standard."""
    table: str
    field: str
    table_text: Optional[str] = None
    description: Optional[str] = None
    data_element: Optional[str] = None
    domain: Optional[str] = None
    type: Optional[str] = None
    length: Optional[int] = None
    check_table: Optional[str] = None
    check_field: Optional[str] = None
    fixed_values: list[FixedValueOut] = []
    fixed_values_total: int = 0


class ShiftCode(BaseModel):
    value: str
    text: Optional[str] = None
    in_check_table: Optional[bool] = None
    count: Optional[int] = None  # appeared: rows with it in this run
    runs: Optional[int] = None   # vanished: baseline runs that had it among their top values


class ValueShiftOut(BaseModel):
    baseline_runs: int
    check_table_snapshot: bool
    appeared: list[ShiftCode]
    vanished: list[ShiftCode]


class EvidenceOut(BaseModel):
    break_id: str
    metric: str
    subject_code: str
    observed: float
    expected_low: Optional[float] = None
    expected_high: Optional[float] = None
    basis: Literal["runs", "band"]
    median: Optional[float] = None
    mad: float
    scaled_mad: float
    z: Optional[float] = None
    z_threshold: float
    floored: bool
    runs: list[EvidenceRun]
    field: Optional[FieldContext] = None
    values: Optional[ValueShiftOut] = None


FIXED_CAP = 40


def _gather(s, tid: str, r) -> dict:
    """Sync: the baseline series the detector reads (lm.collect), run numbers, and for a TABLE.FIELD subject its DDIC
    entry and, on a cardinality or shape shift, the top values of this run and the baseline runs. Counts and codes of
    code-like non-personal fields only: field_profiles masks the rest."""
    from api.services.source_design import dictionary_for
    vid, module, metric, subject, ids = r[1], r[3], r[5], r[6], list(r[13] or [])
    _run, series, _mine = lm.collect(s, tid, vid, module)
    pts = series.get(f"{metric}|{subject}", [])
    nums = {x[0]: x[1] for x in s.execute(text(
        "SELECT id::text, run_number FROM analysis_versions WHERE tenant_id = :t AND id = ANY(CAST(:ids AS uuid[]))"),
        {"t": tid, "ids": ids or [vid]})}
    out: dict = {"points": pts, "numbers": nums, "field": None, "table_text": None, "values": None}
    if metric not in FIELD_METRICS or "." not in subject:
        return out
    sid = s.execute(text("SELECT metadata->>'system_id' FROM analysis_versions WHERE id = CAST(:v AS uuid) AND tenant_id = :t"),
                    {"v": vid, "t": tid}).scalar()
    d = dictionary_for(s, sid)
    f = d.resolve(subject)
    tab = d.table(subject.split(".", 1)[0])
    out.update(field=f, table_text=tab.description if tab else None)
    if metric not in VALUE_METRICS:
        return out
    table, name = subject.split(".", 1)
    tops = {x[0]: json.loads(x[1]) if isinstance(x[1], str) else x[1] for x in s.execute(text(
        "SELECT version_id::text, stats->'top_values' FROM field_profiles WHERE tenant_id = :t AND module = :m "
        "AND table_name = :tb AND field = :f AND version_id = ANY(CAST(:ids AS uuid[]))"),
        {"t": tid, "m": module, "tb": table, "f": name, "ids": [*ids, vid]})}
    check = None
    if f and f.check_ref and sid:
        from api.services.rule_promotion import live_references
        snaps = [(t, json.loads(c) if isinstance(c, str) else c) for t, c in s.execute(text(
            "SELECT config_table, config_data FROM config_snapshots WHERE tenant_id = :t "
            "AND system_id = :sid AND source = 'live' AND config_table = :ct"), {"t": tid, "sid": sid, "ct": f.check_table})]
        check = live_references(snaps).get(f.check_ref) if snaps else None
    texts = {v.low: v.text for v in (f.fixed_values if f else ()) if not v.high}
    shift = lm.value_shift(tops.get(vid), [tops.get(i) for i in ids], texts, check)
    out["values"] = {**shift, "check_table_snapshot": check is not None} if shift else None
    return out


@router.get("/{break_id}/evidence", response_model=EvidenceOut, dependencies=[Depends(require_permission("view"))])
async def evidence(break_id: uuid.UUID, db: AsyncSession = Depends(get_db), tenant: Tenant = Depends(get_tenant)) -> EvidenceOut:
    """Why this is a break: the robust z against the values of the baseline runs, the DDIC definition of the field and,
    for a cardinality or shape shift, the codes that came and went, checked against the live check table. Deterministic;
    nothing is sent to a model."""
    r = await _get(db, tenant, break_id)
    tid = str(tenant.id)
    g = await db.run_sync(lambda s: _gather(s, tid, r))
    e = lm.break_evidence({"observed": r[11], "expected_low": r[8], "expected_high": r[9], "median": r[10],
                           "baseline_run_ids": r[13]}, g["points"])
    f = g["field"]
    ctx = None
    if f:
        fixed = [FixedValueOut(low=v.low, high=v.high, text=v.text) for v in f.fixed_values]
        ctx = FieldContext(table=f.table, field=f.name, table_text=g["table_text"], description=f.description or None,
                           data_element=f.data_element, domain=f.domain, type=f.type, length=f.length,
                           check_table=f.check_table, check_field=f.check_field, fixed_values=fixed[:FIXED_CAP],
                           fixed_values_total=len(fixed))
    return EvidenceOut(
        break_id=r[0], metric=r[5], subject_code=r[6], observed=r[11], expected_low=r[8], expected_high=r[9],
        basis=e["basis"], median=e["median"], mad=e["mad"], scaled_mad=e["scaled_mad"], z=e["z"],
        z_threshold=e["z_threshold"], floored=e["floored"], field=ctx,
        runs=[EvidenceRun(run_id=p["run_id"], run_number=g["numbers"].get(p["run_id"]), run_at=_iso(p["run_at"]),
                          value=p["value"]) for p in e["runs"]],
        values=ValueShiftOut(**g["values"]) if g["values"] else None)
