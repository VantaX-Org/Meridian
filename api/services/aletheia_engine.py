"""Client for Meridian's own Aletheia engine sidecar (the `aletheia` service in docker/docker-compose.customer.yml).

The engine is optional. Every call degrades to None on any failure, so Meridian keeps working when the sidecar is
absent, unreachable or unlicensed, and the screens say which. Trend calls send aggregates only: run-level scores
and counts keyed by metric name. Since the owner's decision of 5 Dec 2026 ("it's all on premise") a run's records
also go to this self-hosted sidecar, written by the worker into the engine's data folder (api/services/aletheia_records.py),
never to an external or vendor LLM. Fact-graph answers (chat, search, standing, foresight, learn) come back here and
are filtered by the caller's object access in the route before any screen shows them.

Env: ALETHEIA_URL (compose sets http://aletheia:8000), ALETHEIA_TOKEN (the sidecar's CORTEX0_TOKEN, needed for
writes), ALETHEIA_TENANT (the prefix of the engine tenants Meridian learns into, default "meridian").

Tenant isolation: every Meridian tenant learns into its own engine tenant, so the engine's fact graph, learned ranges, taught words and standing answers of one tenant are never read or written by
another. The deployment's own tenant (api.deps.deployment_tenant_id, MERIDIAN_TENANT_ID, the seeded
00000000-0000-0000-0000-000000000001 by default) keeps the engine tenant every tenant shared before 0.0.858, the bare
ALETHEIA_TENANT, so a single-tenant install keeps its taught words, learned ranges and standing answers. Every other
tenant gets ``<ALETHEIA_TENANT>-<tenant id>``, which never equals the bare name. Every call that reaches a tenant path takes the Meridian tenant id and refuses (NoTenant) without one; the
in-process cache is keyed by the engine tenant.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

_TIMEOUT = 4
_TTL = 60
_cache: dict[str, tuple[float, object]] = {}

# Run-trend metrics sent to the engine, with the label the screens show beside each.
METRICS = {
    "composite": "Composite data quality score",
    "failing_rules": "Failing rules",
    "affected_records": "Records with a finding",
    "critical": "Critical findings",
    "high": "High-severity failing rules",
    "blockers": "Migration blockers",
    "auto_fixable_pct": "Records with a suggested fix (%)",
}


def _url() -> str:
    return (os.environ.get("ALETHEIA_URL") or "").rstrip("/")


class NoTenant(ValueError):
    """An engine call that names no Meridian tenant. Refused: the engine would not know whose facts these are."""


def is_default_tenant(tenant_id: object) -> bool:
    """Whether ``tenant_id`` is this deployment's own tenant (the one a single-tenant install has)."""
    from api.deps import deployment_tenant_id

    try:
        return uuid.UUID(str(tenant_id).strip()) == deployment_tenant_id()
    except (TypeError, ValueError, AttributeError):
        return False


def _tenant(tenant_id: object) -> str:
    """The engine tenant of one Meridian tenant: the bare ALETHEIA_TENANT for the deployment's own tenant (the name
    every tenant shared before 0.0.858, so its engine state is kept), ``<ALETHEIA_TENANT>-<tenant id>`` for every
    other. Raises NoTenant when ``tenant_id`` is empty."""
    t = re.sub(r"[^A-Za-z0-9_\-]", "_", str(tenant_id or "").strip())
    if not t.strip("_"):
        raise NoTenant("Aletheia engine call without a tenant")
    base = os.environ.get("ALETHEIA_TENANT") or "meridian"
    return base if is_default_tenant(tenant_id) else f"{base}-{t}"


def _call(path: str, body: Optional[dict] = None, timeout: float = _TIMEOUT, error_body: bool = False) -> Optional[dict]:
    """GET (or POST when body is given) a JSON path on the sidecar. None on any failure, never raises. With
    error_body, an HTTP error that carries a JSON body (teach answers 400 with the reason) returns that body."""
    if not _url():
        return None
    headers = {"Accept": "application/json"}
    token = os.environ.get("ALETHEIA_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(_url() + path, data=data, headers=headers, method="POST" if data else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if not error_body:
            return None
        try:
            return json.loads(e.read() or b"{}")
        except Exception:
            return None
    except Exception:
        return None


def _ensure_tenant(tenant_id: object) -> None:
    """Register the tenant's engine tenant once (needs the token). An existing tenant is left untouched. A new engine
    tenant other than the deployment's own is created on the tenant's own records folder, so it never reads the
    shared folder; the deployment's tenant keeps the config it had before 0.0.858."""
    et = _tenant(tenant_id)
    listed = _call("/api/tenants")
    if listed is None or et in (listed.get("tenants") or []):
        return
    body: dict = {"id": et, "name": "Meridian"}
    if not is_default_tenant(tenant_id):
        from api.services import aletheia_records as records

        body["data_dir"] = os.path.join(records.engine_dir(), records.tenant_folder(tenant_id))
    _call("/api/tenants", body)


def _date(epoch) -> Optional[str]:
    try:
        return datetime.fromtimestamp(int(epoch), timezone.utc).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def status(tenant_id: object) -> dict:
    """Configured, reachable, version, licence verdict, expiry and usage of this tenant's engine tenant. Cached 60s
    per engine tenant."""
    et = _tenant(tenant_id)
    hit = _cache.get(f"status:{et}")
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]  # type: ignore[return-value]
    out: dict = {"configured": bool(_url()), "live": False, "token_set": bool(os.environ.get("ALETHEIA_TOKEN")),
                 "tenant": et, "version": None, "licence": None, "usage": None}
    health = _call("/health") if out["configured"] else None
    if health is not None:
        out["live"] = True
        out["version"] = health.get("version")
        if out["token_set"]:
            _ensure_tenant(tenant_id)
        lic = _call(f"/api/{et}/license") or {}
        verdict = lic.get("license") or {}
        payload = verdict.get("payload") or {}
        if lic:
            out["licence"] = {
                "valid": bool(verdict.get("valid")),
                # no key at all: the engine runs unlicensed and does not enforce
                "licensed": verdict.get("reason") != "no license key",
                "reason": verdict.get("reason"),
                "deployment": lic.get("deployment_id"),
                "expires": _date(payload.get("expires")),
                "max_tenants": payload.get("max_tenants"),
            }
            out["usage"] = lic.get("usage")
    _cache[f"status:{et}"] = (time.monotonic(), out)
    return out


def trend_series(runs: list[dict]) -> dict[str, list[float]]:
    """Equal-length, gap-free series per metric from the trend runs (oldest first). A metric missing from any run
    is left out, the engine needs every point."""
    keys = [(k, lambda r, k=k: r.get(k)) for k in METRICS]
    dims = sorted({d for r in runs for d in (r.get("dimensions") or {})})
    keys += [(f"dimension:{d}", lambda r, d=d: (r.get("dimensions") or {}).get(d)) for d in dims]
    out = {}
    for name, get in keys:
        vals = [get(r) for r in runs]
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            out[name] = [float(v) for v in vals]
    return out


def _gate(tenant_id: object, n: int, minimum: int) -> Optional[dict]:
    """The reason the engine cannot be used for a trend of n runs, or None when it can."""
    _tenant(tenant_id)  # refuse a call without a tenant before any other answer
    if n < minimum:
        return {"available": False, "reason": "too_few_runs"}
    st = status(tenant_id)
    if not st["configured"]:
        return {"available": False, "reason": "not_configured"}
    if not st["live"]:
        return {"available": False, "reason": "unreachable"}
    if not st["token_set"]:
        return {"available": False, "reason": "no_token"}
    if st["licence"] and st["licence"]["licensed"] and not st["licence"]["valid"]:
        return {"available": False, "reason": "licence_invalid"}
    return None


def learn_trend(tenant_id: object, runs: list[dict]) -> dict:
    """Learn normal ranges and lead/lag links from the run trend. Always a dict: available False plus a reason
    when the engine cannot be used."""
    off = _gate(tenant_id, len(runs), 3)
    if off:
        return off
    series = trend_series(runs)
    res = _call(f"/api/{_tenant(tenant_id)}/learn", series)
    if res is None:
        return {"available": False, "reason": "engine_error"}
    latest = {k: v[-1] for k, v in series.items()}
    ranges = [{"metric": k, "mean": b.get("mean"), "low": b.get("low"), "high": b.get("high"), "n": b.get("n"),
               "latest": latest.get(k),
               "outside": latest.get(k) is not None and not (b.get("low", latest[k]) <= latest[k] <= b.get("high", latest[k]))}
              for k, b in (res.get("benchmarks") or {}).items()]
    links = [{"source": e.get("source"), "target": e.get("target"), "lag": e.get("lag"),
              "correlation": e.get("correlation")} for e in (res.get("causal_edges") or [])]
    links = sorted(links, key=lambda e: -abs(e["correlation"] or 0))[:8]  # the strongest, not all of them
    return {"available": True, "runs": len(runs), "ranges": ranges, "links": links}


SURPRISE_MIN_RUNS = 6
REASON_MIN_RUNS = 4
_SURPRISE_TIMEOUT = 30
_SURPRISE_TTL = 600


def surprises(tenant_id: object, runs: list[dict]) -> dict:
    """Runs the engine's world model was surprised by. The engine trains a spiking encoder and a JEPA world model on
    the run-trend series (POST /api/{tenant}/model-insights) and flags each run whose reconstruction surprise is more
    than 2.5 robust deviations above the median. Each surprise names the metric that diverged most, what the model
    expected and what was observed. The engine's money figure is dropped: it is costed for business KPIs, not data
    quality. Cached ten minutes per engine tenant and series, training takes seconds."""
    off = _gate(tenant_id, len(runs), SURPRISE_MIN_RUNS)
    if off:
        return off
    series = trend_series(runs)
    et = _tenant(tenant_id)
    # the answer carries run ids and labels: keyed by tenant and runs too, so another tenant never gets it
    key = f"surprise:{et}:" + json.dumps([series, [r.get("version_id") for r in runs]], sort_keys=True, default=str)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < _SURPRISE_TTL:
        return hit[1]  # type: ignore[return-value]
    res = _call(f"/api/{et}/model-insights", {"series": series, "epochs": 30, "context": {}},
                timeout=_SURPRISE_TIMEOUT)
    if res is None:
        return {"available": False, "reason": "engine_error"}
    found = []
    for f in res.get("findings") or []:
        for d in f.get("drilldown") or []:
            t = d.get("timestep")
            if not isinstance(t, int) or not 0 <= t < len(runs):
                continue
            run = runs[t]
            found.append({"metric": d.get("kpi"), "version_id": run.get("version_id"), "label": run.get("label"),
                          "run_at": run.get("run_at"), "expected": d.get("predicted"), "observed": d.get("actual"),
                          "z": d.get("z"), "severity": "high" if f.get("severity") == "neg" else "medium"})
    found.sort(key=lambda s: -(s["z"] or 0))
    learned = res.get("learned") or {}
    out = {"available": True, "runs": len(runs), "metrics": sorted(series), "surprises": found,
           "methodology": [m for m in res.get("methodology") or [] if isinstance(m, str)],
           "recon_loss": learned.get("recon_loss"), "jepa_loss": learned.get("jepa_loss")}
    _cache[key] = (time.monotonic(), out)
    return out


def reason(tenant_id: object, runs: list[dict], aggregates: dict) -> dict:
    """Anomalies and causal risks from the engine (POST /api/{tenant}/reason). Same gate as surprises(): too_few_runs,
    not_configured, unreachable, no_token, licence_invalid. Meridian holds no request or response contract for the
    route, so past the gate it is not called and answers not_configured. Once the contract is known: post
    `aggregates` with a 30s timeout, cache 600s by body, engine_error when _call returns None, drop money figures."""
    return _gate(tenant_id, len(runs), REASON_MIN_RUNS) or {"available": False, "reason": "not_configured"}


# ── the fact graph: standing answers, foresight, chat, search, what to learn, teach ──
# Each answer is the engine's own payload under "result", or available False plus the gate's reason. The routes
# filter every result by the caller's object access (api/services/aletheia_records.filter_items / filter_proof).

_FACT_TIMEOUT = 15


def _fact(tenant_id: object, path: str, body: Optional[dict] = None, error_body: bool = False) -> dict:
    off = _gate(tenant_id, 1, 0)
    if off:
        return off
    res = _call(f"/api/{_tenant(tenant_id)}{path}", body, timeout=_FACT_TIMEOUT, error_body=error_body)
    if res is None:
        return {"available": False, "reason": "engine_error"}
    return {"available": True, "result": res}


def standing(tenant_id: object) -> dict:
    """Every answer the engine has given, re-checked against the current extract: stands, revised or withdrawn, with
    the shelf life it promised (GET /api/{tenant}/standing)."""
    return _fact(tenant_id, "/standing")


def foresight(tenant_id: object, days: int = 7) -> dict:
    """Standing answers most likely to move within `days`, with what usually moves first (GET .../foresight)."""
    return _fact(tenant_id, f"/foresight?days={max(1, min(int(days), 90))}")


def to_learn(tenant_id: object) -> dict:
    """The words people asked about that the engine could not ground, with what each would unlock (GET .../learn)."""
    return _fact(tenant_id, "/learn")


def chat(tenant_id: object, q: str) -> dict:
    """A grounded fact-graph answer with its proof: facts retrieved, coverage, confidence (GET .../chat?q=)."""
    return _fact(tenant_id, "/chat?q=" + urllib.parse.quote(q[:500]))


def memory_search(tenant_id: object, q: str) -> dict:
    """Fact-graph nodes matching `q` (GET .../memory/search?q=)."""
    return _fact(tenant_id, "/memory/search?q=" + urllib.parse.quote(q[:200]))


def teach(tenant_id: object, term: str, attribute: str, forget: bool = False) -> dict:
    """Teach the engine a word for an attribute it knows, or forget one (POST .../teach, write role). An answer the
    engine refused comes back as result {ok: False, error, known}."""
    return _fact(tenant_id, "/teach", {"term": term[:80], "attribute": attribute[:120], "forget": bool(forget)}, error_body=True)
