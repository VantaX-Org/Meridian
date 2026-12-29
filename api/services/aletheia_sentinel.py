"""Aletheia sentinel for one object: does the latest run look like the runs before it?

Three layers over the same per-object run trend (scores and counts only, never record values):

* novelty: the engine's spiking encoder plus JEPA world model (POST /api/{tenant}/model-insights) flags runs whose
  surprise is more than 2.5 robust deviations above the median. This is the spiking network sensing that something
  is new; it does not explain why.
* drift: the engine's learned normal range per measure (POST /api/{tenant}/learn); a measure whose latest value is
  outside its range has drifted.
* deterministic: Meridian's own expanding-window z-score (api/services/aletheia_reason.py), shown with or without
  the engine.

The verdict names the strongest signal on the latest run: novel, drift, unusual, steady, or too_few_runs. The
answer to "why" stays with the rule findings and the cleaning plan, the sentinel only says where to look.
"""
from __future__ import annotations

from typing import Any, Optional

from api.services import aletheia_engine as engine
from api.services import aletheia_reason as reasoning

_NOVELTY_METHOD = ("Aletheia world model: a spiking cortical-column encoder plus JEPA latent dynamics trained on this "
                   "object's run trend; a run is novel when its surprise is more than 2.5 robust deviations (median "
                   "absolute deviation) above the median. The spiking network senses novelty, it does not answer why.")
_DRIFT_METHOD = ("Aletheia learned normal range per measure (POST /learn): the mean plus or minus two standard "
                 "deviations over this object's runs; a measure whose latest value falls outside its range has drifted.")


def _latest(runs: list[dict]) -> Optional[dict]:
    if not runs:
        return None
    r = runs[-1]
    return {"version_id": r.get("version_id"), "label": r.get("label"), "run_at": r.get("run_at")}


def _evidence(inputs: list[str], method: str, runs: list[dict], confidence: Optional[int] = None) -> dict:
    return {"inputs": inputs, "method": method, "confidence": confidence, "runs": len(runs),
            "first_run": runs[0].get("run_at") if runs else None, "last_run": runs[-1].get("run_at") if runs else None}


def sentinel(tenant_id: str, runs: list[dict], module: str) -> dict:
    """Novelty, drift and the deterministic check for one object's runs (oldest first), plus the verdict on the
    latest run. Each layer degrades on its own and carries its gate reason and evidence."""
    series = reasoning._series(runs)
    measures = f"{len(series)} run-level measures of {module} over {len(runs)} runs (scores and counts only, no record values)"
    latest = _latest(runs)
    latest_id = latest and latest["version_id"]

    det_ok = len(runs) >= reasoning.MIN_RUNS
    anomalies = reasoning.anomalies(series, runs) if det_ok else []
    deterministic = {"available": det_ok, "reason": None if det_ok else "too_few_runs", "anomalies": anomalies,
                     "evidence": _evidence([measures], reasoning._METHOD_ANOMALY, runs)}

    seen = engine.surprises(tenant_id, runs)
    surprises: list[dict[str, Any]] = seen.get("surprises") or []
    novelty = {"available": bool(seen.get("available")), "reason": seen.get("reason"),
               "surprises": surprises, "methodology": seen.get("methodology") or [],
               "evidence": _evidence([measures], _NOVELTY_METHOD, runs)}

    learned = engine.learn_trend(tenant_id, runs)
    ranges = learned.get("ranges") or []
    drift = {"available": bool(learned.get("available")), "reason": learned.get("reason"),
             "ranges": sorted(ranges, key=lambda r: (not r.get("outside"), str(r.get("metric")))),
             "evidence": _evidence([measures], _DRIFT_METHOD, runs)}

    novel_now = [s for s in surprises if s.get("version_id") == latest_id]
    drifted = [r for r in ranges if r.get("outside")]
    unusual_now = [a for a in anomalies if a.get("version_id") == latest_id]
    basis: list[dict[str, Any]]
    if novel_now:
        verdict, basis = "novel", [{"metric": s.get("metric"), "expected": s.get("expected"),
                                    "observed": s.get("observed"), "z": s.get("z")} for s in novel_now]
    elif drifted:
        verdict, basis = "drift", [{"metric": r.get("metric"), "expected": r.get("mean"), "observed": r.get("latest"),
                                    "low": r.get("low"), "high": r.get("high")} for r in drifted]
    elif unusual_now:
        verdict, basis = "unusual", [{"metric": a.get("metric"), "expected": a.get("expected"),
                                      "observed": a.get("observed"), "z": a.get("z")} for a in unusual_now]
    elif not det_ok:
        verdict, basis = "too_few_runs", []
    else:
        verdict, basis = "steady", []
    return {"module": module, "latest": latest, "verdict": verdict, "basis": basis[:reasoning.TOP],
            "runs": [{"version_id": r.get("version_id"), "label": r.get("label"), "run_at": r.get("run_at"),
                      "composite": r.get("composite")} for r in runs],
            "novelty": novelty, "drift": drift, "deterministic": deterministic}
