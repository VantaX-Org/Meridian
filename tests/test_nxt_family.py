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
