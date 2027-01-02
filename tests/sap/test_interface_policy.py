"""Clean-core mode (slice C3): the system's interface policy, enforced by the one guard every SAP call passes.

Acceptance (sap-certification.md C3): under ``released`` a fake RFC connection records zero calls to noAPI objects
across a full extraction plan and a write-back run, and the refusal names the interface, SAP's state and the
successor.
"""
from __future__ import annotations

import httpx
import pandas as pd
import pytest

from sap import bapi_create as bc
from sap import bapi_writeback as bw
from sap import interface_register as ir
from sap.base import BAPICall, CloudConnectionParams, SAPConnectorError
from sap.ddic import get_dictionary
from sap.rfc import RFCConnector
from tests.fake_sap_create import FakeSAP
from tests.sap.fake_rfc import FakeRFCConnector
from tests.test_bapi_writeback import MAT_KEY, FakeRFC

NO_API = {k.split(":", 1)[1] for k, v in ir.release_extract()["objects"].items()
          if k.startswith("FUNC:") and ir.sap_state("FUNC", k.split(":", 1)[1]).state == "noAPI"}


@pytest.fixture(autouse=True)
def _no_deployment_policy(monkeypatch):
    monkeypatch.delenv(ir.POLICY_ENV, raising=False)


class _PyRFC:
    """A pyrfc Connection over a fake that answers execute_bapi: what RFCConnector sends is what the fake records."""

    def __init__(self, fake):
        self.fake = fake

    def call(self, fm, **p):
        return self.fake.execute_bapi(BAPICall(fm, p))

    def close(self):
        pass


def _rfc_over(fake, policy: str) -> RFCConnector:
    c = RFCConnector()
    c._conn = _PyRFC(fake)
    c.interface_guard.bind(policy, "MERIDIAN_RFC")
    return c


def _ap_tables():
    return {"LFA1": pd.DataFrame({"MANDT": ["100"] * 2, "LIFNR": ["V1", "V2"], "NAME1": ["A", ""], "KTOKK": ["KRED"] * 2,
                                  "LAND1": ["ZA"] * 2, "ADRNR": ["1", "2"]}),
            "LFB1": pd.DataFrame({"MANDT": ["100"], "LIFNR": ["V1"], "BUKRS": ["1000"], "AKONT": ["160000"]})}


def _extract(fake, monkeypatch, modules=("accounts_payable",)):
    from api.services import connectivity_manager as cm

    class Mgr(cm.ConnectivityManager):
        def __init__(self):
            self.tenant_id, self.session = "t", None

        def _load_system(self, sid):
            return type("R", (), {"system_type": "ecc", "id": sid})()

        def _build_connection_params(self, row):
            return {"system_type": "ecc"}

        def _get_connector(self, system_type, params):
            return fake

    monkeypatch.setattr("api.services.source_design.dictionary_for", lambda s, sid, st=None: get_dictionary("ecc6"))
    return Mgr().extract("sys", list(modules))


# ── RFC: extraction ────────────────────────────────────────────────────────────────────────────────────────────

def test_released_policy_sends_no_noapi_call_across_a_full_extraction_plan(monkeypatch):
    fake = FakeRFCConnector(_ap_tables())
    fake.interface_guard.bind("released", "MERIDIAN_RFC")
    frames, coverage = _extract(fake, monkeypatch)
    sent = {fm for f in fake.fakes for fm, _ in f.calls}
    assert not sent & NO_API, sent & NO_API
    assert "RFC_READ_TABLE" not in sent and "EM_GET_NUMBER_OF_ENTRIES" not in sent
    failed = {c["table"]: c for c in coverage if c["status"] == "failed"}
    assert {"LFA1", "LFB1"} <= set(failed) and not any(t in frames for t in ("LFA1", "LFB1"))
    why = failed["LFA1"]["detail"]  # run coverage keeps 300 characters: the facts come first
    assert "refused RFC_READ_TABLE for table LFA1 before it was sent" in why and "SAP state noAPI" in why
    assert "SAP/abap-atc-cr-cv-s4hc at f5ca759" in why
    assert "Table LFA1: notToBeReleased, successor I_SUPPLIER" in why
    rows = {r["interface"]: r for r in fake.interface_guard.ledger.rows()}
    assert rows["RFC_READ_TABLE"]["refused"] >= 2 and rows["RFC_READ_TABLE"]["calls"] == 0


def test_any_policy_reads_as_before(monkeypatch):
    fake = FakeRFCConnector(_ap_tables())
    frames, coverage = _extract(fake, monkeypatch)
    assert {c["table"]: c["status"] for c in coverage}["LFA1"] == "live" and len(frames["LFA1"]) == 2


def test_the_deployment_variable_sets_the_policy_of_systems_without_their_own(monkeypatch):
    monkeypatch.setenv(ir.POLICY_ENV, "released")
    fake = FakeRFCConnector(_ap_tables())
    with pytest.raises(ir.InterfacePolicyError, match="noAPI"):
        fake.read_table("LFA1", ["LIFNR"])
    fake.interface_guard.bind("any")  # the system's own setting wins over the deployment's
    assert len(fake.read_table("LFA1", ["LIFNR"])) == 2
    monkeypatch.setenv(ir.POLICY_ENV, "clean")
    fake.interface_guard.bind("")
    with pytest.raises(ir.InterfacePolicyError, match="not one of released, classic, any"):
        fake.read_table("LFA1", ["LIFNR"])


def test_classic_allows_the_table_reader_but_never_odp_over_rfc_or_customer_code():
    fake = FakeRFCConnector(_ap_tables())
    fake.interface_guard.bind("classic")
    assert len(fake.read_table("LFA1", ["LIFNR"])) == 2
    with pytest.raises(ir.InterfacePolicyError, match="Prohibited for third-party use by SAP Note 3255746"):
        fake.call("RODPS_REPL_ODP_OPEN")
    with pytest.raises(ir.InterfacePolicyError, match="SAP state customer"):
        fake.call("Z_MERIDIAN_PAYROLL_TOTALS")
    with pytest.raises(ir.InterfacePolicyError, match="not in Meridian's SAP interface register"):
        fake.call("Z_SOMETHING_NEW")
    assert not {fm for f in fake.fakes for fm, _ in f.calls} & {"RODPS_REPL_ODP_OPEN", "Z_MERIDIAN_PAYROLL_TOTALS", "Z_SOMETHING_NEW"}


# ── RFC: write-back and create ─────────────────────────────────────────────────────────────────────────────────

def test_released_policy_write_back_run_sends_no_noapi_call():
    material, customer = FakeRFC(testrun=True), FakeRFC()
    r = bw.write_record(_rfc_over(material, "released"), "material_master", MAT_KEY, {"MARC.PLIFZ": 12}, apply=True)
    # classic BAPIs and SAP's released commit pass: the write goes through unchanged
    assert material.names() == ["BAPI_MATERIAL_SAVEDATA", "BAPI_MATERIAL_SAVEDATA", bw.COMMIT] and r.committed

    key = "KUNNR=0000001234|VKORG=1000|VTWEG=10|SPART=00"
    r = bw.write_record(_rfc_over(customer, "released"), "sd_customer_master", key, {"KNA1.NAME1": "Acme"},
                        apply=True)
    assert customer.names() == [] and not r.committed  # BAPI_CUSTOMER_CHANGEFROMDATA1 is in none of SAP's files
    assert "BAPI_CUSTOMER_CHANGEFROMDATA1" in (r.error or "") and "not-listed" in (r.error or "")
    assert not {n for n, _ in material.calls + customer.calls} & NO_API


def test_released_policy_refuses_the_noapi_number_draw_on_create():
    sap = FakeSAP()
    conn = _rfc_over(sap, "released")
    with pytest.raises(SAPConnectorError) as e:
        conn.execute_bapi(BAPICall(bc.GETINTNUMBER, {"MATERIAL_TYPE": "FERT"}))
    assert isinstance(e.value, ir.InterfacePolicyError)
    msg = str(e.value)
    assert "refused BAPI_MATERIAL_GETINTNUMBER" in msg and "SAP state noAPI" in msg
    assert "Successor named by SAP: CL_MD_PRODUCT_ID_UTILS" in msg
    r = bc.create(conn, "material", {"MARA.MTART": "FERT", "MARA.MBRSH": "M", "MARA.MEINS": "EA",
                                     "MAKT.MAKTX": "Hex bolt M8", "MAKT.SPRAS": "E"})
    assert bc.GETINTNUMBER not in sap.names() and not r.committed
    with pytest.raises(ir.InterfacePolicyError, match="Successor named by SAP: BAPI_BUPA_ROLE_ADD_2"):
        conn.execute_bapi(BAPICall("BAPI_BUPA_ROLE_ADD", {}))
    assert not set(sap.names()) & NO_API


# ── HTTP ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _client(seen: list) -> httpx.Client:
    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(f"{req.method} {req.url.path}")
        return httpx.Response(200, json={"d": {"results": []}})
    return httpx.Client(base_url="https://sap.example.test", transport=httpx.MockTransport(handler))


def test_http_requests_are_refused_before_sending_and_counted(monkeypatch):
    from sap.s4hana_onprem import S4OnPremODataConnector

    seen: list[str] = []
    conn = S4OnPremODataConnector()
    conn._params = CloudConnectionParams(base_url="https://sap.example.test", company_id="", auth_type="basic",
                                         username="ODATA_USER", interface_policy="released")
    conn._client = _client(seen)  # any client the connector holds carries the guard, however it was made
    conn._client.get("/sap/opu/odata/sap/API_PRODUCT_SRV/A_Product")
    with pytest.raises(ir.InterfacePolicyError) as e:
        conn._client.get("/sap/opu/odata/sap/ZCUSTOM_SRV/Items")
    assert "SAP state unverified" in str(e.value)
    assert seen == ["GET /sap/opu/odata/sap/API_PRODUCT_SRV/A_Product"]
    rows = {r["interface"]: r for r in conn.interface_guard.ledger.rows()}
    assert rows["s4op.odata_v2.released_apis"]["calls"] == 1
    assert rows["s4op.odata_v2.released_apis"]["technical_user"] == "ODATA_USER"
    assert rows["s4op.odata_v2.other"]["refused"] == 1 and rows["s4op.odata_v2.other"]["calls"] == 0


def test_deprecated_and_unverified_cloud_paths_under_each_policy():
    from sap.ariba import AribaConnector
    from sap.concur import ConcurConnector

    seen: list[str] = []
    concur = ConcurConnector()
    concur._client = _client(seen)
    concur.interface_guard.bind("released")
    with pytest.raises(ir.InterfacePolicyError, match="SAP state deprecated"):
        concur._client.get("/api/v3.0/expense/expensegroupconfigurations")
    with pytest.raises(ir.InterfacePolicyError, match="SAP state unverified"):
        concur._client.get("/api/v3.0/expense/expensetypes")
    concur._client.get("/profile/identity/v4.1/Users")  # documented-rest
    concur._client.get("/travelrequest/v4/requests")
    concur._client.get("/api/v3.0/expense/reports")
    concur.interface_guard.bind("classic")
    concur._client.get("/api/v3.0/expense/expensegroupconfigurations")
    ariba = AribaConnector()
    ariba._client = _client(seen)
    ariba.interface_guard.bind("released")
    ariba._client.post("/api/supplierdatapagination/v4/prod/vendorDataRequests")  # documented-rest
    with pytest.raises(ir.InterfacePolicyError, match="SAP state unverified"):
        ariba._client.get("/api/x/v1/prod/contractWorkspaces")
    with pytest.raises(ir.InterfacePolicyError, match="SAP state unverified"):
        ariba._client.get("/api/x/v1/prod/views/Invoice_SAP_updatedRange")
    ariba.interface_guard.bind("classic")
    ariba._client.get("/api/x/v1/prod/views/Invoice_SAP_updatedRange")
    assert seen == ["GET /profile/identity/v4.1/Users", "GET /travelrequest/v4/requests",
                    "GET /api/v3.0/expense/reports", "GET /api/v3.0/expense/expensegroupconfigurations",
                    "POST /api/supplierdatapagination/v4/prod/vendorDataRequests",
                    "GET /api/x/v1/prod/views/Invoice_SAP_updatedRange"]


def test_an_unregistered_path_is_counted_without_its_keys_under_any():
    from sap.successfactors import SuccessFactorsConnector

    seen: list[str] = []
    sf = SuccessFactorsConnector()
    sf._client = _client(seen)
    sf._client.get("/rest/person/12345/secret-detail")
    row = sf.interface_guard.ledger.rows()[0]
    assert row["interface"] == "(unregistered) /rest/person/..." and row["state"] == "unregistered"
    assert "12345" not in str(sf.interface_guard.ledger.rows())


def test_an_http_error_status_counts_as_an_error():
    from sap.successfactors import SuccessFactorsConnector

    sf = SuccessFactorsConnector()
    sf._client = httpx.Client(base_url="https://sf.example.test",
                              transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    sf._client.get("/odata/v2/EmpJob")
    row = sf.interface_guard.ledger.rows()[0]
    assert (row["interface"], row["calls"], row["errors"]) == ("sf.odata_v2", 1, 1)


# ── defaults ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_clean_core_is_on_for_new_s4hana_cloud_systems_only():
    assert ir.default_policy("s4hana_cloud") == "released"
    assert all(ir.default_policy(t) is None for t in ("ecc", "s4hana_onprem", "ewm", "successfactors", "btp"))
    assert ir.resolve_policy(None) == "any"  # existing installs: nothing changes


def test_s4hana_cloud_reads_pass_under_released():
    from sap.s4hana_cloud import S4HanaCloudConnector

    seen: list[str] = []
    s4 = S4HanaCloudConnector()
    s4._client = _client(seen)
    s4.interface_guard.bind("released")
    s4._client.get("/sap/opu/odata4/sap/api_product/srvd_a2x/sap/a_product/0001/A_Product")
    assert len(seen) == 1
