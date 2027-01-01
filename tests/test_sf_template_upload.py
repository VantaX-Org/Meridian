"""Data-collection templates back into a move (slice L7): read and checked per cell (sf_templates.read_back), merged
at the target level under the pack's merge policy (mapping_packs.merge_uploads), and the upload route.

The destination is the synthetic $metadata of the target-rules tests (SAP's documented names) plus one MDF custom
object and a legacy picklist property; every value, key and code is synthetic."""
import io
import json
import uuid

import pandas as pd
from openpyxl import load_workbook

from api.services.migration import mapping_packs as mp
from api.services.migration import sf_templates as st
from api.services.sf_roundtrip import read_upload
from sap.sf_target_rules import generate
from sap.successfactors import catalogue
from tests.test_sf_target_rules import VALUES, meta
from tests.test_sf_templates import _CUST

_UPS = 'sap:creatable="false" sap:updatable="false" sap:upsertable="true"'
# a legacy picklist property: its navigation goes to PicklistOption, so it holds the option id
_LEGACY = (f'<Property Name="employeeClass" Type="Edm.String" {_UPS} MaxLength="32" sap:picklist="employee-status"/>'
           '<NavigationProperty Name="employeeClassNav" Relationship="SFOData.job_class" FromRole="j" ToRole="o"/>')
_ASSOC = ('<Association Name="job_class"><End Role="j" Type="SFOData.EmpJob" Multiplicity="*"/>'
          '<End Role="o" Type="SFOData.PicklistOption" Multiplicity="1"/></Association>'
          '<EntityType Name="PicklistOption"><Key><PropertyRef Name="id"/></Key>'
          '<Property Name="id" Type="Edm.Int64" Nullable="false"/></EntityType>')
CAT = catalogue(meta(extra=_LEGACY).replace('<EntityContainer Name="EntityContainer">', _ASSOC + _CUST, 1))
RULES = generate(CAT, {}, curated={})["rules"]
TODAY = "2026-01-01"
JOB = ["seqNumber", "startDate", "userId", "company", "eventReason", "emplStatus", "standardHours"]


def _filled(rows: dict[str, list[dict]], sheets=("EmpJob", "cust_Skill"), pack=None) -> bytes:
    """A generated template with ``rows`` typed in from row 3, as a person fills it."""
    marker = st.marker_of(pack or mp.sf_to_sf_pack(), module="employee_central", destination_system_id="sys1",
                          metadata_hash="h1")
    data, summary = st.build(CAT, VALUES, list(sheets), today=TODAY, marker=marker)
    wb = load_workbook(io.BytesIO(data))
    for s, recs in rows.items():
        ws = wb[summary["sets"][s]["sheet"]]
        head = [c.value for c in ws[1]]
        for i, rec in enumerate(recs, start=3):
            for h, v in rec.items():
                ws.cell(row=i, column=head.index(h) + 1, value=v)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _read(data: bytes) -> dict:
    parsed = read_upload(data, "t.xlsx")
    return st.read_back(parsed["sheets"], parsed["marker"]["map"], CAT, VALUES, RULES)


def _job(**kw) -> dict:
    return {"seqNumber": "1", "startDate": "2021-07-01", "userId": "u9", "company": "C2", "eventReason": "NEWHIRE",
            "emplStatus": "A", "standardHours": "40", **kw}


def test_rows_come_back_as_destination_records_keyed_by_the_catalogue():
    got = _read(_filled({"EmpJob": [_job()], "cust_Skill": [{"externalCode": "S1", "cust_level": "A"}]}))
    assert not got["refused"], got["refused"]
    job = got["records"]["EmpJob"]
    assert job["keys"] == ["seqNumber", "startDate", "userId"] and job["dates"] == ["startDate"]
    key, payload = job["rows"][0]
    assert key == "seqNumber=1|startDate=2021-07-01|userId=u9" and payload["company"] == "C2"
    assert got["records"]["cust_Skill"]["rows"] == [["externalCode=S1", {"externalCode": "S1", "cust_level": "A"}]]
    assert st.STATUS not in payload


def test_a_bad_picklist_value_is_refused_with_its_cell_and_never_merged():
    got = _read(_filled({"EmpJob": [_job(emplStatus="T"), _job(userId="u8")]}, sheets=("EmpJob",)))
    bad = [c for c in got["refused"] if c["field"] == "emplStatus"]
    assert bad and bad[0]["row"] == 3 and bad[0]["sheet"] == "EmpJob" and "PICK" in bad[0]["reason"]
    rows = dict((k, p) for k, p in got["records"]["EmpJob"]["rows"])
    assert "emplStatus" not in rows["seqNumber=1|startDate=2021-07-01|userId=u9"]  # the rest of the row is kept
    assert rows["seqNumber=1|startDate=2021-07-01|userId=u8"]["emplStatus"] == "A"


def test_a_formula_or_excel_error_is_refused():
    got = _read(_filled({"EmpJob": [_job(company="@SUM(1,2)", position="#REF!")]}, sheets=("EmpJob",)))
    fields = {c["field"]: c["reason"] for c in got["refused"]}
    assert "formula" in fields["company"] and "#REF!" in fields["position"]
    payload = got["records"]["EmpJob"]["rows"][0][1]
    assert "company" not in payload and "position" not in payload


def test_a_blank_key_or_a_key_failing_a_rule_refuses_the_row():
    got = _read(_filled({"EmpJob": [_job(userId=None), _job(userId="x" * 120)]}, sheets=("EmpJob",)))
    assert {(c["row"], c["field"]) for c in got["refused"]} >= {(3, "userId"), (4, "userId")}
    assert "EmpJob" not in got["records"]


def test_a_blank_required_cell_is_to_fill_not_refused():
    got = _read(_filled({"EmpJob": [_job(standardHours=None)]}, sheets=("EmpJob",)))
    assert not got["refused"]
    assert any(w["field"] == "standardHours" and w["reason"].startswith("to fill") for w in got["warnings"])


def test_a_legacy_picklist_code_is_sent_as_its_option_id():
    assert st.legacy_picklist(CAT, "EmpJob", "employeeClass") and not st.legacy_picklist(CAT, "EmpJob", "emplStatus")
    got = _read(_filled({"EmpJob": [_job(employeeClass="A")]}, sheets=("EmpJob",)))
    assert got["records"]["EmpJob"]["rows"][0][1]["employeeClass"] == "11" and got["converted"] == 1
    assert not got["refused"]  # the picklist rule accepts the option id (sf_target.active_values)


def test_the_same_key_twice_with_different_values_is_refused():
    got = _read(_filled({"EmpJob": [_job(), _job(company="C1")]}, sheets=("EmpJob",)))
    assert any("rows 3 and 4" in c["reason"] for c in got["refused"])


def test_a_renamed_sheet_is_found_by_its_header_row():
    data = _filled({"EmpJob": [_job()]}, sheets=("EmpJob",))
    wb = load_workbook(io.BytesIO(data))
    wb["EmpJob"].title = "Job info"
    out = io.BytesIO()
    wb.save(out)
    assert _read(out.getvalue())["records"]["EmpJob"]["rows"]


# ── merge at the target level ────────────────────────────────────────────────


def _upload(rows, uid="up1") -> dict:
    return {"id": uid, "sha256": "f" * 64, "file_name": "t.xlsx", "uploaded_by": "user1", "uploaded_at": "2027-01-01",
            "records": {"EmpJob": {"keys": ["seqNumber", "startDate", "userId"], "dates": ["startDate"],
                                   "rows": rows}}}


def _source() -> dict:
    return {"EmpJob": [("k1", {"seqNumber": "1", "startDate": "2021-07-01", "userId": "u1", "company": "C2",
                               "managerId": "NO_MANAGER", "position": ""},
                        {"seqNumber": "source:x", "startDate": "source:x", "userId": "source:x", "company": "source:x",
                         "managerId": "default"})]}


def test_a_new_key_is_inserted_as_a_new_record_tagged_with_the_upload():
    rows = _source()
    rep = mp.merge_uploads(rows, [_upload([["new", {"seqNumber": "1", "startDate": "2022-01-01", "userId": "u2",
                                                     "company": "C2"}]])], {"merge_policy": {}})
    assert rep["inserted"] == 1 and len(rows["EmpJob"]) == 2
    assert rows["EmpJob"][1][2]["company"] == "template:up1" and rep["uploads"][0]["sha256"] == "f" * 64


def test_fill_blanks_fills_and_replaces_a_default_but_lists_a_conflict_with_the_source():
    rows = _source()
    tpl = [["k", {"seqNumber": "1", "startDate": "2021-07-01T00:00:00", "userId": "u1", "company": "C9",
                  "managerId": "m1", "position": "P1"}]]
    rep = mp.merge_uploads(rows, [_upload(tpl)], {"merge_policy": {"template": "fill_blanks"}})
    _, rec, prov = rows["EmpJob"][0]
    assert rep["inserted"] == 0 and rep["entities"]["EmpJob"]["matched"] == 1  # the date key matched as a day
    assert rec["company"] == "C2" and rec["managerId"] == "m1" and rec["position"] == "P1"
    assert prov["position"] == "template:up1" and rep["filled"] == 1 and rep["replaced"] == 1
    assert rep["conflicts"] == [{"entity": "EmpJob", "key": "k", "property": "company", "policy": "fill_blanks",
                                 "kept": "source", "upload": "up1"}]


def test_template_wins_per_field_and_source_wins_keeps_the_default():
    rows = _source()
    tpl = [["k", {"seqNumber": "1", "startDate": "2021-07-01", "userId": "u1", "company": "C9", "managerId": "m1"}]]
    pack = {"merge_policy": {"template": "source_wins", "fields": {"EmpJob.company": "template_wins"}}}
    rep = mp.merge_uploads(rows, [_upload(tpl)], pack)
    rec = rows["EmpJob"][0][1]
    assert rec["company"] == "C9" and rec["managerId"] == "NO_MANAGER"
    assert {(c["property"], c["kept"]) for c in rep["conflicts"]} == {("company", "template"), ("managerId", "default")}


def test_a_later_upload_replaces_an_earlier_uploads_cell_without_a_conflict():
    rows: dict = {}
    key = {"seqNumber": "1", "startDate": "2022-01-01", "userId": "u2"}
    rep = mp.merge_uploads(rows, [_upload([["a", {**key, "company": "C1"}]], "up1"),
                                  _upload([["a", {**key, "company": "C2"}]], "up2")], {"merge_policy": {}})
    assert rows["EmpJob"][0][1]["company"] == "C2" and rows["EmpJob"][0][2]["company"] == "template:up2"
    assert rep["conflicts_total"] == 0 and rep["inserted"] == 1


def test_pack_validation_checks_merge_policies():
    pack = {**mp.sf_to_sf_pack(), "merge_policy": {"template": "newest", "fields": {"EmpJob.nope": "template_wins"}}}
    errs = {e["where"]: e for e in mp.validate(pack, None, CAT)["errors"]}
    assert "merge_policy.template" in errs and errs["merge_policy.fields"]["name"] == "EmpJob.nope"


def test_map_frames_merges_uploads_before_the_rows_reach_the_frames(monkeypatch):
    seen = {}
    monkeypatch.setattr(mp, "apply", lambda pack, src, cat: {"rows": _source(), "report": {}})
    monkeypatch.setattr(mp, "sources_from_frames", lambda pack, frames: {})
    monkeypatch.setattr(mp, "into_frames", lambda frames, rows: seen.update(rows) or {})
    rep = mp.map_frames({"merge_policy": {}}, None, CAT, [_upload([["n", {"seqNumber": "1", "startDate": "2023-01-01",
                                                                           "userId": "u3"}]])])
    assert rep["templates"]["inserted"] == 1 and len(seen["EmpJob"]) == 2


# ── the move binds to the uploads its plan saw ───────────────────────────────


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self.rows


class _Session:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *_a, **_k):
        return _Rows(self.rows)


def test_a_run_merges_only_the_uploads_its_built_plan_named():
    from workers.tasks.run_instance_move import template_uploads

    rows = [{"id": uuid.UUID(int=1), "records": "{}"}, {"id": uuid.UUID(int=2), "records": "{}"}]
    plan = {"id": "p", "plan": {"mapping": {"templates": {"uploads": [{"id": str(uuid.UUID(int=1))}]}}}}
    assert [r["id"] for r in template_uploads(_Session(rows), "t", plan, bound=True)] == [uuid.UUID(int=1)]
    assert len(template_uploads(_Session(rows), "t", plan, bound=False)) == 2


# ── the route ─────────────────────────────────────────────────────────────────


class _DB:
    def __init__(self, pack='{"pack": "sf_to_sf", "version": null}'):
        self.calls: list = []
        self.pack = pack

    async def execute(self, sql, params=None):
        self.calls.append((str(sql), params))

        class R:
            def mappings(_s):
                return _s

            def first(_s):
                return {"id": "p1", "target_system_id": "sys1", "mapping_pack": self.pack}
        return R()

    async def commit(self):
        return None


def _client(monkeypatch, db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import instance_move as route

    queued = []
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr("api.middleware.licence.licensed_module", lambda *a, **k: (lambda: None))
    monkeypatch.setattr(route, "_destination_rules", lambda t, s: (CAT, VALUES, "h1", RULES))
    monkeypatch.setattr("workers.tasks.run_instance_move.plan_move.delay", lambda *a: queued.append(a))

    async def audit(*a, **k):
        return None
    monkeypatch.setattr(route, "write_audit", audit)
    api = FastAPI()
    api.include_router(route.router)

    async def _db():
        yield db
    api.dependency_overrides[get_db] = _db
    api.dependency_overrides[get_tenant] = lambda: Tenant(uuid.uuid4(), "D", [])
    return TestClient(api), queued


def _post(c, data: bytes, **form):
    return c.post("/api/v1/migration/move/plans/00000000-0000-0000-0000-000000000001/templates",
                  files={"file": ("t.xlsx", data)}, data={k: str(v).lower() for k, v in form.items()},
                  headers={"X-User-Role": "admin"})


def test_route_refuses_a_file_with_bad_cells_and_keeps_the_rest_when_asked(monkeypatch):
    db = _DB()
    c, queued = _client(monkeypatch, db)
    data = _filled({"EmpJob": [_job(emplStatus="T"), _job(userId="u8")]}, sheets=("EmpJob",))
    r = _post(c, data)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_values"
    assert r.json()["detail"]["rows"][0]["field"] == "emplStatus" and not queued
    chk = _post(c, data, check_only=True).json()
    assert chk["verdict"] == "fail" and chk["refused_total"] >= 1 and chk["rows"] == 2
    r = _post(c, data, skip_flagged=True)
    assert r.status_code == 200, r.text
    insert = next(p for s, p in db.calls if "INSERT INTO sf_template_uploads" in s)
    stored = json.loads(insert["r"])
    assert len(stored["EmpJob"]["rows"]) == 2 and len(insert["h"]) == 64 and queued  # plan built again
    assert "emplStatus" not in json.loads(insert["rep"])  # counts and positions, no values


def test_route_needs_a_pack_and_a_collection_template(monkeypatch):
    c, _ = _client(monkeypatch, _DB(pack=None))
    assert "mapping pack" in _post(c, _filled({})).text
    c, _ = _client(monkeypatch, _DB())
    buf = io.BytesIO()
    pd.DataFrame({"a": ["1"]}).to_excel(buf, index=False)
    r = _post(c, buf.getvalue())
    assert r.status_code == 422 and "data-collection template" in r.text
