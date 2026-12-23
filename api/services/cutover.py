"""Cutover simulation: runbook, timings, schedule, critical path (docs/phase2/W4-programme-spec.md section 7).

A wave's runbook is a list of steps with predecessors. Steps Meridian runs (extract, check, analyse, export, load,
reconcile) are timed from tables that already exist; steps outside Meridian are timed by hand. The duration model is
``run_prediction.predict_object``, rescaled to the cutover volume. ``schedule`` is pure: same input, same output.

Steward fix steps are not in the runbook (feature 16 forecasts steward work). A removed step keeps its timings.
Every query carries the tenant id and runs under the tenant's row-level security. ``actor`` is a user id or None.
"""
from __future__ import annotations

import heapq
import json
import uuid
from datetime import datetime, timezone
from statistics import median
from typing import Any

from sqlalchemy import text

from api.services import run_prediction

KINDS = ("extract", "check", "fix", "analyse", "export", "load", "reconcile", "manual")
STAGES = ("mock1", "mock2", "dress", "cutover")
SCALES = ("none", "records")
CHAIN = ("extract", "check", "analyse", "export", "load", "reconcile")  # the steps seeded for each object
FIELDS = ("name", "kind", "module", "owner_label", "depends_on", "fixed_minutes", "scales_with", "in_window", "seq")
_RUN_DONE = ("analysed", "exported")  # the runs api/routes/load_plan.py treats as finished


class StepError(Exception):
    """A refused runbook change. ``status`` is the HTTP status the route answers with."""

    def __init__(self, status: int, detail: str, cycle: list[str] | None = None):
        super().__init__(detail)
        self.status, self.detail, self.cycle = status, detail, cycle


class CycleError(ValueError):
    def __init__(self, cycle: list[str]):
        super().__init__("The steps depend on each other in a loop: " + " > ".join(cycle))
        self.cycle = cycle


def _ts(v: Any) -> datetime | None:
    return v if isinstance(v, datetime) or v is None else datetime.fromisoformat(str(v))


def _seconds(a: datetime | None, b: datetime | None) -> float | None:
    return None if a is None or b is None else max((b - a).total_seconds(), 0.0)


# ── pure: graph helpers and the schedule ─────────────────────────────────────────────────────────────────────

def find_cycle(nodes: dict[str, list[str]], names: dict[str, str] | None = None) -> list[str] | None:
    """One cycle of ``{id: [predecessor ids]}`` as names (first name repeated at the end), or None. Deterministic."""
    names = names or {}
    state: dict[str, int] = {}
    for root in sorted(nodes):
        if state.get(root):
            continue
        path, work = [], [(root, iter(sorted(nodes.get(root, ()))))]
        state[root] = 1
        path.append(root)
        while work:
            n, it = work[-1]
            nxt = next(it, None)
            if nxt is None:
                state[n] = 2
                work.pop()
                path.pop()
            elif nxt not in nodes:
                continue
            elif state.get(nxt) == 1:
                loop = path[path.index(nxt):] + [nxt]
                return [names.get(x, x) for x in loop]
            elif not state.get(nxt):
                state[nxt] = 1
                path.append(nxt)
                work.append((nxt, iter(sorted(nodes.get(nxt, ())))))
    return None


def _order(ids: list[str], preds: dict[str, list[str]], seq: dict[str, int], names: dict[str, str]) -> list[str]:
    """Topological order, the lowest ``seq`` first among the ready; raises CycleError naming the loop."""
    indeg = {i: len(preds[i]) for i in ids}
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for i in ids:
        for p in preds[i]:
            succ[p].append(i)
    heap = [(seq[i], i) for i in ids if not indeg[i]]
    heapq.heapify(heap)
    out: list[str] = []
    while heap:
        _, i = heapq.heappop(heap)
        out.append(i)
        for s in succ[i]:
            indeg[s] -= 1
            if not indeg[s]:
                heapq.heappush(heap, (seq[s], s))
    if len(out) != len(ids):
        raise CycleError(find_cycle({i: preds[i] for i in ids}, names) or [])
    return out


def _place(ids: list[str], preds: dict[str, list[str]], dur: dict[str, float], seq: dict[str, int],
           is_load: dict[str, bool], cap: int, names: dict[str, str]) -> tuple[dict[str, float], dict[str, float]]:
    """Earliest start and finish of every step. With ``cap`` > 0 at most ``cap`` loads run at once: among the loads
    whose predecessors are done the one with the longest remaining path starts first, ties by ``seq``."""
    order = _order(ids, preds, seq, names)
    start: dict[str, float] = {}
    end: dict[str, float] = {}
    if cap <= 0:
        for i in order:
            start[i] = max((end[p] for p in preds[i]), default=0.0)
            end[i] = start[i] + dur[i]
        return start, end
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for i in ids:
        for p in preds[i]:
            succ[p].append(i)
    tail: dict[str, float] = {}
    for i in reversed(order):
        tail[i] = dur[i] + max((tail[s] for s in succ[i]), default=0.0)
    todo = set(ids)
    loads: list[tuple[float, float]] = []  # (start, end) of the loads placed so far

    def feasible(ready: float) -> float:
        for t in sorted({ready} | {e for _, e in loads if e > ready}):
            if sum(1 for s, e in loads if s <= t < e) < cap:
                return t
        return ready  # unreachable: the last load's end always has a free slot

    while todo:
        cand: list[tuple[float, float, int, str]] = []
        for i in todo:
            if any(p in todo for p in preds[i]):
                continue
            ready = max((end[p] for p in preds[i]), default=0.0)
            if is_load[i]:
                cand.append((feasible(ready), -tail[i], seq[i], i))
            else:
                cand.append((ready, -tail[i] - 1e18, seq[i], i))  # non-loads never wait: place them first
        t, _, _, i = min(cand)
        start[i], end[i] = t, t + dur[i]
        if is_load[i]:
            loads.append((start[i], end[i]))
        todo.discard(i)
    return start, end


def _pass(ids, preds, dur, seq, is_load, cap, names):
    start, end = _place(ids, preds, dur, seq, is_load, cap, names)
    return start, end, max(end.values(), default=0.0)


def _schedule_group(group: list[dict], dmap: dict[str, dict], cap: int) -> dict:
    ids = [s["id"] for s in group]
    inside = set(ids)
    names = {s["id"]: s["name"] for s in group}
    seq = {s["id"]: s.get("seq", 0) for s in group}
    preds = {s["id"]: sorted(p for p in (s.get("depends_on") or []) if p in inside and p != s["id"]) for s in group}
    is_load = {s["id"]: s["kind"] == "load" for s in group}
    out: dict[str, Any] = {}
    for key in ("p50", "low", "high"):
        dur = {i: float((dmap.get(i) or {}).get(key) or 0.0) for i in ids}
        start, end, total = _pass(ids, preds, dur, seq, is_load, cap, names)
        out[key] = (dur, start, end, total)
    dur, start, end, total = out["p50"]
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for i in ids:
        for p in preds[i]:
            succ[p].append(i)
    late: dict[str, float] = {}
    for i in reversed(_order(ids, preds, seq, names)):
        late[i] = min((late[s] - dur[s] for s in succ[i]), default=total)  # latest finish
    slack = {i: max(round(late[i] - end[i], 6), 0.0) for i in ids}  # a load held back by the cap has none
    chain: list[str] = []
    if ids:  # walk back from the step that ends last; the binding predecessor ends exactly when this one starts
        cur = min((i for i in ids if abs(end[i] - total) < 1e-6), key=lambda i: seq[i])
        while True:
            chain.append(cur)
            binders = [p for p in preds[cur] if abs(end[p] - start[cur]) < 1e-6 and start[cur] > 0]
            if not binders and cap > 0 and start[cur] > 0:  # held back by the cap: the load that freed the slot
                binders = [i for i in ids if is_load[i] and i != cur and abs(end[i] - start[cur]) < 1e-6]
            if not binders:
                break
            cur = min(binders, key=lambda i: (seq[i], i))
        chain.reverse()
    return {"dur": dur, "start": start, "end": end, "slack": slack, "chain": chain,
            "p50": total, "low": out["low"][3], "high": out["high"][3]}


def schedule(steps: list[dict], durations: dict[str, dict], parallel_loads: int = 0) -> dict:
    """Pure. ``steps``: dicts with id, name, kind, module, seq, depends_on, in_window. ``durations``: step id to
    {p50, low, high, basis, confidence} in seconds (p50 None: unknown). Returns the per-step result, the critical path,
    the three durations, the steps with no duration, and the three biggest critical steps. Steps outside the window are
    scheduled apart (``preparation``) and do not count towards the durations. A cycle raises ``CycleError``."""
    cap = max(int(parallel_loads or 0), 0)
    live = [s for s in steps if not s.get("removed_at")]
    live.sort(key=lambda s: (s.get("seq", 0), s["id"]))
    win = [s for s in live if s.get("in_window", True)]
    prep = [s for s in live if not s.get("in_window", True)]
    w = _schedule_group(win, durations, cap)
    p = _schedule_group(prep, durations, cap)

    def rows(group: dict, members: list[dict]) -> list[dict]:
        on = set(group["chain"])
        out = []
        for s in members:
            d = durations.get(s["id"]) or {}
            out.append({"step_id": s["id"], "name": s["name"], "kind": s["kind"], "module": s.get("module"),
                        "p50": d.get("p50"), "low": d.get("low"), "high": d.get("high"), "basis": d.get("basis"),
                        "confidence": d.get("confidence"), "start_offset": round(group["start"][s["id"]], 3),
                        "end_offset": round(group["end"][s["id"]], 3), "slack": group["slack"][s["id"]],
                        "critical": s["id"] in on})
        return out

    steps_out = rows(w, win)
    path_total = sum(float((durations.get(i) or {}).get("p50") or 0.0) for i in w["chain"])
    crit = sorted((r for r in steps_out if r["critical"] and r["p50"]), key=lambda r: (-r["p50"], r["start_offset"]))
    return {
        "steps": steps_out, "preparation": rows(p, prep), "critical_path": list(w["chain"]),
        "duration_p50": int(round(w["p50"])), "duration_low": int(round(w["low"])),
        "duration_high": int(round(w["high"])), "preparation_p50": int(round(p["p50"])),
        "missing": [{"step_id": s["id"], "name": s["name"]} for s in win
                    if (durations.get(s["id"]) or {}).get("p50") is None],
        "biggest": [{"step_id": r["step_id"], "name": r["name"], "p50": r["p50"],
                     "share": round(r["p50"] / path_total, 4) if path_total else 0.0} for r in crit[:3]],
    }


def verdict_of(window: float | None, p50: float, high: float, missing: bool) -> str:
    if missing:
        return "incomplete"
    if window is None:
        return "no_window"
    return "fits" if high <= window else "tight" if p50 <= window else "over"


# ── the runbook ──────────────────────────────────────────────────────────────────────────────────────────────

_STEP_COLS = ("id::text AS id, seq, name, kind, module, owner_label, depends_on::text[] AS depends_on, auto, "
              "fixed_minutes, scales_with, in_window, removed_at")


def _timings(session, tenant_id: str, wave_id: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for r in session.execute(text("""
            SELECT step_id::text AS step_id, id::text AS id, stage, source, started_at, finished_at, records, ok, note
              FROM cutover_step_runs WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid)
             ORDER BY started_at DESC, id"""), {"t": tenant_id, "w": wave_id}).mappings():
        out.setdefault(r["step_id"], []).append({
            "id": r["id"], "stage": r["stage"], "started_at": r["started_at"], "finished_at": r["finished_at"],
            "seconds": _seconds(r["started_at"], r["finished_at"]), "records": r["records"], "ok": r["ok"],
            "source": r["source"], "note": r["note"]})
    return out


def steps(session, tenant_id: str, wave_id: str) -> list[dict]:
    """The wave's runbook in display order, each step with its timings (newest first). Removed steps are left out."""
    rows = session.execute(text(f"""
        SELECT {_STEP_COLS} FROM cutover_steps WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid)
           AND removed_at IS NULL ORDER BY seq, name"""), {"t": str(tenant_id), "w": str(wave_id)}).mappings().all()
    tm = _timings(session, str(tenant_id), str(wave_id))
    return [{**dict(r), "fixed_minutes": float(r["fixed_minutes"]) if r["fixed_minutes"] is not None else None,
             "depends_on": list(r["depends_on"] or []), "timings": tm.get(r["id"], [])} for r in rows]


def _check_cycle(rows: list[dict]) -> None:
    graph = {s["id"]: [d for d in s["depends_on"] if d != s["id"]] + ([s["id"]] if s["id"] in s["depends_on"] else [])
             for s in rows}
    cyc = find_cycle(graph, {s["id"]: s["name"] for s in rows})
    if cyc:
        raise StepError(422, "The steps depend on each other in a loop: " + " > ".join(cyc), cyc)


def upsert_step(session, tenant_id: str, wave_id: str, body: dict, actor: Any) -> dict:
    """Add a step, or change the one named by ``body['id']``. Refuses a loop (422, the steps named), a predecessor
    of another wave or a removed one (422), an unknown kind (422) and a repeated name (409)."""
    t, w = str(tenant_id), str(wave_id)
    live = steps(session, t, w)
    by_id = {s["id"]: s for s in live}
    sid = body.get("id")
    if sid is not None and str(sid) not in by_id:
        raise StepError(404, "Step not found.")
    cur = dict(by_id[str(sid)]) if sid is not None else {
        "id": str(uuid.uuid4()), "name": None, "kind": None, "module": None, "owner_label": None, "depends_on": [],
        "fixed_minutes": None, "scales_with": "none", "in_window": True, "auto": False,
        "seq": max((s["seq"] for s in live), default=0) + 1, "timings": []}
    for k in FIELDS:
        if k in body and not (k == "name" and body[k] is None):
            cur[k] = body[k]
    cur["name"] = (cur["name"] or "").strip()
    if not cur["name"]:
        raise StepError(422, "A step needs a name.")
    if cur["kind"] not in KINDS:
        raise StepError(422, f"kind must be one of {', '.join(KINDS)}.")
    if cur["scales_with"] not in SCALES:
        raise StepError(422, "scales_with must be none or records.")
    if cur["fixed_minutes"] is not None and float(cur["fixed_minutes"]) < 0:
        raise StepError(422, "fixed_minutes cannot be negative.")
    cur["depends_on"] = [str(d) for d in dict.fromkeys(cur["depends_on"] or [])]
    foreign = [d for d in cur["depends_on"] if d not in by_id and d != cur["id"]]
    if foreign:
        raise StepError(422, "A step can depend only on steps of its own wave: " + ", ".join(foreign))
    if any(s["name"] == cur["name"] and s["id"] != cur["id"] for s in live):
        raise StepError(409, "A step with this name exists in the wave.")
    _check_cycle([cur if s["id"] == cur["id"] else s for s in live] + ([cur] if sid is None else []))
    params = {"id": cur["id"], "t": t, "w": w, "seq": cur["seq"], "name": cur["name"], "kind": cur["kind"],
              "module": cur["module"], "owner": cur["owner_label"], "dep": cur["depends_on"],
              "auto": bool(cur["auto"]), "fixed": cur["fixed_minutes"], "scales": cur["scales_with"],
              "win": bool(cur["in_window"])}
    session.execute(text("""
        INSERT INTO cutover_steps (id, tenant_id, wave_id, seq, name, kind, module, owner_label, depends_on, auto,
                                   fixed_minutes, scales_with, in_window)
        VALUES (CAST(:id AS uuid), CAST(:t AS uuid), CAST(:w AS uuid), :seq, :name, :kind, :module, :owner,
                CAST(:dep AS uuid[]), :auto, :fixed, :scales, :win)
        ON CONFLICT (id) DO UPDATE SET seq = :seq, name = :name, kind = :kind, module = :module,
            owner_label = :owner, depends_on = CAST(:dep AS uuid[]), fixed_minutes = :fixed, scales_with = :scales,
            in_window = :win, updated_at = now()"""), params)
    return next(s for s in steps(session, t, w) if s["id"] == cur["id"])


def remove_step(session, tenant_id: str, step_id: str, actor: Any) -> None:
    """Remove a step (``removed_at``; its timings stay). 409 while another step depends on it."""
    t = str(tenant_id)
    row = session.execute(text("SELECT wave_id::text FROM cutover_steps WHERE id = CAST(:i AS uuid) "
                               "AND tenant_id = CAST(:t AS uuid) AND removed_at IS NULL"),
                          {"i": str(step_id), "t": t}).fetchone()
    if row is None:
        raise StepError(404, "Step not found.")
    users = [s["name"] for s in steps(session, t, row[0]) if str(step_id) in s["depends_on"]]
    if users:
        raise StepError(409, "Other steps depend on this one: " + ", ".join(users))
    session.execute(text("UPDATE cutover_steps SET removed_at = now(), updated_at = now() "
                         "WHERE id = CAST(:i AS uuid) AND tenant_id = CAST(:t AS uuid)"), {"i": str(step_id), "t": t})


def step_wave(session, tenant_id: str, step_id: str) -> str | None:
    """The wave a step belongs to (the routes check access to the wave through it)."""
    return session.execute(text("SELECT wave_id::text FROM cutover_steps WHERE id = CAST(:i AS uuid) "
                                "AND tenant_id = CAST(:t AS uuid)"), {"i": str(step_id), "t": str(tenant_id)}).scalar()


def seed(session, tenant_id: str, wave: Any) -> int:
    """Build the first runbook from the wave's load plan: per object, in plan order, extract, check, analyse, export,
    load, reconcile in a chain, the object's load after the load of each object it needs (a ``required`` edge); a
    ``deferred`` reference edge adds a delta load of the object after both loads. Idempotent on (wave, name); a step
    a person added or removed stays as it is. Returns the steps added."""
    from api.services.migration.load_plan import build_plan
    from checks.runner import get_required_columns
    from sap.ddic import get_dictionary

    t, w = str(tenant_id), str(wave.id)
    plan = build_plan(list(wave.modules or []), get_dictionary("s4hana"), get_required_columns)
    have = {r[1]: r[0] for r in session.execute(text(
        "SELECT id::text, name FROM cutover_steps WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid)"),
        {"t": t, "w": w})}
    seq = int(session.execute(text("SELECT COALESCE(max(seq), 0) FROM cutover_steps WHERE tenant_id = CAST(:t AS uuid) "
                                   "AND wave_id = CAST(:w AS uuid)"), {"t": t, "w": w}).scalar())
    ids = dict(have)
    new: list[dict] = []

    def add(name: str, kind: str, module: str, dep: list[str], scales: str) -> None:
        nonlocal seq
        if name in ids:
            return
        seq += 1
        ids[name] = str(uuid.uuid4())
        new.append({"id": ids[name], "seq": seq, "name": name, "kind": kind, "module": module,
                    "dep": [ids[d] for d in dep if d in ids], "scales": scales})

    for o in plan.objects:
        prev: str | None = None
        for kind in CHAIN:
            name = f"{o.module}: {kind}"
            dep = [prev] if prev else []
            if kind == "load":
                dep += [f"{e.before}: load" for e in plan.edges if e.after == o.module and e.kind == "required"
                        and not e.deferred]
            add(name, kind, o.module, dep, "records")
            prev = name
    for e in plan.edges:
        if e.deferred:
            add(f"{e.after}: delta load of references to {e.before}", "load", e.after,
                [f"{e.before}: load", f"{e.after}: load"], "none")
    for s in new:
        session.execute(text("""
            INSERT INTO cutover_steps (id, tenant_id, wave_id, seq, name, kind, module, depends_on, auto, scales_with)
            VALUES (CAST(:id AS uuid), CAST(:t AS uuid), CAST(:w AS uuid), :seq, :name, :kind, :module,
                    CAST(:dep AS uuid[]), :auto, :scales)"""),
            {**s, "t": t, "w": w, "auto": s["scales"] == "records"})
    return len(new)


# ── timings ──────────────────────────────────────────────────────────────────────────────────────────────────

def _insert_run(session, t: str, w: str, step_id: str, stage: str, source: str, ref_kind: str | None,
                ref_id: str | None, started: datetime, finished: datetime | None, records: int | None,
                ok: bool | None, note: str | None, actor: Any = None) -> str | None:
    return session.execute(text("""
        INSERT INTO cutover_step_runs (tenant_id, wave_id, step_id, stage, source, ref_kind, ref_id, started_at,
                                       finished_at, records, ok, note, entered_by)
        VALUES (CAST(:t AS uuid), CAST(:w AS uuid), CAST(:s AS uuid), :stage, :source, :rk, :rid, :a, :f, :n, :ok,
                :note, CAST(:by AS uuid))
        ON CONFLICT ON CONSTRAINT uq_cutover_step_runs DO NOTHING RETURNING id::text"""),
        {"t": t, "w": w, "s": step_id, "stage": stage, "source": source, "rk": ref_kind, "rid": ref_id, "a": started,
         "f": finished, "n": records, "ok": ok, "note": note, "by": str(actor) if actor else None}).scalar()


def record_manual(session, tenant_id: str, step_id: str, stage: str, started_at: datetime,
                  finished_at: datetime | None, ok: bool | None, note: str | None, actor: Any) -> dict:
    """A timing entered by a person (a step outside Meridian, or a correction). 422 when it finishes before it starts."""
    if stage not in STAGES:
        raise StepError(422, f"stage must be one of {', '.join(STAGES)}.")
    if finished_at is not None and finished_at < started_at:
        raise StepError(422, "The step cannot finish before it starts.")
    wave = step_wave(session, tenant_id, step_id)
    if wave is None:
        raise StepError(404, "Step not found.")
    rid = str(uuid.uuid4())
    _insert_run(session, str(tenant_id), wave, str(step_id), stage, "manual", "manual", rid, started_at, finished_at,
                None, ok, note, actor)
    return {"id": rid, "step_id": str(step_id), "stage": stage, "started_at": started_at, "finished_at": finished_at,
            "seconds": _seconds(started_at, finished_at), "ok": ok, "note": note, "source": "manual"}


def _object_records(gap: Any, module: str) -> int | None:
    n = (gap.get(module) or {}).get("records") if isinstance(gap, dict) else None
    return int(n) if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0 else None


def capture(session, tenant_id: str, wave_id: str, stage: str) -> dict:
    """Time the wave's automatic steps from the runs stamped with ``stage`` (migration_runs.stage; a run with no stage
    is never attributed): analyse from the run, extract and check from the analysis steps of the version it read,
    export from the export file (finish only: it has no measured duration), load from load_logs that carry times,
    reconcile from the reconciliation. Idempotent. Returns {captured, skipped: [{step, reason}]}."""
    from api.services.receipt_math import records_checked_of
    from api.services.task_progress import STEP_PARSE, STEP_RUN_CHECKS, STEP_UPLOAD_VALIDATE
    from api.services.migration.load_plan import OWNED_TABLES

    t, w = str(tenant_id), str(wave_id)
    if stage not in STAGES:
        return {"captured": 0, "skipped": [{"step": None, "reason": f"stage {stage} is not timed"}]}
    auto = {(s["module"], s["kind"]): s for s in steps(session, t, w)
            if s["auto"] and s["module"] and s["name"] == f"{s['module']}: {s['kind']}"}
    runs = session.execute(text("""
        SELECT id::text AS id, modules, status, started_at, completed_at, created_at, gap_summary,
               source_version_id::text AS version_id
          FROM migration_runs WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) AND stage = :s
         ORDER BY created_at"""), {"t": t, "w": w, "s": stage}).mappings().all()
    captured, skipped = 0, []

    def put(step, ref_kind, ref_id, started, finished, records, ok, source="auto", note=None) -> None:
        nonlocal captured
        if _insert_run(session, t, w, step["id"], stage, source, ref_kind, ref_id, started, finished, records, ok, note):
            captured += 1

    for run in runs:
        gap = run["gap_summary"] if isinstance(run["gap_summary"], dict) else {}
        ok = run["status"] != "failed"
        dq: dict[str, Any] = {}
        if run["version_id"]:
            dq = session.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = CAST(:v AS uuid) "
                                      "AND tenant_id = CAST(:t AS uuid)"), {"v": run["version_id"], "t": t}).scalar() or {}
            spans = {k: session.execute(text("""
                SELECT min(started_at), max(finished_at), bool_and(status <> 'failed') FROM analysis_run_steps
                 WHERE tenant_id = CAST(:t AS uuid) AND version_id = CAST(:v AS uuid) AND finished_at IS NOT NULL
                   AND (step_number = ANY(:n) OR step_name = ANY(:m))"""),
                {"t": t, "v": run["version_id"], "n": nums, "m": nms}).fetchone()
                for k, (nums, nms) in {"extract": ([STEP_UPLOAD_VALIDATE[0], STEP_PARSE[0]],
                                                   [STEP_UPLOAD_VALIDATE[1], STEP_PARSE[1]]),
                                       "check": ([STEP_RUN_CHECKS[0]], [STEP_RUN_CHECKS[1]])}.items()}
        else:
            spans = {}
        exports = session.execute(text("SELECT id::text, record_count, created_at FROM migration_export_files "
                                       "WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) "
                                       "ORDER BY created_at"), {"t": t, "r": run["id"]}).fetchall()
        recs = session.execute(text("""SELECT id::text, created_at, completed_at, summary FROM migration_reconciliations
            WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid) AND status = 'done'"""),
            {"t": t, "r": run["id"]}).fetchall()
        for m in run["modules"] or []:
            records = _object_records(gap, m)
            if (m, "analyse") in auto:
                if run["started_at"] and run["completed_at"]:
                    put(auto[(m, "analyse")], "run", run["id"], run["started_at"], run["completed_at"], records, ok)
                else:
                    skipped.append({"step": auto[(m, "analyse")]["name"], "reason": "the run has no start or end time"})
            for kind in ("extract", "check"):
                step, span = auto.get((m, kind)), spans.get(kind)
                if step is None:
                    continue
                if span is None or span[0] is None or span[1] is None:
                    skipped.append({"step": step["name"], "reason": "no analysis steps with times for the version"})
                    continue
                n = records_checked_of(dq.get(m) or {}) if isinstance(dq, dict) and isinstance(dq.get(m), dict) else None
                put(step, "version", run["version_id"], span[0], span[1], n, span[2])
            if (m, "export") in auto:
                if not exports:
                    skipped.append({"step": auto[(m, "export")]["name"], "reason": "no export file for the run"})
                for eid, cnt, at in exports:  # finish only: the export route records no start, so no duration
                    put(auto[(m, "export")], "export", eid, at, None, records or cnt, ok, note="finish only; no start recorded")
            if (m, "reconcile") in auto:
                if not recs:
                    skipped.append({"step": auto[(m, "reconcile")]["name"], "reason": "no finished reconciliation"})
                for rid, a, b, summary in recs:
                    exp = (summary or {}).get("expected") if isinstance(summary, dict) else None
                    one = len(run["modules"] or []) == 1 and isinstance(exp, (int, float)) and exp > 0
                    put(auto[(m, "reconcile")], "reconciliation", rid, a, b, int(exp) if one and exp is not None else records, True)
        logs = session.execute(text("""SELECT id::text, target_table, started_at, finished_at, records, status
            FROM load_logs WHERE tenant_id = CAST(:t AS uuid) AND run_id = CAST(:r AS uuid)"""),
            {"t": t, "r": run["id"]}).fetchall()
        for lid, table, a, b, n, status in logs:
            owner = [m for m in (run["modules"] or []) if table in OWNED_TABLES.get(m, ())]
            step = auto.get((owner[0], "load")) if owner else None
            if step is None:
                skipped.append({"step": None, "reason": f"load log {lid[:8]}: no load step for table {table}"})
            elif a is None or b is None:
                skipped.append({"step": step["name"], "reason": "the load log carries no times; enter them by hand"})
            else:
                put(step, "log", lid, a, b, int(n) if n else None, status != "failed", source="log")
    return {"captured": captured, "skipped": skipped}


# ── prediction ───────────────────────────────────────────────────────────────────────────────────────────────

def _volume(session, t: str, wave_id: str, modules: list[str]) -> dict[str, int]:
    """Per object, its records on the wave's newest finished run that measured it (the cutover volume)."""
    out: dict[str, int] = {}
    for gap in session.execute(text("""
            SELECT gap_summary FROM migration_runs WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid)
               AND status = ANY(:ok) AND gap_summary IS NOT NULL ORDER BY coalesce(completed_at, created_at) DESC"""),
            {"t": t, "w": wave_id, "ok": list(_RUN_DONE)}).scalars():
        for m in modules:
            n = _object_records(gap, m)
            if m not in out and n:
                out[m] = n
    return out


def _band(secs: list[float]) -> tuple[float, float, float]:
    lo, hi = ((run_prediction.percentile(secs, 0.25), run_prediction.percentile(secs, 0.75)) if len(secs) >= 4
              else (min(secs), max(secs)))
    return float(median(secs)), lo, hi


_STAGE_RANK = {s: i for i, s in enumerate(STAGES)}


def _predict(step: dict, volume: dict[str, int]) -> dict:
    """Prediction for one step (section 7.3). Seconds; a failed rehearsal is counted and kept out."""
    done = [x for x in step.get("timings", []) if x.get("seconds") is not None]
    failed = sum(1 for x in done if x.get("ok") is False)
    use = sorted((x for x in done if x.get("ok") is not False),
                 key=lambda x: (_STAGE_RANK.get(x["stage"], -1), _ts(x["started_at"])), reverse=True)[:run_prediction.HISTORY]
    base = {"runs": len(use), "failed": failed}
    if step.get("scales_with") == "records" and step.get("module"):
        hist = [{"records": x["records"], "run_records": x["records"], "seconds": x["seconds"]}
                for x in use if x.get("records")]
        pred = run_prediction.predict_object(hist)
        vol = volume.get(step["module"])
        if pred["runs"] and pred["records"]:
            k = (vol if vol else pred["records"]) / pred["records"]
            return {**base, "p50": round(pred["seconds"] * k, 1), "low": round(pred["seconds_low"] * k, 1),
                    "high": round(pred["seconds_high"] * k, 1), "confidence": pred["confidence"],
                    "basis": "scaled to the cutover volume" if vol else "rehearsal median (no run volume)"}
    if use:
        p50, lo, hi = _band([float(x["seconds"]) for x in use])
        return {**base, "p50": round(p50, 1), "low": round(lo, 1), "high": round(hi, 1),
                "confidence": run_prediction.confidence(len(use)), "basis": "rehearsal median and band"}
    if step.get("fixed_minutes") is not None:
        s = float(step["fixed_minutes"]) * 60
        return {**base, "p50": s, "low": s, "high": s, "confidence": "none", "basis": "planned, not measured"}
    return {**base, "p50": None, "low": None, "high": None, "confidence": "none", "basis": "unknown"}


def durations(session, tenant_id: str, wave: Any, steps: list[dict]) -> dict[str, dict]:
    """Step id to {p50, low, high (seconds), basis, confidence, runs, failed}. A records-scaled step is rescaled to the
    object's records on the wave's newest finished run; no rehearsal uses ``fixed_minutes``; neither is ``unknown``."""
    vol = _volume(session, str(tenant_id), str(wave.id), sorted({s["module"] for s in steps if s.get("module")}))
    return {s["id"]: _predict(s, vol) for s in steps}


def _stage_plan(session, t: str, wave_id: str) -> dict | None:
    r = session.execute(text("SELECT planned_start, planned_end, parallel_loads FROM wave_stage_plan "
                             "WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) AND stage = 'cutover'"),
                        {"t": t, "w": wave_id}).fetchone()
    return None if r is None else {"start": r[0], "end": r[1], "parallel_loads": int(r[2] or 0)}


def simulate(session, tenant_id: str, wave: Any, overrides: dict | None = None, save: bool = False,
             actor: Any = None) -> dict:
    """The runbook's predicted duration against the cutover window. ``overrides``: {durations: {step id: seconds},
    parallel_loads, exclude: [step ids]} (a step left out drops with its edges). Stored only when ``save``."""
    t, w = str(tenant_id), str(wave.id)
    ov = overrides or {}
    sts = steps(session, t, w)
    gone = {str(i) for i in ov.get("exclude") or []}
    sts = [{**s, "depends_on": [d for d in s["depends_on"] if d not in gone]} for s in sts if s["id"] not in gone]
    durs = durations(session, t, wave, sts)
    for sid, secs in (ov.get("durations") or {}).items():
        if str(sid) in durs and secs is not None and float(secs) >= 0:
            durs[str(sid)] = {**durs[str(sid)], "p50": float(secs), "low": float(secs), "high": float(secs),
                              "basis": "override", "confidence": "override"}
    plan = _stage_plan(session, t, w)
    cap = int(ov["parallel_loads"]) if ov.get("parallel_loads") is not None else (plan or {}).get("parallel_loads", 0)
    try:
        sch = schedule(sts, durs, cap)
    except CycleError as e:
        raise StepError(422, str(e), e.cycle)
    window = None
    if plan and plan["start"] and plan["end"]:
        window = int((plan["end"] - plan["start"]).total_seconds())
    verdict = verdict_of(window, sch["duration_p50"], sch["duration_high"], bool(sch["missing"]))
    stages = [x["stage"] for s in sts for x in s["timings"] if x.get("seconds") is not None]
    basis = max(stages, key=lambda s: _STAGE_RANK.get(s, -1)) if stages else None
    res = {"id": None, "wave_id": w, "verdict": verdict, "window_seconds": window,
           "duration_p50": sch["duration_p50"], "duration_low": sch["duration_low"],
           "duration_high": sch["duration_high"],
           "gap_p50": None if window is None else sch["duration_p50"] - window,
           "gap_high": None if window is None else sch["duration_high"] - window,
           "basis_stage": basis, "parallel_loads": cap, "critical_path": sch["critical_path"], "steps": sch["steps"],
           "preparation": sch["preparation"], "preparation_p50": sch["preparation_p50"], "biggest": sch["biggest"],
           "missing": sch["missing"],
           "volume": _volume(session, t, w, sorted({s["module"] for s in sts if s.get("module")})),
           "created_at": None}
    if save:
        row = session.execute(text("""
            INSERT INTO cutover_simulations (tenant_id, wave_id, basis_stage, window_seconds, duration_p50, duration_low,
                duration_high, verdict, critical_path, steps, volume, overrides, created_by)
            VALUES (CAST(:t AS uuid), CAST(:w AS uuid), :b, :win, :p, :l, :h, :v, CAST(:cp AS uuid[]),
                    CAST(:steps AS jsonb), CAST(:vol AS jsonb), CAST(:ov AS jsonb), CAST(:by AS uuid))
            RETURNING id::text, created_at"""),
            {"t": t, "w": w, "b": basis, "win": window, "p": res["duration_p50"], "l": res["duration_low"],
             "h": res["duration_high"], "v": verdict, "cp": res["critical_path"],
             "steps": json.dumps({"steps": res["steps"], "preparation": res["preparation"], "biggest": res["biggest"],
                                  "missing": res["missing"], "parallel_loads": cap}),
             "vol": json.dumps(res["volume"]), "ov": json.dumps(overrides) if overrides else None,
             "by": str(actor) if actor else None}).fetchone()
        res["id"], res["created_at"] = row[0], row[1]
    return res


def latest_simulation(session, tenant_id: str, wave_id: str) -> dict | None:
    """The newest stored simulation in the shape ``simulate`` returns, or None."""
    r = session.execute(text("""
        SELECT id::text AS id, basis_stage, window_seconds, duration_p50, duration_low, duration_high, verdict,
               critical_path::text[] AS critical_path, steps, volume, created_at FROM cutover_simulations
         WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) ORDER BY created_at DESC LIMIT 1"""),
        {"t": str(tenant_id), "w": str(wave_id)}).mappings().first()
    if r is None:
        return None
    body = r["steps"] if isinstance(r["steps"], dict) else {"steps": r["steps"]}
    win = r["window_seconds"]
    return {"id": r["id"], "wave_id": str(wave_id), "verdict": r["verdict"], "window_seconds": win,
            "duration_p50": r["duration_p50"], "duration_low": r["duration_low"], "duration_high": r["duration_high"],
            "gap_p50": None if win is None or r["duration_p50"] is None else r["duration_p50"] - win,
            "gap_high": None if win is None or r["duration_high"] is None else r["duration_high"] - win,
            "basis_stage": r["basis_stage"], "parallel_loads": body.get("parallel_loads", 0),
            "critical_path": list(r["critical_path"] or []), "steps": body.get("steps", []),
            "preparation": body.get("preparation", []), "biggest": body.get("biggest", []),
            "missing": body.get("missing", []), "volume": r["volume"] or {}, "created_at": r["created_at"]}


def stage_summary(session, tenant_id: str, wave_id: str) -> list[dict]:
    """Per stage: the first start and last finish of the timed steps, the span and how many steps were timed."""
    rows = {r["stage"]: r for r in session.execute(text("""
        SELECT stage, min(started_at) AS a, max(finished_at) AS b, count(DISTINCT step_id) AS n
          FROM cutover_step_runs WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) GROUP BY stage"""),
        {"t": str(tenant_id), "w": str(wave_id)}).mappings()}
    return [{"stage": s, "actual_start": rows[s]["a"] if s in rows else None,
             "actual_end": rows[s]["b"] if s in rows else None,
             "duration": _seconds(rows[s]["a"], rows[s]["b"]) if s in rows else None,
             "steps_timed": int(rows[s]["n"]) if s in rows else 0} for s in STAGES]


# ── the runbook report ───────────────────────────────────────────────────────────────────────────────────────

def _hm(seconds: Any) -> str:
    if seconds is None:
        return ""
    m = int(round(float(seconds) / 60))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def runbook_xlsx(tenant_name: str, wave: Any, sim: dict, sts: list[dict]) -> bytes:
    from api.services.branded_xlsx import ColumnSpec, SheetSpec, build_workbook

    name = {s["id"]: s["name"] for s in sts}
    seqs = {s["id"]: s for s in sts}
    rows = []
    for r in sorted(sim["steps"] + sim["preparation"], key=lambda r: (r["start_offset"], seqs.get(r["step_id"], {}).get("seq", 0))):
        s = seqs.get(r["step_id"], {})
        rows.append({"seq": s.get("seq"), "name": r["name"], "kind": r["kind"], "module": r["module"] or "",
                     "owner": s.get("owner_label") or "", "after": ", ".join(name.get(d, d) for d in s.get("depends_on", [])),
                     "window": "In window" if r in sim["steps"] else "Preparation", "start": _hm(r["start_offset"]),
                     "end": _hm(r["end_offset"]), "p50": _hm(r["p50"]), "low": _hm(r["low"]), "high": _hm(r["high"]),
                     "basis": r["basis"] or "", "critical": "yes" if r["critical"] else ""})
    cols = [ColumnSpec("seq", "Seq", "int"), ColumnSpec("name", "Step", width=44), ColumnSpec("kind", "Kind"),
            ColumnSpec("module", "Object"), ColumnSpec("owner", "Owner"), ColumnSpec("after", "After", width=40),
            ColumnSpec("window", "Phase"), ColumnSpec("start", "Start at"), ColumnSpec("end", "End at"),
            ColumnSpec("p50", "Predicted"), ColumnSpec("low", "Fast"), ColumnSpec("high", "Slow"),
            ColumnSpec("basis", "Basis", width=30), ColumnSpec("critical", "Critical path")]
    summary = [{"k": k, "v": v} for k, v in (
        ("Verdict", sim["verdict"]), ("Window", _hm(sim["window_seconds"]) or "Not planned"),
        ("Predicted duration", _hm(sim["duration_p50"])), ("Fast case", _hm(sim["duration_low"])),
        ("Slow case", _hm(sim["duration_high"])), ("Gap to the window (predicted)", _hm(sim["gap_p50"])),
        ("Gap to the window (slow case)", _hm(sim["gap_high"])), ("Rehearsal basis", sim["basis_stage"] or "None"),
        ("Loads at once", str(sim.get("parallel_loads") or "No limit")),
        ("Steps with no duration", ", ".join(m["name"] for m in sim["missing"]) or "None"))]
    sheets = [SheetSpec("Summary", [ColumnSpec("k", "Item", width=34), ColumnSpec("v", "Value", width=50)], summary),
              SheetSpec("Runbook", cols, rows)]
    return build_workbook(tenant_name=tenant_name, run_label=None, run_id=None,
                          title=f"Cutover runbook: {wave.name}", sheets=sheets)


def runbook_pdf_context(tenant_name: str, wave: Any, sim: dict, sts: list[dict]) -> dict:
    from api.services.pdf_reports import fmt_sast

    now = datetime.now(timezone.utc)
    seqs = {s["id"]: s for s in sts}
    return {"title": f"Cutover runbook: {wave.name}", "eyebrow": "Cutover simulation", "scope_label": tenant_name,
            "generated_at": now, "generated_sast": fmt_sast(now.isoformat()),
            "meta": [("Wave", wave.name), ("Stage", wave.stage), ("Verdict", sim["verdict"]),
                     ("Window", _hm(sim["window_seconds"]) or "Not planned"),
                     ("Predicted", _hm(sim["duration_p50"]))],
            "sim": sim, "hm": _hm, "owner": {k: v.get("owner_label") for k, v in seqs.items()}}
