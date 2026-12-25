"""Readiness forecast: counts, throughput, exit dates (docs/phase2/W4-programme-spec.md section 6.6).

Reads the database; the pure arithmetic is in insights_readiness and run_prediction. Sessions are sync and carry the
tenant's RLS context; routes call through ``AsyncSession.run_sync``.

A record is ready when it has no open blocking rule result (W2 rule identity: advisory rules excluded), no open decision
(W1 decision review at status 'open', or an item of a draft remediation batch) and no blocking non-provisional shadow
prediction (lane A's predicted.parquet). Throughput is records closed per calendar week from the decision ledger, net of
arrivals; only steward, approval and review origins count, carried-forward and back-filled rows do not, and nothing is
ever split per steward.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from sqlalchemy import text

from api.services import insights_readiness as ir
from api.services import run_prediction as rp

logger = logging.getLogger("meridian.readiness_forecast")

STAGES = ("mock1", "mock2", "dress", "cutover")
BLOCKING = ("critical", "high")
OPEN_ISSUE = ("open", "in_progress")
THROUGHPUT_ORIGINS = ("steward", "approval", "review")
KEEP_DAYS = 400
CLIENT = "client:(client)"
KIND_LABEL = {"company_code": "Company code", "plant": "Plant", "sales_org": "Sales organisation",
              "purchasing_org": "Purchasing organisation", "valuation_area": "Valuation area",
              "controlling_area": "Controlling area", "client": "Client level"}
_CONF_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}
_WORST = ("will_miss", "not_converging", "at_risk", "no_history", "no_deadline", "on_track", "ready")
_CLASS_WORDS = {"rule": "an open rule result", "decision": "an open decision", "load": "a predicted load error"}


# ── pure helpers ────────────────────────────────────────────────────────────────────────────────────────────

def anchor_key(record_key: str, anchor_fields: tuple[str, ...]) -> str:
    """The anchor record a record of a dependent table counts against: ``KUNNR=1|BUKRS=1000`` under ``KUNNR`` is
    ``KUNNR=1``. A key that does not carry every anchor field (or has no ``FIELD=value`` shape) stays as it is."""
    if not anchor_fields:
        return record_key
    parts = {}
    for p in record_key.split("|"):
        f, eq, v = p.partition("=")
        if not eq:
            return record_key
        parts[f] = v
    if not all(f in parts for f in anchor_fields):
        return record_key
    return "|".join(f"{f}={parts[f]}" for f in anchor_fields)


def week_buckets(days: int) -> int:
    return max(1, days // 7)


def _bucket(week_index_from_today: int, n: int) -> int:
    return n - 1 - week_index_from_today  # oldest week first


def load_weekly(points: list[tuple[date, int]], today: date, n: int) -> tuple[list[float], list[float]]:
    """Closed and arrived predicted records per week from successive snapshots of the open load count: the change
    between two snapshots is spread evenly over the days after the first, up to and including the second."""
    closed, arrived = [0.0] * n, [0.0] * n
    pts = sorted(points)
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        span = (d1 - d0).days
        if span <= 0 or v1 == v0:
            continue
        per_day = (v1 - v0) / span
        for i in range(1, span + 1):
            age = (today - (d0 + timedelta(days=i))).days
            if 0 <= age < 7 * n:
                (arrived if per_day > 0 else closed)[_bucket(age // 7, n)] += abs(per_day)
    return closed, arrived


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def build_forecast(open_by_class: dict[str, int], union: int, records: int, min_readiness: float,
                   weekly: dict[str, dict[str, list[float]]], today: date, deadline_stage: str | None,
                   deadline: date | None) -> dict:
    """One object's forecast (section 6.4) from its open counts and its weekly closures and arrivals."""
    beyond = max(0, union - ir.allowed_not_ready(records, min_readiness))
    total = sum(open_by_class.values())
    remaining = {c: (round(beyond * open_by_class.get(c, 0) / total) if total else 0) for c in ir.CLASSES}
    by_class: dict[str, dict] = {}
    preds: dict[str, dict] = {}
    for c in ir.CLASSES:
        w = weekly.get(c) or {"closed": [], "arrived": []}
        closed, arrived = w["closed"], w["arrived"]
        p = rp.predict_throughput(closed, arrived, remaining[c], today)
        preds[c] = p
        net = p["net_median"]
        by_class[c] = {"remaining": remaining[c], "closed_per_week": round(_mean(closed), 2),
                       "arrived_per_week": round(_mean(arrived), 2),
                       "net_per_week": None if net is None else round(net, 2),
                       "weeks": round(remaining[c] / net, 1) if net and net > 0 and remaining[c] else None,
                       "observed_weeks": p["weeks_observed"], "closure_weeks": p["weeks"]}
    live = [c for c in ir.CLASSES if remaining[c] > 0]

    def latest(key: str) -> date | None:
        ds = [preds[c][key] for c in live]
        return None if not ds or any(d is None for d in ds) else max(ds)

    p50, early, late = latest("exit_p50"), latest("exit_early"), latest("exit_late")
    if not live:
        p50 = early = late = today
    weeks = max((preds[c]["weeks"] for c in live), default=0)
    net_by = {c: (preds[c]["net_median"] or 0) for c in ir.CLASSES}
    status = ir.forecast_status(p50, late, deadline, remaining, net_by, weeks)
    if status in ("no_history", "not_converging"):
        p50 = early = late = None  # no date is promised when none can be measured
    rem_total = sum(remaining.values())
    req = None
    if deadline and deadline > today and rem_total:
        req = round(rem_total / ((deadline - today).days / 7), 2)
    conf = min((preds[c]["confidence"] for c in live), key=_CONF_RANK.__getitem__, default="none") if live else "none"
    reasons = []
    for c in live:
        b = by_class[c]
        reasons.append(f"{remaining[c]} records with {_CLASS_WORDS[c]}; {b['closed_per_week']:g} closed and "
                       f"{b['arrived_per_week']:g} arrived per week over {b['observed_weeks']} weeks")
    if status == "no_history":
        reasons.append("Nothing was closed in the window, so no date is given")
    elif status == "not_converging":
        reasons.append("Records arrive as fast as they are closed or faster, so the work does not converge")
    elif status in ("will_miss", "at_risk", "on_track") and deadline:
        reasons.append(f"Expected exit {p50} against the {deadline_stage} deadline {deadline}")
        if req is not None:
            reasons.append(f"{req:g} records per week must close to make it")
    return {"status": status, "exit_p50": p50, "exit_early": early, "exit_late": late, "deadline": deadline,
            "deadline_stage": deadline_stage, "required_per_week": req, "confidence": conf, "by_class": by_class,
            "reasons": reasons}


# ── reading the wave ────────────────────────────────────────────────────────────────────────────────────────

def _load(session: Any, tenant_id: str, wave_id: str):
    r = session.execute(text(
        "SELECT id, name, source_system_id, modules, target_date, stage, min_readiness, signed_off_at "
        "FROM migration_waves WHERE id = CAST(:w AS uuid) AND tenant_id = CAST(:t AS uuid)"),
        {"w": str(wave_id), "t": str(tenant_id)}).fetchone()
    return SimpleNamespace(**r._mapping) if r else None


def _sid(wave: Any) -> str | None:
    return str(wave.source_system_id) if getattr(wave, "source_system_id", None) else None


def anchor_fields(module: str) -> tuple[str, ...]:
    from api.services.migration.load_plan import OWNED_TABLES
    from sap.ddic import get_dictionary

    tables = OWNED_TABLES.get(module)
    if not tables:
        return ()
    try:
        return tuple(get_dictionary("ecc6").keys(tables[0]))
    except Exception:  # noqa: BLE001 - a table the dictionary does not know keeps its keys whole
        return ()


def _run_and_records(session: Any, tenant_id: str, wave: Any, module: str) -> tuple[str | None, int]:
    from api.services.receipt_math import records_checked_of
    from api.services.run_context import latest_run_sync

    rid = latest_run_sync(session, tenant_id, system_id=_sid(wave), module=module)
    if not rid:
        return None, 0
    summary = session.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = CAST(:v AS uuid) "
                                   "AND tenant_id = CAST(:t AS uuid)"), {"v": rid, "t": str(tenant_id)}).scalar() or {}
    return rid, int(records_checked_of(summary.get(module) or {}) or 0)


def _shadow_run(session: Any, tenant_id: str, wave: Any) -> str | None:
    """The wave's newest analysed migration run that has a shadow load."""
    return session.execute(text("""
        SELECT r.id::text FROM migration_runs r JOIN load_shadow_runs s ON s.run_id = r.id
         WHERE r.tenant_id = CAST(:t AS uuid) AND r.wave_id = CAST(:w AS uuid) AND r.status = 'analysed'
         ORDER BY r.completed_at DESC NULLS LAST LIMIT 1"""), {"t": str(tenant_id), "w": str(wave.id)}).scalar()


def _issue_keys(session: Any, tenant_id: str, wave: Any, module: str, run_id: str | None, fields: tuple) -> set[str]:
    rows = session.execute(text("""
        SELECT record_key FROM record_issues ri
         WHERE ri.tenant_id = CAST(:t AS uuid) AND ri.module = :m AND ri.severity = ANY(:sev)
           AND ri.status = ANY(:open) AND (CAST(:s AS text) IS NULL OR ri.scope = :s)
           AND NOT EXISTS (SELECT 1 FROM findings f WHERE f.tenant_id = ri.tenant_id
                              AND f.version_id = CAST(:v AS uuid) AND f.check_id = ri.check_id AND f.advisory)"""),
        {"t": str(tenant_id), "m": module, "sev": list(BLOCKING), "open": list(OPEN_ISSUE), "s": _sid(wave),
         "v": run_id})
    # ponytail: keys held in memory; a stream into a temp table if one object passes ten million open issues
    return {anchor_key(r[0], fields) for r in rows}


def _decision_keys(session: Any, tenant_id: str, wave: Any, module: str, fields: tuple) -> set[str]:
    p = {"t": str(tenant_id), "m": module, "s": _sid(wave)}
    out = {anchor_key(r[0], fields) for r in session.execute(text("""
        SELECT record_key FROM decision_reviews WHERE tenant_id = CAST(:t AS uuid) AND module = :m
           AND status = 'open' AND record_key IS NOT NULL AND (CAST(:s AS text) IS NULL OR scope = :s)"""), p)}
    out |= {anchor_key(r[0], fields) for r in session.execute(text("""
        SELECT i.record_key FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id
         WHERE i.tenant_id = CAST(:t AS uuid) AND i.module = :m AND b.status = 'draft'
           AND (CAST(:s AS text) IS NULL OR i.scope = :s)"""), p)}
    return out


def _load_keys(session: Any, tenant_id: str, wave: Any, module: str, fields: tuple) -> set[str]:
    run = _shadow_run(session, tenant_id, wave)
    if not run:
        return set()
    from api.services import columnar
    from api.services.migration import shadow_store
    from api.services.migration.engine import BLOCKING_SEVERITIES

    try:
        with columnar.connect() as con:
            view = shadow_store.predicted_view(con, str(tenant_id), run)
            rows = con.execute(
                f"SELECT DISTINCT record_key FROM {view} WHERE module = ? AND NOT provisional "
                f"AND (severity IN ({', '.join('?' * len(BLOCKING_SEVERITIES))}) OR predictor = 'SL-CT')",  # as shadow_load._block
                [module, *BLOCKING_SEVERITIES]).fetchall()
    except (NotImplementedError, LookupError, OSError) as e:  # no prediction yet: the class is empty, and says so
        logger.warning("predicted load errors unavailable for run %s: %s", run, e)
        return set()
    return {anchor_key(r[0], fields) for r in rows}


def not_ready_sets(session: Any, tenant_id: str, wave: Any) -> dict[str, dict[str, set[str]]]:
    """module -> class -> anchor record keys."""
    out: dict[str, dict[str, set[str]]] = {}
    for m in list(wave.modules or []):
        run_id, _ = _run_and_records(session, tenant_id, wave, m)
        fields = anchor_fields(m)
        out[m] = {"rule": _issue_keys(session, tenant_id, wave, m, run_id, fields),
                  "decision": _decision_keys(session, tenant_id, wave, m, fields),
                  "load": _load_keys(session, tenant_id, wave, m, fields)}
    return out


def _columns(con: Any, view: str) -> set[str]:
    return {d[0] for d in con.execute(f"SELECT * FROM {view} LIMIT 0").description}


def org_units_of(session: Any, tenant_id: str, wave: Any, module: str) -> dict[str, set[str]]:
    """'kind:code' -> anchor keys, read from the unit tables of the sealed snapshot of the module's newest run. An
    anchor with no unit row is in ``client:(client)``. Empty when no snapshot can be read."""
    import yaml  # type: ignore[import-untyped]

    from api.services import columnar
    from api.services.migration.load_plan import OWNED_TABLES
    from sap.ddic import get_dictionary

    tables = OWNED_TABLES.get(module)
    run_id, _ = _run_and_records(session, tenant_id, wave, module)
    fields = anchor_fields(module)
    if not tables or not run_id or not fields:
        return {}
    from pathlib import Path
    cfg = yaml.safe_load((Path(__file__).resolve().parents[2] / "sap/dictionaries/migration/org_units.yaml").read_text())
    dd = get_dictionary("ecc6")

    def key_sql(fs: tuple[str, ...]) -> str:
        return " || '|' || ".join(f"'{f}=' || trim(coalesce(CAST(\"{f}\" AS VARCHAR), ''))" for f in fs)

    try:
        with columnar.connect() as con:
            av = columnar.table_view(con, session, str(tenant_id), run_id, tables[0], view="ru_anchor", bare=True)
            if not set(fields) <= _columns(con, av):
                return {}
            anchors = {r[0] for r in con.execute(f"SELECT DISTINCT {key_sql(fields)} FROM {av}").fetchall()}
            units: dict[str, set[str]] = {}
            for i, t in enumerate(x for x in tables if x in cfg):
                spec = cfg[t]
                tbl = dd.table(t)
                cols = set(tbl.fields) if tbl is not None else set()
                if spec["field"] not in cols or not all(f in cols for f in fields):
                    continue
                try:
                    v = columnar.table_view(con, session, str(tenant_id), run_id, t, view=f"ru_{i}", bare=True)
                except LookupError:
                    continue
                if not {spec["field"], *fields} <= _columns(con, v):  # the dictionary has it, the sealed table not
                    continue
                for k, code in con.execute(f"SELECT DISTINCT {key_sql(fields)}, "
                                           f"trim(CAST(\"{spec['field']}\" AS VARCHAR)) FROM {v}").fetchall():
                    if code:
                        units.setdefault(f"{spec['kind']}:{code}", set()).add(k)
    except (LookupError, OSError) as e:
        logger.warning("organisational units unavailable for %s: %s", module, e)
        return {}
    placed = set().union(*units.values()) if units else set()
    if anchors - placed:
        units[CLIENT] = anchors - placed
    return units


def _measure(session: Any, tenant_id: str, wave: Any) -> dict[str, dict]:
    sets = not_ready_sets(session, tenant_id, wave)
    out = {}
    for m, s in sets.items():
        run_id, records = _run_and_records(session, tenant_id, wave, m)
        out[m] = {"run_id": run_id, "records": records, "sets": s, "union": set().union(*s.values())}
    return out


def _count(ref: str, records: int, s: dict[str, set[str]], keys: set[str] | None = None) -> ir.ReadinessCount:
    if keys is not None:
        s = {c: v & keys for c, v in s.items()}
    union = set().union(*s.values())
    return ir.ReadinessCount(ref, records, max(0, records - len(union)), len(s["rule"]), len(s["decision"]),
                             len(s["load"]))


def _counts_from(session: Any, tenant_id: str, wave: Any, meas: dict[str, dict]) -> list[tuple[str, str | None, Any]]:
    from sap.process_definitions import definitions

    out: list[tuple[str, str | None, Any]] = []
    objs: dict[str, ir.ReadinessCount] = {}
    for m, d in meas.items():
        c = _count(m, d["records"], d["sets"])
        objs[m] = c
        out.append(("object", m, c))
        units = org_units_of(session, tenant_id, wave, m) if d["records"] else {}
        for ref, keys in sorted(units.items()):
            out.append(("org_unit", m, _count(ref, len(keys), d["sets"], keys)))
    for p in definitions():
        mods = [m for m in p.get("modules", []) if m in objs]
        if mods:
            out.append(("process", None, ir.combine([objs[m] for m in mods], p["id"])))
    return out


def counts(session: Any, tenant_id: str, wave: Any) -> list[tuple[str, str | None, Any]]:
    """(dimension, module, ReadinessCount) for every object, organisational unit and process of the wave."""
    return _counts_from(session, tenant_id, wave, _measure(session, tenant_id, wave))


def weekly(session: Any, tenant_id: str, wave: Any, module: str, today: date) -> dict[str, dict[str, list[float]]]:
    """Per class, closed and arrived records per week over the trailing THROUGHPUT_DAYS, oldest week first."""
    from api.config import settings
    from api.services import ledger

    n = week_buckets(settings.readiness_throughput_days)
    lo = today - timedelta(days=7 * n - 1)
    p = {"t": str(tenant_id), "m": module, "s": _sid(wave), "lo": lo, "hi": today}

    def series(sql: str, extra: dict | None = None) -> list[float]:
        out = [0.0] * n
        for age, k in session.execute(text(sql), {**p, **(extra or {}), "today": today}):
            out[_bucket(int(age) // 7, n)] += float(k)
        return out

    scope = "(CAST(:s AS text) IS NULL OR {c} = :s)"
    d = lambda col: f"(CAST(:today AS date) - ({col} AT TIME ZONE 'UTC')::date)"  # noqa: E731
    rng = lambda col: f"({col} AT TIME ZONE 'UTC')::date BETWEEN :lo AND :hi"  # noqa: E731
    rule_closed = series(f"""
        SELECT {d('decided_at')} AS age, count(DISTINCT key_hash) FROM decision_ledger
         WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND decision = ANY(:act) AND origin = ANY(:org)
           AND {scope.format(c='scope')} AND {rng('decided_at')} GROUP BY 1""",
                         {"act": list(ledger.ACTIVE), "org": list(THROUGHPUT_ORIGINS)})
    rule_arrived = series(f"""
        SELECT {d('first_seen_at')}, count(*) FROM record_issues
         WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND severity = ANY(:sev)
           AND {scope.format(c='scope')} AND {rng('first_seen_at')} GROUP BY 1""", {"sev": list(BLOCKING)})
    dec_closed = [a + b for a, b in zip(series(f"""
        SELECT {d('resolved_at')}, count(*) FROM decision_reviews
         WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND status IN ('confirmed', 'revised', 'dismissed')
           AND {scope.format(c='scope')} AND {rng('resolved_at')} GROUP BY 1"""), series(f"""
        SELECT {d('b.approved_at')}, count(*) FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id
         WHERE i.tenant_id = CAST(:t AS uuid) AND i.module = :m AND {scope.format(c='i.scope')}
           AND {rng('b.approved_at')} GROUP BY 1"""))]
    dec_arrived = [a + b for a, b in zip(series(f"""
        SELECT {d('created_at')}, count(*) FROM decision_reviews
         WHERE tenant_id = CAST(:t AS uuid) AND module = :m AND status <> 'shadow'
           AND {scope.format(c='scope')} AND {rng('created_at')} GROUP BY 1"""), series(f"""
        SELECT {d('b.created_at')}, count(*) FROM remediation_items i JOIN remediation_batches b ON b.id = i.batch_id
         WHERE i.tenant_id = CAST(:t AS uuid) AND i.module = :m AND {scope.format(c='i.scope')}
           AND {rng('b.created_at')} GROUP BY 1"""))]
    pts = [(r[0], int(r[1])) for r in session.execute(text("""
        SELECT taken_on, open_load FROM readiness_snapshots WHERE tenant_id = CAST(:t AS uuid)
           AND wave_id = CAST(:w AS uuid) AND dimension = 'object' AND ref = :m AND taken_on >= :lo ORDER BY taken_on"""),
        {"t": str(tenant_id), "w": str(wave.id), "m": module, "lo": lo - timedelta(days=14)})]
    load_closed, load_arrived = load_weekly(pts, today, n)
    return {"rule": {"closed": rule_closed, "arrived": rule_arrived},
            "decision": {"closed": dec_closed, "arrived": dec_arrived},
            "load": {"closed": load_closed, "arrived": load_arrived}}


def next_deadline(session: Any, tenant_id: str, wave: Any) -> tuple[str | None, date | None]:
    """The stage after the wave's current one that starts in the future, and its start less the freeze days.
    The cutover falls back to the wave's target date when its row has no planned start."""
    from api.config import settings

    cur = STAGES.index(wave.stage) if wave.stage in STAGES else -1
    plan = {r[0]: r[1] for r in session.execute(text(
        "SELECT stage, planned_start FROM wave_stage_plan WHERE tenant_id = CAST(:t AS uuid) "
        "AND wave_id = CAST(:w AS uuid)"), {"t": str(tenant_id), "w": str(wave.id)})}
    now = datetime.now(timezone.utc)
    for st in STAGES[cur + 1:]:
        start = plan.get(st)
        if start is None and st == "cutover" and getattr(wave, "target_date", None):
            return st, wave.target_date - timedelta(days=settings.readiness_freeze_days)
        if start is not None and start > now:
            return st, start.date() - timedelta(days=settings.readiness_freeze_days)
    return None, None


# ── snapshots ───────────────────────────────────────────────────────────────────────────────────────────────

def snapshot(session: Any, tenant_id: str, wave_id: str, today: date | None = None) -> dict:
    """Writes the day's readiness rows and forecasts of one wave; a second call on the same day replaces the first."""
    today = today or datetime.now(timezone.utc).date()
    wave = _load(session, tenant_id, wave_id)
    if wave is None:
        return {"status": "missing"}
    t, w = str(tenant_id), str(wave_id)
    meas = _measure(session, tenant_id, wave)
    shadow = _shadow_run(session, tenant_id, wave)
    session.execute(text("DELETE FROM readiness_snapshots WHERE tenant_id = CAST(:t AS uuid) "
                         "AND wave_id = CAST(:w AS uuid) AND taken_on = :d"), {"t": t, "w": w, "d": today})
    rows = _counts_from(session, tenant_id, wave, meas)
    for dim, module, c in rows:
        session.execute(text("""
            INSERT INTO readiness_snapshots (tenant_id, wave_id, taken_on, dimension, ref, module, records, ready,
                open_rule, open_decision, open_load, score, run_id, migration_run_id)
            VALUES (CAST(:t AS uuid), CAST(:w AS uuid), :d, :dim, :ref, :m, :rec, :rdy, :r, :dc, :l, :sc,
                    CAST(:run AS uuid), CAST(:mr AS uuid))"""),
            {"t": t, "w": w, "d": today, "dim": dim, "ref": c.ref, "m": module, "rec": c.records, "rdy": c.ready,
             "r": c.open_rule, "dc": c.open_decision, "l": c.open_load, "sc": c.score if c.records else None,
             "run": (meas.get(module) or {}).get("run_id") if module else None, "mr": shadow})
    session.execute(text("DELETE FROM readiness_forecasts WHERE tenant_id = CAST(:t AS uuid) "
                         "AND wave_id = CAST(:w AS uuid) AND taken_on = :d"), {"t": t, "w": w, "d": today})
    stage, deadline = next_deadline(session, tenant_id, wave)
    import json

    forecasts = {}
    for m, d in meas.items():
        s = d["sets"]
        f = build_forecast({c: len(s[c]) for c in ir.CLASSES}, len(d["union"]), d["records"],
                           float(wave.min_readiness), weekly(session, tenant_id, wave, m, today), today, stage, deadline)
        forecasts[m] = f
        session.execute(text("""
            INSERT INTO readiness_forecasts (tenant_id, wave_id, taken_on, module, status, exit_p50, exit_early,
                exit_late, deadline, deadline_stage, required_per_week, by_class, confidence, reasons)
            VALUES (CAST(:t AS uuid), CAST(:w AS uuid), :d, :m, :st, :p, :e, :l, :dl, :ds, :rq, CAST(:bc AS jsonb),
                    :cf, CAST(:rs AS jsonb))"""),
            {"t": t, "w": w, "d": today, "m": m, "st": f["status"], "p": f["exit_p50"], "e": f["exit_early"],
             "l": f["exit_late"], "dl": f["deadline"], "ds": f["deadline_stage"], "rq": f["required_per_week"],
             "bc": json.dumps(f["by_class"]), "cf": f["confidence"], "rs": json.dumps(f["reasons"])})
    session.commit()
    return {"status": "done", "wave_id": w, "taken_on": today.isoformat(), "rows": len(rows),
            "forecasts": {m: f["status"] for m, f in forecasts.items()}}


def prune(session: Any, today: date | None = None) -> int:
    cutoff = (today or datetime.now(timezone.utc).date()) - timedelta(days=KEEP_DAYS)
    n = 0
    for t in ("readiness_snapshots", "readiness_forecasts"):
        n += session.execute(text(f"DELETE FROM {t} WHERE taken_on < :c"), {"c": cutoff}).rowcount or 0
    session.commit()
    return n


# ── reading what was stored ─────────────────────────────────────────────────────────────────────────────────

def _iso(d: Any) -> str | None:
    return d.isoformat() if d else None


def _forecast_row(r: Any) -> dict:
    return {"status": r["status"], "exit_p50": _iso(r["exit_p50"]), "exit_early": _iso(r["exit_early"]),
            "exit_late": _iso(r["exit_late"]), "deadline": _iso(r["deadline"]), "deadline_stage": r["deadline_stage"],
            "required_per_week": float(r["required_per_week"]) if r["required_per_week"] is not None else None,
            "confidence": r["confidence"], "by_class": r["by_class"], "reasons": r["reasons"]}


def _label(dimension: str, ref: str, module: str | None) -> str:
    if dimension == "object":
        from api.services.migration import object_label
        return object_label(ref)
    if dimension == "process":
        from sap.process_definitions import get_process_by_id
        p = get_process_by_id(ref)
        return p["name"] if p else ref
    kind, _, code = ref.partition(":")
    return f"{KIND_LABEL.get(kind, kind)} {code}"


def _total(items: list[dict]) -> dict:
    t = {"records": sum(i["records"] for i in items), "ready": sum(i["ready"] for i in items),
         "open_rule": sum(i["open_rule"] for i in items), "open_decision": sum(i["open_decision"] for i in items),
         "open_load": sum(i["open_load"] for i in items)}
    t["score"] = ir.readiness_score(t["records"], t["records"] - t["ready"]) if t["records"] else None
    return t


def read(session: Any, tenant_id: str, wave_id: str, *, dimension: str = "object", module: str | None = None) -> dict:
    """The newest snapshot of the wave, at one dimension (section 9.2)."""
    wave = _load(session, tenant_id, wave_id)
    if wave is None:
        raise LookupError("wave")
    t, w = str(tenant_id), str(wave_id)
    taken = session.execute(text("SELECT max(taken_on) FROM readiness_snapshots WHERE tenant_id = CAST(:t AS uuid) "
                                 "AND wave_id = CAST(:w AS uuid)"), {"t": t, "w": w}).scalar()
    stage, deadline = next_deadline(session, tenant_id, wave)
    out: dict[str, Any] = {"taken_on": _iso(taken),
           "wave": {"id": w, "name": wave.name, "stage": wave.stage, "min_readiness": float(wave.min_readiness)},
           "deadline": {"stage": stage, "date": _iso(deadline)} if stage else None, "items": [], "total": _total([])}
    if taken is None:
        return out
    q = ("SELECT ref, module, records, ready, open_rule, open_decision, open_load, score FROM readiness_snapshots "
         "WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) AND taken_on = :d AND dimension = :dim "
         "AND (CAST(:m AS text) IS NULL OR module = :m) ORDER BY ref")
    forecasts = {r["module"]: _forecast_row(r) for r in session.execute(text(
        "SELECT * FROM readiness_forecasts WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid) "
        "AND taken_on = :d"), {"t": t, "w": w, "d": taken}).mappings()}
    items = []
    for r in session.execute(text(q), {"t": t, "w": w, "d": taken, "dim": dimension, "m": module}).mappings():
        items.append({"ref": r["ref"], "label": _label(dimension, r["ref"], r["module"]), "module": r["module"],
                      "records": int(r["records"]), "ready": int(r["ready"]), "score": float(r["score"]) if r["score"] is not None else None,
                      "open_rule": int(r["open_rule"]), "open_decision": int(r["open_decision"]),
                      "open_load": int(r["open_load"]),
                      "forecast": forecasts.get(r["ref"]) if dimension == "object" else None})
    if dimension == "process":
        objs = {r["ref"]: r for r in session.execute(text(
            "SELECT ref, records, score FROM readiness_snapshots WHERE tenant_id = CAST(:t AS uuid) "
            "AND wave_id = CAST(:w AS uuid) AND taken_on = :d AND dimension = 'object' AND records > 0"),
            {"t": t, "w": w, "d": taken}).mappings()}
        from sap.process_definitions import get_process_by_id
        for i in items:
            p = get_process_by_id(i["ref"]) or {}
            mods = [m for m in p.get("modules", []) if m in objs]
            i["weakest"] = min(mods, key=lambda m: float(objs[m]["score"]), default=None)
    if dimension == "object":
        out["total"] = _total(items)
    else:  # org units overlap (a record sits under several units): the total is the objects'
        objs = read(session, tenant_id, wave_id, dimension="object", module=module)["items"]
        out["total"] = _total(objs)
    out["items"] = items
    return out


def history(session: Any, tenant_id: str, wave_id: str, module: str | None, days: int = 90) -> list[dict]:
    """Per day: pooled score and open counts of the wave (or one object) and the P50 exit date of that day's forecast."""
    t, w = str(tenant_id), str(wave_id)
    since = datetime.now(timezone.utc).date() - timedelta(days=days)
    snaps = session.execute(text("""
        SELECT taken_on, sum(records) AS records, sum(ready) AS ready, sum(open_rule) AS open_rule,
               sum(open_decision) AS open_decision, sum(open_load) AS open_load
          FROM readiness_snapshots WHERE tenant_id = CAST(:t AS uuid) AND wave_id = CAST(:w AS uuid)
           AND dimension = 'object' AND taken_on >= :s AND (CAST(:m AS text) IS NULL OR ref = :m)
         GROUP BY taken_on ORDER BY taken_on"""), {"t": t, "w": w, "s": since, "m": module}).mappings().all()
    exits: dict[date, Any] = {}
    for r in session.execute(text("""
            SELECT taken_on, module, status, exit_p50 FROM readiness_forecasts WHERE tenant_id = CAST(:t AS uuid)
               AND wave_id = CAST(:w AS uuid) AND taken_on >= :s AND (CAST(:m AS text) IS NULL OR module = :m)"""),
                             {"t": t, "w": w, "s": since, "m": module}).mappings():
        cur = exits.setdefault(r["taken_on"], [])
        cur.append(r["exit_p50"] if r["status"] != "ready" else None)
    out = []
    for r in snaps:
        ds = exits.get(r["taken_on"]) or []
        known = [d for d in ds if d]
        p50 = max(known) if known else None
        out.append({"taken_on": _iso(r["taken_on"]),
                    "score": ir.readiness_score(int(r["records"]), int(r["records"]) - int(r["ready"])) if r["records"] else None,
                    "open_rule": int(r["open_rule"]), "open_decision": int(r["open_decision"]),
                    "open_load": int(r["open_load"]), "exit_p50": _iso(p50)})
    return out


def insights(session: Any, tenant_id: str) -> dict:
    """Every wave with the objects that will miss their deadline or do not converge (section 9.2)."""
    from api.services.migration import object_label

    t = str(tenant_id)
    latest: dict[Any, Any] = {}
    for r in session.execute(text("""
            SELECT DISTINCT ON (f.wave_id, f.module) f.wave_id::text AS wave_id, f.module, f.status, f.exit_p50,
                   f.deadline, f.deadline_stage
              FROM readiness_forecasts f WHERE f.tenant_id = CAST(:t AS uuid)
             ORDER BY f.wave_id, f.module, f.taken_on DESC"""), {"t": t}).mappings():
        latest.setdefault(r["wave_id"], []).append(r)
    waves = []
    for w in session.execute(text("SELECT id::text AS id, name, stage FROM migration_waves "
                                  "WHERE tenant_id = CAST(:t AS uuid) ORDER BY created_at"), {"t": t}).mappings():
        rows = latest.get(w["id"], [])
        statuses = [r["status"] for r in rows]
        status = next((s for s in _WORST if s in statuses), "no_history")
        open_rows = [r for r in rows if r["status"] != "ready"]
        p50s = [r["exit_p50"] for r in open_rows]
        dl = next(({"stage": r["deadline_stage"], "date": _iso(r["deadline"])} for r in rows if r["deadline"]), None)
        waves.append({"wave_id": w["id"], "name": w["name"], "stage": w["stage"], "deadline": dl, "status": status,
                      "exit_p50": _iso(max(p50s)) if p50s and all(p50s) else None,
                      "missing": [{"module": r["module"], "label": object_label(r["module"]), "status": r["status"],
                                   "exit_p50": _iso(r["exit_p50"])}
                                  for r in rows if r["status"] in ("will_miss", "not_converging")]})
    return {"waves": waves}


def certificate_figures(session: Any, tenant_id: str, wave_id: str) -> dict:
    """Per object: the readiness, forecast and shadow figures of the newest snapshot, for the certificate."""
    r = read(session, tenant_id, wave_id)
    match = session.execute(text("""
        SELECT m.match_rate FROM load_shadow_matches m JOIN migration_runs r ON r.id = m.run_id
         WHERE m.tenant_id = CAST(:t AS uuid) AND r.wave_id = CAST(:w AS uuid)
         ORDER BY m.created_at DESC LIMIT 1"""), {"t": str(tenant_id), "w": str(wave_id)}).scalar()
    out = {}
    for i in r["items"]:
        f = i["forecast"] or {}
        out[i["ref"]] = {"readiness": {"score": i["score"], "open_rule": i["open_rule"],
                                       "open_decision": i["open_decision"], "open_load": i["open_load"]},
                         "forecast": {"status": f.get("status"), "exit_p50": f.get("exit_p50")},
                         "shadow": {"predicted_fail": i["open_load"],
                                    "match_rate": float(match) if match is not None else None}}
    return {"taken_on": r["taken_on"], "objects": out}
