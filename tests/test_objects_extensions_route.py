"""GET /objects/{module}/extensions: module scoped, needs a run with an extracted dataset."""
import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import api.routes.objects as objects_module
import api.routes.rule_authoring as rule_authoring
import workers.dataset as dataset
from api.routes.objects import get_object_extensions, router
from tests.test_extensions_service import material_frames

TENANT = SimpleNamespace(id=uuid.uuid4(), name="T")
RUN = uuid.uuid4()


class _Row:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Db:
    def __init__(self, row):
        self.row = row

    async def execute(self, stmt, params=None):
        return _Row(self.row)


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    async def ok(*a, **k):
        return None
    monkeypatch.setattr(objects_module, "_rls", ok)
    monkeypatch.setattr(objects_module, "require_object", ok)


def _call(module, db, record=None):
    return asyncio.run(get_object_extensions(module=module, run=RUN, record=record, db=db, tenant=TENANT))


def test_route_is_module_scoped_and_declared():
    assert "/api/v1/objects/{module}/extensions" in [r.path for r in router.routes]


def test_unsupported_module_is_404():
    with pytest.raises(HTTPException) as e:
        _call("fi_gl", _Db(None))
    assert e.value.status_code == 404


def test_run_without_dataset_is_409():
    with pytest.raises(HTTPException) as e:
        _call("material_master", _Db((str(RUN), {})))
    assert e.value.status_code == 409


def test_returns_the_matrix_for_a_record(monkeypatch):
    async def dictionary(db, meta):
        return None
    seen = {}

    def load(path, d, modules, tables=None):
        seen.update(path=path, modules=modules, tables=tables)
        return (material_frames(),)
    monkeypatch.setattr(rule_authoring, "_dictionary", dictionary)
    monkeypatch.setattr(dataset, "load_dataset", load)
    out = _call("material_master", _Db((str(RUN), {"dataset_path": "/data/run"})), record=" M1 ")
    assert seen["modules"] == ["material_master"] and "MARC" in seen["tables"]
    assert out["version_id"] == str(RUN) and out["record"]["record"] == "M1"
    assert out["record"]["matrices"][0]["table"] == "MARC"
