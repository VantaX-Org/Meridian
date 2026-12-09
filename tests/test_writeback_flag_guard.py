"""With MERIDIAN_LIVE_WRITEBACK_ENABLED off, no SAP write path sends anything, whoever calls it."""
import pandas as pd
import pytest

from api.config import settings
from api.services.migration import staging_load
from sap import bapi_create, bapi_writeback as bw
from sap.base import LiveWritebackOff

pytestmark = pytest.mark.writeback_off


class Spy:
    def __init__(self):
        self.calls = []

    def execute_bapi(self, call):
        self.calls.append(call.bapi_name)
        return {}

    def call(self, fn, **kw):
        self.calls.append(fn)
        return {}


@pytest.fixture(autouse=True)
def _off(monkeypatch):
    monkeypatch.setattr(settings, "live_writeback_enabled", False)


def test_write_record_apply_blocked():
    c = Spy()
    with pytest.raises(LiveWritebackOff):
        bw.write_record(c, "material_master", "X", {"MARC.PLIFZ": 1}, apply=True)
    assert c.calls == []


def test_create_blocked():
    c = Spy()
    with pytest.raises(LiveWritebackOff):
        bapi_create.create(c, "material", {})
    assert c.calls == []


def test_staging_real_load_blocked():
    c = Spy()
    with pytest.raises(LiveWritebackOff):
        staging_load.load(c, "Z_LOAD", "T", pd.DataFrame(), [], testrun=False)
    assert c.calls == []


def test_cloud_writes_blocked_when_flag_off():
    from sap.successfactors import SuccessFactorsConnector
    from sap.s4hana_cloud import S4HanaCloudConnector
    with pytest.raises(LiveWritebackOff):
        SuccessFactorsConnector().upsert("PerPerson", [{"a": 1}])
    with pytest.raises(LiveWritebackOff):
        S4HanaCloudConnector().update_entity("A_BusinessPartner", "1", {"x": 1})
