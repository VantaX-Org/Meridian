"""The SuccessFactors tenant catalogue: one $metadata parse gives sets, keys, types, module tags, picklists,
effective dating, families and the flags, so the extract and the move need no tenant's set names in code.
A small handwritten $metadata; no system is contacted."""
from types import SimpleNamespace

from api.services.connectivity_manager import ConnectivityManager
from api.services.migration import instance_move as im
from sap.successfactors import binary_properties, catalogue, entity_keys, entity_model, entity_sets, family

EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="Thing"><Key><PropertyRef Name="code"/><PropertyRef Name="effectiveStartDate"/></Key>
  <Property Name="code" Type="Edm.String" Nullable="false" sap:label="Code"/>
  <Property Name="effectiveStartDate" Type="Edm.DateTime"/>
  <Property Name="status" Type="Edm.String" sap:picklist="ThingStatus"/>
  <Property Name="file" Type="Edm.Binary"/>
  <NavigationProperty Name="ownerNav" Relationship="SFOData.thing_owner" FromRole="t" ToRole="o"/></EntityType>
<EntityType Name="Owner" sap:upsertable="false"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.String" sap:required="true"/>
  <Property Name="effectiveStartDate" Type="Edm.DateTime"/><Property Name="effectiveEndDate" Type="Edm.DateTime"/>
</EntityType>
<EntityType Name="Plain"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/></EntityType>
<Association Name="thing_owner"><End Role="t" Type="SFOData.Thing"/><End Role="o" Type="SFOData.Owner"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="Thing" EntityType="SFOData.Thing" sap:label="Thing" sap:deletable="false"><Documentation>
    <sap:tagcollection><sap:tag>Area One</sap:tag><sap:tag>Results List Not Supported</sap:tag></sap:tagcollection>
  </Documentation></EntitySet>
  <EntitySet Name="Owner" EntityType="SFOData.Owner" sap:creatable="false"/>
  <EntitySet Name="InfoAAA" EntityType="SFOData.Plain"/><EntitySet Name="InfoBBB" EntityType="SFOData.Plain"/>
  <EntitySet Name="LoneCCC" EntityType="SFOData.Plain"/>
  <EntitySet Name="Plan_7" EntityType="SFOData.Plain"/><EntitySet Name="Plan_12" EntityType="SFOData.Plain"/>
  <EntitySet Name="Plan_Extra" EntityType="SFOData.Plain"/>
  <EntitySet Name="cust_alpha" EntityType="SFOData.Plain"/><EntitySet Name="cust_beta" EntityType="SFOData.Plain"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""


def test_catalogue_describes_every_set():
    cat = catalogue(EDMX)
    assert len(cat["sets"]) == 10
    thing = cat["sets"]["Thing"]
    assert thing["keys"] == ["code", "effectiveStartDate"] and thing["effective_dated"]
    assert thing["tags"] == ["Area One", "Results List Not Supported"] and not thing["results_list"]
    assert thing["picklists"] == {"status": "ThingStatus"} and thing["binary"] == ["file"]
    assert thing["label"] == "Thing" and not thing["deletable"] and thing["upsertable"]
    props = cat["types"]["Thing"]["properties"]
    assert {k: props["code"][k] for k in ("type", "label", "picklist", "required", "key")} == {
        "type": "Edm.String", "label": "Code", "picklist": None, "required": True, "key": True}
    assert cat["types"]["Thing"]["navigations"] == {"ownerNav": "Owner"}
    owner = cat["sets"]["Owner"]
    assert owner["effective_dated"] and owner["results_list"] and not owner["creatable"]  # start + end dates
    assert not cat["sets"]["InfoAAA"]["effective_dated"] and cat["sets"]["InfoAAA"]["type"] == "Plain"


def test_families_by_country_and_by_plan():
    fam = catalogue(EDMX)["families"]
    assert fam["Info"] == {"AAA": "InfoAAA", "BBB": "InfoBBB"}
    assert "Lone" not in fam  # one country member is no family
    assert fam["Plan_"] == {"7": "Plan_7", "12": "Plan_12"}  # numeric order; Plan_Extra is no plan
    assert family(EDMX, "Plan_") == ["Plan_7", "Plan_12"]
    assert family(EDMX, "cust_") == ["cust_alpha", "cust_beta"]  # no family: every set with the prefix
    assert family(EDMX, "") == entity_sets(EDMX, "")


def test_readers_share_the_catalogue():
    assert entity_keys(EDMX, "Thing") == ["code", "effectiveStartDate"]
    assert entity_keys(EDMX, "Missing") is None
    props, navs = entity_model(EDMX, "Thing")
    assert props == {"code", "effectiveStartDate", "status", "file"}
    assert navs == {"ownerNav": {"id", "effectiveStartDate", "effectiveEndDate"}}
    assert binary_properties(EDMX)["Thing"] == {"file"} and binary_properties(EDMX)["Owner"] == set()
    meta = im.parse_metadata(EDMX)
    assert meta["Owner"]["properties"]["id"]["required"] and not meta["Owner"]["upsertable"]
    assert not meta["Owner"]["creatable"] and meta["Thing"]["creatable"]
    assert catalogue(EDMX) is catalogue(EDMX)  # parsed once per document


def test_a_broken_document_keeps_set_names_only():
    assert catalogue("not xml")["sets"] == {}
    assert entity_sets('<EntitySet Name="A1"/><EntitySet Name="A2"', "A") == ["A1", "A2"]


def test_move_patterns_expand_from_the_tenant():
    """cust_*, a country family and Goal_* load in their stage whatever the tenant names them."""
    assert im.stage_of("cust_anything") == im.stage_of("cust_alpha")
    assert [label for label, _, _ in im.SF_MOVE_STAGES][im.stage_of("cust_alpha")] == "cust_ MDF"
    assert im.stage_of("Goal_42") == im.stage_of("FormTemplate")
    assert im.stage_of("PaymentInformationDetailV3XYZ") == im.stage_of("PaymentInformationV3")
    cm = ConnectivityManager.__new__(ConnectivityManager)
    cm._sf_edmx = None
    assert cm._sf_family(SimpleNamespace(metadata=lambda: EDMX), "Plan_") == ["Plan_7", "Plan_12"]
