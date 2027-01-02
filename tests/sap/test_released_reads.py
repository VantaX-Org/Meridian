"""Clean-core slices C5, C6, C7 and C13 on fake transports (no SAP contact).

C5: each table Meridian reads through SAP's released CDS successor (sap/released_reads.py, the successor names from
SAP's own release files), elements confirmed by the system's $metadata. C6: ODP through OData (sap/odp_odata.py);
ODP over RFC refused outside ``any`` (SAP Note 3255746). C7: the run coverage names each table's interface and its
release state. C13: S/4HANA creates through SAP's released APIs, never BAPI_MATERIAL_GETINTNUMBER."""
from __future__ import annotations

import json

import httpx
import pytest

from sap import interface_register as ir
from sap import released_reads as rr
from sap.base import BAPICall, CloudConnectionParams
from sap.extraction_plan import ODP_RFC_REFUSED, TablePlan, choose_read_paths
from sap.odp_odata import ODPODataReader, configured
from sap.s4hana_onprem import S4OnPremODataConnector

BASE = "https://s4gw.example.test:44300"
SVC = "/sap/opu/odata/sap/ZMERIDIAN_RELEASED_SRV"   # the customer's own service name: Meridian names none

EDMX = """<?xml version="1.0"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
 <edmx:DataServices m:DataServiceVersion="2.0">
  <Schema Namespace="ZMERIDIAN" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
   <EntityType Name="I_ProductType"><Key><PropertyRef Name="Product"/></Key>
    <Property Name="Product" Type="Edm.String" Nullable="false"/>
    <Property Name="ProductType" Type="Edm.String"/>
   </EntityType>
   <EntityContainer Name="ZMERIDIAN_Entities" m:IsDefaultEntityContainer="true">
    <EntitySet Name="I_Product" EntityType="ZMERIDIAN.I_ProductType"/>
   </EntityContainer>
  </Schema>
 </edmx:DataServices>
</edmx:Edmx>"""


class Gateway:
    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []
        self.routes: dict[str, object] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        r = self.routes.get(request.url.path)
        if callable(r):
            return r(request)
        if isinstance(r, str):
            return httpx.Response(200, text=r, headers={"content-type": "application/xml"}, request=request)
        if r is None:
            return httpx.Response(404, json={"error": {"message": {"value": "not found"}}}, request=request)
        return httpx.Response(200, json=r, request=request)


@pytest.fixture(autouse=True)
def _service(monkeypatch):
    """The customer's released-view service, as the deployment configures it (the guard lets only this path by)."""
    monkeypatch.setenv(rr.SERVICE_ENV, SVC)


def _gw(gw: Gateway, policy: str = "released", system_type: str = "s4hana_onprem") -> S4OnPremODataConnector:
    c = S4OnPremODataConnector(sap_client="100", transport=httpx.MockTransport(gw.handler), system_type=system_type)
    c.connect(CloudConnectionParams(base_url=BASE, company_id="", auth_type="basic", username="RO", password="x",
                                    interface_policy=policy))
    return c


def _plans(*tables: str, fields: tuple[str, ...] = ("MATNR", "MTART")) -> dict[str, TablePlan]:
    out = {}
    for t in tables:
        p = TablePlan(table=t)
        p.fields.update(fields)
        out[t] = p
    return out


# ── the mapping: SAP names only, checked against SAP's files ─────────────────────────────────────────────────────

def test_every_mapped_view_is_the_released_successor_sap_names():
    for t, m in rr.mappings().items():
        assert m.view in rr.successor_views(t), t
        assert ir.sap_state("CDS_STOB", m.view).state == "released", m.view
        assert set(m.keys) <= set(m.fields), t


def test_coverage_counts_are_what_the_report_states():
    c = rr.coverage()
    assert (c["tables"], c["with_released_successor"], c["mapped"]) == (178, 58, 53)
    assert c["elements_statically_verified"] == 0   # SAP's files name objects, not elements
    assert c["successor_not_mapped"] == ["AFKO", "AUFK", "EINE", "KONV", "PLKO"]


def test_a_view_that_is_not_the_successor_is_refused(tmp_path):
    bad = tmp_path / "m.yaml"
    bad.write_text("tables:\n  MARA: {view: I_BUSINESSPARTNER, keys: [MATNR], fields: {MATNR: Product}}\n")
    with pytest.raises(rr.MappingError):
        rr.load(bad)


def test_an_element_source_must_be_a_page_the_register_cites(tmp_path):
    bad = tmp_path / "m.yaml"
    bad.write_text("tables:\n  MARA: {view: I_PRODUCT, keys: [MATNR],"
                   " fields: {MATNR: {element: Product, source: 'https://example.test/x'}}}\n")
    with pytest.raises(rr.MappingError):
        rr.load(bad)


# ── C5: resolve and read through the system's own $metadata ─────────────────────────────────────────────────────

def test_resolve_confirms_elements_by_metadata_and_reads_them_as_table_fields():
    gw = Gateway()
    gw.routes[f"{SVC}/$metadata"] = EDMX
    gw.routes[f"{SVC}/I_Product"] = {"d": {"results": [{"Product": "M1", "ProductType": "FERT"}]}}
    views = rr.ReleasedViews(_gw(gw), SVC)
    res = views.resolve("MARA", ["MATNR", "MTART", "MATKL"])
    assert res.available and res.entity_set == "I_Product"
    assert res.elements == {"MATNR": "Product", "MTART": "ProductType"}
    assert res.not_carried == ["MATKL"] and res.unverified == ["MATKL"]   # mapped, not in this $metadata
    df = views.read(res, ["MATNR", "MTART"], 0)
    assert df.to_dict("records") == [{"MATNR": "M1", "MTART": "FERT"}]
    assert all(r.method == "GET" for r in gw.seen)


def test_static_only_reads_nothing_until_elements_cite_a_source(monkeypatch):
    monkeypatch.setenv(rr.STATIC_ONLY_ENV, "1")
    gw = Gateway()
    gw.routes[f"{SVC}/$metadata"] = EDMX
    res = rr.ReleasedViews(_gw(gw), SVC).resolve("MARA", ["MATNR"])
    assert not res.available and "static verification only" in res.reason


def test_a_view_the_service_does_not_expose_is_not_available():
    gw = Gateway()
    gw.routes[f"{SVC}/$metadata"] = EDMX
    res = rr.ReleasedViews(_gw(gw), SVC).resolve("KNA1", ["KUNNR"])
    assert not res.available and "does not expose I_CUSTOMER" in res.reason


def test_the_guard_passes_only_released_view_sets_under_the_configured_service():
    reg = ir.register()
    assert reg.http("s4hana_onprem", "GET", f"{SVC}/I_Product").id == rr.INTERFACE_ID
    assert reg.http("s4hana_onprem", "GET", f"{SVC}/$metadata").id == rr.INTERFACE_ID
    other = reg.http("s4hana_onprem", "GET", f"{SVC}/ZSECRET")   # a custom set under the same service
    assert other.id != rr.INTERFACE_ID and not ir.allowed(other, "released")


# ── path choice by policy ──────────────────────────────────────────────────────────────────────────────────────

def _views_for(plans_needed: dict) -> rr.ReleasedViews:
    gw = Gateway()
    gw.routes[f"{SVC}/$metadata"] = EDMX
    return rr.ReleasedViews(_gw(gw), SVC)


def test_released_reads_the_successor_and_never_the_table_reader():
    plans = _plans("MARA", "KONV", fields=("MATNR", "MTART"))
    paths = choose_read_paths(plans, "table_reader", "s4hana_onprem", False, policy="released",
                              views=_views_for(plans))
    assert paths["MARA"].path == "released_odata" and paths["MARA"].released.entity_set == "I_Product"
    assert paths["KONV"].path == "not_read"
    assert "RFC_READ_TABLE is noAPI" in paths["KONV"].reason and "382318" in paths["KONV"].reason


def test_classic_uses_the_successor_where_available_else_the_table_reader_with_the_reason():
    plans = _plans("MARA", "KNA1", "T001W", fields=("MATNR",))
    paths = choose_read_paths(plans, "table_reader", "s4hana_onprem", False, policy="classic",
                              views=_views_for(plans))
    assert paths["MARA"].path == "released_odata"
    assert paths["KNA1"].path == "table_reader" and "does not expose I_CUSTOMER" in paths["KNA1"].successor_unavailable
    assert paths["T001W"].path == "table_reader" and paths["T001W"].successor_unavailable is None


def test_any_leaves_the_extraction_path_alone():
    plans = _plans("MARA")
    paths = choose_read_paths(plans, "table_reader", "s4hana_onprem", False, policy="any", views=_views_for(plans))
    assert paths["MARA"].path == "table_reader"


def test_ecc_has_no_released_successor_path():
    plans = _plans("MARA")
    paths = choose_read_paths(plans, "table_reader", "ecc", False, policy="released")
    assert paths["MARA"].path == "not_read" and "S/4HANA only" in paths["MARA"].reason


# ── C6: ODP through OData; ODP over RFC refused outside any ─────────────────────────────────────────────────────

def test_odp_over_rfc_is_refused_outside_any_with_note_3255746():
    plans = _plans("MARA", fields=("MATNR",))
    for policy in ("released", "classic"):
        assert "3255746" in ODP_RFC_REFUSED
        with pytest.raises(ir.InterfacePolicyError, match="3255746"):
            g = ir.InterfaceGuard("s4hana_onprem")
            g.bind(policy)
            with g.rfc("RODPS_REPL_ODP_OPEN"):
                pass
    paths = choose_read_paths(plans, "odp", "ecc", True, policy="classic")
    assert paths["MARA"].path == "table_reader" and "3255746" in paths["MARA"].reason


def test_odp_odata_full_read_pages_and_keeps_the_delta_link(monkeypatch):
    monkeypatch.setenv("MERIDIAN_ODP_ODATA_SERVICES", "0MATERIAL_ATTR=/sap/opu/odata/sap/ZODP_SRV#FactsOf0MATERIAL")
    svc = configured()
    assert svc == {"0MATERIAL_ATTR": ("/sap/opu/odata/sap/ZODP_SRV", "FactsOf0MATERIAL")}
    gw = Gateway()
    path = "/sap/opu/odata/sap/ZODP_SRV/FactsOf0MATERIAL"

    def page(req: httpx.Request) -> httpx.Response:
        assert req.headers["Prefer"] == "odata.track-changes" and req.method == "GET"
        if req.url.params.get("!deltatoken"):
            return httpx.Response(200, json={"d": {"results": [{"MATERIAL": "M3"}]}}, request=req)
        if req.url.params.get("skiptoken"):
            return httpx.Response(200, json={"d": {"results": [{"MATERIAL": "M2"}],
                                                   "__delta": f"{BASE}{path}?!deltatoken='D1'"}}, request=req)
        return httpx.Response(200, json={"d": {"results": [{"MATERIAL": "M1", "__metadata": {}}],
                                               "__next": f"{BASE}{path}?skiptoken=1"}}, request=req)
    gw.routes[path] = page
    reader = ODPODataReader(_gw(gw, policy="classic", system_type="ecc"), svc)
    r = reader.read("0MATERIAL_ATTR", ["MATERIAL"])
    assert r.frame["MATERIAL"].tolist() == ["M1", "M2"] and r.pages == 2 and "deltatoken" in r.delta_link
    d = reader.read("0MATERIAL_ATTR", ["MATERIAL"], delta_link=r.delta_link)
    assert d.frame["MATERIAL"].tolist() == ["M3"]


def test_a_delta_link_to_another_host_is_refused(monkeypatch):
    gw = Gateway()
    reader = ODPODataReader(_gw(gw, policy="any", system_type="ecc"), {"X": ("/sap/opu/odata/sap/ZODP_SRV", "S")})
    with pytest.raises(Exception):
        reader.read("X", [], delta_link="https://elsewhere.example.test/steal")
    assert gw.seen == []


# ── C7: the coverage names the interface and its release state ──────────────────────────────────────────────────

def test_describe_read_gives_interface_and_table_states():
    d = ir.describe_read("table_reader", "MARA", "RFC_READ_TABLE")
    assert d == {"interface": "RFC_READ_TABLE", "interface_state": "noAPI", "table_state": "notToBeReleased",
                 "table_successor": list(ir.sap_state("TABL", "MARA").successors)}
    assert ir.describe_read("released_odata", "MARA")["interface_state"] == "released"


def test_path_info_carries_the_successor_reason_under_classic():
    from api.services.connectivity_manager import ConnectivityManager
    plans = _plans("KNA1", fields=("KUNNR",))
    rp = choose_read_paths(plans, "table_reader", "s4hana_onprem", False, policy="classic",
                           views=_views_for(plans))["KNA1"]
    info = ConnectivityManager._path_info(rp, "RFC_READ_TABLE")
    assert info["path"] == "table_reader" and info["interface_state"] == "noAPI"
    assert "I_CUSTOMER" in info["successor_unavailable"]


def test_the_noapi_fallbacks_are_gone():
    import inspect

    from api.services import relationship_discovery
    from sap import bapi_create
    assert "RFC_READ_TABLE\"" not in inspect.getsource(relationship_discovery)
    assert not hasattr(bapi_create, "ROLE_ADD")
    assert ir.register().by_id["BAPI_BUPA_ROLE_ADD"].called_by == ()


# ── C13: S/4HANA creates through the released APIs ─────────────────────────────────────────────────────────────

PRODUCT_EDMX = """<?xml version="1.0"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
 xmlns:sap="http://www.sap.com/Protocols/SAPData">
 <edmx:DataServices m:DataServiceVersion="2.0">
  <Schema Namespace="API_PRODUCT_SRV" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
   <EntityType Name="A_ProductType"><Key><PropertyRef Name="Product"/></Key>
    <Property Name="Product" Type="Edm.String" MaxLength="40" Nullable="false"/>
    <Property Name="ProductType" Type="Edm.String" MaxLength="4"/>
    <Property Name="BaseUnit" Type="Edm.String" MaxLength="3"/>
   </EntityType>
   <EntityContainer Name="API_PRODUCT_SRV_Entities" m:IsDefaultEntityContainer="true">
    <EntitySet Name="A_Product" EntityType="API_PRODUCT_SRV.A_ProductType"/>
   </EntityContainer>
  </Schema>
 </edmx:DataServices>
</edmx:Edmx>"""


class ProductAPI(Gateway):
    """API_PRODUCT_SRV: $metadata, the CSRF fetch and a $batch that creates (the API numbers the product)."""

    def __init__(self) -> None:
        super().__init__()
        base = "/sap/opu/odata/sap/API_PRODUCT_SRV"
        self.routes[f"{base}/$metadata"] = PRODUCT_EDMX
        self.routes[f"{base}/"] = lambda req: httpx.Response(200, json={}, headers={"x-csrf-token": "T"}, request=req)
        self.routes[f"{base}/$batch"] = self.batch
        self.bodies: list[str] = []

    def batch(self, req: httpx.Request) -> httpx.Response:
        text = req.content.decode()
        self.bodies.append(text)
        created = {"d": {"Product": "000000000000100001"}}
        part = ("--resp\r\nContent-Type: multipart/mixed; boundary=cs\r\n\r\n--cs\r\nContent-Type: application/http\r\n"
                "Content-Transfer-Encoding: binary\r\n\r\nHTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n"
                + json.dumps(created) + "\r\n--cs--\r\n--resp--\r\n")
        return httpx.Response(202, content=part.encode(), headers={"content-type": "multipart/mixed; boundary=resp"},
                              request=req)


class NoRFC:
    """An RFC connection that fails the test on any call: the S/4 path must not use it."""
    def execute_bapi(self, call: BAPICall):
        raise AssertionError(f"RFC call {call.bapi_name} on the S/4HANA released path")


def test_s4_material_create_uses_api_product_srv_and_never_getintnumber():
    from sap import bapi_create as bc
    api = ProductAPI()
    phases: list[str] = []
    r = bc.create(NoRFC(), "material", {"MARA.MTART": "FERT", "MARA.MBRSH": "M", "MARA.MEINS": "EA",
                                        "MAKT.MAKTX": "Hex bolt M8", "MAKT.SPRAS": "E"},
                  on_phase=phases.append, system_type="s4hana_onprem", odata=_gw(api, policy="released"))
    assert r.committed and r.key == "MATNR=000000000000100001", (r.error, r.unavailable)
    assert phases == ["committing", "committed"] and r.bapis == ["API_PRODUCT_SRV"]
    assert "POST A_Product HTTP" in api.bodies[0] and '"ProductType": "FERT"' in api.bodies[0]
    assert len(api.bodies) == 1 and bc.GETINTNUMBER not in api.bodies[0]
    assert {e["field"] for e in r.export} >= {"MAKT.MAKTX"}   # no description entity is mapped: it is exported


def test_s4_without_a_gateway_exports_under_released_and_keeps_bapis_under_any():
    from sap import bapi_create as bc

    class Guarded(NoRFC):
        def __init__(self, policy):
            self.interface_guard = ir.InterfaceGuard("s4hana_onprem")
            self.interface_guard.bind(policy)
    r = bc.create(Guarded("released"), "material", {"MARA.MTART": "FERT", "MARA.MBRSH": "M", "MARA.MEINS": "EA",
                                                    "MAKT.MAKTX": "x", "MAKT.SPRAS": "E"}, system_type="s4hana_onprem")
    assert not r.committed and "notToBeReleased" in r.unavailable and "I_PRODUCTTP_2" in r.unavailable


# ── the extraction end to end: policy released on S/4HANA, fake RFC and fake Gateway ────────────────────────────

SUPPLIER_EDMX = EDMX.replace("I_ProductType", "I_SupplierType").replace(
    '<PropertyRef Name="Product"/>', '<PropertyRef Name="Supplier"/>').replace(
    '<Property Name="Product" Type="Edm.String" Nullable="false"/>\n    <Property Name="ProductType" Type="Edm.String"/>',
    '<Property Name="Supplier" Type="Edm.String" Nullable="false"/>\n'
    '    <Property Name="OrganizationBPName1" Type="Edm.String"/>').replace(
    '<EntitySet Name="I_Product"', '<EntitySet Name="I_Supplier"')


def _extract(monkeypatch, policy: str):
    import pandas as pd

    from api.services import connectivity_manager as cm
    from sap.ddic import get_dictionary
    from tests.sap.fake_rfc import FakeRFCConnector

    lfb1 = pd.DataFrame([{"LIFNR": "V1", "BUKRS": "1000", "AKONT": "160000", "ZTERM": "0001"}])
    fake = FakeRFCConnector({"LFB1": lfb1, "LFA1": pd.DataFrame([{"LIFNR": "V1", "NAME1": "rfc"}])})
    gw = Gateway()
    gw.routes[f"{SVC}/$metadata"] = SUPPLIER_EDMX
    gw.routes[f"{SVC}/I_Supplier"] = {"d": {"results": [{"Supplier": "V1", "OrganizationBPName1": "Acme"}]}}
    gateway = _gw(gw, policy=policy)

    class Mgr(cm.ConnectivityManager):
        def __init__(self):
            self.tenant_id, self.session = "t", None

        def _load_system(self, sid):
            return type("R", (), {"system_type": "s4hana_onprem", "id": sid})()

        def _build_connection_params(self, row):
            return {"system_type": "s4hana_onprem", "extraction_path": "table_reader", "interface_policy": policy}

        def _get_connector(self, system_type, params):
            return fake

        def _get_onprem_odata_connector(self, params):
            return gateway

    monkeypatch.setattr("api.services.source_design.dictionary_for",
                        lambda s, sid, st=None: get_dictionary("s4hana"))
    frames, coverage = Mgr().extract("sys", ["accounts_payable"])
    return frames, {c["table"]: c for c in coverage}, fake, gw


def test_released_extraction_reads_lfa1_through_i_supplier_and_says_why_lfb1_was_not_read(monkeypatch):
    frames, cov, fake, gw = _extract(monkeypatch, "released")
    lfa1 = cov["LFA1"]
    assert lfa1["path"] == "released_odata" and lfa1["view"] == "I_SUPPLIER" and lfa1["entity_set"] == "I_Supplier"
    assert lfa1["interface"] == rr.INTERFACE_ID and lfa1["interface_state"] == "released"
    assert lfa1["table_state"] == ir.sap_state("TABL", "LFA1").state
    assert frames["LFA1"]["LFA1.NAME1"].tolist() == ["Acme"]
    lfb1 = cov["LFB1"]   # I_SUPPLIERCOMPANY is not in this service
    assert lfb1["status"] == "not_read" and "does not expose I_SUPPLIERCOMPANY" in lfb1["detail"]
    assert "RFC_READ_TABLE is noAPI" in lfb1["detail"]
    assert "LFB1" not in frames


def test_classic_extraction_falls_back_to_rfc_and_says_the_successor_was_unavailable(monkeypatch):
    frames, cov, fake, gw = _extract(monkeypatch, "classic")
    assert cov["LFA1"]["path"] == "released_odata"
    lfb1 = cov["LFB1"]
    assert lfb1["path"] == "table_reader" and lfb1["interface"] == "RFC_READ_TABLE"
    assert "I_SUPPLIERCOMPANY" in lfb1["successor_unavailable"]


BP_EDMX = """<?xml version="1.0"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
 <edmx:DataServices m:DataServiceVersion="2.0">
  <Schema Namespace="API_BUSINESS_PARTNER" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
   <EntityType Name="A_BusinessPartnerType"><Key><PropertyRef Name="BusinessPartner"/></Key>
    <Property Name="BusinessPartner" Type="Edm.String" MaxLength="10" Nullable="false"/>
    <Property Name="BusinessPartnerCategory" Type="Edm.String" MaxLength="1"/>
    <Property Name="OrganizationBPName1" Type="Edm.String" MaxLength="40"/>
    <Property Name="Supplier" Type="Edm.String" MaxLength="10"/>
   </EntityType>
   <EntityType Name="A_BusinessPartnerRoleType"><Key><PropertyRef Name="BusinessPartner"/>
    <PropertyRef Name="BusinessPartnerRole"/></Key>
    <Property Name="BusinessPartner" Type="Edm.String" MaxLength="10" Nullable="false"/>
    <Property Name="BusinessPartnerRole" Type="Edm.String" MaxLength="6" Nullable="false"/>
   </EntityType>
   <EntityContainer Name="API_BUSINESS_PARTNER_Entities" m:IsDefaultEntityContainer="true">
    <EntitySet Name="A_BusinessPartner" EntityType="API_BUSINESS_PARTNER.A_BusinessPartnerType"/>
    <EntitySet Name="A_BusinessPartnerRole" EntityType="API_BUSINESS_PARTNER.A_BusinessPartnerRoleType"/>
   </EntityContainer>
  </Schema>
 </edmx:DataServices>
</edmx:Edmx>"""


def test_s4_vendor_create_uses_api_business_partner_with_its_role_and_reads_the_supplier_number():
    from sap import bapi_create as bc
    base = "/sap/opu/odata/sap/API_BUSINESS_PARTNER"
    api = ProductAPI()
    api.routes = {f"{base}/$metadata": BP_EDMX,
                  f"{base}/": lambda req: httpx.Response(200, json={}, headers={"x-csrf-token": "T"}, request=req),
                  f"{base}/$batch": api.batch,
                  f"{base}/A_BusinessPartner('0000100042')": {"d": {"Supplier": "0000100042"}}}

    def batch(req: httpx.Request) -> httpx.Response:
        text = req.content.decode()
        api.bodies.append(text)
        created = {"BusinessPartner": "0000100042"} if "POST A_BusinessPartner HTTP" in text else \
            {"BusinessPartner": "0000100042", "BusinessPartnerRole": "FLVN01"}
        part = ("--resp\r\nContent-Type: multipart/mixed; boundary=cs\r\n\r\n--cs\r\nContent-Type: application/http\r\n"
                "Content-Transfer-Encoding: binary\r\n\r\nHTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n"
                + json.dumps({"d": created}) + "\r\n--cs--\r\n--resp--\r\n")
        return httpx.Response(202, content=part.encode(), headers={"content-type": "multipart/mixed; boundary=resp"},
                              request=req)
    api.routes[f"{base}/$batch"] = batch
    r = bc.create(NoRFC(), "vendor", {"LFA1.NAME1": "Acme"}, system_type="s4hana_onprem", odata=_gw(api))
    assert r.committed and r.key == "PARTNER=0000100042|LIFNR=0000100042", (r.error, r.unavailable, r.note)
    assert "POST A_BusinessPartner HTTP" in api.bodies[0] and "Acme" in api.bodies[0]
    assert any("POST A_BusinessPartnerRole HTTP" in b for b in api.bodies[1:]) and not r.note
