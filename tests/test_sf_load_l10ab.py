"""Slices L10a (Recruiting) and L10b (Onboarding and Offboarding): the SAP-documented write routes.

L10b: an onboarding starts through the function import initiateOnboardingForUser, never through an ONB2Process
upsert (SAP SuccessFactors API Reference Guide, OData V2, 2H 2026, p.2501-2502, p.2527-2529), behind the load's
guards, dry run first. L10a: a Recruiting set takes no null (p.2955) and a candidate's documents go inline with the
candidate (p.2962). A handwritten catalogue with SAP's documented names; every value is synthetic; no system is
contacted."""
import io

import pandas as pd
from openpyxl import load_workbook

from api.services.migration import instance_move as im
from api.services.migration import sf_files
from api.services.migration import sf_module_api as api
from api.services.migration import sf_templates as st
from api.services.migration.move_order import ONB_START, function_of, route_of
from api.services.sf_roundtrip import read_upload
from checks.frames import TableFrames
from sap.ddic import get_dictionary
from sap.successfactors import SuccessFactorsConnector, catalogue

_S = 'Type="Edm.String"'
EDMX = f"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx">
<edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm"
  xmlns:sap="http://www.successfactors.com/edm/sap"
  xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
<EntityType Name="ONB2Process"><Key><PropertyRef Name="processId"/></Key>
  <Property Name="processId" {_S}/><Property Name="user" {_S}/><Property Name="processType" {_S}/>
  <Property Name="processStatus" {_S}/><Property Name="targetDate" Type="Edm.DateTime"/></EntityType>
<EntityType Name="ONB2ProcessTask"><Key><PropertyRef Name="ONB2Process_processId"/><PropertyRef Name="taskId"/></Key>
  <Property Name="ONB2Process_processId" {_S}/><Property Name="taskId" {_S}/></EntityType>
<EntityType Name="Candidate"><Key><PropertyRef Name="candidateId"/></Key>
  <Property Name="candidateId" Type="Edm.Int64"/><Property Name="primaryEmail" {_S} sap:required="true"/>
  <Property Name="lastName" {_S}/>
  <NavigationProperty Name="resume" Relationship="SFOData.cand_res" FromRole="c" ToRole="a"/></EntityType>
<EntityType Name="Attachment"><Key><PropertyRef Name="attachmentId"/></Key>
  <Property Name="attachmentId" Type="Edm.Int64"/><Property Name="fileContent" Type="Edm.Binary"/></EntityType>
<Association Name="cand_res"><End Role="c" Type="SFOData.Candidate" Multiplicity="*"/>
  <End Role="a" Type="SFOData.Attachment" Multiplicity="0..1"/></Association>
<EntityContainer Name="EC">
  <EntitySet Name="ONB2Process" EntityType="SFOData.ONB2Process"><Documentation><sap:tagcollection>
    <sap:tag>Onboarding (ONB)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="ONB2ProcessTask" EntityType="SFOData.ONB2ProcessTask"><Documentation><sap:tagcollection>
    <sap:tag>Onboarding (ONB)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="Candidate" EntityType="SFOData.Candidate"><Documentation><sap:tagcollection>
    <sap:tag>Recruiting (RCM)</sap:tag></sap:tagcollection></Documentation></EntitySet>
  <EntitySet Name="Attachment" EntityType="SFOData.Attachment"/>
  <FunctionImport Name="initiateOnboardingForUser" ReturnType="Edm.String" m:HttpMethod="POST"
    sap:support-payload="true"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(EDMX)
NO_FN = catalogue(EDMX.replace("initiateOnboardingForUser", "somethingElse"))
D = get_dictionary("s4hana")


def _onb(**kw) -> dict:
    return {"processId": "P1", "user": "u1", "processType": "ONBOARDING", "processStatus": "OPEN",
            "targetDate": "/Date(1767225600000)/", api.ATS_SOURCES[0]: "A-1", **kw}


class Conn:
    def __init__(self, answers=None):
        self.calls, self.upserts, self.answers = [], [], answers or {}

    def ping(self):
        return True

    def call_function(self, name, payload):
        self.calls.append((name, payload))
        return self.answers.get(payload["userId"], {"status": "ok", "value": "G1", "http_code": 200, "message": ""})

    def upsert(self, entity, records, **kw):
        self.upserts.append((entity, records))
        return [{"key": None, "status": "ok", "http_code": 200, "message": ""} for _ in records]


def _store():
    return im.MemoryStore()


# ── routes ──────────────────────────────────────────────────────────────────


def test_onboarding_is_routed_to_the_function_import_even_when_the_catalogue_upserts_it():
    assert CAT["sets"]["ONB2Process"]["upsertable"]  # the tenant says yes; SAP's guide says do not (p.2501)
    assert route_of("ONB2Process", CAT) == ONB_START and route_of("ONB2Process", None) == ONB_START
    assert function_of("ONB2Process", CAT) == "initiateOnboardingForUser"
    assert function_of("ONB2Process", NO_FN) is None  # a destination without it: archive file, never a call
    assert route_of("ONB2ProcessTask", CAT).startswith("archive file: runtime data")
    assert route_of("Candidate", CAT) is None  # Candidate loads on /upsert
    assert route_of("CandidateBackground_Education", None).startswith("archive file")
    assert CAT["functions"]["initiateOnboardingForUser"] == {"method": "POST", "payload": True}


def test_onb2process_left_the_plain_upsert_stage():
    labels = [label for label, _, _ in im.SF_MOVE_STAGES]
    assert labels[im.stage_of("ONB2Process")] == "Onboarding start (module API)"
    assert im.stage_of("ONB2Process") > im.stage_of("EmpJob")  # EC records first ([G] p.2527)


def test_the_plan_calls_the_function_and_archives_the_process_children():
    raw = {f"{im.RAW_PREFIX}{e}": pd.DataFrame({f"{im.RAW_PREFIX}{e}.processId": ["1"]})
           for e in ("ONB2Process", "ONB2ProcessTask")}
    plan = im.build_move_plan(["recruiting_onboarding"], D, TableFrames(raw), cat=CAT)
    steps = {s["entity"]: s for w in plan["waves"] for s in w["steps"]}
    assert steps["ONB2Process"]["method"] == "module_api"
    assert steps["ONB2Process"]["function"] == "initiateOnboardingForUser"
    assert steps["ONB2ProcessTask"]["method"] == "archive_only" and steps["ONB2ProcessTask"]["route"]
    plan = im.build_move_plan(["recruiting_onboarding"], D, TableFrames(raw), cat=NO_FN)
    onb = next(s for w in plan["waves"] for s in w["steps"] if s["entity"] == "ONB2Process")
    assert onb["method"] == "archive_only" and onb["route"] == ONB_START


# ── the call ────────────────────────────────────────────────────────────────


def test_only_an_onboarding_still_to_run_is_started_with_sap_s_parameters():
    payload, kind, _ = api.onboarding_call(_onb())
    assert kind == "call"
    assert payload == {"userId": "u1", "atsApplicationId": "A-1", "startDate": "2026-01-01T00:00:00"}
    assert api.onboarding_call(_onb(targetDate="2026-02-03"))[0]["startDate"] == "2026-02-03T00:00:00"
    assert api.onboarding_call(_onb(processType="OFFBOARDING"))[1] == "archive"
    assert api.onboarding_call(_onb(processStatus="CANCELLED"))[1] == "archive"
    _, kind, why = api.onboarding_call(_onb(**{api.ATS_SOURCES[0]: None}))
    assert kind == "error" and "atsApplicationId" in why
    rec = {k: v for k, v in _onb().items() if k != api.ATS_SOURCES[0]}
    assert api.onboarding_call({**rec, "atsApplicationId": "T-9"})[0]["atsApplicationId"] == "T-9"  # template column


def _step(recs):
    return {"entity": "ONB2Process", "wave": im.stage_of("ONB2Process"), "method": "module_api",
            "function": "initiateOnboardingForUser", "purge_type": im.PURGE_DEFAULT, "batches": [recs]}


RECS = [("P1", _onb()), ("P2", _onb(user="u2", processType="OFFBOARDING")), ("P3", _onb(user="u3", targetDate=None)),
        ("P4", _onb(user="u4"))]


def test_a_dry_run_checks_each_payload_and_calls_nothing():
    conn = Conn()
    rep = im.load([_step(RECS)], conn, _store(), dry_run=True)
    s = rep["waves"][0]["steps"][0]
    assert conn.calls == [] and conn.upserts == []
    assert (s["sent"], s["ok"], s["failed"]) == (4, 3, 1)  # checked, exported (offboarding), failed, checked
    assert s["calls"] == {"initiateOnboardingForUser": 4}


def test_a_live_run_calls_once_per_onboarding_and_never_upserts_onb2process():
    conn = Conn({"u4": {"status": "failed", "value": None, "http_code": 400,
                        "message": "OPEN_ONBOARDING_PROCESS_EXISTS: an open process exists"}})
    store = _store()
    rep = im.load([_step(RECS)], conn, store, dry_run=False)
    assert conn.upserts == []
    assert [c[1]["userId"] for c in conn.calls] == ["u1", "u4"]  # not the offboarding, not the one with no date
    s = rep["waves"][0]["steps"][0]
    assert (s["ok"], s["failed"]) == (3, 1)  # a re-run's already-open process counts as done (p.2529)


def test_a_live_run_stops_before_any_call_when_the_sign_in_is_refused():
    class Refused(Conn):
        def ping(self):
            raise RuntimeError("401")
    conn = Refused()
    assert im.load([_step(RECS)], conn, _store(), dry_run=False)["status"] == "failed" and conn.calls == []


def test_preflight_lists_what_cannot_be_called():
    issues = api.issues(_step(RECS), RECS)
    assert [(i["records"], i["severity"]) for i in issues] == [(["P2"], "warning"), (["P3"], "error")]


def test_call_function_posts_the_payload_and_reads_the_process_id():
    class Resp:
        status_code = 200

        def json(self):
            return {"d": {"initiateOnboardingForUser": "9FA5F6976E4642D8BD4541D245AA924B"}}
    c = SuccessFactorsConnector()
    seen = {}

    def req(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        return Resp()
    c._ensure_connected = lambda: None
    c._request_with_retry = req
    r = c.call_function("initiateOnboardingForUser", {"userId": "u1"})
    assert r["status"] == "ok" and r["value"] == "9FA5F6976E4642D8BD4541D245AA924B"
    assert seen["method"] == "POST" and seen["url"] == "/odata/v2/initiateOnboardingForUser"
    assert seen["json_body"] == {"userId": "u1"}


# ── Recruiting: no nulls, inline candidate files ─────────────────────────────


def test_a_recruiting_upsert_never_sends_a_null():
    step = {"entity": "Candidate", "wave": im.stage_of("Candidate"), "method": "upsert",
            "purge_type": im.PURGE_DEFAULT, "batches": [[("1", {"candidateId": 1, "lastName": None, "city": ""})]]}
    conn = Conn()
    im.load([step], conn, _store(), dry_run=False)
    assert conn.upserts == [("Candidate", [{"candidateId": 1}])]


def test_a_candidate_document_goes_inline_as_sap_s_sample_sends_it():
    assert sf_files.inline_navs(CAT, "Candidate") == ["resume"]
    rec = {"candidateId": 1, "resume" + im.BLOB_REF: "obj1", "resume" + im.FILE_BYTES: 3,
           "resume" + im.FILE_NAME: "cv.pdf"}
    out = sf_files.payload("Candidate", rec, lambda name: b"YWJj")
    assert out == {"candidateId": 1, "resume": {**sf_files.INLINE_META, "fileName": "cv.pdf", "fileContent": "YWJj"}}
    assert sf_files.check("Candidate", {**rec, "resume" + im.FILE_NAME: "cv.exe"})[0] == "error"
    assert sf_files.check("Candidate", rec) is None


# ── templates ────────────────────────────────────────────────────────────────


def test_templates_offer_the_onboarding_start_and_no_sheet_for_archived_sets():
    sets = st.writable_sets(CAT)
    assert "ONB2Process" in sets and "ONB2ProcessTask" not in sets and "Candidate" in sets
    assert st.columns(CAT, "ONB2Process")[-1] == api.ATS_PARAM
    assert st.columns(CAT, "Candidate")[-1] == "resume" and st.file_columns(CAT, "Candidate") == ["resume"]
    data, summary = st.build(CAT, None, ["ONB2Process", "Candidate"], today="2026-01-01",
                             marker={"module": "recruiting_onboarding"})
    wb = load_workbook(io.BytesIO(data))
    cover = [r for r in wb[st.COVER].iter_rows(values_only=True)]
    assert any(r[1] and "initiateOnboardingForUser" in str(r[1]) for r in cover)
    assert any(r[1] and "no blank value" in str(r[1]) for r in cover)
    help_rows = {r[2]: r[-1] for r in wb[st.HELP].iter_rows(values_only=True)}
    assert "mandatory (API guide p.2528)" in help_rows[api.ATS_PARAM] and "inline" in help_rows["resume"]
    ws = wb[summary["sets"]["ONB2Process"]["sheet"]]
    head = [c.value for c in ws[1]]
    for h, v in {"processId": "P1", "user": "u1", "processType": "ONBOARDING", "processStatus": "OPEN",
                 "targetDate": "2026-01-01", api.ATS_PARAM: "A-7"}.items():
        ws.cell(row=3, column=head.index(h) + 1, value=v)
    out = io.BytesIO()
    wb.save(out)
    parsed = read_upload(out.getvalue(), "t.xlsx")
    back = st.read_back(parsed["sheets"], parsed["marker"]["map"], CAT, None, [])
    (_, rec), = back["records"]["ONB2Process"]["rows"]
    assert rec[api.ATS_PARAM] == "A-7" and api.onboarding_call(rec)[1] == "call"


def test_the_canonical_tables_carry_what_the_routes_need():
    onb = im.entity_fields(D.table("ONBOARDINGCANDIDATEINFO"), "ONB2Process")
    assert {"user", "processType", "processStatus", "targetDate", api.ATS_SOURCES[0]} <= set(onb)
    assert im.table_entity(D.table("CANDIDATE")) == ("Candidate", "")
    assert "CANDIDATE" in __import__("api.services.migration.load_plan", fromlist=["x"]).OWNED_TABLES[
        "recruiting_onboarding"]
