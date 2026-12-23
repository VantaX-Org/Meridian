"""One wave's cockpit: objects, verdict, trend and top blockers (spec 2, build 3).

S/4 areas are not here: the UI calls GET /findings/s4-readiness with source_version_id.
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.services.insights_readiness import build_wave_cells, wave_verdict
from api.services.migration import object_label
from api.services.migration.engine import BLOCKING_SEVERITIES

TOP_BLOCKERS = 20
TREND_POINTS = 30  # readiness-score history points shown on the cockpit trend chart

# The one definition of a blocking gap: a finding of the run with a blocking severity (the severities
# that block a record, engine.BLOCKING_SEVERITIES). The Blockers tab lists these, grouped; an object's
# blocker_count counts them, so the tab's gaps per object add up to its blocker_count.
BLOCKING_GAP_WHERE = "tenant_id = :t AND run_id = :r AND severity = ANY(:sev)"


def _blocking_params(tenant_id: str, run_id: object) -> dict:
    return {"t": tenant_id, "r": str(run_id), "sev": list(BLOCKING_SEVERITIES)}


async def list_wave_verdicts(db: AsyncSession, tenant_id: str, waves: list[dict]) -> None:
    """Sets ``last_verdict`` on each wave row of the list to the verdict the cockpit shows for it (None when the
    wave has no analysed run), and drops the run's raw gap summary from the row."""
    version_ids = {str(w["last_version_id"]) for w in waves if w.get("last_version_id")}
    summaries: dict[str, dict] = {}
    if version_ids:
        summaries = {str(r.id): (r.dqs_summary or {}) for r in (await db.execute(
            text("SELECT id, dqs_summary FROM analysis_versions WHERE tenant_id = :t AND id = ANY(CAST(:v AS uuid[]))"),
            {"t": tenant_id, "v": sorted(version_ids)})).fetchall()}
    from api.services.wave_gate import gate_scores, wave_threshold
    gates = await gate_scores(db, tenant_id, [w["id"] for w in waves if w.get("id")])
    for w in waves:
        gap_summary = w.pop("last_gap_summary", None)
        version_id = w.pop("last_version_id", None)
        if not w.get("last_run_id"):
            w["last_verdict"] = None
            continue
        dqs = {m: (d or {}).get("composite_score") for m, d in summaries.get(str(version_id), {}).items()}
        w["threshold"] = wave_threshold(gates.get(str(w.get("id"))), w["min_dqs"])
        cells = build_wave_cells(w["name"], list(w["modules"] or []), gap_summary or {}, dqs, w["min_readiness"],
                                 w["threshold"])
        w["last_verdict"] = wave_verdict(cells)


async def wave_dependencies(db: AsyncSession, tenant_id: str, wave) -> dict:
    """The wave's load-order check (wave_gate.dependency_check): its DDIC load plan against the objects already
    loaded into the target (an accepted reconciliation of a run into it) and the target's latest config load."""
    import asyncio

    from api.services.migration import load_plan as lp
    from api.services.wave_gate import dependency_check
    from checks.runner import get_required_columns
    from sap.ddic import get_dictionary

    modules = list(wave.modules or [])

    def columns_of(m: str) -> set[str]:
        if m not in modules:  # an outside object is planned only so that edges into the wave can name it
            return set()
        try:
            return get_required_columns(m)
        except Exception:  # a module without a rule pack reads nothing
            return set()

    plan = await asyncio.to_thread(lp.build_plan, modules + [m for m in lp.OWNED_TABLES if m not in modules],
                                   get_dictionary("s4hana"), columns_of)
    dst = str(wave.target_system_id) if wave.target_system_id else None
    loaded = {r[0] for r in (await db.execute(text("""
        SELECT DISTINCT unnest(r.modules) FROM migration_runs r
          JOIN migration_reconciliations c ON c.run_id = r.id AND c.tenant_id = r.tenant_id
         WHERE r.tenant_id = :t AND c.status = 'done' AND c.accepted_at IS NOT NULL
           AND (CAST(:d AS text) IS NULL OR r.dest_system_id::text = :d)"""), {"t": tenant_id, "d": dst})).fetchall()}
    target_config = None
    if dst:
        rows = (await db.execute(text("""
            SELECT DISTINCT upper(object) FROM config_items WHERE tenant_id = :t AND load_id = (
                SELECT id FROM config_loads WHERE tenant_id = :t AND system_id::text = :d AND status = 'completed'
                 ORDER BY finished_at DESC NULLS LAST, created_at DESC LIMIT 1)"""),
            {"t": tenant_id, "d": dst})).fetchall()
        target_config = {r[0] for r in rows} or None  # no completed load: not checked
    return dependency_check(plan, modules, loaded, target_config)


async def load_cockpit(db: AsyncSession, tenant_id: str, wave) -> dict:
    run = (await db.execute(text("""
        SELECT id, gap_summary, readiness_score, records_total, records_blocked, source_version_id
          FROM migration_runs WHERE tenant_id = :t AND wave_id = :w AND status = 'analysed'
         ORDER BY completed_at DESC LIMIT 1"""), {"t": tenant_id, "w": str(wave.id)})).fetchone()
    # dest_type: the target S/4 system's own type when a live target is connected; otherwise
    # target_release names the S/4 standard target type the wave is planned against.
    dest_type = wave.target_release
    if wave.target_system_id:
        dest_type = (await db.execute(text("SELECT system_type FROM sap_systems WHERE id = :s AND tenant_id = :t"),
                                      {"s": str(wave.target_system_id), "t": tenant_id})).scalar() or dest_type
    dqs: dict[str, float | None] = {}
    if run and run.source_version_id:
        summary = (await db.execute(text("SELECT dqs_summary FROM analysis_versions WHERE id = :v AND tenant_id = :t"),
                                    {"v": str(run.source_version_id), "t": tenant_id})).scalar() or {}
        dqs = {m: (d or {}).get("composite_score") for m, d in summary.items()}
    # measured DQS in the target: the connected target system's own latest complete analysis
    actual: dict[str, float | None] = {}
    if wave.target_system_id:
        summary = (await db.execute(text("""
            SELECT dqs_summary FROM analysis_versions
             WHERE tenant_id = :t AND metadata->>'system_id' = :s AND status LIKE '%complete%'
             ORDER BY run_at DESC LIMIT 1"""), {"t": tenant_id, "s": str(wave.target_system_id)})).scalar() or {}
        actual = {m: d.get("composite_score") for m, d in summary.items() if isinstance(d, dict)}
    gap_summary = (run.gap_summary if run else None) or {}
    from api.services.wave_gate import gate_scores, wave_threshold
    min_dqs = wave_threshold((await gate_scores(db, tenant_id, [str(wave.id)])).get(str(wave.id)), wave.min_dqs)
    cells = build_wave_cells(wave.name, list(wave.modules or []), gap_summary, dqs, wave.min_readiness, min_dqs)
    blocking: dict[str, int] = {}
    if run:
        blocking = {r.module: int(r.n) for r in (await db.execute(text(
            f"SELECT module, COUNT(*) AS n FROM migration_gap_findings WHERE {BLOCKING_GAP_WHERE} GROUP BY module"),
            _blocking_params(tenant_id, run.id))).fetchall()}
    objects = [{"module": c.module, "label": object_label(c.module), "verdict": c.verdict, "score": c.score,
                "records": int((gap_summary.get(c.module) or {}).get("records") or 0),
                "records_blocked": c.records_blocked,
                "blocker_count": blocking.get(c.module, 0) if run else c.blocker_count, "dqs": c.dqs,
                # projected in the target shape by the readiness run (dest_score.project), measured on the target
                "dest_dqs_projected": ((gap_summary.get(c.module) or {}).get("dest_dqs") or {}).get("composite_score"),
                "dest_dqs_actual": actual.get(c.module),
                "dest_contributors": ((gap_summary.get(c.module) or {}).get("dest_dqs") or {}).get("contributors") or []}
               for c in cells]

    trend = (await db.execute(text("""
        SELECT id AS run_id, completed_at, readiness_score AS score FROM (
            SELECT id, completed_at, readiness_score FROM migration_runs
             WHERE tenant_id = :t AND wave_id = :w AND status = 'analysed' AND readiness_score IS NOT NULL
             ORDER BY completed_at DESC LIMIT :n) t
         ORDER BY completed_at"""), {"t": tenant_id, "w": str(wave.id), "n": TREND_POINTS})).fetchall()
    # blocking findings of the wave's objects per trend run: the series the go-live forecast is fitted on
    per_run: dict[str, int] = {}
    if trend:
        per_run = {str(r.run_id): int(r.n) for r in (await db.execute(text("""
            SELECT run_id, COUNT(*) AS n FROM migration_gap_findings
             WHERE tenant_id = :t AND run_id = ANY(:runs) AND severity = ANY(:sev) AND module = ANY(:m)
             GROUP BY run_id"""), {"t": tenant_id, "runs": [str(t.run_id) for t in trend],
                                   "sev": list(BLOCKING_SEVERITIES), "m": list(wave.modules or [])})).fetchall()}
    from api.services.wave_gate import forecast_gate
    trend_out = [{"run_id": str(t.run_id), "completed_at": t.completed_at, "score": t.score,
                  "blocking": per_run.get(str(t.run_id), 0)} for t in trend]

    blockers = []
    if run:
        blockers = (await db.execute(text(f"""
            SELECT module, gap_type, field,
                   (ARRAY_AGG(severity ORDER BY CASE severity WHEN 'critical' THEN 0 ELSE 1 END))[1] AS severity,
                   COUNT(DISTINCT record_key) AS records, COUNT(*) AS gaps
              FROM migration_gap_findings
             WHERE {BLOCKING_GAP_WHERE}
             GROUP BY module, gap_type, field
             ORDER BY COUNT(DISTINCT record_key) DESC, COUNT(*) DESC, module, gap_type
             LIMIT :n"""), {**_blocking_params(tenant_id, run.id), "n": TOP_BLOCKERS})).fetchall()

    readiness = await _readiness_block(db, tenant_id, wave)
    return {
        "wave": dict(wave._mapping),
        "run_id": str(run.id) if run else None,
        "source_version_id": str(run.source_version_id) if run and run.source_version_id else None,
        "dest_system_type": dest_type,
        "verdict": wave_verdict(cells),
        "threshold": min_dqs,  # the wave's one score threshold (gate min score, else min_dqs; F16)
        "score": run.readiness_score if run else None,
        "records_total": run.records_total if run else 0,
        "records_blocked": run.records_blocked if run else 0,
        "objects": objects,
        "trend": trend_out,
        "forecast": forecast_gate({"at": t["completed_at"], "blocking": t["blocking"]} for t in trend_out),
        "blockers": [{**dict(b._mapping), "label": object_label(b.module)} for b in blockers],
        # load order (V1, V2): signoff refuses while it fails; the verdict above stays the data verdict
        "dependencies": await wave_dependencies(db, tenant_id, wave),
        # Wave 4: readiness by object from the newest snapshot, and the exit forecast of each (the trend card above is
        # the older go-live fit, kept until the screen retires it)
        "readiness": readiness["readiness"],
        "exit_forecast": readiness["exit_forecast"],
    }


async def _readiness_block(db: AsyncSession, tenant_id: str, wave) -> dict:
    from api.config import settings

    if not settings.readiness_forecast:
        return {"readiness": None, "exit_forecast": None}
    from api.services import readiness_forecast

    r = await db.run_sync(lambda s: readiness_forecast.read(s, str(tenant_id), str(wave.id)))
    return {"readiness": {"taken_on": r["taken_on"], "total": r["total"],
                          "items": [{k: v for k, v in i.items() if k != "forecast"} for i in r["items"]]},
            "exit_forecast": {"deadline": r["deadline"],
                              "items": [{"module": i["module"], **i["forecast"]} for i in r["items"] if i["forecast"]]}}


_VERDICT_LABEL = {"go": "Go", "at_risk": "At risk", "no_go": "No-go"}
_VERDICT_SENTENCE = {
    "go": "Every object meets the wave's readiness and data-quality thresholds.",
    "at_risk": "No object is blocked outright, but at least one is below a threshold or needs conditional fixes.",
    "no_go": "At least one object has blocking gaps or has not been analysed.",
}


def readiness_report_context(cockpit: dict, tenant_name: str, generated_at) -> dict:
    from datetime import datetime, timezone

    from api.services.pdf_reports import fmt_pct, fmt_sast

    w = cockpit["wave"]
    return {
        "title": f"Migration readiness: {w['name']}",
        "eyebrow": "Migration cockpit",
        "scope_label": tenant_name,
        "generated_at": generated_at or datetime.now(timezone.utc),
        "meta": [
            ("Stage", w["stage"]),
            ("Target date", str(w["target_date"]) if w.get("target_date") else "Not set"),
            ("Target", cockpit["dest_system_type"]),
            ("Readiness", fmt_pct(cockpit["score"])),
            ("Minimum readiness", fmt_pct(w["min_readiness"])),
            ("Signed off", fmt_sast(w["signed_off_at"]) if w.get("signed_off_at") else "Not signed off"),
        ],
        "verdict": cockpit["verdict"],
        "verdict_label": _VERDICT_LABEL[cockpit["verdict"]],
        "verdict_sentence": _VERDICT_SENTENCE[cockpit["verdict"]],
        "objects": cockpit["objects"],
        "blockers": cockpit["blockers"],
        "trend": cockpit["trend"],
        "has_run": cockpit["run_id"] is not None,
    }


def readiness_report_sheets(cockpit: dict) -> dict:
    import pandas as pd

    from api.services.pdf_reports import fmt_sast

    w = cockpit["wave"]
    return {
        "Summary": pd.DataFrame([{"Wave": w["name"], "Stage": w["stage"], "Target date": w.get("target_date"),
                                  "Verdict": _VERDICT_LABEL[cockpit["verdict"]], "Readiness %": cockpit["score"],
                                  "Records": cockpit["records_total"], "Records blocked": cockpit["records_blocked"]}]),
        "Objects": pd.DataFrame([{"Object": o["label"], "Module": o["module"], "Verdict": _VERDICT_LABEL[o["verdict"]],
                                  "Readiness %": o["score"], "Records": o["records"],
                                  "Records blocked": o["records_blocked"], "Blocking gaps": o["blocker_count"],
                                  "DQS": o["dqs"], "Projected DQS in target": o.get("dest_dqs_projected"),
                                  "Measured DQS in target": o.get("dest_dqs_actual")} for o in cockpit["objects"]]),
        "Blockers": pd.DataFrame([{"Object": b["label"], "Gap type": b["gap_type"], "Field": b["field"],
                                   "Severity": b["severity"], "Records": b["records"], "Gaps": b["gaps"]}
                                  for b in cockpit["blockers"]]),
        "Trend": pd.DataFrame([{"Completed (SAST)": fmt_sast(t["completed_at"]), "Readiness %": t["score"]}
                               for t in cockpit["trend"]]),
    }
