"""Modules from sap:tagcollection tags and the load order derived from catalogue references (slice 9), on a small
handwritten $metadata. No system is contacted and no tenant's names are used."""
import pandas as pd

from api.services.connectivity_manager import ConnectivityManager
from api.services.migration.load_plan import EC_LOAD_ORDER, OWNED_TABLES, derived_order, load_orders
from sap.ddic import get_dictionary
from sap.sf_tables import generate, module_for, non_data, references, with_tables
from sap.successfactors import catalogue


def _tags(*tags: str) -> str:
    return "<Documentation><sap:tagcollection>" + "".join(f"<sap:tag>{t}</sap:tag>" for t in tags) + \
        "</sap:tagcollection></Documentation>"


EDMX = f"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="FOCompany"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/></EntityType>
<EntityType Name="cust_site"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/>
  <Property Name="cust_company" Type="Edm.String" sap:required="true"/>
  <NavigationProperty Name="cust_companyNav" Relationship="SFOData.site_company" FromRole="s" ToRole="c"/>
  <NavigationProperty Name="cust_items" Relationship="SFOData.site_items" FromRole="p" ToRole="i"/>
</EntityType>
<EntityType Name="cust_item"><Key><PropertyRef Name="cust_site_externalCode"/><PropertyRef Name="externalCode"/></Key>
  <Property Name="cust_site_externalCode" Type="Edm.String"/><Property Name="externalCode" Type="Edm.String"/>
</EntityType>
<EntityType Name="cust_a"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/><Property Name="cust_b" Type="Edm.String"/>
  <NavigationProperty Name="cust_bNav" Relationship="SFOData.a_b" FromRole="a" ToRole="b"/></EntityType>
<EntityType Name="cust_b"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/><Property Name="cust_a" Type="Edm.String"/>
  <NavigationProperty Name="cust_aNav" Relationship="SFOData.b_a" FromRole="b" ToRole="a"/></EntityType>
<EntityType Name="Skin"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/></EntityType>
<Association Name="site_company"><End Role="s" Type="SFOData.cust_site" Multiplicity="*"/>
  <End Role="c" Type="SFOData.FOCompany" Multiplicity="1"/></Association>
<Association Name="site_items"><End Role="p" Type="SFOData.cust_site" Multiplicity="1"/>
  <End Role="i" Type="SFOData.cust_item" Multiplicity="*"/></Association>
<Association Name="a_b"><End Role="a" Type="SFOData.cust_a"/><End Role="b" Type="SFOData.cust_b"/></Association>
<Association Name="b_a"><End Role="b" Type="SFOData.cust_b"/><End Role="a" Type="SFOData.cust_a"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="FOCompany" EntityType="SFOData.FOCompany">{_tags("Employee Central (EC)",
                                                                   "EC - Foundation/Organization")}</EntitySet>
  <EntitySet Name="cust_site" EntityType="SFOData.cust_site">{_tags("Foundation/Platform (PLT)",
                                                                   "PLT - Generic Objects")}</EntitySet>
  <EntitySet Name="cust_item" EntityType="SFOData.cust_item">{_tags("PLT - Generic Objects")}</EntitySet>
  <EntitySet Name="cust_a" EntityType="SFOData.cust_a">{_tags("Recruiting (RCM)")}</EntitySet>
  <EntitySet Name="cust_b" EntityType="SFOData.cust_b">{_tags("Recruiting (RCM)")}</EntitySet>
  <EntitySet Name="Skin" EntityType="SFOData.Skin">{_tags("Foundation/Platform (PLT)",
                                                         "PLT - User Interface Themes")}</EntitySet>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""

CAT = catalogue(EDMX)
DATA = {"FOCompany", "cust_site", "cust_item", "cust_a", "cust_b"}


def test_module_comes_from_the_sap_area_code_and_specific_beats_general():
    assert module_for(["Employee Central (EC)", "EC - Time Off"]) == "time_attendance"
    assert module_for(["Employee Central (EC)", "EC - Position Management"]) == "employee_central"
    assert module_for(["Foundation/Platform (PLT)", "Recruiting (RCM)"]) == "recruiting_onboarding"
    assert module_for(["Performance and Goals (PM/GM)", "PM/GM - Goal Management"]) == "performance_goals"
    assert module_for(["Compensation Management (COMP)", "COMP - Spot Awards"]) == "compensation"
    assert module_for(["SD - Succession Management"]) == "succession_planning"
    assert module_for(["Recommended", "Results List Not Supported"]) == "employee_central"
    assert non_data(CAT["sets"]["Skin"]["tags"]) == "PLT - User Interface Themes"
    assert non_data(CAT["sets"]["cust_site"]["tags"]) is None


def test_references_name_their_navigation_and_expand_lists_give_none():
    edges = {(e["before"], e["after"]): e for e in references(CAT, DATA)}
    assert edges[("FOCompany", "cust_site")] == {"before": "FOCompany", "after": "cust_site", "via": "cust_companyNav",
                                                 "required": True}
    assert edges[("cust_site", "cust_item")]["via"] == "cust_items" and edges[("cust_site", "cust_item")]["required"]
    assert not edges[("cust_b", "cust_a")]["required"] and not edges[("cust_a", "cust_b")]["required"]
    assert all("Skin" not in k for k in edges)  # a set without data is not a node


def test_derived_order_is_topological_and_reports_cycles():
    r = derived_order(sorted(DATA), references(CAT, DATA))
    order = r["order"]
    assert order.index("FOCompany") < order.index("cust_site") < order.index("cust_item")
    assert r["wave"]["FOCompany"] == 1 and r["wave"]["cust_item"] == 3
    (cycle,) = r["cycles"]
    assert cycle["sets"] == ["cust_a", "cust_b"] and len(cycle["deferred"]) == 2 and cycle["together"] == []
    # a cycle of required references cannot be deferred: it loads together, still reported
    req = [{"before": "x", "after": "y", "via": "n1", "required": True},
           {"before": "y", "after": "x", "via": "n2", "required": True}]
    r = derived_order(["x", "y"], req)
    assert r["cycles"][0]["together"] == ["x", "y"] and r["wave"]["x"] == r["wave"]["y"]


def test_hand_written_order_overrides_and_the_disagreement_is_listed():
    edges = [{"before": "B", "after": "A", "via": "aNav", "required": False},
             {"before": "A", "after": "C", "via": "cNav", "required": False}]
    r = derived_order(["A", "B", "C"], edges, fixed=["A", "B"])
    assert r["order"] == ["A", "B", "C"]
    assert r["overridden"] == [edges[0]] and r["cycles"] == []


def test_generated_tables_join_their_module_after_what_they_reference():
    d = get_dictionary("s4hana")
    dictionary = with_tables(d, generate(CAT, DATA, d))
    orders = load_orders(dictionary)
    ec = list(orders["employee_central"])
    assert [t for t in ec if t in EC_LOAD_ORDER] == list(EC_LOAD_ORDER)  # the hand-written order is kept
    assert ec.index("FOCOMPANY") < ec.index("cust_site") < ec.index("cust_item")
    assert {"cust_a", "cust_b"} <= set(orders["recruiting_onboarding"])
    assert orders["recruiting_onboarding"][0] == OWNED_TABLES["recruiting_onboarding"][0]
    assert load_orders(d)["employee_central"] == EC_LOAD_ORDER  # no generated table: as written
    assert load_orders()["compensation"] == OWNED_TABLES["compensation"]


def test_a_normal_run_skips_sets_sap_tags_as_ui_content_and_says_why():
    class Conn:
        def read_entity_set(self, entity, **kw):
            return pd.DataFrame([{"id": "1"}])

    mgr = ConnectivityManager.__new__(ConnectivityManager)
    mgr.tenant_id, mgr.session, mgr._sf_edmx = "t1", None, EDMX
    mgr._sf_family = lambda connector, prefix: ["Skin"]
    cov = mgr._sf_every_entity_set(Conn(), set(), {}, full=False)
    assert cov[0]["status"] == "excluded" and cov[0]["skipped"] == "non_data"
    assert "PLT - User Interface Themes" in cov[0]["detail"]
    frames: dict = {}
    assert mgr._sf_every_entity_set(Conn(), set(), frames, full=True)[0]["status"] == "live" and "Skin" in frames
