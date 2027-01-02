"""api/services/aletheia_engine.py against a stub sidecar on a local port: degrade paths and the learn shape."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from api.services import aletheia_engine as engine

SEEN: list[tuple[str, str, object]] = []
TA, TB = "0a0a0a0a-0000-4000-8000-00000000000a", "0b0b0b0b-0000-4000-8000-00000000000b"
EA, EB = f"meridian-{TA}", f"meridian-{TB}"
LICENCE = {"valid": False, "reason": "no license key", "payload": {}}


class _Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        SEEN.append(("GET", self.path, self.headers.get("Authorization")))
        if self.path == "/health":
            return self._send({"status": "ok", "version": "1.7.0"})
        if self.path == "/api/tenants":
            return self._send({"tenants": ["other"]})
        if self.path.startswith("/api/meridian") and self.path.endswith("/license"):
            return self._send({"deployment_id": "meridian", "tenant": self.path.split("/")[2], "license": LICENCE,
                               "usage": {"calls": 3}})
        self._send({"error": "nope"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(("POST", self.path, body))
        if self.path.startswith("/api/meridian") and self.path.endswith("/learn"):
            return self._send({"benchmarks": {"composite": {"mean": 80.0, "low": 78.0, "high": 82.0, "n": 4}},
                               "causal_edges": [{"source": "failing_rules", "target": "composite", "lag": 1,
                                                 "correlation": -0.9, "note": "x"}]})
        self._send({"added": body.get("id")})


@pytest.fixture
def sidecar(monkeypatch):
    try:
        srv = HTTPServer(("127.0.0.1", 0), _Stub)
    except PermissionError:  # sandboxed runner forbids binding a local port
        pytest.skip("environment: local port binding not permitted (sandbox); runs in CI")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ALETHEIA_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("ALETHEIA_TOKEN", "t0k")
    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    engine._cache.clear()
    SEEN.clear()
    yield
    srv.shutdown()
    engine._cache.clear()


RUNS = [{"composite": c, "failing_rules": f, "affected_records": 10, "critical": 0, "high": 1, "blockers": 0,
         "auto_fixable_pct": None, "dimensions": {"completeness": c, "validity": None if i == 0 else 90}}
        for i, (c, f) in enumerate([(70, 9), (75, 7), (79, 4), (90, 1)])]


@pytest.mark.offline_probe
def test_not_configured_and_unreachable_degrade(monkeypatch):
    engine._cache.clear()
    monkeypatch.delenv("ALETHEIA_URL", raising=False)
    assert engine.status(TA)["configured"] is False
    assert engine.learn_trend(TA, RUNS) == {"available": False, "reason": "not_configured"}
    engine._cache.clear()
    monkeypatch.setenv("ALETHEIA_URL", "http://127.0.0.1:9")  # nothing listens
    assert engine.learn_trend(TA, RUNS)["reason"] == "unreachable"
    assert engine.learn_trend(TA, RUNS[:2])["reason"] == "too_few_runs"
    engine._cache.clear()


def test_unlicensed_sidecar_reports_and_still_learns(sidecar):
    st = engine.status(TA)
    assert st["live"] and st["version"] == "1.7.0" and st["tenant"] == EA
    assert st["licence"]["licensed"] is False and st["usage"] == {"calls": 3}
    # registered once, on the tenant's own records folder: a new engine tenant never reads the shared folder
    assert ("POST", "/api/tenants", {"id": EA, "name": "Meridian", "data_dir": f"/data/records/{TA}"}) in SEEN
    out = engine.learn_trend(TA, RUNS)
    assert out["available"] is True
    sent = next(b for m, p, b in SEEN if p == f"/api/{EA}/learn")
    # only gap-free numeric aggregates go out: no None series, no labels, no ids
    assert set(sent) == {"composite", "failing_rules", "affected_records", "critical", "high", "blockers",
                         "dimension:completeness"}
    assert all(len(v) == 4 for v in sent.values())
    assert out["ranges"][0]["outside"] is True  # latest 90 is above 78..82
    assert out["links"] == [{"source": "failing_rules", "target": "composite", "lag": 1, "correlation": -0.9}]
    assert all(a == "Bearer t0k" for m, p, a in SEEN if m == "GET")


def test_invalid_licence_blocks_learning(sidecar, monkeypatch):
    monkeypatch.setitem(LICENCE, "reason", "expired")
    st = engine.status(TA)
    assert st["licence"]["licensed"] and not st["licence"]["valid"]
    assert engine.learn_trend(TA, RUNS) == {"available": False, "reason": "licence_invalid"}


def test_no_token_is_said_not_sent(sidecar, monkeypatch):
    monkeypatch.delenv("ALETHEIA_TOKEN")
    assert engine.learn_trend(TA, RUNS) == {"available": False, "reason": "no_token"}
    assert not any(m == "POST" for m, *_ in SEEN)


# ── tenant isolation: one engine tenant per Meridian tenant, no call without a tenant, caches keyed by tenant ──

def test_each_tenant_learns_into_its_own_engine_tenant(sidecar):
    engine.learn_trend(TA, RUNS)
    engine.learn_trend(TB, RUNS)
    posted = [p for m, p, _ in SEEN if m == "POST" and p.endswith("/learn")]
    assert posted == [f"/api/{EA}/learn", f"/api/{EB}/learn"]
    registered = [b["id"] for m, p, b in SEEN if m == "POST" and p == "/api/tenants"]
    assert registered == [EA, EB]
    assert engine.status(TA)["tenant"] == EA and engine.status(TB)["tenant"] == EB


def test_engine_tenant_name_is_prefixed_and_safe(monkeypatch):
    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    assert engine._tenant(TA) == EA
    monkeypatch.setenv("ALETHEIA_TENANT", "site1")
    assert engine._tenant(TA) == f"site1-{TA}"
    assert "/" not in engine._tenant("../x/y") and engine._tenant("../x/y") != engine._tenant(TA)


@pytest.mark.parametrize("tid", [None, "", "  ", "///"])
def test_every_engine_call_refuses_without_a_tenant(tid, monkeypatch):
    monkeypatch.setenv("ALETHEIA_URL", "http://127.0.0.1:9")
    calls = [lambda: engine.status(tid), lambda: engine.learn_trend(tid, RUNS), lambda: engine.surprises(tid, RUNS),
             lambda: engine.reason(tid, RUNS, {}), lambda: engine.standing(tid), lambda: engine.foresight(tid),
             lambda: engine.to_learn(tid), lambda: engine.chat(tid, "q"), lambda: engine.memory_search(tid, "q"),
             lambda: engine.teach(tid, "t", "a")]
    for call in calls:
        with pytest.raises(engine.NoTenant):
            call()


def test_status_and_surprise_caches_are_keyed_by_tenant(monkeypatch):
    engine._cache.clear()
    monkeypatch.delenv("ALETHEIA_URL", raising=False)
    engine.status(TA)
    engine.status(TB)
    assert set(engine._cache) == {f"status:{EA}", f"status:{EB}"}
    engine._cache.clear()

    runs = [{**r, "version_id": f"a{i}", "label": f"A {i}"} for i, r in enumerate(RUNS * 2)]
    monkeypatch.setattr(engine, "_gate", lambda t, n, m: None)
    posted: list[str] = []

    def call(path, body=None, timeout=4, error_body=False):
        posted.append(path)
        return {"findings": [{"severity": "neg", "drilldown": [{"timestep": 0, "kpi": "composite", "z": 3}]}]}

    monkeypatch.setattr(engine, "_call", call)
    a = engine.surprises(TA, runs)
    b = engine.surprises(TB, runs)  # the same series from another tenant is not served from A's cache
    assert posted == [f"/api/{EA}/model-insights", f"/api/{EB}/model-insights"]
    assert a["surprises"][0]["version_id"] == "a0" and b == a
    assert all(k.startswith(("surprise:" + EA, "surprise:" + EB)) for k in engine._cache)
    engine.surprises(TA, runs)  # A again: its own cache
    assert len(posted) == 2
    engine._cache.clear()


def test_fact_graph_calls_go_to_the_callers_engine_tenant(monkeypatch):
    monkeypatch.setattr(engine, "_gate", lambda t, n, m: None)
    paths: list[str] = []
    monkeypatch.setattr(engine, "_call", lambda path, body=None, timeout=4, error_body=False: paths.append(path) or {})
    engine.standing(TA)
    engine.chat(TB, "who")
    engine.memory_search(TA, "x")
    engine.teach(TB, "t", "a")
    engine.to_learn(TA)
    engine.foresight(TB, 3)
    assert paths == [f"/api/{EA}/standing", f"/api/{EB}/chat?q=who", f"/api/{EA}/memory/search?q=x",
                     f"/api/{EB}/teach", f"/api/{EA}/learn", f"/api/{EB}/foresight?days=3"]


# ── the deployment's own tenant keeps the legacy engine tenant ───────────────

DEFAULT_TID = "00000000-0000-0000-0000-000000000001"


def test_the_default_tenant_keeps_the_legacy_engine_tenant_name(monkeypatch):
    from api.config import settings

    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    monkeypatch.setattr(settings, "deployment_tenant_id", DEFAULT_TID)
    import uuid as _uuid

    assert engine._tenant(DEFAULT_TID) == "meridian"
    assert engine._tenant(_uuid.UUID(DEFAULT_TID)) == "meridian"  # a UUID object, as tenant.id is
    assert engine._tenant(DEFAULT_TID.upper()) == "meridian"
    monkeypatch.setenv("ALETHEIA_TENANT", "site1")
    assert engine._tenant(DEFAULT_TID) == "site1" and engine._tenant(TA) == f"site1-{TA}"


def test_a_configured_deployment_tenant_is_the_one_mapped_to_the_legacy_name(monkeypatch):
    from api.config import settings

    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    monkeypatch.setattr(settings, "deployment_tenant_id", TA)  # MERIDIAN_TENANT_ID set on the host
    assert engine._tenant(TA) == "meridian"
    assert engine._tenant(DEFAULT_TID) == f"meridian-{DEFAULT_TID}"


@pytest.mark.parametrize("tid", [TA, TB, "00000000-0000-0000-0000-000000000002", "meridian", "x"])
def test_other_tenants_get_suffixed_names_that_never_collide_with_the_default(tid, monkeypatch):
    from api.config import settings

    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    monkeypatch.setattr(settings, "deployment_tenant_id", DEFAULT_TID)
    name = engine._tenant(tid)
    assert name == f"meridian-{tid}" and name != engine._tenant(DEFAULT_TID)
    assert engine._tenant(TA) != engine._tenant(TB)


def test_the_default_tenant_learns_into_the_legacy_engine_tenant(sidecar, monkeypatch):
    from api.config import settings

    monkeypatch.setattr(settings, "deployment_tenant_id", DEFAULT_TID)
    engine.learn_trend(DEFAULT_TID, RUNS)
    engine.learn_trend(TA, RUNS)
    assert [p for m, p, _ in SEEN if m == "POST" and p.endswith("/learn")] == ["/api/meridian/learn",
                                                                               f"/api/{EA}/learn"]


def test_a_new_engine_tenant_is_created_on_its_own_folder_and_the_default_keeps_its_config(monkeypatch):
    from api.config import settings

    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    monkeypatch.delenv("ALETHEIA_RECORDS_ENGINE_DIR", raising=False)
    monkeypatch.setattr(settings, "deployment_tenant_id", DEFAULT_TID)
    posted = []

    def call(path, body=None, **k):
        if body is None:
            return {"tenants": ["other"]}
        posted.append(body)
        return {}

    monkeypatch.setattr(engine, "_call", call)
    engine._ensure_tenant(TA)
    engine._ensure_tenant(DEFAULT_TID)
    assert posted == [{"id": EA, "name": "Meridian", "data_dir": f"/data/records/{TA}"},
                      {"id": "meridian", "name": "Meridian"}]
    posted.clear()
    monkeypatch.setattr(engine, "_call", lambda path, body=None, **k: posted.append(body) or {"tenants": [EA]})
    engine._ensure_tenant(TA)  # already there: left untouched
    assert posted == [None]
