"""Generated tables and generic rules for SF sets the dictionary does not map (sap/sf_tables.py), from a small
handwritten $metadata. No system is contacted and no tenant's names are used."""
import pandas as pd

from api.services.source_design import generated_definitions, store_generated
from checks.frames import TableFrames
from checks.runner import run_rule
from sap.ddic import get_dictionary
from sap.sf_tables import PROVENANCE, curated_sets, generate, module_for, picklist_values, rules, with_tables
from sap.successfactors import catalogue

EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="cust_gadget"><Key><PropertyRef Name="externalCode"/><PropertyRef Name="effectiveStartDate"/></Key>
  <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:label="Code"/>
  <Property Name="effectiveStartDate" Type="Edm.DateTime" sap:label="Start"/>
  <Property Name="effectiveEndDate" Type="Edm.DateTime" sap:label="End"/>
  <Property Name="cust_owner" Type="Edm.String" sap:label="Owner"/>
  <Property Name="cust_colour" Type="Edm.String" sap:picklist="GADGET_COLOUR" sap:label="Colour"/>
  <Property Name="cust_note" Type="Edm.String" sap:required="true" sap:label="Note"/>
  <Property Name="cust_file" Type="Edm.Binary"/>
  <NavigationProperty Name="cust_ownerNav" Relationship="SFOData.gadget_owner" FromRole="g" ToRole="o"/>
  <NavigationProperty Name="cust_ghostNav" Relationship="SFOData.gadget_owner" FromRole="g" ToRole="o"/>
</EntityType>
<EntityType Name="Holder"><Key><PropertyRef Name="holderId"/></Key>
  <Property Name="holderId" Type="Edm.String" sap:label="Holder"/></EntityType>
<EntityType Name="EmpJob"><Key><PropertyRef Name="userId"/><PropertyRef Name="startDate"/></Key>
  <Property Name="userId" Type="Edm.String"/><Property Name="startDate" Type="Edm.DateTime"/></EntityType>
<Association Name="gadget_owner"><End Role="g" Type="SFOData.cust_gadget"/><End Role="o" Type="SFOData.Holder"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="cust_gadget" EntityType="SFOData.cust_gadget" sap:label="Gadget"><Documentation><sap:tagcollection>
    <sap:tag>Foundation/Platform (PLT)</sap:tag><sap:tag>PLT - Generic Objects</sap:tag></sap:tagcollection></Documentation>
  </EntitySet>
  <EntitySet Name="Holder" EntityType="SFOData.Holder" sap:label="Holder"><Documentation><sap:tagcollection>
    <sap:tag>Recruiting (RCM)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="EmpJob" EntityType="SFOData.EmpJob"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""

D = get_dictionary("s4hana")
CAT = catalogue(EDMX)
DATA = {"cust_gadget", "Holder", "EmpJob"}


def test_definitions_for_sets_the_dictionary_does_not_map():
    defs = generate(CAT, DATA, D)
    assert sorted(defs) == ["Holder", "cust_gadget"]  # EmpJob is curated: the dictionary wins
    assert "EmpJob" in curated_sets(D, CAT)
    g = defs["cust_gadget"]
    assert g["generated"] is True and g["module"] == "employee_central" and g["label"] == "Gadget"
    assert g["keys"] == ["externalCode", "effectiveStartDate"] and g["effective_dated"]
    assert (g["start"], g["end"]) == ("effectiveStartDate", "effectiveEndDate")
    assert "cust_file" not in g["properties"]  # a file is not a field
    assert g["properties"]["cust_colour"]["picklist"] == "GADGET_COLOUR"
    assert g["parents"] == [{"property": "cust_owner", "navigation": "cust_ownerNav", "set": "Holder",
                             "key": "holderId", "column": "Holder.holderId"}]  # no cust_ghost property: no parent
    assert defs["Holder"]["module"] == "recruiting_onboarding"
    assert generate(CAT, DATA - {"Holder"}, D)["cust_gadget"]["parents"] == []  # parent must hold data
    assert generate(CAT, DATA, D) == defs  # deterministic


def test_module_from_tags():
    assert module_for(["EC - Time Off"]) == "time_attendance"
    assert module_for(["RCM - Offer"]) == "recruiting_onboarding"
    assert module_for([]) == "employee_central"


def test_dictionary_gets_generated_tables_but_curated_wins():
    defs = generate(CAT, DATA, D)
    d = with_tables(D, defs)
    t = d.table("cust_gadget")
    assert t.name == "cust_gadget" and t.provenance == PROVENANCE and t.keys == ("externalCode", "effectiveStartDate")
    f = d.resolve("cust_gadget.cust_owner")
    assert (f.name, f.check_table, f.check_field) == ("cust_owner", "Holder", "holderId")
    assert d.resolve("cust_gadget.cust_colour").picklist == "GADGET_COLOUR"
    clash = {"EmpEmployment": {**defs["Holder"], "set": "EmpEmployment"}}
    assert D.table("EMPEMPLOYMENT") is not None and with_tables(D, clash).table("EMPEMPLOYMENT") is D.table("EMPEMPLOYMENT")  # never replaces a dictionary table


def test_rule_families_and_ids():
    rs = rules(generate(CAT, DATA, D))
    fam = {}
    for r in rs:
        fam.setdefault(r["family"], []).append(r["id"])
        assert r["generated"] and r["severity"] in ("low", "medium")
    assert fam == {"key_not_null": ["SFG-KEY-Holder-holderId", "SFG-KEY-cust_gadget-externalCode",
                                    "SFG-KEY-cust_gadget-effectiveStartDate"],
                   "key_unique": ["SFG-UNIQ-Holder-holderId", "SFG-UNIQ-cust_gadget-externalCode"],
                   "required": ["SFG-REQ-cust_gadget-cust_note"],
                   "picklist": ["SFG-PICK-cust_gadget-cust_colour"],
                   "date_range": ["SFG-DATE-cust_gadget-effectiveStartDate"],
                   "no_overlap": ["SFG-OVLP-cust_gadget-effectiveStartDate"],
                   "parent_exists": ["SFG-FK-cust_gadget-cust_owner"]}
    assert len({r["id"] for r in rs}) == len(rs)


def test_rules_run_on_raw_frames():
    defs = generate(CAT, DATA, D)
    d = with_tables(D, defs)
    gadget = pd.DataFrame({"externalCode": ["a", "a", "b", ""], "effectiveStartDate": ["2020-01-01", "2020-06-01",
                                                                                      "2021-01-01", "2021-01-01"],
                           "effectiveEndDate": ["2020-12-31", "9999-12-31", "2020-01-01", "9999-12-31"],
                           "cust_owner": ["h1", "h9", "h1", "h1"], "cust_colour": ["red", "teal", None, "red"],
                           "cust_note": ["x", "", "y", "z"]}).add_prefix("cust_gadget.")
    holder = pd.DataFrame({"Holder.holderId": ["h1", "h2"]})
    frames = TableFrames({"cust_gadget": gadget, "Holder": holder}, d)
    refs = picklist_values([{"PickListV2_id": "GADGET_COLOUR", "externalCode": "red", "optionId": 7.0}])
    assert refs == {"PICKLIST.GADGET_COLOUR": {"red", "7"}}
    got = {}
    for r in rules(defs):
        _, res = run_rule(r, frames, refs)
        got[r["id"]] = None if res is None else res.affected_count
    assert got["SFG-KEY-cust_gadget-externalCode"] == 1
    assert got["SFG-REQ-cust_gadget-cust_note"] == 1
    assert got["SFG-PICK-cust_gadget-cust_colour"] == 1  # teal
    assert got["SFG-DATE-cust_gadget-effectiveStartDate"] == 1  # b ends before it starts
    assert got["SFG-OVLP-cust_gadget-effectiveStartDate"] == 1  # a's second period starts inside the first
    assert got["SFG-FK-cust_gadget-cust_owner"] == 1  # h9
    assert got["SFG-UNIQ-Holder-holderId"] == 0


class _Session:
    def __init__(self):
        self.rows: dict[tuple[str, str], dict] = {}

    def execute(self, sql, p):
        sql = str(sql)
        if sql.startswith("DELETE"):
            self.rows = {k: v for k, v in self.rows.items() if k[0] != p["sid"]}
        elif sql.startswith("INSERT"):
            import json
            self.rows[(p["sid"], p["n"])] = json.loads(p["d"])
        else:
            rows = sorted((k[1], v) for k, v in self.rows.items() if k[0] == p["sid"])
            return type("R", (), {"fetchall": lambda self: rows})()


def test_stored_per_system():
    s, defs = _Session(), generate(CAT, DATA, D)
    store_generated(s, "t1", "sys-a", defs)
    store_generated(s, "t1", "sys-b", {"Holder": defs["Holder"]})
    assert generated_definitions(s, "sys-a") == defs
    assert list(generated_definitions(s, "sys-b")) == ["Holder"]  # one system's cust_ objects stay its own
    store_generated(s, "t1", "sys-a", {})
    assert generated_definitions(s, "sys-a") == {} and generated_definitions(s, None) == {}
