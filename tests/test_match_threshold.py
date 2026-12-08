"""The per-object match threshold replaces the hard-coded 0.85: its own row when set, else MATCH_THRESHOLD."""

import asyncio

from api.routes.mining import _severity_from_score
from api.services.cleansing_mode import MATCH_THRESHOLD, object_threshold
from api.services.config_pairing import compare_object
from sap.config_snapshot import ConfigItem


class _Result:
    def __init__(self, row): self._row = row
    def fetchone(self): return self._row


class _Db:
    def __init__(self, row): self.row, self.params = row, None
    async def execute(self, stmt, params):
        self.params = params
        return _Result(self.row)


def test_object_threshold_uses_the_module_row_else_the_default():
    assert asyncio.run(object_threshold(_Db((0.7,)), "t1", "customer")) == 0.7
    assert asyncio.run(object_threshold(_Db((None,)), "t1", "customer")) == MATCH_THRESHOLD == 0.85
    db = _Db(None)
    assert asyncio.run(object_threshold(db, "t1", "material")) == 0.85
    assert db.params == {"t": "t1", "m": "material"}


def test_mining_severity_follows_the_object_threshold():
    assert _severity_from_score(0.86) == "high"
    assert _severity_from_score(0.86, 0.9) == "medium"
    assert _severity_from_score(0.75, 0.7) == "high"
    assert _severity_from_score(0.96, 0.99) == "medium"


def test_config_pairing_cutoff_is_a_parameter():
    src = [ConfigItem("T001L", "LGORT=A1", {"LGORT": "A1", "LGOBE": "Main store room"})]
    tgt = [ConfigItem("T001L", "LGORT=B2", {"LGORT": "B2", "LGOBE": "Main store roam"})]
    assert compare_object("T001L", src, tgt)[0].status == "desc_match"
    assert compare_object("T001L", src, tgt, cutoff=0.99)[0].status == "missing"
