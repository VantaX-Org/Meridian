"""Phase P4: an SAP BTP destination (the Business Partner API behind a BTP destination, sap/btp.py) goes through the
P2 OData load path end to end: the same system-type seam (sap.s4_target_rules.is_s4_cloud) opens the service
documents, target rules, dry run, load and read-back; the connector is BTPConnector. Synthetic documents of
test_s4_catalogue and the destination fake of test_s4_load; no tenant is contacted."""
from __future__ import annotations

import uuid

import httpx
import pytest

from sap import s4_load as sl
from sap import s4_target_rules as s4t
from sap.btp import BTPConnector
from tests.test_s4_load import CAT, ITEMS, PATHS, RULES, Fake


def test_btp_and_s4_cloud_share_the_odata_load_seam_and_nothing_else_does():
    assert s4t.is_s4_cloud("btp") and s4t.is_s4_cloud("s4hana_cloud")
    assert not any(s4t.is_s4_cloud(t) for t in ("successfactors", "ariba", "concur", "fieldglass", "ecc", None))


def test_a_btp_connector_runs_the_dry_run_load_and_reconcile():
    fake = Fake()
    conn = BTPConnector()
    conn._client = httpx.Client(base_url="https://btp.example", transport=httpx.MockTransport(fake))
    dry = sl.dry_run(CAT, RULES, {"Item": ITEMS[:2]}, {"codes": {}, "errors": {}})
    assert dry["sets"]["Item"]["records"] == 2
    got = sl.load(conn, CAT, PATHS, {"Item": ITEMS[:2]})
    assert got["sets"]["Item"] == {"updated": 1, "created": 1}
    loaded = {("Item", r["key"]): r for r in got["records"]}
    rec = sl.reconcile(conn, CAT, PATHS, {"Item": ITEMS[:2]}, loaded)
    assert rec["summary"]["records"] == 2 and fake.batches


class _Rows(list):
    def fetchall(self):
        return list(self)


class _Session:
    """staging_load._run, _system and the service documents of a run whose target is ``system_type``."""

    def __init__(self, system_type):
        self.system_type = system_type

    def execute(self, stmt, p=None):
        q = str(stmt)
        if "FROM migration_runs" in q:
            class _R:
                def fetchone(_):
                    return type("Run", (), {"status": "analysed", "dest_system_id": uuid.uuid4(),
                                            "source_system_id": uuid.uuid4()})()
            return _R()
        if "FROM sap_systems" in q:
            st = self.system_type

            class _M:
                def mappings(m):
                    return m

                def first(m):
                    return {"id": "x", "system_type": st}
            return _M()
        return _Rows([])


@pytest.mark.parametrize("system_type,code", [("btp", 409), ("s4hana_cloud", 409), ("ariba", 422)])
def test_the_s4_load_routes_take_a_btp_target(system_type, code):
    from fastapi import HTTPException

    from api.routes import s4_load as r
    with pytest.raises(HTTPException) as e:
        r._documents(_Session(system_type), str(uuid.uuid4()), uuid.uuid4())
    assert e.value.status_code == code  # 409: accepted, no service document stored yet; 422: not an OData target
