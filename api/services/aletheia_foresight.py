"""Aletheia foresight: where the composite score is heading, when it reaches the go-live target, and which runs the
engine's world model did not expect.

Two layers. The projection is deterministic and always shown. It first looks for a structural break in the run
trend (a new extract, a mass correction): the latest break restarts the fit window, so the forecast is built only from
runs after it. Over that window it fits a damped-trend Holt model (ETS(A,Ad,N)) whose trend flattens out instead of
running on forever, with a 95% prediction interval that widens with the horizon. The go-live date is the first day the
forecast reaches the target; the earliest and latest dates are the first days the upper and lower band edges reach it. The engine layer adds what the
Aletheia sidecar learned from the same run trend: the composite's learned normal range (POST /learn) and the runs
its world model was surprised by (POST /model-insights). Only run-level aggregates go to the engine.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median
from typing import Any, Optional

import numpy as np

from api.services import aletheia_engine as engine
from scipy.stats import f as f_dist

from api.services.analytics_engine import _days_since_first, _interval_confidence

HORIZON_DAYS = 365
BREAK_ALPHA = 0.01  # family-wise, Bonferroni over the candidate split points
MIN_SEGMENT = 4  # runs on each side of a break; a break is only looked for from 2 * MIN_SEGMENT runs
_METHOD = ("Structural break test first: for each split point, two separate least-squares lines against calendar days "
           "versus one (Chow F test, 1% family-wise with a Bonferroni correction over the split points, at least 4 "
           "runs a side); the latest significant break restarts the fit window. Over the window, a damped-trend Holt "
           "model (ETS(A,Ad,N), smoothing and damping chosen by least one-step-ahead squared error on a fixed grid) "
           "with a 95% prediction interval from the one-step errors. The go-live date is the first day the forecast "
           "reaches the target; earliest and latest are the first days the upper and lower band edges do.")

# Damping between 0.9 and 0.98: the range Gardner and McKenzie found to forecast well. Below 0.9 the trend is gone
# within a handful of runs, which on a short run history would call almost every object "never reaching the target".
_ALPHAS = np.round(np.arange(0.1, 1.0001, 0.1), 2)
_BETAS = (0.01, 0.05, 0.1, 0.2, 0.3, 0.5)
_PHIS = (0.9, 0.92, 0.94, 0.96, 0.98)
_Z95 = 1.959963984540054


def _sse_line(x: np.ndarray, y: np.ndarray) -> float:
    a, b = np.polyfit(x, y, 1)
    return float(np.sum((y - (a * x + b)) ** 2))


def latest_break(days: list[float], scores: list[float]) -> int:
    """Index of the first run after the latest structural break (0 when there is none).

    Binary segmentation to the right: the best single split of the series by the Chow F statistic, F = ((SSE_one -
    SSE_two) / 2) / (SSE_two / (n - 4)); if it is significant at BREAK_ALPHA divided by the number of split points
    tried, the search repeats on the part after the split, so the break returned is the latest one."""
    x, y = np.asarray(days, float), np.asarray(scores, float)
    start = 0
    while len(x) - start >= 2 * MIN_SEGMENT:
        xs, ys = x[start:], y[start:]
        n = len(xs)
        one = _sse_line(xs, ys)
        if one <= 1e-12 * max(1.0, float(np.sum(ys ** 2))):
            break  # the runs already sit on one line
        splits = range(MIN_SEGMENT, n - MIN_SEGMENT + 1)
        two = [(_sse_line(xs[:k], ys[:k]) + _sse_line(xs[k:], ys[k:]), k) for k in splits]
        best, k = min(two)
        p = 0.0 if best <= 1e-12 * one else float(f_dist.sf(((one - best) / 2) / (best / (n - 4)), 2, n - 4))
        if p >= BREAK_ALPHA / len(splits):
            break
        start += k
    return start


def holt_damped(y: list[float]) -> dict:
    """Fit ETS(A,Ad,N) to y: level l, trend b, damping phi, smoothing alpha and beta (beta <= alpha), and sigma, the
    root mean one-step-ahead squared error. Deterministic grid search; the first best on the grid wins ties."""
    v = np.asarray(y, float)
    best = None
    for phi in _PHIS:
        for alpha in _ALPHAS:
            for beta in _BETAS:
                if beta > alpha:
                    continue
                level, trend, sse = v[0], v[1] - v[0], 0.0
                for obs in v[1:]:
                    err = obs - (level + phi * trend)
                    sse += err * err
                    level, trend = level + phi * trend + alpha * err, phi * trend + beta * err
                if best is None or sse < best[0] - 1e-12:
                    best = (sse, dict(level=float(level), trend=float(trend), phi=phi, alpha=float(alpha), beta=beta))
    assert best is not None
    sse, fit = best
    fit["sigma"] = float(np.sqrt(sse / (len(v) - 1)))
    return fit


def holt_forecast(fit: dict, h: float) -> tuple[float, float, float]:
    """Point and 95% interval h steps ahead (h may be fractional; the variance counts whole steps).

    Point l + (phi + ... + phi^h) b. Variance sigma^2 (1 + sum over j < h of c_j^2), c_j = alpha + beta (phi + ... +
    phi^j) (Hyndman et al., Forecasting with Exponential Smoothing, class 1 models). The damped sum tends to
    phi / (1 - phi), so the point stays bounded however far out; values are clamped to 0..100 and rounded."""
    phi, a, b = fit["phi"], fit["alpha"], fit["beta"]
    point = fit["level"] + phi * (1 - phi ** h) / (1 - phi) * fit["trend"]
    j = np.arange(1, max(1, int(np.ceil(h))))
    var = fit["sigma"] ** 2 * (1 + float(np.sum((a + b * phi * (1 - phi ** j) / (1 - phi)) ** 2)))
    half = _Z95 * np.sqrt(var)

    def clamp(v: float) -> float:
        return round(float(np.clip(v, 0, 100)), 1)

    return clamp(point), clamp(point - half), clamp(point + half)


def _stamp(v) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def project(runs: list[dict], target: float) -> dict:
    """The deterministic projection of the composite toward target. available False plus a reason when it cannot
    be projected: too_few_runs (under three scored runs), undated (runs without distinct dates)."""
    pts = [(r.get("run_at"), float(r["composite"])) for r in runs
           if isinstance(r.get("composite"), (int, float)) and not isinstance(r.get("composite"), bool)]
    raw_stamps = [_stamp(t) for t, _ in pts]
    evidence: dict[str, Any] = {"inputs": [f"Composite score of {len(pts)} runs"], "method": _METHOD, "confidence": 0,
                "runs": len(pts), "first_run": pts[0][0] if pts else None, "last_run": pts[-1][0] if pts else None}
    if len(pts) < 3:
        return {"available": False, "reason": "too_few_runs", "evidence": evidence}
    stamps = [s for s in raw_stamps if s is not None]
    if len(stamps) < len(raw_stamps) or len({s.date() for s in stamps}) < 2:
        return {"available": False, "reason": "undated", "evidence": evidence}
    days = _days_since_first([t for t, _ in pts])
    scores = [s for _, s in pts]
    cut = latest_break(days, scores)
    window = scores[cut:]
    if cut:
        evidence["inputs"].append(f"Break detected before run {cut + 1} ({pts[cut][0]}): the forecast uses only the "
                                  f"{len(window)} runs from there on")
    last_at = stamps[-1]
    gaps = [b - a for a, b in zip(days[cut:], days[cut + 1:]) if b > a]
    step = median(gaps) if gaps else 7.0
    fit = holt_damped(window)
    slope = fit["phi"] * fit["trend"] / step  # score points a day at the next run

    def at(offset: float) -> tuple[float, float, float]:
        # ponytail: runs are treated as evenly spaced at the median gap; a state-space model with a time-varying step
        # would honour irregular spacing exactly, if run cadence ever becomes very uneven.
        return holt_forecast(fit, offset / step)

    nxt = at(step)
    first: dict[str, Optional[int]] = {"point": None, "high": None, "low": None}
    for d in range(1, HORIZON_DAYS + 1):
        point, low, high = at(d)
        for k, v in (("point", point), ("high", high), ("low", low)):
            if first[k] is None and v >= target:
                first[k] = d
        if first["low"] is not None:
            break

    def date(offset: Optional[int]) -> Optional[str]:
        return (last_at + timedelta(days=offset)).date().isoformat() if offset is not None else None

    latest = scores[-1]
    if latest >= target:
        status = "reached"
    elif slope <= 0:
        status = "not_converging"
    elif first["point"] is None:
        status = "beyond_horizon"
    else:
        status = "projected"
    reach = first["low"] or first["point"] or 0
    span = int(min(HORIZON_DAYS, max(30, reach, step * 4)))
    band = [{"date": date(d), "point": p, "low": lo, "high": hi}
            for d in sorted({round(span * i / 8) for i in range(1, 9)}) for p, lo, hi in [at(d)]]
    evidence["confidence"] = _interval_confidence(nxt[1], nxt[2])
    return {
        "available": True, "latest": latest, "slope_per_30d": round(slope * 30, 2),
        "next": {"date": date(round(step)), "point": nxt[0], "low": nxt[1], "high": nxt[2]},
        "go_live": {"status": status, "projected": date(first["point"]),
                    "earliest": date(first["high"]), "latest": date(first["low"])},
        "band": band, "evidence": evidence,
    }


def foresight(tenant_id: str, runs: list[dict], target: float) -> dict:
    """Projection plus the engine layer. The engine layer degrades on its own: the projection never waits on it."""
    learned = engine.learn_trend(tenant_id, runs)
    normal = None
    if learned.get("available"):
        normal = next(({k: r.get(k) for k in ("mean", "low", "high", "n", "latest", "outside")}
                       for r in learned.get("ranges") or [] if r.get("metric") == "composite"), None)
    seen = engine.surprises(tenant_id, runs)
    eng: dict = {"available": bool(seen.get("available")), "reason": seen.get("reason"), "normal": normal,
                 "surprises": seen.get("surprises") or [], "methodology": seen.get("methodology") or []}
    eng["evidence"] = {
        "inputs": [f"{len(seen.get('metrics') or [])} run-level measures over {len(runs)} runs (scores and counts "
                   "only, no record values)"],
        "method": "Aletheia world model: spiking encoder plus JEPA latent dynamics, surprise above 2.5 robust "
                  "deviations; learned normal range is the mean plus or minus two standard deviations.",
        "confidence": None,  # per surprise: its z score, the higher the less the run fits the learned dynamics
    }
    return {"target": target, "runs": [{"version_id": r.get("version_id"), "label": r.get("label"),
                                        "run_at": r.get("run_at"), "composite": r.get("composite")} for r in runs],
            "projection": project(runs, target), "engine": eng}


# ── per module / object / rule-family foresight, with backtest ───────────────────────────────────────────────────

BACKTEST_MIN_TRAIN = 6


def backtest(values: list[float]) -> dict:
    """Rolling-origin one-step-ahead backtest of the same damped-Holt model: from BACKTEST_MIN_TRAIN runs on, refit on
    the runs so far (the structural-break window is not applied here, so the error is conservative), forecast the next
    run and compare. Reports MAE, the share of actuals inside the 95% interval, and MAE of the naive last-value
    forecast, so skill (naive MAE / model MAE) says whether the model earns its place."""
    v = [float(x) for x in values]
    if len(v) < BACKTEST_MIN_TRAIN + 2:
        return {"available": False, "reason": "too_few_runs", "runs": len(v)}
    errs, naive, hits = [], [], 0
    for i in range(BACKTEST_MIN_TRAIN, len(v)):
        fit = holt_damped(v[:i])
        point, low, high = holt_forecast(fit, 1)
        errs.append(abs(v[i] - point))
        naive.append(abs(v[i] - v[i - 1]))
        hits += low <= v[i] <= high
    mae, nmae = float(np.mean(errs)), float(np.mean(naive))
    return {"available": True, "origins": len(errs), "mae": round(mae, 3), "naive_mae": round(nmae, 3),
            "skill": round(nmae / mae, 2) if mae > 1e-9 else None, "coverage_95": round(hits / len(errs), 3)}


def foresight_by_key(series: dict[str, list[dict]], target: float) -> dict[str, dict]:
    """A projection and a backtest for each key (a module, an object, a rule family). ``series[key]`` is that key's runs
    as {"run_at", "value"} in time order; values are the key's own score (0-100), already tenant-scoped by the caller.
    Each key stands alone: too few runs for one key marks that key unavailable, never the others."""
    out: dict[str, dict] = {}
    for key in sorted(series):
        pts = series[key]
        runs = [{"run_at": p.get("run_at"), "composite": p.get("value")} for p in pts]
        out[key] = {"projection": project(runs, target),
                    "backtest": backtest([p["value"] for p in pts if isinstance(p.get("value"), (int, float))])}
    return out
