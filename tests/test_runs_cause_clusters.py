"""GET /api/v1/runs/{id}/cause-clusters: overlapping rules grouped, the shared attribute and the run's remediation
text given only with their basis, a few record keys, and no field values."""
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import Tenant, get_db, get_tenant
from api.routes import runs as route

VID = str(uuid.uuid4())
KEYS = [f"M{i:03d}" for i in range(10)]
# R1 and R2 fail the same 10 records (one cause); R3 fails 2 of them only
RECORDS = ([("R1", k, {"MARA.MATKL": "PUMPS", "MARA.MTART": "ROH"}) for k in KEYS]
           + [("R2", k, {"MARA.MATKL": "PUMPS" if i < 8 else "SEALS"}) for i, k in enumerate(KEYS)]
           + [("R3", k, None) for k in KEYS[:2]])


class _Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _DB:
    def __init__(self, exists=True, fix=True):
        self.exists, self.fix, self.fix_params = exists, fix, None

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "FROM analysis_versions" in sql:
            return _Result([(1,)] if self.exists else [])
        if "FROM finding_records" in sql:
            return _Result(RECORDS)
        if "remediation_text" in sql:
            self.fix_params = params
            return _Result([("R1", "Fill the material type"), ("R2", "Set the material type from the material group")]
                           if self.fix else [])
        return _Result()


def _client(monkeypatch, db):
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")

    async def _noop(*_a, **_k):
        return None

    monkeypatch.setattr(route, "_rls", _noop)
    app = FastAPI()
    app.include_router(route.router)

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(app)


def test_clusters_carry_cause_and_fix_with_basis(monkeypatch):
    db = _DB()
    body = _client(monkeypatch, db).get(f"/api/v1/runs/{VID}/cause-clusters",
                                        headers={"X-User-Role": "viewer"}).json()
    assert body["records_read"] == len(RECORDS) and body["truncated"] is False
    assert body["clusters"] == [{
        "size": 10, "rule_ids": ["R1", "R2"], "shared_records": 10, "jaccard": 1.0,
        "shared_cause": {"text": "MATKL = PUMPS", "basis": "10 of 10 failing records share MATKL = PUMPS"},
        "suggested_fix": {"text": "Set the material type from the material group",
                          "basis": "Remediation of rule R2 in this run"},  # equal size: last rule id wins
        "sample_record_keys": KEYS[:5]}]
    assert db.fix_params["c"] == ["R1", "R2"]
    assert "ROH" not in str(body)  # attribute values outside the segment columns never leave


def test_no_basis_no_suggestion(monkeypatch):
    monkeypatch.setattr(route, "CLUSTER_RECORD_CAP", 5)  # five R1 rows read: still one rule, no cluster
    body = _client(monkeypatch, _DB(fix=False)).get(f"/api/v1/runs/{VID}/cause-clusters",
                                                    headers={"X-User-Role": "viewer"}).json()
    assert body["truncated"] is True and body["clusters"] == []
    monkeypatch.setattr(route, "CLUSTER_RECORD_CAP", 1000)
    body = _client(monkeypatch, _DB(fix=False)).get(f"/api/v1/runs/{VID}/cause-clusters",
                                                    headers={"X-User-Role": "viewer"}).json()
    assert body["clusters"][0]["suggested_fix"] is None


@pytest.mark.parametrize("exists,code", [(False, 404), (True, 200)])
def test_missing_run_404(monkeypatch, exists, code):
    r = _client(monkeypatch, _DB(exists=exists)).get(f"/api/v1/runs/{VID}/cause-clusters",
                                                     headers={"X-User-Role": "viewer"})
    assert r.status_code == code
