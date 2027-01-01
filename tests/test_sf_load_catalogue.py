"""The destination catalogue for loading (slice L1): the write flags SuccessFactors really sends, field lengths,
``required`` as SAP documents it, and the destination's live picklist values and FO and MDF codes.

The $metadata fragment reproduces the attribute pattern of SuccessFactors' core Employee Central sets: the set is
``sap:upsertable="true"`` with ``sap:creatable`` and ``sap:updatable`` false (written through /upsert only), a key
that is ``Nullable="false" sap:required="false"`` and a property that is ``sap:upsertable="false"``. Entity and
property names are SAP's documented ones; every value is synthetic."""

import uuid
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services import sf_catalogue_cache as cc
from api.services.migration import instance_move as im
from sap import sf_target
from sap.successfactors import catalogue

_P = 'sap:visible="true" sap:sortable="true" sap:filterable="true"'
_UPS = 'sap:creatable="false" sap:updatable="false" sap:upsertable="true"'
META = f"""<?xml version="1.0"?>
<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" xmlns:sap="http://www.successfactors.com/edm/sap">
 <edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
  <EntityType Name="EmpJob">
   <Key><PropertyRef Name="seqNumber"/><PropertyRef Name="startDate"/><PropertyRef Name="userId"/></Key>
   <Property Name="seqNumber" Type="Edm.Int64" Nullable="false" sap:required="false" {_UPS} {_P}/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS} {_P} sap:display-format="Date"/>
   <Property Name="userId" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} {_P} MaxLength="100"/>
   <Property Name="company" Type="Edm.String" Nullable="true" sap:required="true" {_UPS} {_P} MaxLength="15"/>
   <Property Name="event" Type="Edm.String" Nullable="true" sap:required="false" sap:creatable="false" sap:updatable="false" sap:upsertable="false" {_P} MaxLength="32" sap:picklist="event"/>
   <Property Name="emplStatus" Type="Edm.String" Nullable="true" sap:required="false" {_UPS} {_P} MaxLength="32" sap:picklist="employee-status"/>
   <Property Name="standardHours" Type="Edm.Double" Nullable="true" sap:required="false" {_UPS} {_P} Precision="12" Scale="2"/>
   <NavigationProperty Name="companyNav" Relationship="SFOData.empjob_company" FromRole="EmpJob" ToRole="FOCompany"/>
  </EntityType>
  <EntityType Name="User">
   <Key><PropertyRef Name="userId"/></Key>
   <Property Name="userId" Type="Edm.String" Nullable="false" sap:required="true" sap:upsertable="true" MaxLength="100"/>
   <Property Name="assignmentUUID" Type="Edm.String" Nullable="false" sap:required="false" sap:creatable="true" sap:updatable="false" sap:upsertable="true" MaxLength="32"/>
  </EntityType>
  <EntityType Name="FOCompany">
   <Key><PropertyRef Name="externalCode"/><PropertyRef Name="startDate"/></Key>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="32"/>
   <Property Name="startDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="endDate" Type="Edm.DateTime" Nullable="true" {_UPS}/>
   <Property Name="status" Type="Edm.String" Nullable="true" {_UPS} MaxLength="1"/>
  </EntityType>
  <EntityType Name="PicklistOption">
   <Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.Int64" Nullable="false"/>
  </EntityType>
  <EntityType Name="PickListValueV2">
   <Key><PropertyRef Name="PickListV2_id"/><PropertyRef Name="externalCode"/></Key>
   <Property Name="PickListV2_id" Type="Edm.String" Nullable="false" sap:required="true"/>
   <Property Name="externalCode" Type="Edm.String" Nullable="false" sap:required="true"/>
   <Property Name="status" Type="Edm.String"/><Property Name="optionId" Type="Edm.Int64"/>
   <Property Name="label_defaultValue" Type="Edm.String"/><Property Name="label_en_US" Type="Edm.String"/>
   <Property Name="label_de_DE" Type="Edm.String"/><Property Name="label_localized" Type="Edm.String"/>
  </EntityType>
  <EntityType Name="PerGlobalInfoAAA"><Key><PropertyRef Name="personIdExternal"/></Key>
   <Property Name="personIdExternal" Type="Edm.String" Nullable="false" sap:required="true"/></EntityType>
  <EntityType Name="PerGlobalInfoBBB"><Key><PropertyRef Name="personIdExternal"/></Key>
   <Property Name="personIdExternal" Type="Edm.String" Nullable="false" sap:required="true"/></EntityType>
  <Association Name="empjob_company">
   <End Type="SFOData.EmpJob" Multiplicity="*" Role="EmpJob"/><End Type="SFOData.FOCompany" Multiplicity="1" Role="FOCompany"/>
  </Association>
  <EntityContainer Name="EntityContainer">
   <EntitySet Name="EmpJob" EntityType="SFOData.EmpJob" sap:creatable="false" sap:updatable="false" sap:upsertable="true" sap:deletable="false"/>
   <EntitySet Name="User" EntityType="SFOData.User" sap:creatable="false" sap:updatable="false" sap:upsertable="true" sap:deletable="false"/>
   <EntitySet Name="FOCompany" EntityType="SFOData.FOCompany" sap:creatable="false" sap:updatable="false" sap:upsertable="true" sap:deletable="true"/>
   <EntitySet Name="PicklistOption" EntityType="SFOData.PicklistOption" sap:creatable="true" sap:updatable="true" sap:upsertable="false" sap:deletable="false"/>
   <EntitySet Name="PickListValueV2" EntityType="SFOData.PickListValueV2" sap:upsertable="false"/>
   <EntitySet Name="PerGlobalInfoAAA" EntityType="SFOData.PerGlobalInfoAAA"/>
   <EntitySet Name="PerGlobalInfoBBB" EntityType="SFOData.PerGlobalInfoBBB"/>
  </EntityContainer>
 </Schema></edmx:DataServices>
</edmx:Edmx>"""


def test_the_catalogue_keeps_length_precision_format_and_per_field_write_flags():
    cat = catalogue(META)
    p = cat["types"]["EmpJob"]["properties"]
    assert (p["userId"]["max_length"], p["company"]["max_length"], p["seqNumber"]["max_length"]) == (100, 15, None)
    assert (p["standardHours"]["precision"], p["standardHours"]["scale"]) == (12, 2)
    assert p["startDate"]["display_format"] == "Date"
    assert p["event"]["upsertable"] is False and p["event"]["creatable"] is False
    assert p["company"]["upsertable"] is True and p["company"]["updatable"] is False
    assert p["seqNumber"]["key"] and not p["company"]["key"]
    assert p["seqNumber"]["nullable"] is False and p["company"]["nullable"] is True
    s = cat["sets"]["EmpJob"]
    assert (s["upsertable"], s["creatable"], s["updatable"], s["deletable"]) == (True, False, False, False)
    assert cat["sets"]["FOCompany"]["deletable"] is True


def test_required_is_sap_required_never_nullable_false():
    """SAP SuccessFactors API Reference Guide (OData V2) 6.2.4, p.93-94: Nullable (default true) and sap:required
    (default false) are separate annotations. EmpJob.seqNumber and User.assignmentUUID are Nullable="false" with
    sap:required="false": not required."""
    cat = catalogue(META)
    req = {t: sorted(p for p, d in cat["types"][t]["properties"].items() if d["required"]) for t in ("EmpJob", "User")}
    assert req == {"EmpJob": ["company", "startDate", "userId"], "User": ["userId"]}
    # a key the document gives no sap:required at all counts as required
    assert cat["types"]["PicklistOption"]["properties"]["id"]["required"] is True


def test_country_family_base_and_member_are_on_the_set():
    cat = catalogue(META)
    assert cat["sets"]["PerGlobalInfoAAA"]["family"] == ["PerGlobalInfo", "AAA"]
    assert cat["sets"]["EmpJob"]["family"] is None


def test_an_upsert_only_set_is_loadable_and_its_fields_are_checked():
    """The bug: upsertable with creatable and updatable false went to the archive file unchecked."""
    meta = im.parse_metadata(META)
    step = {"entity": "EmpJob", "method": "upsert", "pass": 1}
    recs = [("u1|startDate=2020-01-01", {"userId": "u1", "startDate": "/Date(1577836800000)/", "event": "H",
                                         "ghost": "x"})]
    issues = im.metadata_issues(step, recs, meta)
    assert step["method"] == "upsert"
    assert {(i["field"], i["severity"]) for i in issues} == {
        ("ghost", "error"), ("company", "error"), ("event", "warning")}
    assert not any("seqNumber" == i["field"] for i in issues)  # seqNumber is not required
    for name in ("User", "FOCompany"):
        s = {"entity": name, "method": "upsert", "pass": 1}
        im.metadata_issues(s, [], meta)
        assert s["method"] == "upsert"


def test_a_set_that_is_not_upsertable_still_goes_to_the_archive_file():
    meta = im.parse_metadata(META)
    step = {"entity": "PicklistOption", "method": "upsert"}
    [w] = im.metadata_issues(step, [("1", {"id": 1})], meta)
    assert w["severity"] == "warning" and step["method"] == "archive_only"


class _Conn:
    """A read-only destination: read_entity_set answers from frames, and records what was asked."""

    def __init__(self, frames, refuse=()):
        self.frames, self.refuse, self.calls = frames, set(refuse), []

    def read_entity_set(self, name, select=None, from_date=None, to_date=None, **kw):
        self.calls.append((name, tuple(select or ()), from_date, to_date))
        if name in self.refuse:
            raise RuntimeError("HTTP 403: [COE0020] no permission")
        return pd.DataFrame(self.frames.get(name, []))


PLV = [{"PickListV2_id": "employee-status", "externalCode": "A", "status": "A", "optionId": 11.0,
        "label_defaultValue": "Active", "label_en_US": "Active", "label_de_DE": "Aktiv", "label_localized": "x"},
       {"PickListV2_id": "employee-status", "externalCode": "T", "status": "I", "optionId": 12.0,
        "label_defaultValue": "Terminated", "label_en_US": "Terminated", "label_de_DE": None},
       {"PickListV2_id": "event", "externalCode": "H", "status": "A", "label_en_US": "Hire"},
       {"PickListV2_id": "unrelated", "externalCode": "Z", "status": "A"}]
FOC = [{"externalCode": "C1", "startDate": "1900-01-01", "endDate": "2019-12-31", "status": "A"},
       {"externalCode": "C1", "startDate": "2020-01-01", "endDate": "9999-12-31", "status": "I"},
       {"externalCode": "C2", "startDate": "2021-06-01", "endDate": None, "status": "A"}]


def test_target_values_reads_the_picklists_and_codes_the_writable_fields_take():
    cat = catalogue(META)
    # event is sap:upsertable="false", so its picklist is not one a load can set
    assert sf_target.picklist_ids(cat) == ["employee-status"]
    assert sf_target.code_sets(cat) == {"FOCompany": {"code": "externalCode", "start": "startDate",
                                                      "end": "endDate", "status": "status", "attrs": []}}
    conn = _Conn({"PickListValueV2": PLV, "FOCompany": FOC})
    v = sf_target.target_values(conn, cat)
    assert v["errors"] == {}
    assert v["picklists"] == {"employee-status": {
        "A": {"status": "A", "optionId": "11", "labels": {"defaultValue": "Active", "en_US": "Active", "de_DE": "Aktiv"}},
        "T": {"status": "I", "optionId": "12", "labels": {"defaultValue": "Terminated", "en_US": "Terminated"}}}}
    # under its code and its option id: a legacy picklist field holds the option id
    assert sf_target.active_values(v, "employee-status", "de_DE") == {"A": "Aktiv", "11": "Aktiv"}
    assert sf_target.codes_on(v, "FOCompany", "2019-06-30") == {"C1"}
    assert sf_target.codes_on(v, "FOCompany", "2022-01-01") == {"C2"}  # C1 inactive from 2020
    # only GETs; the effective-dated code list is read over its whole history
    assert ("FOCompany", ("externalCode", "startDate", "endDate", "status"), "1900-01-01", "9999-12-31") in conn.calls
    assert {c[0] for c in conn.calls} == {"PickListValueV2", "FOCompany"}


def test_a_refused_read_is_kept_and_the_rest_goes_on():
    v = sf_target.target_values(_Conn({"PickListValueV2": PLV}, refuse={"FOCompany"}), catalogue(META))
    assert "COE0020" in v["errors"]["FOCompany"] and v["picklists"]


DDL = ("CREATE TABLE system_catalogue_cache (tenant_id text NOT NULL, system_id text NOT NULL, metadata_hash text NOT "
       "NULL, etag text, edmx text NOT NULL, fetched_at timestamp, checked_at timestamp, preflight text, "
       "preflight_at timestamp, target_values text, target_values_at timestamp, PRIMARY KEY (tenant_id, system_id))")


@pytest.fixture
def db():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text(DDL))
    with Session(eng) as s:
        yield s


class _Meta:
    def __init__(self, doc):
        self.doc, self.metadata_etag = doc, None

    def metadata(self, etag=None):
        return self.doc


def test_target_values_are_cached_per_tenant_system_and_document(db, monkeypatch):
    a, b, system = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    runs: list[str] = []
    _, h, _ = cc.metadata(db, a, system, _Meta(META))
    cc.metadata(db, b, system, _Meta(META + " "))
    hb = cc.digest(META + " ")
    assert cc.target_values(db, a, system, h, lambda: runs.append("a") or {"codes": {"x": 1}}) == ({"codes": {"x": 1}}, False)
    assert cc.target_values(db, a, system, h, lambda: runs.append("a2") or {}) == ({"codes": {"x": 1}}, True)
    assert cc.target_values(db, b, system, hb, lambda: runs.append("b") or {"codes": {}})[1] is False  # other tenant
    assert cc.target_values(db, a, system, h, lambda: {"new": 1}, force=True) == ({"new": 1}, False)
    # a new document: the values read against the old one are not reused
    _, h2, _ = cc.metadata(db, a, system, _Meta(META + "  "))
    assert cc.target_values(db, a, system, h2, lambda: {"v": 2}) == ({"v": 2}, False)
    # too old
    monkeypatch.setattr(cc, "_now", lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                        + timedelta(hours=25))
    assert cc.target_values(db, a, system, h2, lambda: {"v": 3}) == ({"v": 3}, False)
    assert runs == ["a", "b"]
