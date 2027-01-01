"""Slices L10f (role-based permissions and Benefits) and L10g (Learning): the SAP-documented routes.

L10f: a permission group loads through a DynamicGroup upsert that carries the whole definition, created without
groupID, members as user names (SAP SuccessFactors API Reference Guide, OData V2, 2H 2026, p.357-358, p.365-367).
Security data is off unless the project's policy move_security is on, and then loads in its own last wave with a
warning. RBPRole and RBPRule go to the archive file (p.348, p.350, p.352). The Global Benefits sets the guide documents
as Query only go to the SF import whatever the catalogue says (6.7.4.10, p.994-1156). L10g: the Learning tables name
no OData entity; a flag says whether Learning is licensed, and the route is stated (no writer).
A handwritten catalogue with SAP's documented names; every value is synthetic; no system is contacted."""
import io

import pandas as pd
import pytest
from openpyxl import load_workbook

from api.services.migration import instance_move as im
from api.services.migration import move_order as mo
from api.services.migration import sf_module_api as api
from api.services.migration import sf_templates as st
from api.services.migration.move_policy import resolve
from api.services.sf_roundtrip import read_upload
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from sap.successfactors import catalogue

_S = 'Type="Edm.String"'
_UP = 'sap:upsertable="true" sap:creatable="false" sap:updatable="false"'


def _set(name: str, tag: str, up: bool = True) -> str:
    return (f'<EntitySet Name="{name}" EntityType="SFOData.{name}" sap:upsertable="{str(up).lower()}">'
            f"<Documentation><sap:tagcollection><sap:tag>{tag}</sap:tag></sap:tagcollection></Documentation>"
            "</EntitySet>")


EDMX = f"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap"
  xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
<EntityType Name="DynamicGroup"><Key><PropertyRef Name="groupID"/></Key>
  <Property Name="groupID" Type="Edm.Int64" {_UP}/><Property Name="groupName" {_S} {_UP}/>
  <Property Name="groupType" {_S} {_UP}/><Property Name="userType" {_S} {_UP}/>
  <Property Name="activeMembershipCount" Type="Edm.Int32" {_UP}/></EntityType>
<EntityType Name="RBPRole"><Key><PropertyRef Name="roleId"/></Key>
  <Property Name="roleId" Type="Edm.Int64" {_UP}/><Property Name="roleName" {_S} {_UP} sap:required="true"/></EntityType>
<EntityType Name="RBPRule"><Key><PropertyRef Name="ruleId"/></Key>
  <Property Name="ruleId" Type="Edm.Int64" {_UP}/><Property Name="status" {_S} {_UP}/></EntityType>
<EntityType Name="DGFilter"><Key><PropertyRef Name="filterId"/></Key>
  <Property Name="filterId" {_S} sap:upsertable="false"/></EntityType>
<EntityType Name="Benefit"><Key><PropertyRef Name="benefitId"/><PropertyRef Name="effectiveStartDate"/></Key>
  <Property Name="benefitId" {_S}/><Property Name="effectiveStartDate" Type="Edm.DateTime"/>
  <Property Name="benefitName" {_S}/><Property Name="mdfSystemRecordStatus" {_S}/></EntityType>
<EntityType Name="BenefitLegalEntity"><Key><PropertyRef Name="externalCode"/></Key>
  <Property Name="externalCode" {_S}/><Property Name="mdfSystemRecordStatus" {_S}/></EntityType>
<EntityType Name="User"><Key><PropertyRef Name="userId"/></Key>
  <Property Name="userId" {_S}/><Property Name="username" {_S}/></EntityType>
<EntityContainer Name="EC">
  {_set("DynamicGroup", "PLT - Role Based Permissions")}{_set("RBPRole", "PLT - Role Based Permissions")}
  {_set("RBPRule", "PLT - Role Based Permissions")}{_set("DGFilter", "PLT - Role Based Permissions", up=False)}
  {_set("Benefit", "EC - Global Benefits")}{_set("BenefitLegalEntity", "EC - Global Benefits")}
  {_set("User", "Foundation/Platform (PLT)")}
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)
NO_UPSERT = catalogue(EDMX.replace('<EntitySet Name="DynamicGroup" EntityType="SFOData.DynamicGroup" '
                                   'sap:upsertable="true"', '<EntitySet Name="DynamicGroup" '
                                   'EntityType="SFOData.DynamicGroup" sap:upsertable="false"'))
D = get_dictionary("s4hana")
GROUP = {"groupID": "7", "groupName": "HR admins", "groupType": "permission", "userType": "ONB",
         api.MEMBERS: "ana, ben;ana\ncy"}


class Conn:
    def __init__(self, held=()):
        self.held, self.upserts, self.reads, self.calls = set(held), [], [], []

    def ping(self):
        return True

    def read_entity_set(self, entity, select=None, filter_expr=None, **kw):
        self.reads.append((entity, filter_expr))
        name = filter_expr.split("'", 1)[1][:-1].replace("''", "'")
        return pd.DataFrame([{"groupID": 1, "groupName": name}] if name in self.held else [])

    def upsert(self, entity, records, **kw):
        self.upserts.append((entity, records, kw))
        return [{"key": "9", "status": "ok", "http_code": 201, "message": ""} for _ in records]

    def call_function(self, name, payload):
        self.calls.append(name)
        raise AssertionError("a group is an upsert, never a function call")


# ── routes ──────────────────────────────────────────────────────────────────


def test_rbp_and_benefit_routes_follow_the_guide_not_the_catalogue():
    assert mo.route_of("DynamicGroup", CAT) == mo.GROUP_ROUTE
    assert mo.function_of("DynamicGroup", CAT) == "upsert" and mo.function_of("DynamicGroup", None) == "upsert"
    assert mo.function_of("DynamicGroup", NO_UPSERT) is None  # a destination that does not take it: archive file
    assert CAT["sets"]["RBPRole"]["upsertable"] and mo.route_of("RBPRole", CAT).startswith("archive file")
    assert "p.348" in mo.route_of("RBPRole", CAT) and "p.352" in mo.route_of("RBPRule", CAT)
    assert mo.route_of("DGFilter", CAT).startswith("module API: part of a DynamicGroup")
    assert CAT["sets"]["Benefit"]["upsertable"] and mo.route_of("Benefit", CAT).startswith("SF import")
    assert mo.route_of("BenefitEnrollment", None).startswith("SF import") and "p.1033" in mo.route_of("Benefit", CAT)
    assert mo.route_of("BenefitLegalEntity", CAT) is None  # the guide has no section for it: the catalogue decides
    assert all(mo.is_security(e) for e in ("DynamicGroup", "RBPRole", "RBPRule", "DGFilter", "DynamicGroupDefinition"))
    assert not mo.is_security("User")


# ── the group payload ────────────────────────────────────────────────────────


def test_a_group_is_sent_as_sap_s_create_sample_with_its_members_only():
    payload, kind, _ = api.group_call(GROUP)
    assert kind == "call"
    assert set(payload) == {"__metadata", "groupName", "groupType", "dgIncludePools"}  # no groupID, no userType
    (pool,) = payload["dgIncludePools"]
    (flt,) = pool["filters"]
    assert flt["field"] == {"__metadata": {"uri": "DGField"}, "name": "std_username",
                            "allowedOperators": {"__metadata": {"uri": "DGFieldOperator"}, "token": "eq"}}
    assert [(e["operator"]["token"], e["values"][0]["fieldValue"]) for e in flt["expressions"]] == [
        ("eq", "ana"), ("eq", "ben"), ("eq", "cy")]  # one per member, repeats dropped


@pytest.mark.parametrize("rec, kind", [
    ({**GROUP, api.MEMBERS: " , "}, "archive"),  # no member: never a group that could reach everyone
    ({k: v for k, v in GROUP.items() if k != api.MEMBERS}, "archive"),  # a flat extract row holds no definition
    ({**GROUP, "groupType": "dynamic"}, "error"),
    ({**GROUP, "groupName": ""}, "error"),
])
def test_a_group_without_members_a_name_or_a_documented_type_is_not_sent(rec, kind):
    assert api.group_call(rec)[1] == kind


def _step(recs):
    return {"entity": "DynamicGroup", "wave": im.stage_of("DynamicGroup"), "method": "module_api",
            "function": "upsert", "purge_type": im.PURGE_DEFAULT, "batches": [recs]}


RECS = [("g1", GROUP), ("g2", {**GROUP, "groupName": "Payroll"}), ("g3", {"groupName": "Flat", "groupType": "permission"})]


def test_a_dry_run_sends_nothing():
    conn = Conn()
    s = im.load([_step(RECS)], conn, im.MemoryStore(), dry_run=True)["waves"][0]["steps"][0]
    assert conn.upserts == [] and conn.reads == []
    assert (s["sent"], s["ok"], s["failed"]) == (3, 3, 0) and s["calls"] == {"upsert": 3}


def test_a_live_run_creates_each_new_group_once_and_leaves_a_held_name_alone():
    conn = Conn(held={"Payroll"})
    s = im.load([_step(RECS)], conn, im.MemoryStore(), dry_run=False)["waves"][0]["steps"][0]
    assert [(e, r[0]["groupName"], kw["purge_type"]) for e, r, kw in conn.upserts] == [
        ("DynamicGroup", "HR admins", "incremental")]  # an explicit purgeType on every upsert
    assert conn.calls == [] and (s["ok"], s["failed"]) == (3, 0)  # created, held (left as it is), archived


def test_preflight_warns_about_members_who_are_not_users_of_the_move():
    issues = api.member_issues(RECS, {"ana", "ben"})
    assert [(i["records"], i["severity"]) for i in issues] == [(["g1"], "warning"), (["g2"], "warning")]
    assert "cy" in issues[0]["reason"] and api.member_issues(RECS, set()) == []


# ── the plan: security off by default, its own last wave when on ─────────────


def _frames():
    raw = {"DynamicGroup": {"groupID": ["7"], "groupName": ["HR admins"], "groupType": ["permission"]},
           "RBPRole": {"roleId": ["3"], "roleName": ["Admin"]}, "User": {"userId": ["u1"], "username": ["ana"]}}
    return TableFrames({f"{im.RAW_PREFIX}{e}": pd.DataFrame({f"{im.RAW_PREFIX}{e}.{c}": v for c, v in cols.items()})
                        for e, cols in raw.items()})


def _steps(plan):
    return {s["entity"]: s for w in plan["waves"] for s in w["steps"]}


def test_security_data_is_left_out_unless_the_project_switches_it_on():
    plan = im.build_move_plan(["employee_central"], D, _frames(), cat=CAT, policy=resolve(None))
    steps = _steps(plan)
    assert "User" in steps and "DynamicGroup" not in steps and "RBPRole" not in steps
    held = {u["entity"]: u["reason"] for u in plan["unplaced"] if u.get("entity") in ("DynamicGroup", "RBPRole")}
    assert set(held) == {"DynamicGroup", "RBPRole"} and all("move_security is off" in r for r in held.values())
    assert not any("Security data" in w for w in plan["warnings"])


def test_switched_on_security_loads_last_in_its_own_wave_with_a_warning():
    plan = im.build_move_plan(["employee_central"], D, _frames(), cat=CAT, policy=resolve({"move_security": True}))
    steps = _steps(plan)
    last = plan["waves"][-1]
    assert last["label"] == "Security: permission groups and role assignments"
    assert {s["entity"] for s in last["steps"]} == {"DynamicGroup", "RBPRole", "RBPRule"}  # RBPRule: 0 rows
    assert steps["DynamicGroup"]["method"] == "module_api" and steps["DynamicGroup"]["function"] == "upsert"
    assert steps["RBPRole"]["method"] == "archive_only" and steps["RBPRole"]["route"].startswith("archive file")
    assert steps["User"]["wave"] < last["wave"]
    (w,) = [w for w in plan["warnings"] if w.startswith("Security data moves")]
    assert "DynamicGroup, RBPRole" in w and "never with criteria that reach everyone" in w


def test_one_project_s_switch_never_reaches_another():
    a, b = resolve({"move_security": True}), resolve(None)
    assert a["move_security"] and not b["move_security"] and not b["learning_licensed"]
    with pytest.raises(ValueError):
        resolve({"move_security": "yes"})


# ── Learning (L10g): a flag and a stated route ──────────────────────────────


def _learning_frames():
    return TableFrames({"LEARNINGCOMPLETION": pd.DataFrame({"LEARNINGCOMPLETION.USERID": ["u1", "u2"]})})


def test_learning_is_listed_as_not_licensed_by_default():
    plan = im.build_move_plan(["learning_management"], D, _learning_frames(), cat=CAT)
    assert not any(s["module"] == "learning_management" for w in plan["waves"] for s in w["steps"])
    reasons = {u["table"]: u["reason"] for u in plan["unplaced"] if u.get("module") == "learning_management"}
    assert {"LEARNINGASSIGNMENT", "LEARNINGCOMPLETION"} <= set(reasons)
    assert all("not licensed" in r and "recordLearningEvents" in r for r in reasons.values())


def test_licensed_learning_goes_to_the_archive_file_with_the_learning_api_route():
    plan = im.build_move_plan(["learning_management"], D, _learning_frames(), cat=CAT,
                              policy=resolve({"learning_licensed": True}))
    steps = _steps(plan)
    lc = steps["LEARNINGCOMPLETION"]
    assert lc["method"] == "archive_only" and lc["route"] == mo.LEARNING_ROUTE and lc["rows"] == 2
    assert "recordLearningEvents" in lc["route"] and "p.2392" in lc["route"]
    assert im.load([{**lc, "batches": [[("k", {})]]}], Conn(), im.MemoryStore(), dry_run=False)[
        "waves"][0]["steps"][0]["ok"] == 1  # exported, never sent


# ── templates ────────────────────────────────────────────────────────────────


def test_the_group_sheet_collects_name_type_and_members_and_reads_back_keyed_by_name():
    sets = st.writable_sets(CAT)
    assert "DynamicGroup" in sets and "RBPRole" not in sets and "RBPRule" not in sets and "Benefit" not in sets
    assert "BenefitLegalEntity" in sets
    assert st.columns(CAT, "DynamicGroup") == ["groupName", "groupType", api.MEMBERS]
    data, summary = st.build(CAT, None, ["DynamicGroup"], today="2026-01-01", marker={"module": "employee_central"})
    wb = load_workbook(io.BytesIO(data))
    cover = [r for r in wb[st.COVER].iter_rows(values_only=True)]
    assert any(r[1] and "move_security" in str(r[1]) for r in cover)
    help_rows = {r[2]: r[-1] for r in wb[st.HELP].iter_rows(values_only=True)}
    assert "never sent" in help_rows[api.MEMBERS]
    ws = wb[summary["sets"]["DynamicGroup"]["sheet"]]
    head = [c.value for c in ws[1]]
    for h, v in {"groupName": "HR admins", "groupType": "permission", api.MEMBERS: "ana, ben"}.items():
        ws.cell(row=3, column=head.index(h) + 1, value=v)
    out = io.BytesIO()
    wb.save(out)
    parsed = read_upload(out.getvalue(), "t.xlsx")
    back = st.read_back(parsed["sheets"], parsed["marker"]["map"], CAT, None, [])
    (key, rec), = back["records"]["DynamicGroup"]["rows"]
    assert key == "groupName=HR admins" and api.group_call(rec)[1] == "call"


def test_the_canonical_tables_name_sap_s_properties():
    assert im.table_entity(D.table("PERMISSION_GROUP")) == ("DynamicGroup", "")
    assert im.table_entity(D.table("PERMISSION_ROLE")) == ("RBPRole", "")
    assert im.table_entity(D.table("PERMISSION_RULE")) == ("RBPRule", "")
    assert im.table_entity(D.table("BENEFIT")) == ("Benefit", "")
