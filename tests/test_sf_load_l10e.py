"""Slice L10e (PM/GM, CDP, Succession, talent): the SAP-documented write routes.

Succession nominations and talent pool members go in through the OData V4 action NominationService upsertNomination
(SAP SuccessFactors API Reference Guide, OData V4, 2H 2026, p.3136-3138), never through the Query-only V2 sets; PM and
Comp forms go to the archive file with SAP's reason; goals upsert with a pre-flight for what /upsert cannot set. A
handwritten catalogue with SAP's documented names; every value is synthetic; no system is contacted."""
import pandas as pd

from api.services.migration import instance_move as im
from api.services.migration import sf_module_api as api
from api.services.migration import sf_templates as st
from api.services.migration.move_order import NOMINATION, V4_ACTIONS, function_of, route_of
from api.services.connectivity_manager import ConnectivityManager
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from sap.successfactors import SuccessFactorsConnector, catalogue

_S = 'Type="Edm.String"'
_RO = 'sap:upsertable="false"'


def _set(name: str, tag: str, up: bool = True) -> str:
    return (f'<EntitySet Name="{name}" EntityType="SFOData.{name}" sap:upsertable="{str(up).lower()}">'
            f"<Documentation><sap:tagcollection><sap:tag>{tag}</sap:tag></sap:tagcollection></Documentation>"
            "</EntitySet>")


_PG, _SD = "Performance and Goals (PM/GM)", "Succession and Development (SD)"
EDMX = f"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap"
  xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
<EntityType Name="Successor"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.Int64" {_RO}/><Property Name="nomineeUserId" {_S} {_RO}/>
  <Property Name="readiness" Type="Edm.Double" {_RO}/><Property Name="rank" Type="Edm.Int32" {_RO}/>
  <Property Name="note" {_S} {_RO}/><Property Name="isEmergencyCover" Type="Edm.Boolean" {_RO}/></EntityType>
<EntityType Name="NominationTarget"><Key><PropertyRef Name="nominationId"/></Key>
  <Property Name="nominationId" Type="Edm.Int64" {_RO}/><Property Name="nominationType" Type="Edm.Int32" {_RO}/>
  </EntityType>
<EntityType Name="TalentPool"><Key><PropertyRef Name="code"/><PropertyRef Name="effectiveStartDate"/></Key>
  <Property Name="code" {_S}/><Property Name="effectiveStartDate" Type="Edm.DateTime"/>
  <Property Name="owner" {_S}/></EntityType>
<EntityType Name="FormHeader"><Key><PropertyRef Name="formDataId"/></Key>
  <Property Name="formDataId" Type="Edm.Int64" {_RO}/></EntityType>
<EntityType Name="FormObjective"><Key><PropertyRef Name="formDataId"/><PropertyRef Name="itemId"/></Key>
  <Property Name="formDataId" Type="Edm.Int64"/><Property Name="itemId" {_S}/></EntityType>
<EntityType Name="Goal_2"><Key><PropertyRef Name="id"/></Key>
  <Property Name="id" Type="Edm.Int64"/><Property Name="name" {_S}/><Property Name="userId" {_S} {_RO}/>
  <Property Name="type" {_S} {_RO}/></EntityType>
<EntityContainer Name="EC">
  {_set("Successor", _SD, False)}{_set("NominationTarget", _SD, False)}{_set("TalentPool", _SD)}
  {_set("FormHeader", _PG, False)}{_set("FormObjective", _PG)}{_set("Goal_2", _PG)}
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)
D = get_dictionary("s4hana")


class Conn:
    def __init__(self, answer=None):
        self.calls, self.upserts = [], []
        self.answer = answer or {"status": "ok", "action": "add", "value": True, "http_code": 200, "message": ""}

    def ping(self):
        return True

    def call_action(self, service, name, payload):
        self.calls.append((service, name, payload))
        return self.answer

    def upsert(self, entity, records, **kw):
        self.upserts.append((entity, records))
        return [{"key": None, "status": "ok", "http_code": 200, "message": ""} for _ in records]


# ── routes ──────────────────────────────────────────────────────────────────


def test_nominations_route_to_the_v4_action_and_the_v2_sets_stay_query_only():
    assert route_of("Successor", CAT) == NOMINATION and route_of("Successor", None) == NOMINATION
    assert function_of("Successor", CAT) == "upsertNomination" and function_of("Successor", None) == "upsertNomination"
    assert function_of("Successor", {"sets": {}, "functions": {}}) is None  # no succession on the destination
    assert V4_ACTIONS["upsertNomination"] == "/odatav4/talent/succession/NominationService.svc/v1"  # [G] p.3137
    assert route_of("NominationTarget", CAT).startswith("module API: the nomination target is made by")
    assert route_of("NomineeHistory", None).startswith("archive file: NominationService cannot manage")
    assert route_of("TalentPool", CAT) is None  # the pool itself is an MDF object the destination upserts


def test_pm_and_comp_forms_go_to_the_archive_file_with_sap_s_reason():
    assert CAT["sets"]["FormObjective"]["upsertable"]  # the tenant says yes, but only into a form it holds
    for s in ("FormHeader", "FormContent", "FormObjective", "FormAuditTrail"):
        assert route_of(s, CAT).startswith("archive file: PM and Comp forms are Query only")
    assert route_of("TalentRatings", None).startswith("archive file") and route_of("CalibrationSession", None)


def test_the_plan_calls_the_action_for_nominations_and_states_the_form_route():
    raw = {f"{im.RAW_PREFIX}{e}": pd.DataFrame({f"{im.RAW_PREFIX}{e}.id": ["1"]})
           for e in ("FormHeader", "FormObjective", "Goal_2")}
    raw["Position__successorNav"] = pd.DataFrame({"Position__successorNav.nomineeUserId": ["u1", "u2"],
                                                  "Position__successorNav.Position_code": ["P1", "P1"]})
    plan = im.build_move_plan(["performance_goals", "succession_planning"], D, TableFrames(raw), cat=CAT)
    steps = {s["entity"]: s for w in plan["waves"] for s in w["steps"]}
    suc = steps["Successor"]  # the SUCCESSIONCANDIDATE table's step
    assert suc["method"] == "module_api" and suc["function"] == "upsertNomination" and suc["rows"] == 2
    assert steps["FormObjective"]["method"] == "archive_only"
    assert steps["FormHeader"]["method"] == "file_load" and steps["FormHeader"]["route"].startswith("archive file")
    # the destination marks the goal owner creatable but not upsertable: goals go in by Insert (slice LY)
    assert (steps["Goal_2"]["method"], steps["Goal_2"]["function"]) == ("module_api", "insert")
    assert any(s.get("route") for w in im.public_plan(plan)["waves"] for s in w["steps"])


# ── the nomination ──────────────────────────────────────────────────────────


def test_a_nomination_carries_sap_s_parameters_and_a_pool_member_is_flagged():
    p, kind, _ = api.nomination_call({"Position_code": "P1", "nomineeUserId": "u1", "readiness": "3", "rank": "4.0",
                                      "note": "n", "isEmergencyCover": "false"})
    assert kind == "call"
    assert p == {"nominationTarget": "P1", "userId": "u1", "readiness": 3.0, "rank": 4, "note": "n",
                 "emergencyCover": False}
    p, _, _ = api.nomination_call({"TalentPool_code": "TP1", "nomineeUserId": "u2"})
    assert p == {"nominationTarget": "TP1", "userId": "u2", "isPoolNomination": True}
    p, _, _ = api.nomination_call({"nominationTarget": "TP2", "userId": "u3", "isPoolNomination": "TRUE"})  # template
    assert p["isPoolNomination"] is True and p["userId"] == "u3"


def test_what_the_service_refuses_is_archived_or_failed_before_any_call():
    assert api.nomination_call({"nominationType": 1, "Position_code": "L1", "nomineeUserId": "u"})[1] == "archive"
    assert api.nomination_call({"nominationType": "4", "nominationTarget": "X", "userId": "u"})[1] == "archive"
    assert api.nomination_call({"LegacyPositionEntity_positionId": 7, "userId": "u"})[1] == "archive"
    _, kind, why = api.nomination_call({"nomineeUserId": "u"})
    assert kind == "error" and "nominationTarget" in why
    assert api.nomination_call({"Position_code": "P", "nomineeUserId": "u", "rank": "first"})[1] == "error"


def test_nominations_come_once_per_target_and_nominee_from_the_link_tables():
    f = TableFrames({
        "Position__successorNav": pd.DataFrame({  # a position read with history repeats its successors
            "Position__successorNav.nomineeUserId": ["u1", "u1", "u2"],
            "Position__successorNav.rank": [1, 2, 3],
            "Position__successorNav.Position_code": ["P1", "P1", "P1"], "__parent_key__": ["a", "b", "b"]}),
        "TalentPool__successorNav": pd.DataFrame({"TalentPool__successorNav.nomineeUserId": ["u1"],
                                                  "TalentPool__successorNav.TalentPool_code": ["TP1"]})})
    recs = dict(api.nomination_records(f, {"u1": "n1"}))
    assert len(recs) == 3 and api.nomination_rows(f) == 4
    assert recs["Position__successorNav|P1|n1"]["rank"] == 2  # the last slice wins
    assert api.nomination_call(recs["TalentPool__successorNav|TP1|n1"])[0]["isPoolNomination"] is True


def _step(recs):
    return {"entity": "Successor", "wave": 0, "method": "module_api", "function": "upsertNomination",
            "purge_type": im.PURGE_DEFAULT, "batches": [recs]}


RECS = [("1", {"Position_code": "P1", "nomineeUserId": "u1"}), ("2", {"nomineeUserId": "u2"}),
        ("3", {"nominationType": "1", "Position_code": "L1", "nomineeUserId": "u3"})]


def test_a_dry_run_checks_each_nomination_and_calls_nothing():
    conn = Conn()
    s = im.load([_step(RECS)], conn, im.MemoryStore(), dry_run=True)["waves"][0]["steps"][0]
    assert conn.calls == [] and conn.upserts == []
    assert (s["sent"], s["ok"], s["failed"]) == (3, 2, 1) and s["calls"] == {"upsertNomination": 3}


def test_a_live_run_calls_the_v4_action_once_per_nomination():
    conn = Conn()
    store = im.MemoryStore()
    s = im.load([_step(RECS)], conn, store, dry_run=False)["waves"][0]["steps"][0]
    assert conn.upserts == [] and [c[2]["userId"] for c in conn.calls] == ["u1"]
    assert conn.calls[0][:2] == (V4_ACTIONS["upsertNomination"], "upsertNomination")
    assert (s["ok"], s["failed"]) == (2, 1)
    refused = Conn({"status": "ok", "action": "add", "value": False, "http_code": 200, "message": ""})
    s = im.load([_step(RECS[:1])], refused, im.MemoryStore(), dry_run=False)["waves"][0]["steps"][0]
    assert s["failed"] == 1


def test_preflight_lists_nominations_that_cannot_be_sent():
    issues = api.issues(_step(RECS), RECS)
    assert [(i["records"], i["severity"]) for i in issues] == [(["2"], "error"), (["3"], "warning")]


def test_call_action_posts_the_parameters_to_the_v4_service():
    class Resp:
        status_code = 200

        def json(self):
            return {"@odata.context": "$metadata#Edm.Boolean", "action": "update", "value": True}
    c = SuccessFactorsConnector()
    seen = {}

    def req(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return Resp()
    c._ensure_connected = lambda: None
    c._request_with_retry = req
    r = c.call_action(V4_ACTIONS["upsertNomination"] + "/", "upsertNomination", {"userId": "u1"})
    assert r == {"status": "ok", "action": "update", "value": True, "http_code": 200, "message": ""}
    assert seen["method"] == "POST"
    assert seen["url"] == "/odatav4/talent/succession/NominationService.svc/v1/upsertNomination"
    assert seen["json_body"] == {"userId": "u1"}


# ── goals, templates, extract ───────────────────────────────────────────────


def test_goal_preflight_needs_a_name_and_says_when_upsert_cannot_set_the_owner():
    step = {"entity": "Goal_2"}
    issues = api.goal_issues(step, [("1", {"id": 1, "name": "g"}), ("2", {"id": 2})], CAT)
    assert [(i["field"], i["severity"]) for i in issues] == [("name", "error"), ("userId, type", "warning")]
    assert api.goal_issues({"entity": "TalentPool"}, [("1", {})], CAT) == []


def test_templates_give_nominations_the_action_s_columns_and_forms_no_sheet():
    sets = st.writable_sets(CAT)
    assert "Successor" in sets and "TalentPool" in sets and "Goal_2" in sets
    assert "FormObjective" not in sets and "FormHeader" not in sets
    assert st.columns(CAT, "Successor") == list(api.NOMINATION_PARAMS)
    assert "isPoolNomination true" in st.set_note("Successor", CAT)
    assert "name" in st.set_note("Goal_2", CAT)


def test_the_raw_read_skips_only_the_set_a_move_step_loads_from_a_canonical_table():
    class FakeSF:
        def __init__(self):
            self.read = []

        def metadata(self):
            return EDMX

        def read_entity_set(self, ent, **kw):
            self.read.append(ent)
            return pd.DataFrame({"code": ["X"]})
    mgr = ConnectivityManager.__new__(ConnectivityManager)
    conn, frames = FakeSF(), {}
    coverage = [{"table": "SUCCESSIONCANDIDATE", "status": "live", "entities": ["Successor", "TalentPool"]}]
    mgr._sf_raw_sets(conn, ["succession_planning"], frames, coverage, dictionary=D)
    assert "TalentPool" in conn.read  # SUCCESSIONCANDIDATE loads Successor; the pool is still read for its own step
