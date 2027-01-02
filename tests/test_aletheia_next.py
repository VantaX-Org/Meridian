"""The engine's v1.8.0 contract (what prod runs, cortex0:1.8.0-fd10775) and its main line after it (untagged, 1.8.1),
against one fake engine on a local port that answers as each does (shapes read from vantax-aletheia cortex0/server.py,
standing.py, watcher.py, model_insights.py and gsi.py at v1.8.0 and origin/main c5e8b0c).

Meridian must use each main-line feature when the engine offers it and say engine_upgrade_needed, never
engine_error, when it does not."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

import pytest

from api.services import aletheia_engine as engine
from api.services import aletheia_records as records

TA = "0a0a0a0a-0000-4000-8000-00000000000a"
ET = f"meridian-{TA}"
MODE = {"contract": "main", "licence": "ok"}

PROOF_180 = {"query": "q", "answer": "MARA has 12 records", "epistemic_coverage": {"ratio": 1.0, "matched": 1,
             "required": 1, "gaps": [], "state": "complete"}, "facts_retrieved": [], "confidence": 1.0, "basis": []}
PROOF_MAIN = {**PROOF_180, "confidence_parts": {"coverage": 1.0, "verified": 1, "cited": 1, "credibility": 1.0,
                                                "source_credibility": 0.9},
              "calibration": {"class": "count", "accuracy": 0.9, "error_rate": 0.1, "calibrated_confidence": 0.9,
                              "track_record": {"confirmed": 9, "falsified": 1}, "refused": False},
              "shelf_life": {"expected_days": 12.0}, "degraded": []}
RECORD = {"tenant": ET, "answers": [{"query": "how many MARA", "answer": "12", "status": "stands", "since": 1.0,
                                     "revisions": 0}],
          "retractions": [{"query": "how many KNA1", "status": "revised", "at": 2.0, "was": "5", "answer": "6",
                           "moved": ["KNA1.count"], "seq": 4}],
          "foresight": {"at_risk": [{"query": "secret KNA1", "risk": 0.9}]},
          "looks": {"count": 3, "first": 1.0, "last": 3.0}, "ledger": {"entries": 9, "head": "ab12", "verified": None}}
INSIGHTS = {"findings": [{"severity": "neg", "drilldown": [{"timestep": 1, "kpi": "composite", "z": 4,
                                                             "predicted": 80, "actual": 60}]}],
            "learned": {"recon_loss": 0.1, "jepa_loss": 0.2}, "methodology": ["m"]}
SEEN: list[tuple[str, str, object]] = []


class _Engine(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _lapsed(self, parts):
        # both versions: a lapsed licence stops every data route with 503; health and /license stay open
        return (MODE["licence"] == "lapsed" and parts[:1] == ["api"]
                and not (len(parts) == 3 and parts[2] == "license"))

    def do_GET(self):
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        SEEN.append(("GET", self.path, None))
        main = MODE["contract"] == "main"
        if path == "/health":
            return self._send({"status": "ok", "version": "1.8.1" if main else "1.8.0",
                               "build": "c5e8b0c" if main else "fd10775", "tenants": 1})
        if self._lapsed(parts):
            return self._send({"error": "licence invalid", "reason": "expired"}, 503)
        if path == "/api/tenants":
            return self._send({"tenants": [ET]})
        action = parts[2] if len(parts) > 2 else ""
        if action == "license":
            valid = MODE["licence"] == "ok"
            return self._send({"deployment_id": "d", "tenant": ET, "usage": {},
                               "license": {"valid": valid, "reason": "ok" if valid else "expired", "payload": {}}})
        if action == "chat":
            return self._send(PROOF_MAIN if main else PROOF_180)
        if not main:
            return self._send({"error": "unknown action"}, 404)
        if action == "open-questions":
            return self._send({"open_questions": [], "count": 0})
        if action == "record":
            return self._send(RECORD)
        if action == "standing":
            return self._send({"tenant": ET, "checked": 0, "stands": 0, "revised": 0, "withdrawn": 0, "live": 0,
                               "unchecked": 0, "answers": [], "track_record": {}})
        return self._send({"error": "unknown action"}, 404)

    def do_POST(self):
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        SEEN.append(("POST", self.path, body))
        main = MODE["contract"] == "main"
        if self._lapsed(parts):
            return self._send({"error": "licence invalid", "reason": "expired"}, 503)
        action = parts[2] if len(parts) > 2 else ""
        if action == "model-insights":
            if not main:
                return self._send(INSIGHTS)
            return self._send({**INSIGHTS, "learned": {**INSIGHTS["learned"], "promotion": {
                "action": "adapt", "promoted": True, "reason": "challenger beat the incumbent on held-out data", "version": 2}},
                "proposals": {"proposed": ["MDL-composite-t1"],
                              "rejected": [{"finding": "x", "reason": "already proposed"}]}})
        if action == "teach" and main:
            if body.get("attribute") != "MARA.MATNR":
                return self._send({"ok": False, "error": "term required, and attribute must be a fact it holds",
                                   "known": ["MARA.MATNR"]}, 400)
            return self._send({"ok": True, "seq": 7, "term": body["term"], "attribute": body["attribute"]})
        return self._send({"error": "not found"}, 404)


@pytest.fixture
def fake(monkeypatch):
    try:
        srv = HTTPServer(("127.0.0.1", 0), _Engine)
    except PermissionError:  # sandboxed runner forbids binding a local port
        pytest.skip("environment: local port binding not permitted (sandbox); runs in CI")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ALETHEIA_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("ALETHEIA_TOKEN", "t0k")
    monkeypatch.delenv("ALETHEIA_TENANT", raising=False)
    MODE.update(contract="main", licence="ok")
    engine._cache.clear()
    SEEN.clear()
    yield MODE
    srv.shutdown()
    engine._cache.clear()


RUNS = [{"version_id": f"v{i}", "label": f"Run {i}", "composite": c, "failing_rules": f}
        for i, (c, f) in enumerate([(70, 9), (60, 7), (79, 4), (80, 3), (81, 2), (82, 1)])]


def test_status_reads_the_main_contract_and_lists_every_feature_on(fake):
    st = engine.status(TA)
    assert st["live"] and st["version"] == "1.8.1" and st["build"] == "c5e8b0c"
    assert st["contract"] == "next"
    assert st["features"] == {k: True for k in engine.NEXT_FEATURES}


def test_status_reads_the_180_contract_and_lists_every_feature_off(fake):
    fake["contract"] = "1.8.0"
    st = engine.status(TA)
    assert st["version"] == "1.8.0" and st["contract"] == "1.8.0"
    assert st["features"] == {k: False for k in engine.NEXT_FEATURES}


def test_status_without_a_token_does_not_guess_the_contract(fake, monkeypatch):
    monkeypatch.delenv("ALETHEIA_TOKEN")
    st = engine.status(TA)
    assert st["contract"] is None and set(st["features"].values()) == {None}


@pytest.mark.parametrize("call", [lambda: engine.standing(TA), lambda: engine.foresight(TA, 7),
                                  lambda: engine.to_learn(TA), lambda: engine.record(TA),
                                  lambda: engine.teach(TA, "material", "MARA.MATNR")])
def test_main_line_routes_on_180_say_upgrade_needed_not_error(fake, call):
    fake["contract"] = "1.8.0"
    assert call() == {"available": False, "reason": "engine_upgrade_needed"}


def test_record_on_main_drops_the_nested_foresight(fake):
    res = engine.record(TA, days=200)
    assert res["available"] and "foresight" not in res["result"]
    assert res["result"]["ledger"] == {"entries": 9, "head": "ab12", "verified": None}
    assert ("GET", f"/api/{ET}/record?days=90", None) in SEEN  # clamped


def test_teach_refusal_is_an_answer_and_acceptance_too(fake):
    no = engine.teach(TA, "material", "NOPE")
    assert no["available"] and no["result"]["ok"] is False and no["result"]["known"] == ["MARA.MATNR"]
    yes = engine.teach(TA, "material", "MARA.MATNR")
    assert yes["available"] and yes["result"]["ok"] is True


def test_chat_carries_calibration_on_main_and_not_on_180(fake):
    main = engine.chat(TA, "how many MARA")["result"]
    assert main["calibration"]["track_record"] == {"confirmed": 9, "falsified": 1}
    fake["contract"] = "1.8.0"
    engine._cache.clear()
    old = engine.chat(TA, "how many MARA")["result"]
    assert "calibration" not in old and old["answer"]


@pytest.mark.parametrize("contract", ["1.8.0", "main"])
def test_a_lapsed_licence_reads_licence_invalid_not_engine_error(fake, contract):
    fake["contract"] = contract
    assert engine.status(TA)["licence"]["valid"] is True  # cached as valid for 60 s
    fake["licence"] = "lapsed"
    # the cached verdict lets the call through; the engine's 503 is read as the licence, not as an error
    assert engine.chat(TA, "how many MARA") == {"available": False, "reason": "licence_invalid"}
    engine._cache.clear()
    assert engine.standing(TA) == {"available": False, "reason": "licence_invalid"}  # the gate sees it first now


def test_surprises_send_the_run_index_and_read_promotion_and_proposals_on_main(fake):
    out = engine.surprises(TA, RUNS)
    body = next(b for m, p, b in SEEN if m == "POST" and p.endswith("/model-insights"))
    assert body["index"] == [r["version_id"] for r in RUNS]
    assert out["surprises"][0]["version_id"] == "v1"
    assert out["promotion"] == {"action": "adapt", "promoted": True,
                                "reason": "challenger beat the incumbent on held-out data", "version": 2}
    assert out["proposals"] == {"kept": 1, "refused": 1, "refusals": ["already proposed"]}


def test_surprises_on_180_have_no_promotion_or_proposals(fake):
    fake["contract"] = "1.8.0"
    out = engine.surprises(TA, RUNS)
    assert out["available"] and out["surprises"][0]["version_id"] == "v1"
    assert out["promotion"] is None and out["proposals"] is None


def test_reason_is_not_applicable_past_the_gate(fake):
    assert engine.reason(TA, RUNS, {}) == {"available": False, "reason": "not_applicable"}
    assert not any(p.endswith("/reason") for _, p, _ in SEEN)  # never called


def test_off_reads_error_bodies():
    assert engine._off(None) == "engine_error"
    assert engine._off({"answers": []}) is None
    assert engine._off({"ok": False, "error": "x"}) is None
    assert engine._off({"error": "unknown action"}) == "engine_upgrade_needed"
    assert engine._off({"error": "not found"}) == "engine_upgrade_needed"
    assert engine._off({"error": "unauthorized"}) == "engine_error"


def test_filter_proof_withholds_every_new_proof_list_that_names_another_object(monkeypatch):
    monkeypatch.setattr(records, "modules_in", lambda v: {"hcm"} if "PA0008" in json.dumps(v) else set())
    proof = {**PROOF_MAIN, "facts_retrieved": [{"fact_id": "f1", "statement": "PA0008 pay"}],
             "retrieval": [{"id": "f1", "statement": "PA0008"}, {"id": "f2"}],
             "ranking": [{"id": "f1", "why": "PA0008"}], "degraded": ["withheld: PA0008 and PA0008 differ"],
             "contradictions": [{"narrative": "PA0008"}], "derivation_paths": [["PA0008"]],
             "basis": ["f1"], "ranking_scores": {"f1": 1.0}}
    out = records.filter_proof(proof, frozenset({"material"}))
    assert out["withheld"] is True and out["answer"] is None and out["shelf_life"] is None
    assert out["facts_retrieved"] == [] and out["retrieval"] == [{"id": "f2"}]
    assert out["ranking"] == out["degraded"] == out["contradictions"] == out["derivation_paths"] == []
    assert out["basis"] == [] and out["ranking_scores"] == {}
    assert out["calibration"] == PROOF_MAIN["calibration"]  # counts only, no object named
