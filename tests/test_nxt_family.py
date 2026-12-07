"""NXT family link (api/routes/family.py): off by default, guarded, contract-versioned."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_tenant
from api.routes import family


def _client(monkeypatch, enabled: bool) -> TestClient:
    import uuid

    if enabled:
        monkeypatch.setenv("NXT_FAMILY_ENABLED", "1")
    else:
        monkeypatch.delenv("NXT_FAMILY_ENABLED", raising=False)
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    app = FastAPI()
    app.include_router(family.router)
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "T", [])
    return TestClient(app, raise_server_exceptions=False)


PKG = {"contract_version": "1", "engagement_id": "E1", "product": "SuccessFactors",
       "objects": [{"entity": "PerPerson", "module": "employee_central", "fields": [{"name": "dateOfBirth"}]}]}


def test_flag_off_hides_every_route(monkeypatch):
    c = _client(monkeypatch, enabled=False)
    h = {"X-User-Role": "admin"}
    assert c.post("/api/v1/family/jidoku/target-package", json=PKG, headers=h).status_code == 404
    assert c.get("/api/v1/family/jidoku/dq-result/employee_central", headers=h).status_code == 404


def test_wrong_contract_version_is_refused(monkeypatch):
    c = _client(monkeypatch, enabled=True)
    r = c.post("/api/v1/family/jidoku/target-package", json={**PKG, "contract_version": "9"},
               headers={"X-User-Role": "admin"})
    assert r.status_code == 422


def test_type_map_folds_target_types():
    m = family._TYPE_MAP
    assert m["datetime"] == "date" and m["bool"] == "boolean" and m["decimal"] == "number"
    assert m.get("picklist", "string") == "string"


def test_new_routes_hidden_when_off(monkeypatch):
    c = _client(monkeypatch, enabled=False)
    h = {"X-User-Role": "admin"}
    assert c.post("/api/v1/family/jidoku/design-requirements", json={}, headers=h).status_code == 404
    assert c.get("/api/v1/family/jidoku/design-questions/x?engagement_id=E", headers=h).status_code == 404
    assert c.get("/api/v1/family/jidoku/design-decisions/x?engagement_id=E", headers=h).status_code == 404
    assert c.post("/api/v1/family/jidoku/extract", json={}, headers=h).status_code == 404
    assert c.get("/api/v1/family/jidoku/job/dl-1", headers=h).status_code == 404


def test_design_decisions_needs_jidoku_url(monkeypatch):
    monkeypatch.delenv("NXT_FAMILY_JIDOKU_URL", raising=False)
    c = _client(monkeypatch, enabled=True)
    r = c.get("/api/v1/family/jidoku/design-decisions/employee_central?engagement_id=E1", headers={"X-User-Role": "admin"})
    assert r.status_code == 409


def test_viewer_cannot_send_design_requirements(monkeypatch):
    c = _client(monkeypatch, enabled=True)
    body = {"contract_version": "1", "engagement_id": "E1", "objects": []}
    assert c.post("/api/v1/family/jidoku/design-requirements", json=body,
                  headers={"X-User-Role": "viewer"}).status_code == 403


def test_question_recommends_from_evidence():
    rule = {"allowed_values": ["Married", "Single"], "basis": ["picklist read from target"]}
    common = family._question("maritalStatus", "Widowed", 40, 100, rule)
    assert common["recommendation"] == "add:Widowed" and common["share"] == 0.4
    typo = family._question("maritalStatus", "Maried", 1, 100, rule)
    assert typo["recommendation"] == "map:Maried->Married"
    stray = family._question("maritalStatus", "zz", 1, 100, rule)
    assert stray["recommendation"] == "clean:zz" and "picklist read from target" in stray["basis"]
    empty = family._question("maritalStatus", "", 3, 100, {"mandatory": True})
    assert empty["recommendation"] == "clean:fill at source"


def test_question_uses_strongest_evidence_first():
    rule = {"allowed_values": ["Married", "Single", "Divorced"]}
    case = family._question("maritalStatus", "MARRIED ", 40, 100, rule)
    assert case["recommendation"] == "map:MARRIED ->Married" and case["confidence"] == 0.95
    prior = family._question("maritalStatus", "M", 30, 100, rule, prior={"M": "Married"})
    assert prior["recommendation"] == "map:M->Married" and "engagement" in prior["method"]
    abbr = family._question("maritalStatus", "Div", 1, 100, rule)
    assert abbr["recommendation"] == "map:Div->Divorced" and abbr["confidence"] == 0.75
    common = family._question("maritalStatus", "Widowed", 40, 100, rule)
    assert common["recommendation"] == "add:Widowed" and common["method"] == "common value"
    mostly_empty = family._question("maritalStatus", "", 60, 60, {"mandatory": True}, records=100)
    assert mostly_empty["recommendation"] == "design:make optional in target"


def test_job_unknown_is_404(monkeypatch):
    monkeypatch.setattr(family.jobs, "get_job", lambda t, j: None)
    c = _client(monkeypatch, enabled=True)
    assert c.get("/api/v1/family/jidoku/job/dl-x", headers={"X-User-Role": "admin"}).status_code == 404


def test_job_reports_status(monkeypatch):
    monkeypatch.setattr(family.jobs, "get_job", lambda t, j: {"status": "completed", "percent": 100})
    c = _client(monkeypatch, enabled=True)
    r = c.get("/api/v1/family/jidoku/job/dl-x", headers={"X-User-Role": "admin"}).json()
    assert r["status"] == "completed" and r["cleaned_export"].startswith("/api/v1/cleaning/export/")


def test_conflicts_read_golden_by_source_field_and_honour_mappings():
    import asyncio

    class _Rows:
        def __init__(self, rows): self.rows = rows
        def fetchall(self): return self.rows

    class _DB:
        async def execute(self, *_a, **_k):
            return _Rows([("1", {"FAMST": "Married"}), ("2", {"FAMST": "Maried"}), ("3", {"FAMST": "Widowed"}),
                          ("4", {})])

    schema = {"modules": ["employee_central"],
              "maritalStatus": {"mandatory": True, "allowed_values": ["Married"], "mappings": {"Maried": "Married"},
                                "source_field": "FAMST"}}
    conflicts, carried, records = asyncio.run(family._conflicts(_DB(), "employee_central", schema))
    assert records == 4 and carried["maritalStatus"] == 3
    assert conflicts["maritalStatus"] == {"Widowed": 1, "": 1}
