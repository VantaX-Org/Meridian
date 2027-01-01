"""Slice L9: project policies as data, the load order derived from the destination catalogue with SF_MOVE_STAGES as
fallback, and a stated route for every set the destination does not take on /upsert. Synthetic names and codes
only (QQA, QQB: ISO 3166 user-assigned); no system is contacted."""
import json
import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services.migration import instance_move as im
from api.services.migration import move_policy as mpol
from api.services.migration.move_order import ARCHIVE, MDF_IMPORT, place, route_of
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from sap.successfactors import catalogue

D = get_dictionary("s4hana")
DDL = """CREATE TABLE move_policies (tenant_id text NOT NULL, project text NOT NULL, body text NOT NULL,
         updated_by text, updated_at timestamp DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (tenant_id, project))"""


@pytest.fixture
def db():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text(DDL))
    with Session(eng) as s:
        yield s


def _save(db, tenant: str, project: str, body: dict) -> None:
    db.execute(text(mpol.UPSERT_SQL), {"t": tenant, "p": project, "b": json.dumps(body), "u": "tester"})


def _get(db, tenant: str, project: str) -> dict:
    row = db.execute(text(mpol.SELECT_SQL), {"t": tenant, "p": project}).first()
    return mpol.resolve(row[1] if row else None)


def _job(rows):
    cols = ["USERID", "START_DATE", "SEQ_NUMBER", "PAY_GRADE", "COUNTRY_OF_COMPANY", "EMPL_STATUS", "MANAGER_ID"]
    return pd.DataFrame([dict(zip([f"EMPJOBHIST.{c}" for c in cols], r)) for r in rows])


def test_defaults_are_sap_standard_and_unknown_decisions_are_refused():
    p = mpol.resolve(None)
    assert p["exclude_countries"] == [] and p["active_status"] == [] and p["decisions"] == []
    assert p["source_wins_stages"] == [] and p["not_in_source"] == [] and p["first_record"] == {}
    assert mpol.resolve({"exclude_countries": None, "unknown": 1}) == p
    with pytest.raises(ValueError):
        mpol.resolve({"decisions": ["D9"]})


def test_one_projects_policy_does_not_reach_another(db):
    t, other = str(uuid.uuid4()), str(uuid.uuid4())
    _save(db, t, "alpha", {"exclude_countries": ["QQA"], "active_status": ["A"], "decisions": ["D2"],
                           "source_wins_stages": ["Foundation"], "not_in_source": ["PerSocialAccount"]})
    _save(db, t, "alpha", {"exclude_countries": ["QQA", "QQB"], "decisions": ["D2"],
                           "source_wins_stages": ["Foundation"]})  # a second save replaces, never adds a row
    alpha, beta, elsewhere = _get(db, t, "alpha"), _get(db, t, "beta"), _get(db, other, "alpha")
    assert alpha["exclude_countries"] == ["QQA", "QQB"] and alpha["active_status"] == []
    assert beta == mpol.resolve(None) and elsewhere == mpol.resolve(None)  # another project, another tenant
    assert db.execute(text("SELECT COUNT(*) FROM move_policies")).scalar() == 1

    f = TableFrames({"EMPJOBHIST": _job([("U1", "2020-01-01", 1, "A", "QQA", "A", None),
                                         ("U2", "2020-01-01", 1, "A", "QQC", "A", None)])})
    assert im.move_scope(f, D, None, alpha["exclude_countries"])["drop"] == ["U1"]
    assert im.move_scope(f, D, None, beta["exclude_countries"])["drop"] == []
    cfg_a = im.config_diff({"FOPayGroup": [{"externalCode": "W", "name": "src"}]},
                           {"FOPayGroup": [{"externalCode": "W", "name": "tgt"}]}, None, alpha["source_wins_stages"])
    cfg_b = im.config_diff({"FOPayGroup": [{"externalCode": "W", "name": "src"}]},
                           {"FOPayGroup": [{"externalCode": "W", "name": "tgt"}]}, None, beta["source_wins_stages"])
    rec = [("W", {"externalCode": "W", "name": "src"})]
    assert im.config_filter({"entity": "FOPayGroup"}, rec, cfg_a) == rec  # alpha: the source wins
    assert im.config_filter({"entity": "FOPayGroup"}, rec, cfg_b) == []  # beta: create-only, the target keeps it
    # a plan carries the policy it copied: a later save of the project does not reach it
    plan = {"policy": json.dumps(alpha)}
    _save(db, t, "alpha", {"exclude_countries": []})
    assert mpol.of_plan(plan)["exclude_countries"] == ["QQA", "QQB"]


def test_decisions_apply_only_when_the_policy_names_them():
    addr = pd.DataFrame({"PERADDRESS.PERSON_ID": ["P1", "P1"], "PERADDRESS.ADDRESS_TYPE": ["home", "home"],
                         "PERADDRESS.START_DATE": ["2018-10-01", "2018-10-01"], "PERADDRESS.CITY": ["X", "X"]})
    f = TableFrames({"PERADDRESS": addr})
    out, review, s = im.apply_defaults(f, D, im.move_scope(f, D))
    assert out is f and review == [] and s == {"needs_review": {}}
    out, _, s = im.apply_defaults(f, D, im.move_scope(f, D), ["D2"])
    assert len(out.frames["PERADDRESS"]) == 1 and set(s) == {"D2", "needs_review"}


def test_a_pilot_needs_the_projects_active_status_codes():
    f = TableFrames({"EMPJOBHIST": _job([("U1", "2020-01-01", 1, "A", "QQA", "A", None)])})
    with pytest.raises(ValueError, match="active"):
        im.move_scope(f, D, {"per_cell": 1})
    assert im.move_scope(f, D, {"per_cell": 1, "active_status": ["A"]})["keep"] == ["U1"]


def test_jpb_labels_come_from_the_policy():
    meta = {"FamilyEntity": {"properties": {"name_en_US": {}, "title_en_US": {}}}}
    recs = [("F1", {"externalCode": "F1", "name_en_US": "", "title_en_US": "x", "status": "A"})]
    assert [i["field"] for i in im.jpb_issues({"entity": "FamilyEntity"}, recs, meta)] == ["name_en_US"]
    assert im.jpb_issues({"entity": "FamilyEntity"}, recs, meta, labels={"FamilyEntity": "title"}) == []


# ── load order and routes from a handwritten catalogue ──────────────────────

EDMX = """<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="FOCompany"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" Type="Edm.String"/>
  <Property Name="headOfUnit" Type="Edm.String" sap:required="false"/>
  <NavigationProperty Name="headOfUnitNav" Relationship="SFOData.co_user" FromRole="c" ToRole="u"/></EntityType>
<EntityType Name="User"><Key><PropertyRef Name="userId"/></Key><Property Name="userId" Type="Edm.String"/></EntityType>
<EntityType Name="ToyRef"><Key><PropertyRef Name="code"/></Key><Property Name="code" Type="Edm.String"/></EntityType>
<EntityType Name="ToyChild"><Key><PropertyRef Name="code"/></Key><Property Name="code" Type="Edm.String"/>
  <Property Name="job" Type="Edm.String" sap:required="true"/>
  <NavigationProperty Name="jobNav" Relationship="SFOData.child_job" FromRole="c" ToRole="j"/></EntityType>
<EntityType Name="ToyPerson"><Key><PropertyRef Name="userId"/><PropertyRef Name="startDate"/></Key>
  <Property Name="userId" Type="Edm.String"/><Property Name="startDate" Type="Edm.DateTime"/></EntityType>
<EntityType Name="EmpJob"><Key><PropertyRef Name="userId"/><PropertyRef Name="startDate"/></Key>
  <Property Name="userId" Type="Edm.String"/><Property Name="startDate" Type="Edm.DateTime"/></EntityType>
<EntityType Name="ToyMdf"><Key><PropertyRef Name="externalCode"/></Key><Property Name="externalCode" Type="Edm.String"/>
  <Property Name="mdfSystemRecordStatus" Type="Edm.String"/></EntityType>
<EntityType Name="ToyAudit"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/></EntityType>
<EntityType Name="NominationTarget"><Key><PropertyRef Name="id"/></Key><Property Name="id" Type="Edm.String"/></EntityType>
<Association Name="co_user"><End Role="c" Type="SFOData.FOCompany" Multiplicity="*"/>
  <End Role="u" Type="SFOData.User" Multiplicity="1"/></Association>
<Association Name="child_job"><End Role="c" Type="SFOData.ToyChild" Multiplicity="*"/>
  <End Role="j" Type="SFOData.EmpJob" Multiplicity="1"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="FOCompany" EntityType="SFOData.FOCompany"/>
  <EntitySet Name="User" EntityType="SFOData.User"/>
  <EntitySet Name="ToyRef" EntityType="SFOData.ToyRef"><Documentation><sap:tagcollection>
    <sap:tag>Employee Central (EC)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="ToyChild" EntityType="SFOData.ToyChild"><Documentation><sap:tagcollection>
    <sap:tag>Employee Central (EC)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="ToyPerson" EntityType="SFOData.ToyPerson"/>
  <EntitySet Name="EmpJob" EntityType="SFOData.EmpJob"/>
  <EntitySet Name="ToyMdf" EntityType="SFOData.ToyMdf" sap:upsertable="false"/>
  <EntitySet Name="ToyAudit" EntityType="SFOData.ToyAudit" sap:upsertable="false"/>
  <EntitySet Name="NominationTarget" EntityType="SFOData.NominationTarget" sap:upsertable="false"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)


def test_the_catalogue_order_is_the_default_and_stages_the_fallback():
    p = place(["FOCompany", "User", "ToyRef", "ToyChild", "ToyPerson", "EmpJob"], CAT)
    assert p["FOCompany"] == {**p["FOCompany"], "wave": im.stage_of("FOCompany"), "reason": "stage Foundation"}
    # an optional reference (headOfUnit) does not move a staged set past User: it fills on the second pass
    assert p["FOCompany"]["wave"] < p["User"]["wave"]
    assert p["ToyRef"]["wave"] == 0 and "first stage of its module employee_central" in p["ToyRef"]["reason"]
    assert p["ToyChild"]["wave"] == im.stage_of("EmpJob") and p["ToyChild"]["reason"] == "after EmpJob (jobNav)"
    assert p["ToyPerson"]["wave"] == im.stage_of("PerPerson") and "keyed by person" in p["ToyPerson"]["reason"]
    assert p["EmpJob"]["rank"] < p["ToyChild"]["rank"]
    assert all(v["reason"] for v in p.values())


def test_a_mapping_pack_can_add_edges():
    p = place(["ToyRef", "EmpJob"], CAT, [{"before": "EmpJob", "after": "ToyRef", "reason": "needs the job"}])
    assert p["ToyRef"]["wave"] == im.stage_of("EmpJob") and "mapping pack: needs the job" in p["ToyRef"]["reason"]
    assert place(["ToyRef"], CAT, [{"before": "Nope", "after": "ToyRef"}])["ToyRef"]["wave"] == 0  # unknown set: ignored


def test_without_a_catalogue_the_stages_place_every_set():
    p = place(["FOCompany", "EmpJob", "Unnamed"], None)
    assert [p[n]["wave"] for n in ("FOCompany", "EmpJob")] == [im.stage_of("FOCompany"), im.stage_of("EmpJob")]
    assert p["Unnamed"]["wave"] == im.stage_of("Unnamed") and p["Unnamed"]["reason"].startswith("no stage or module")


def test_every_set_the_destination_does_not_upsert_has_a_route():
    assert route_of("EmpJob", CAT) is None and route_of("Unknown", CAT) is None and route_of("EmpJob", None) is None
    assert route_of("ToyMdf", CAT) == MDF_IMPORT
    assert route_of("ToyAudit", CAT) == ARCHIVE
    assert route_of("Successor", CAT).startswith("module API: NominationService upsertNomination")  # L10e: the guide
    assert route_of("NominationTarget", CAT).startswith("module API: the nomination target is made by upsertNomination")


def test_the_plan_carries_reason_and_route_per_step():
    raw = {f"{im.RAW_PREFIX}{e}": pd.DataFrame({f"{im.RAW_PREFIX}{e}.id": ["1"]}) for e in ("EmpJob", "NominationTarget")}
    f = TableFrames(raw)
    plan = im.build_move_plan(["employee_central", "succession_planning"], D, f,
                              cat=CAT)
    steps = {s["entity"]: s for w in plan["waves"] for s in w["steps"] if s.get("raw")}
    nom = steps["NominationTarget"]
    assert nom["method"] == "archive_only" and nom["route"].startswith("module API") and nom["reason"]
    assert all(s["reason"] for w in plan["waves"] for s in w["steps"] if s["wave"] < im.SAP_WAVE_BASE)
    public = im.public_plan(plan)["waves"]
    assert any(s.get("route") for w in public for s in w["steps"])
