"""GET /business-process/{run}/{module} for an object with no SPRO registry entry: no 500.

An object with a process definition still gets its document (config notes empty); one without
gets the empty list the process page reads as "no process definition", plus a reason.
"""

import uuid
from types import SimpleNamespace

import pytest

from api.routes import business_process as bp


class _Res:
    def fetchall(self):
        return []

    def scalar(self):
        return None  # the version has no system id: no evidence is looked up


class _FakeDB:
    async def execute(self, stmt, params=None):
        return _Res()


@pytest.fixture(autouse=True)
def _upload_run(monkeypatch):
    async def live(db, version_id):
        return "ecc", {}
    monkeypatch.setattr("api.services.source_design.live_config_for_version", live)


async def _get(module: str) -> dict:
    return await bp.get_business_process(str(uuid.uuid4()), module, None, db=_FakeDB(),
                                         tenant=SimpleNamespace(id=uuid.uuid4()))


@pytest.mark.asyncio
async def test_object_outside_the_spro_registry_still_gets_its_process():
    from sap.spro_tables import SPRO_REGISTRY
    assert "controlling" not in SPRO_REGISTRY
    out = await _get("controlling")
    assert out["processes"] and "reason" not in out


@pytest.mark.asyncio
async def test_object_without_a_process_definition_is_an_empty_list_with_a_reason():
    out = await _get("grc_compliance")
    assert out["processes"] == [] and out["reason"] == "no_process_definition"


@pytest.mark.asyncio
async def test_a_passing_or_errored_critical_rule_does_not_colour_its_field_red():
    """The route passes details->>'error' through, so an errored check is not read as failing."""
    class _Rows:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

        def scalar(self):
            return None

    class _DB:
        async def execute(self, stmt, params=None):
            if "FROM findings" in str(stmt):
                return _Rows([("AP018", 100.0, 0, "critical", "ok", "accounts_payable", None),
                              ("AP019", 0.0, 7, "high", "x", "accounts_payable", "column missing")])
            return _Rows([])

    out = await bp.get_business_process(str(uuid.uuid4()), "accounts_payable", None, db=_DB(),
                                        tenant=SimpleNamespace(id=uuid.uuid4()))
    fields = [f for l1 in out["processes"] for l2 in l1["l2_groups"] for l3 in l2["l3_processes"]
              for l4 in l3["l4_subprocesses"] for a in l4["activities"] for f in a["fields"]]
    ours = [f for f in fields if f["check_id"] in ("AP018", "AP019")]
    assert ours and all(f["dq_status"] == "green" for f in ours)


@pytest.mark.asyncio
async def test_l6_comes_from_the_current_evidence_run(monkeypatch):
    """With a system and an evidence run the route hands field_actions.by_l5 to the writer; without, l6 stays empty."""
    from api.services.process_discovery import field_actions as fa

    seen = {}

    def by_l5(session, tenant_id, system_id):
        seen["args"] = (tenant_id, system_id)
        return {"OTC-SO-VA01-01": [{"field": "VBAK.AUART"}]}, {"run_id": "r1"}

    class _R(_Res):
        def scalar(self):
            return "sys-1"

    class _DB(_FakeDB):
        async def execute(self, stmt, params=None):
            return _R()

        async def run_sync(self, fn):
            return fn(None)

    got = {}

    def gen(module, f, s, c, field_actions=None, l6_evidence=None):
        got.update(field_actions=field_actions, l6_evidence=l6_evidence)
        return [{"x": 1}]

    monkeypatch.setattr(fa, "by_l5", by_l5)
    monkeypatch.setattr("api.services.process_writer.generate_process_document", gen)
    tid = uuid.uuid4()
    await bp.get_business_process(str(uuid.uuid4()), "customer", None, db=_DB(), tenant=SimpleNamespace(id=tid))
    assert seen["args"] == (str(tid), "sys-1") and got["l6_evidence"] == {"run_id": "r1"}
    assert got["field_actions"] == {"OTC-SO-VA01-01": [{"field": "VBAK.AUART"}]}
