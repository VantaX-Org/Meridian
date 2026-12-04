"""GET /api/v1/objects/{module}/source-config: the object's customer fields as the source configuration states them."""

import uuid

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import objects
from sap.ddic import get_dictionary

ECC = get_dictionary("ecc")
RUN = str(uuid.uuid4())


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class _DB:
    def __init__(self, meta):
        self.meta, self.sql = meta, []

    async def execute(self, stmt, params=None):
        self.sql.append((str(stmt), params))
        return _Result(self.meta)


def _client(monkeypatch, meta, frames=None, tables=("KNA1",)):
    api = FastAPI()
    api.include_router(objects.router)
    db = _DB(meta)

    async def _db():
        yield db

    async def _noop(*_a, **_k):
        return None

    async def _latest(*_a, **_k):
        return RUN

    async def _dictionary(_db, _meta):
        return ECC

    monkeypatch.setattr(objects, "_rls", _noop)
    monkeypatch.setattr(objects, "require_object", _noop)
    monkeypatch.setattr(objects, "latest_run", _latest)
    monkeypatch.setattr("api.routes.rule_authoring._dictionary", _dictionary)
    monkeypatch.setattr("checks.runner.get_required_columns", lambda m: {f"{t}.KUNNR" for t in tables})
    loaded = []

    def _load(path, d, modules, *, tables=None):
        loaded.append((path, tables))
        if frames is None:
            raise ValueError(f"No table parquet files under {path}")
        return (type("TF", (), {"frames": frames})(), None, 0, 0)

    monkeypatch.setattr("workers.dataset.load_dataset", _load)
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(api), db, loaded


def _get(client, role="steward"):
    return client.get("/api/v1/objects/sd_customer_master/source-config", headers={"X-User-Role": role})


def test_extracted_run_reports_fill_rate_groups_and_unknown_columns(monkeypatch):
    frame = pd.DataFrame({"KNA1.KUNNR": ["1", "2", "3"], "KNA1.KTOKD": ["Z001", "Z001", "KUNA"],
                          "KNA1.ZZTIER": ["A", "", "B"]})
    client, db, loaded = _client(monkeypatch, {"dataset_path": "t/run/"}, frames={"KNA1": frame})
    r = _get(client)
    assert r.status_code == 200
    body = r.json()
    assert (body["module"], body["run_id"], body["extracted"]) == ("sd_customer_master", RUN, True)
    assert loaded == [("t/run/", {"KNA1"})]
    # dirty: ZZTIER is in the extract but not in the bundled dictionary, reported as unknown, never invented
    assert body["undeclared_columns"] == {"KNA1": ["ZZTIER"]}
    # the bundle has no include rows: said so, with the basis
    assert body["structures"]["KNA1"].startswith("absent:")
    assert "unfed_mandatory" in body and "custom_tables" in body
    assert "tenant_id" in db.sql[0][0] and db.sql[0][1]["v"] == RUN


def test_run_without_dataset_answers_from_the_dictionary(monkeypatch):
    client, _db, loaded = _client(monkeypatch, {})
    body = _get(client).json()
    # clean: no extract, no usage, nothing loaded; the dictionary still answers
    assert body["extracted"] is False and loaded == [] and body["undeclared_columns"] == {}
    assert all(f.get("extracted") is False for f in body["fields"])


def test_unknown_run_is_404(monkeypatch):
    client, _db, _l = _client(monkeypatch, None)
    r = client.get(f"/api/v1/objects/sd_customer_master/source-config?run={uuid.uuid4()}",
                   headers={"X-User-Role": "steward"})
    assert r.status_code == 404


def test_storage_fault_is_not_read_as_no_data(monkeypatch):
    client, _db, _l = _client(monkeypatch, {"dataset_path": "t/run/"})

    def boom(*_a, **_k):
        raise ValueError("bucket unreachable")

    monkeypatch.setattr("workers.dataset.load_dataset", boom)
    with pytest.raises(ValueError, match="bucket unreachable"):
        _get(client)
