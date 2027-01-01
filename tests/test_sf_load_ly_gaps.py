"""Slice LY, the SF load gaps that needed code:

1. Sets that load from an Admin Center import file (move_order.import_only) get target rules on their import columns,
   a collection template sheet, import-file rows that keep those columns, and the rules check the file's rows.
2. Legacy picklists: sap.sf_target.target_values reads PicklistOption (and PicklistLabel) for a picklist
   PickListValueV2 does not hold, with the option id a legacy field holds; a refusal keeps the picklist unread.
3. Goals a destination cannot give an owner by /upsert go in by Insert ([G] p.2739-2740), their milestones after them
   with objId rewritten to the new goal id ([G] p.2743-2744).

A handwritten catalogue with SAP's documented entity and property names; every value is synthetic; no system is
contacted."""
import io

import pandas as pd

from api.services.migration import export
from api.services.migration import instance_move as im
from api.services.migration import sf_module_api as api
from api.services.migration import sf_templates as st
from api.services.migration.move_order import (GOAL_INSERT, MDF_IMPORT, goal_edges, import_columns, import_only,
                                               route_of, sent_props)
from checks.frames import TableFrames
from sap import sf_target
from sap.sf_target_rules import generate, step_findings
from sap.successfactors import SuccessFactorsConnector, catalogue

_S = 'Type="Edm.String"'
_RO = 'sap:upsertable="false"'
_NO = 'sap:creatable="false" sap:updatable="false" sap:upsertable="false"'
EDMX = f"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap">
<EntityType Name="Holiday"><Key><PropertyRef Name="holidayCode"/></Key>
  <Property Name="holidayCode" {_S} Nullable="false" sap:required="true" MaxLength="8" {_NO}/>
  <Property Name="country" {_S} MaxLength="3" {_NO}/>
  <Property Name="name_defaultValue" {_S} sap:required="true" MaxLength="20" {_NO}/>
  <Property Name="name_localized" {_S} {_NO}/>
  <Property Name="createdBy" {_S} {_NO}/><Property Name="lastModifiedDateTime" Type="Edm.DateTimeOffset" {_NO}/>
  <Property Name="mdfSystemRecordStatus" {_S} {_NO}/></EntityType>
<EntityType Name="EmpJob"><Key><PropertyRef Name="userId"/><PropertyRef Name="startDate"/></Key>
  <Property Name="userId" {_S} Nullable="false"/><Property Name="startDate" Type="Edm.DateTime" Nullable="false"/>
  <Property Name="employeeClass" {_S} sap:picklist="EMPLOYEECLASS"/>
  <NavigationProperty Name="employeeClassNav" Relationship="SFOData.job_class" FromRole="j" ToRole="o"/></EntityType>
<EntityType Name="PicklistOption"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.Int64" Nullable="false"/><Property Name="externalCode" {_S}/>
  <Property Name="status" {_S}/><Property Name="localeLabel" {_S}/>
  <NavigationProperty Name="picklist" Relationship="SFOData.option_picklist" FromRole="o" ToRole="p"/></EntityType>
<EntityType Name="Picklist"><Key><PropertyRef Name="picklistId"/></Key>
  <Property Name="picklistId" {_S} Nullable="false"/></EntityType>
<EntityType Name="PicklistLabel"><Key><PropertyRef Name="optionId"/><PropertyRef Name="locale"/></Key>
  <Property Name="optionId" Type="Edm.Int64"/><Property Name="locale" {_S}/><Property Name="label" {_S}/></EntityType>
<EntityType Name="PickListValueV2"><Key><PropertyRef Name="PickListV2_id"/><PropertyRef Name="externalCode"/></Key>
  <Property Name="PickListV2_id" {_S}/><Property Name="externalCode" {_S}/><Property Name="status" {_S}/>
  <Property Name="optionId" Type="Edm.Int64"/></EntityType>
<EntityType Name="Goal_7"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.Int64" Nullable="false"/><Property Name="name" {_S}/>
  <Property Name="userId" {_S} {_RO}/><Property Name="type" {_S} {_RO}/>
  <Property Name="numbering" {_S} {_RO}/>
  <NavigationProperty Name="milestones" Relationship="SFOData.goal_ms" FromRole="g" ToRole="m"/></EntityType>
<EntityType Name="GoalMilestone_7"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.Int64" Nullable="false"/><Property Name="objId" {_S}/>
  <Property Name="description" {_S}/></EntityType>
<Association Name="job_class"><End Role="j" Type="SFOData.EmpJob" Multiplicity="*"/>
  <End Role="o" Type="SFOData.PicklistOption" Multiplicity="1"/></Association>
<Association Name="option_picklist"><End Role="o" Type="SFOData.PicklistOption" Multiplicity="*"/>
  <End Role="p" Type="SFOData.Picklist" Multiplicity="1"/></Association>
<Association Name="goal_ms"><End Role="g" Type="SFOData.Goal_7" Multiplicity="1"/>
  <End Role="m" Type="SFOData.GoalMilestone_7" Multiplicity="*"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="Holiday" EntityType="SFOData.Holiday" {_NO}/>
  <EntitySet Name="EmpJob" EntityType="SFOData.EmpJob"/>
  <EntitySet Name="PicklistOption" EntityType="SFOData.PicklistOption" {_RO}/>
  <EntitySet Name="Picklist" EntityType="SFOData.Picklist" {_NO}/>
  <EntitySet Name="PicklistLabel" EntityType="SFOData.PicklistLabel"/>
  <EntitySet Name="PickListValueV2" EntityType="SFOData.PickListValueV2" {_RO}/>
  <EntitySet Name="Goal_7" EntityType="SFOData.Goal_7"/>
  <EntitySet Name="GoalMilestone_7" EntityType="SFOData.GoalMilestone_7"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)


# ── 1. import-only sets ─────────────────────────────────────────────────────


def test_an_mdf_set_the_destination_cannot_upsert_is_import_only_with_its_own_columns():
    assert route_of("Holiday", CAT) == MDF_IMPORT and import_only("Holiday", CAT)
    assert not import_only("EmpJob", CAT)
    # the MDF system fields and the API user's _localized view are never import columns ([G] p.186-187)
    assert import_columns(CAT, "Holiday") == ["holidayCode", "country", "name_defaultValue"]
    assert st.columns(CAT, "Holiday") == ["holidayCode", "country", "name_defaultValue"]
    assert "Holiday" in st.writable_sets(CAT)


def test_import_only_sets_get_target_rules_on_their_import_columns():
    rules = [r for r in generate(CAT, curated={})["rules"] if r["set"] == "Holiday"]
    fams = {(r["family"], r["field"]) for r in rules}
    assert ("required", "Holiday.holidayCode") in fams and ("required", "Holiday.name_defaultValue") in fams
    assert ("max_length", "Holiday.country") in fams and ("key_unique", "Holiday.holidayCode") in fams
    assert not any(r["field"].endswith(("createdBy", "mdfSystemRecordStatus", "_localized")) for r in rules)


def test_the_import_file_keeps_the_import_columns_and_counts_rows_failing_a_rule():
    raw = {"SFRAW_Holiday": pd.DataFrame({"SFRAW_Holiday.holidayCode": ["H1", "H2"],
                                          "SFRAW_Holiday.name_defaultValue": ["New year", None],
                                          "SFRAW_Holiday.country": ["AAAA", "AAA"],
                                          "SFRAW_Holiday.createdBy": ["x", "x"],
                                          "SFRAW_Holiday.__raw_key__": ["H1", "H2"]})}
    recs = im.raw_records({"table": "SFRAW_Holiday", "entity": "Holiday"}, TableFrames(raw), None, CAT)
    # before: the not-upsertable flags dropped every property, keys too, and the file rows came out blank
    assert recs == [("H1", {"holidayCode": "H1", "name_defaultValue": "New year", "country": "AAAA"}),
                    ("H2", {"holidayCode": "H2", "country": "AAA"})]
    rules = generate(CAT, curated={})["rules"]
    found = step_findings(CAT, rules, "Holiday", recs)
    assert set(found) == {"H1", "H2"}  # H1 country too long (MaxLength 3), H2 name blank (required)
    data, summary = export.sf_import_files(CAT, [{"entity": "Holiday", "route": MDF_IMPORT, "records": recs}],
                                           rules=rules)
    f = summary["files"][0]
    assert (f["rows"], f["rows_with_errors"], f["rules_checked"]) == (2, 2, True)
    assert f["import"] == export.DATA_IMPORT
    _, unchecked = export.sf_import_files(CAT, [{"entity": "Holiday", "records": recs}])
    assert unchecked["files"][0]["rules_checked"] is False


def test_a_collection_template_sheet_is_built_for_an_import_only_set():
    data, summary = st.build(CAT, None, ["Holiday"])
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(data))["Holiday"]
    assert [c.value for c in ws[1]] == ["holidayCode", "country", "name_defaultValue", st.STATUS]
    assert summary["sets"]["Holiday"]["required"] == 2
    assert "SF import" in st.set_note("Holiday", CAT)


# ── 2. legacy picklists ─────────────────────────────────────────────────────


class ReadConn:
    """read_entity_set over handwritten rows; a set in ``refuse`` answers as a 403 would."""

    def __init__(self, refuse=()):
        self.refuse, self.reads = set(refuse), []

    def read_entity_set(self, name, select=None, **kw):
        self.reads.append((name, tuple(select or ()), tuple(kw.get("expand") or ())))
        if name in self.refuse:
            raise RuntimeError("HTTP 403: picklists_sys_admin is required")
        rows = {"PickListValueV2": [{"PickListV2_id": "OTHER", "externalCode": "X", "status": "A", "optionId": None}],
                "PicklistOption": [{"id": 101, "externalCode": "REG", "status": "ACTIVE", "localeLabel": "Regular",
                                    "picklist/picklistId": "EMPLOYEECLASS"},
                                   {"id": 102, "externalCode": "OLD", "status": "OBSOLETED", "localeLabel": "Old",
                                    "picklist/picklistId": "EMPLOYEECLASS"},
                                   {"id": 103, "externalCode": "Z", "status": "ACTIVE", "localeLabel": "z",
                                    "picklist/picklistId": "NOT_WANTED"}],
                "PicklistLabel": [{"optionId": 101, "locale": "en_US", "label": "Regular"}]}.get(name, [])
        return pd.DataFrame(rows)


def test_a_legacy_picklist_is_read_from_picklist_option_with_its_option_id():
    conn = ReadConn()
    v = sf_target.target_values(conn, CAT)
    assert v["picklists"]["EMPLOYEECLASS"] == {
        "REG": {"status": "A", "optionId": "101", "labels": {"en_US": "Regular"}},
        "OLD": {"status": "OBSOLETED", "optionId": "102", "labels": {"defaultValue": "Old"}}}
    assert "NOT_WANTED" not in v["picklists"] and v["errors"] == {}
    assert ("PicklistOption", ("id", "externalCode", "status", "localeLabel", "picklist/picklistId"),
            ("picklist",)) in conn.reads
    # the rule and the dropdown take the active code; a legacy field holds the option id, so both are valid
    assert sf_target.active_values(v, "EMPLOYEECLASS") == {"REG": "Regular", "101": "Regular"}
    assert st.allowed(v, "picklist", "EMPLOYEECLASS", "2026-01-01") == ["REG"]


def test_the_upload_sends_a_legacy_picklist_code_as_its_option_id():
    v = sf_target.target_values(ReadConn(), CAT)
    sheets = [("EmpJob", [["userId", "startDate", "employeeClass"], ["", "", ""], ["u1", "2024-01-01", "REG"]])]
    maps = {"EmpJob": {"set": "EmpJob", "columns": ["userId", "startDate", "employeeClass"], "header_rows": 2}}
    out = st.read_back(sheets, maps, CAT, v, generate(CAT, curated={})["rules"])
    assert out["records"]["EmpJob"]["rows"][0][1]["employeeClass"] == "101" and out["converted"] == 1
    assert out["refused"] == []


def test_a_refused_legacy_read_keeps_the_picklist_unread_and_says_why():
    v = sf_target.target_values(ReadConn(refuse={"PicklistOption"}), CAT)
    assert "EMPLOYEECLASS" not in v["picklists"] and "picklists_sys_admin" in v["errors"]["legacy_picklists"]
    rule = next(r for r in generate(CAT, curated={})["rules"] if r["id"] == "SFT-PICK-EmpJob-employeeClass")
    from sap.sf_target_rules import prepare
    assert prepare(rule, v) == "picklist EMPLOYEECLASS not read from the destination"
    # labels refused alone: options still read, each with its localeLabel
    v = sf_target.target_values(ReadConn(refuse={"PicklistLabel"}), CAT)
    assert v["picklists"]["EMPLOYEECLASS"]["REG"]["labels"] == {"defaultValue": "Regular"}
    assert "legacy_picklist_labels" in v["errors"]


# ── 3. goal insert ──────────────────────────────────────────────────────────


def test_goals_whose_owner_cannot_be_upserted_load_by_insert_and_milestones_after_them():
    from api.services.migration.move_order import function_of
    assert function_of("Goal_7", CAT) == GOAL_INSERT and function_of("GoalMilestone_7", CAT) == GOAL_INSERT
    assert "p.2739-2740" in route_of("Goal_7", CAT) and "p.2743-2744" in route_of("GoalMilestone_7", CAT)
    assert sent_props(CAT, "Goal_7") == {"id", "name", "userId", "type"}  # the owner, not the read-only numbering
    assert st.columns(CAT, "Goal_7") == ["id", "name", "userId", "type"]
    assert [(e["before"], e["after"]) for e in goal_edges(CAT, ["GoalMilestone_7", "Goal_7"])] == \
        [("Goal_7", "GoalMilestone_7")]
    # a destination that upserts the owner keeps the upsert
    up = catalogue(EDMX.replace(f'<Property Name="userId" {_S} {_RO}/><Property Name="type" {_S} {_RO}/>',
                                f'<Property Name="userId" {_S}/><Property Name="type" {_S}/>'))
    assert function_of("Goal_7", up) is None and route_of("Goal_7", up) is None


def test_the_plan_puts_goals_before_their_milestones_as_inserts():
    from sap.ddic import get_dictionary
    raw = {f"{im.RAW_PREFIX}{e}": pd.DataFrame({f"{im.RAW_PREFIX}{e}.id": ["1"]}) for e in ("GoalMilestone_7", "Goal_7")}
    plan = im.build_move_plan(["performance_goals"], get_dictionary("s4hana"), TableFrames(raw), cat=CAT)
    steps = [s for w in plan["waves"] for s in w["steps"] if s["entity"] in ("Goal_7", "GoalMilestone_7")]
    assert [(s["entity"], s["method"], s["function"], s["goal_set"]) for s in steps] == [
        ("Goal_7", "module_api", GOAL_INSERT, "Goal_7"), ("GoalMilestone_7", "module_api", GOAL_INSERT, "Goal_7")]


class GoalConn:
    def __init__(self, held=()):
        self.inserts, self.held, self.n = [], set(held), 500

    def ping(self):
        return True

    def read_entity_set(self, name, select=None, filter_expr=None, **kw):
        hit = [n for n in self.held if f"name eq '{n}'" in (filter_expr or "")]
        return pd.DataFrame({"id": ["900"]} if hit else {"id": []})

    def insert(self, entity, payload):
        self.inserts.append((entity, payload))
        self.n += 1
        return {"status": "ok", "value": str(self.n), "http_code": 201, "message": ""}


def _steps():
    goals = [("id=1", {"id": "1", "name": "g1", "userId": "u1", "type": "user"}),
             ("id=2", {"id": "2", "name": "kept", "userId": "u2", "type": "user"}),
             ("id=3", {"id": "3", "userId": "u3"})]
    ms = [("id=10", {"id": "10", "objId": "1", "description": "m1"}),
          ("id=11", {"id": "11", "objId": "2", "description": "m2"}),
          ("id=12", {"id": "12", "objId": "3", "description": "m3"})]
    base = {"wave": 0, "method": "module_api", "function": GOAL_INSERT, "purge_type": im.PURGE_DEFAULT,
            "goal_set": "Goal_7"}
    return [{**base, "entity": "Goal_7", "batches": [goals]}, {**base, "entity": "GoalMilestone_7", "batches": [ms]}]


def test_a_live_run_inserts_goals_and_sends_milestones_with_the_new_goal_id():
    conn = GoalConn(held={"kept"})
    rep = im.load(_steps(), conn, im.MemoryStore(), dry_run=False, threshold=1.0)["waves"][0]["steps"]
    # goal 1 inserted without its id; goal 2 the target holds (id 900), not inserted again; goal 3 has no name
    assert conn.inserts[0] == ("Goal_7", {"name": "g1", "userId": "u1", "type": "user"})
    assert [e for e, _ in conn.inserts] == ["Goal_7", "GoalMilestone_7", "GoalMilestone_7"]
    assert [p["objId"] for e, p in conn.inserts[1:]] == ["501", "900"]
    assert (rep[0]["ok"], rep[0]["failed"]) == (2, 1) and (rep[1]["ok"], rep[1]["failed"]) == (2, 1)


def test_a_dry_run_checks_goal_inserts_and_sends_nothing():
    conn = GoalConn()
    rep = im.load(_steps(), conn, im.MemoryStore(), dry_run=True)["waves"][0]["steps"]
    assert conn.inserts == [] and rep[0]["calls"] == {GOAL_INSERT: 3}
    issues = api.issues(_steps()[0], _steps()[0]["batches"][0])
    assert [(i["records"], i["severity"]) for i in issues] == [(["id=3"], "error")]


def test_insert_posts_one_record_and_answers_the_new_id():
    class Resp:
        status_code = 201

        def json(self):
            return {"d": {"__metadata": {"uri": "Goal_7(8099L)"}, "id": "8099", "name": "g"}}
    c = SuccessFactorsConnector()
    seen = {}

    def req(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return Resp()
    c._ensure_connected = lambda: None
    c._request_with_retry = req
    assert c.insert("Goal_7", {"name": "g"}) == {"status": "ok", "value": "8099", "http_code": 201, "message": ""}
    assert (seen["method"], seen["url"], seen["json_body"]) == ("POST", "/odata/v2/Goal_7", {"name": "g"})
