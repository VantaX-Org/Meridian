"""Join-up of the SF load slices: a profiled file reaches the move's frames and its plan; a boolean meets a
one-character flag; a navigation is sent as a link; raw payloads drop read-only properties; every set the move
holds gets a step; a pack's load_order edges are validated; a template's file column reads the zip sent with it.

Every name is SAP's documented SuccessFactors name (API Reference Guide, OData V2); every value is synthetic."""
import io
import json
import uuid
import zipfile
from types import SimpleNamespace

import pandas as pd

from api.services.migration import instance_move as im
from api.services.migration import mapping_packs as mp
from sap.successfactors import catalogue

_UPS = 'sap:creatable="false" sap:updatable="false" sap:upsertable="true"'
_RO = 'sap:creatable="false" sap:updatable="false" sap:upsertable="false"'
META = f"""<?xml version="1.0"?>
<edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx" xmlns:sap="http://www.successfactors.com/edm/sap">
 <edmx:DataServices><Schema Namespace="SFOData" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
  <EntityType Name="Position">
   <Key><PropertyRef Name="code"/><PropertyRef Name="effectiveStartDate"/></Key>
   <Property Name="code" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="128"/>
   <Property Name="effectiveStartDate" Type="Edm.DateTime" Nullable="false" sap:required="true" {_UPS}/>
   <Property Name="externalName_defaultValue" Type="Edm.String" {_UPS} MaxLength="128"/>
   <Property Name="createdBy" Type="Edm.String" {_RO} MaxLength="100"/>
   <NavigationProperty Name="parentPosition" Relationship="SFOData.pos_parent" FromRole="c" ToRole="p"/>
  </EntityType>
  <EntityType Name="PerEmergencyContacts">
   <Key><PropertyRef Name="name"/><PropertyRef Name="personIdExternal"/><PropertyRef Name="relationship"/></Key>
   <Property Name="personIdExternal" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="100"/>
   <Property Name="name" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="100"/>
   <Property Name="relationship" Type="Edm.String" Nullable="false" sap:required="true" {_UPS} MaxLength="32"/>
   <Property Name="primaryFlag" Type="Edm.String" {_UPS} MaxLength="1"/>
   <Property Name="isDependent" Type="Edm.Boolean" {_UPS}/>
  </EntityType>
  <EntityType Name="Attachment">
   <Key><PropertyRef Name="attachmentId"/></Key>
   <Property Name="attachmentId" Type="Edm.Int64" Nullable="false" {_UPS}/>
   <Property Name="userId" Type="Edm.String" {_UPS} MaxLength="100"/>
   <Property Name="fileName" Type="Edm.String" {_UPS} MaxLength="255"/>
   <Property Name="fileContent" Type="Edm.Binary" {_UPS}/>
  </EntityType>
  <Association Name="pos_parent"><End Role="c" Type="SFOData.Position" Multiplicity="*"/>
   <End Role="p" Type="SFOData.Position" Multiplicity="0..1"/></Association>
  <EntityContainer Name="EntityContainer" m:IsDefaultEntityContainer="true"
    xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
   <EntitySet Name="Position" EntityType="SFOData.Position" {_UPS}/>
   <EntitySet Name="PerEmergencyContacts" EntityType="SFOData.PerEmergencyContacts" {_UPS}/>
   <EntitySet Name="Attachment" EntityType="SFOData.Attachment" {_UPS}/>
  </EntityContainer>
 </Schema></edmx:DataServices></edmx:Edmx>"""
CAT = catalogue(META)

PACK = {"pack": "joinup_test", "source": {"type": "file"}, "target": "successfactors",
        "targets": {e: None for e in mp.target_map({})["entities"] if e not in ("Position", "PerEmergencyContacts")},
        "maps": [{"to": "position", "from": "positions",
                  "fields": {"position_id": "code", "valid_from": "start", "name": "name",
                             "parent_position_id": "parent"}},
                 {"to": "emergency_contact", "from": "contacts",
                  "fields": {"person_id": "person", "name": "name", "relationship": "rel", "is_primary": "primary",
                             "is_dependant": "dependant"}}]}
POSITIONS = "code,start,name,parent\nP2,2020-01-01,Head,\nP2,2022-01-01,Head,\nP1,2021-01-01,Planner,P2\nP3,2021-01-01,Clerk,P9\n"
CONTACTS = "person,name,rel,primary,dependant\nE1,Sam,spouse,yes,no\n"


def _rows(pack=PACK) -> dict:
    src = mp.file_sources({"positions.csv": POSITIONS.encode(), "contacts.csv": CONTACTS.encode()})
    return mp.apply(pack, src, CAT)["rows"]


# ── 4. booleans and navigations ──────────────────────────────────────────────


def test_a_boolean_becomes_y_or_n_only_where_the_destination_types_a_one_character_string():
    (_, rec, _), = _rows()["PerEmergencyContacts"]
    assert rec["primaryFlag"] == "Y"  # Edm.String MaxLength 1 in this catalogue: SF's Y/N (guide p.1266)
    assert rec["isDependent"] == "false"  # Edm.Boolean stays true/false
    wide = catalogue(META.replace('Name="primaryFlag" Type="Edm.String"', 'Name="primaryFlag" Type="Edm.Boolean"'))
    src = mp.file_sources({"contacts.csv": CONTACTS.encode()})
    (_, rec, _), = mp.apply(PACK, src, wide)["rows"]["PerEmergencyContacts"]
    assert rec["primaryFlag"] == "true"


def _steps():
    return [{"entity": e, "method": "upsert", "batches": [[(k, dict(r)) for k, r, _ in rows]]}
            for e, rows in _rows().items()]


def test_a_navigation_code_is_sent_as_a_link_to_the_earliest_slice_the_load_holds():
    steps = _steps()
    got = im.link_navigations(steps, CAT)
    pos = {r["code"]: r for _, r in steps[0]["batches"][0]} if steps[0]["entity"] == "Position" else \
        {r["code"]: r for _, r in steps[1]["batches"][0]}
    assert pos["P1"]["parentPosition"] == {"__metadata": {"uri": "Position(code='P2',effectiveStartDate="
                                                                 "datetime'2020-01-01T00:00:00')"}}
    assert pos["P3"]["parentPosition"] == "P9" and got == {"linked": 1, "unresolved": 1}
    meta = im.parse_metadata(META)
    step = next(s for s in steps if s["entity"] == "Position")
    issues = im.metadata_issues(step, step["batches"][0], meta)
    assert not any("not in the target's $metadata" in i["reason"] for i in issues)
    bad = [i for i in issues if i["field"] == "parentPosition"]
    assert len(bad) == 1 and bad[0]["severity"] == "error" and bad[0]["records"] == ["code=P3|effectiveStartDate=2021-01-01"]


# ── 5. raw payloads drop read-only properties ────────────────────────────────


def test_raw_records_drop_what_the_destination_marks_read_only_and_say_so():
    frames = SimpleNamespace(frames={"SFRAW_Position": pd.DataFrame([
        {"SFRAW_Position.code": "P1", "SFRAW_Position.effectiveStartDate": "2021-01-01", "SFRAW_Position.createdBy": "x",
         "__raw_key__": "k1"}])})
    step = {"entity": "Position", "table": "SFRAW_Position"}
    (_, rec), = im.raw_records(step, frames, None, CAT)
    assert "createdBy" not in rec and rec["code"] == "P1" and step["dropped_read_only"] == {"createdBy": 1}
    assert "createdBy" in im.raw_records({"entity": "Position", "table": "SFRAW_Position"}, frames)[0][1]


# ── 3. every set the move holds gets a step ──────────────────────────────────


def test_a_set_no_stage_names_gets_a_raw_step_and_a_wave_when_the_move_holds_rows_for_it():
    from api.services.migration.move_order import place

    frames = SimpleNamespace(frames={"SFRAW_cust_Skill": pd.DataFrame([{"SFRAW_cust_Skill.externalCode": "S1"}])},
                             unread={})
    steps = im._raw_steps(["employee_central"], set(), frames, [])
    mine = [s for s in steps if s["entity"] == "cust_Skill"]
    assert len(mine) == 1 and mine[0]["raw"] and mine[0]["rows"] == 1
    assert place(["cust_Skill"], None)["cust_Skill"]["reason"]


# ── 6. load_order edges ──────────────────────────────────────────────────────


def test_pack_load_order_edges_name_sets_the_destination_has():
    pack = {**PACK, "load_order": [{"before": "Position", "after": "PerEmergencyContacts"},
                                   {"before": "Position", "after": "NoSuchSet"}, {"before": "Position"}]}
    errs = [e for e in mp.validate(pack, None, CAT)["errors"] if e["where"].startswith("load_order")]
    assert {(e["where"], e["name"]) for e in errs} == {("load_order 2", "NoSuchSet"), ("load_order 3", str(
        {"before": "Position"}))}
    assert not [e for e in mp.validate({**PACK, "load_order": [{"before": "a", "after": "b"}]}, None, None)["errors"]
                if e["where"].startswith("load_order")]  # no catalogue: names not checked


# ── 1. a profiled file feeds the move ────────────────────────────────────────


class _Session:
    def __init__(self, data: bytes, name: str):
        self.data, self.name = data, name

    def execute(self, sql, params=None):
        q = str(sql)
        if "move_plan_sources" in q:
            return SimpleNamespace(first=lambda: (self.name, self.data))
        return SimpleNamespace(scalar=lambda: None, first=lambda: None)


def test_a_profiled_file_becomes_the_moves_frames_and_reaches_a_placed_raw_step(monkeypatch):
    from sap.ddic import get_dictionary
    from workers.tasks import run_instance_move as task

    monkeypatch.setattr("api.services.source_design.dictionary_for", lambda *a, **k: get_dictionary("ecc6"))
    plan = {"id": "p1", "target_system_id": str(uuid.uuid4()), "modules": ["employee_central"],
            "source_profile": json.dumps({"kind": "file", "profiles": [{"kind": "file", "table": "positions",
                                                                         "header_row": 1}]})}
    ctx = task._profiled(_Session(POSITIONS.encode(), "export.csv"), "t", plan, task._source_profile(plan))
    assert list(ctx["frames"].frames) == ["positions"] and ctx["profile_reports"]["positions"]["rows"] == 4
    rep = mp.map_frames(PACK, ctx["frames"], CAT)
    table = rep["frames"]["tables"]["Position"]
    assert len(ctx["frames"].frames[table]) == 4
    built = im.build_move_plan(["employee_central"], ctx["frames"].dictionary, ctx["frames"], cat=CAT)
    steps = {s["entity"]: s for w in built["waves"] for s in w["steps"] if s.get("pass", 1) == 1}
    assert "Position" in steps and steps["Position"]["reason"]
    ctx.update(dictionary=ctx["frames"].dictionary, target_cat=CAT)
    sent = next(s for s in task._steps({"plan": built}, ctx, {}) if s["entity"] == "Position" and s.get("pass", 1) == 1)
    recs = [r for b in sent["batches"] for _, r in b]
    assert len(recs) == 4 and all(not str(k).startswith(("Position.", "SFRAW_")) for r in recs for k in r)


def test_the_prepare_of_a_profiled_plan_needs_a_pack(monkeypatch):
    import pytest

    from workers.tasks import run_instance_move as task

    with pytest.raises(ValueError, match="mapping pack"):
        task._prepare(_Session(b"", ""), None, "t", {"modules": ["employee_central"], "target_system_id": "x",
                                                     "source_profile": '{"kind": "file", "profiles": []}'})


def test_plan_out_of_a_profiled_plan_has_no_source_system_and_shows_its_profile():
    from api.routes import instance_move as route

    out = route._plan_out({"id": "p1", "source_system_id": None, "target_system_id": "t", "modules": ["m"],
                           "mode": "as_is", "plan": None, "preflight": None,
                           "source_profile": '{"kind": "file", "profiles": [], "file_name": "x.csv"}'})
    assert out["source"] is None and out["source_profile"]["file_name"] == "x.csv"
    assert im.check_safety({}, {"id": "t", "base_url": "https://x", "company_id": "c"}, True) is None


# ── 2. a template's file column reads the zip sent with it ───────────────────


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return buf.getvalue()


def test_read_back_stores_zip_files_and_refuses_a_path_the_zip_lacks():
    from api.services.migration import sf_templates as st

    head = ["attachmentId", "userId", "fileName", "fileContent"]
    sheets = [("Attachment", [head, ["id"] * 4, ["1", "u1", "a.pdf", "docs/a.pdf"], ["2", "u2", "b.pdf", "b.pdf"]])]
    maps = {"Attachment": {"set": "Attachment", "columns": head, "header_rows": 2}}
    stored: dict = {}
    got = st.read_back(sheets, maps, CAT, None, [], (_zip({"docs/a.pdf": b"%PDF"}), stored.__setitem__, "pre/"))
    rows = dict((k, p) for k, p in got["records"]["Attachment"]["rows"])
    a = rows["attachmentId=1"]
    assert "fileContent" not in a and a["fileContent@ref"].startswith("pre/Attachment/") and a["fileContent@bytes"] == 4
    assert list(stored) == [a["fileContent@ref"]] and got["files"] == 1
    assert "fileContent" not in rows["attachmentId=2"]
    bad, = [c for c in got["refused"] if c["field"] == "fileContent"]
    assert bad["row"] == 4 and "not in the uploaded zip" in bad["reason"]
    none = st.read_back(sheets, maps, CAT, None, [], (None, stored.__setitem__, "pre/"))
    assert len([c for c in none["refused"] if c["field"] == "fileContent"]) == 2


# ── the profiled-plan route ───────────────────────────────────────────────────


class _DB:
    def __init__(self):
        self.calls: list = []

    async def execute(self, sql, params=None):
        self.calls.append((str(sql), params))
        row = {"id": (params or {}).get("i", "p"), "source_system_id": None, "target_system_id": "t",
               "modules": ["employee_central"], "mode": "as_is", "plan": None, "preflight": None,
               "policy": None, "project": "default", "source_profile": None}

        class R:
            def mappings(_s):
                return _s

            def first(_s):
                return None if "mapping_packs" in str(sql) else row

            def scalar(_s):
                return None
        return R()

    async def commit(self):
        return None


def test_profiled_plan_route_keeps_the_file_and_builds_the_plan_at_once(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import instance_move as route

    queued: list = []
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr("workers.tasks.run_instance_move.plan_move.delay", lambda *a: queued.append(a))

    async def audit(*a, **k):
        return None

    async def policy(*a, **k):
        return {"exclude_countries": []}
    monkeypatch.setattr(route, "write_audit", audit)
    monkeypatch.setattr(route, "_policy", policy)
    db = _DB()
    api = FastAPI()
    api.include_router(route.router)

    async def _db():
        yield db
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    c = TestClient(api)
    spec = {"target_system_id": str(uuid.uuid4()), "modules": ["employee_central"],
            "mapping_pack": {"pack": "generic_hr_csv"}, "profiles": [{"kind": "file", "table": "hr_export"}]}
    url, h = "/api/v1/migration/move/plans/profiled", {"X-User-Role": "admin"}
    r = c.post(url, data={"spec": json.dumps(spec)}, headers=h)
    assert r.status_code == 422 and "either a file" in r.text and not queued
    r = c.post(url, data={"spec": json.dumps(spec)}, files={"file": ("x.csv", POSITIONS.encode())}, headers=h)
    assert r.status_code == 200, r.text
    plan_sql, plan_p = next((q, p) for q, p in db.calls if "INSERT INTO move_plans" in q)
    assert "NULL" in plan_sql and json.loads(plan_p["sp"])["kind"] == "file"
    kept = next(p for q, p in db.calls if "INSERT INTO move_plan_sources" in q)
    assert kept["d"] == POSITIONS.encode() and len(kept["h"]) == 64 and queued
    assert r.json()["source"] is None
