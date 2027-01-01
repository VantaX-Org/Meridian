"""SF import CSVs, the Admin Center load route (slice L13, export.sf_import_files).

The destination is the synthetic catalogue of the L6 template tests (SAP's documented names plus one MDF custom
object); every key and value here is synthetic."""
import csv
import io
import zipfile

from api.services.migration import export
from api.services.migration import sf_templates as st
from tests.test_sf_templates import CAT


def _files(data: bytes) -> dict[str, list[list[str]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: list(csv.reader(io.StringIO(z.read(n).decode("utf-8")))) for n in z.namelist()}


JOB = [("USERID=u1|START_DATE=2024-01-01", {"userId": "u1", "startDate": "/Date(1704067200000)/", "seqNumber": "1",
                           "company": "C2", "isFulltimeEmployee": "True", "notAColumn": "x"}),
       ("USERID=u1|START_DATE=2025-02-01", {"userId": "u1", "startDate": "2025-02-01", "seqNumber": "1", "company": "C2"})]
STEPS = [{"entity": "FOCompany", "pass": 1, "purge_type": "incremental",
          "records": [("C2", {"externalCode": "C2", "startDate": "1900-01-01"})]},
         {"entity": "EmpJob", "pass": 1, "purge_type": "full", "records": JOB},
         {"entity": "EmpJob", "pass": 2, "purge_type": "incremental",
          "records": [("USERID=u1|START_DATE=2024-01-01", {"userId": "u1", "startDate": "2024-01-01", "seqNumber": "1",
                                          "managerId": "u2"})]},
         {"entity": "cust_Skill", "pass": 1, "purge_type": "incremental", "route": "SF import",
          "records": [("S1", {"externalCode": "S1", "cust_level": "A", "cust_file": "a.pdf"})]},
         {"entity": "NotInTheDestination", "records": [("k", {"a": "b"})]}]


def test_one_file_per_step_in_load_order_with_catalogue_ids_then_labels():
    data, summary = export.sf_import_files(CAT, STEPS)
    files = _files(data)
    assert [f["file"] for f in summary["files"]] == ["01_FOCompany.csv", "02_EmpJob.csv", "03_EmpJob_pass2.csv",
                                                      "04_cust_Skill.csv"]
    assert set(files) == {*(f["file"] for f in summary["files"]), export.IMPORT_COVER}
    job = files["02_EmpJob.csv"]
    props = CAT["types"][CAT["sets"]["EmpJob"]["type"]]["properties"]
    assert job[0] == st.columns(CAT, "EmpJob")  # row 1: the catalogue ids, nothing invented
    assert job[1] == [props[h]["label"] or "" for h in job[0]]  # row 2: their labels
    assert len(job) == 2 + len(JOB)
    row = dict(zip(job[0], job[2]))
    assert row["startDate"] == "2024-01-01" and row["userId"] == "u1" and row["isFulltimeEmployee"] == "true"
    assert summary["files"][1]["not_in_headers"] == ["notAColumn"]  # named, never written under a made-up header


def test_purge_type_per_file_on_the_cover_with_validate_first():
    data, summary = export.sf_import_files(CAT, STEPS)
    by = {f["file"]: f for f in summary["files"]}
    assert by["02_EmpJob.csv"]["purge_type"] == "Full Purge"
    assert by["03_EmpJob_pass2.csv"]["purge_type"] == "Incremental Load"
    assert by["02_EmpJob.csv"]["import"] == export.EMPLOYEE_IMPORT
    assert by["01_FOCompany.csv"]["import"] == export.DATA_IMPORT
    cover = _files(data)[export.IMPORT_COVER]
    assert cover[1] == ["Validate first", export.VALIDATE_FIRST] and "Validate Import File Data" in cover[1][1]
    rows = {r[0]: r for r in cover if r and r[0].endswith(".csv")}
    assert rows["02_EmpJob.csv"][3] == "Full Purge" and rows["01_FOCompany.csv"][3] == "Incremental Load"
    assert rows["02_EmpJob.csv"][4] == st.GENERATED


def test_binary_columns_are_left_out_and_said_so():
    data, summary = export.sf_import_files(CAT, STEPS)
    skill = _files(data)["04_cust_Skill.csv"]
    assert "cust_file" not in skill[0] and skill[0] == ["externalCode", "cust_level"]
    f = summary["files"][3]
    assert f["binary_left_out"] == ["cust_file"] and "cust_file" not in f["not_in_headers"]


def test_the_tenants_template_headers_win_and_hyphen_ids_fill_from_their_property():
    uploaded = [("JobHistory", [("user-id", "start-date", "seq-number", "company", "operation", "custom-thing"),
                                ("User ID", "Start Date", "Seq", "Company", "Operation", "Custom")])]
    rebase = st.rebase_headers(CAT, ["EmpJob", "FOCompany"], uploaded)
    assert "EmpJob" in rebase  # matched by the camel-case spelling of its ids
    data, summary = export.sf_import_files(CAT, STEPS[1:2], rebase=rebase, rebase_file="job.csv")
    job = _files(data)["01_EmpJob.csv"]
    assert job[0] == list(uploaded[0][1][0]) and job[1] == list(uploaded[0][1][1])
    assert job[2] == ["u1", "2024-01-01", "1", "C2", "", ""]  # operation blank; an unknown id stays blank
    f = summary["files"][0]
    assert f["basis"] == "the tenant's template job.csv"
    assert f["headers_unfilled"] == ["operation", "custom-thing"]


def test_date_format_is_a_knob_and_a_person_stays_in_one_file():
    data, summary = export.sf_import_files(CAT, STEPS[1:2], date_format="%m/%d/%Y")
    job = _files(data)["01_EmpJob.csv"]
    assert dict(zip(job[0], job[2]))["startDate"] == "01/01/2024"
    assert summary["files"][0]["people"] == 1 and summary["rows"] == 2


# ── the plan's steps and the routes ──────────────────────────────────────────


def test_steps_routed_to_an_sf_import_get_their_rows_and_other_routes_none(monkeypatch):
    from api.services.migration.move_order import MDF_IMPORT
    from workers.tasks import run_instance_move as task

    seen = []

    def fake_steps(plan, ctx, config):
        seen.extend(s["method"] for w in plan["plan"]["waves"] for s in w["steps"])
        return [{**s, "batches": [[("k", {"a": "1"})]] if s["method"] == "upsert" else []}
                for w in plan["plan"]["waves"] for s in w["steps"]]
    monkeypatch.setattr(task, "_steps", fake_steps)
    plan = {"plan": {"waves": [{"wave": 0, "steps": [
        {"entity": "A", "method": "upsert"},
        {"entity": "cust_B", "method": "archive_only", "route": MDF_IMPORT},
        {"entity": "C", "method": "archive_only", "route": "module API: x"}]}]}}
    out = task.import_steps(plan, {}, {})
    assert [s["entity"] for s in out] == ["A", "cust_B"] and out[1]["records"] == [("k", {"a": "1"})]
    assert seen == ["upsert", "upsert", "archive_only"]
    assert plan["plan"]["waves"][0]["steps"][1]["method"] == "archive_only"  # the stored plan is not changed


class _DB:
    def __init__(self, import_files=None):
        self.calls: list = []
        self.row = {"import_files": import_files}

    async def execute(self, sql, params=None):
        self.calls.append((str(sql), params))
        row = self.row

        class R:
            def mappings(_s):
                return _s

            def first(_s):
                return row
        return R()

    async def commit(self):
        return None


def _client(monkeypatch, db):
    import uuid

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.deps import Tenant, get_db, get_tenant
    from api.routes import instance_move as route

    queued = []
    monkeypatch.setenv("MERIDIAN_DEV_ROLE_HEADER", "1")
    monkeypatch.setattr("api.middleware.licence.licensed_module", lambda *a, **k: (lambda: None))
    monkeypatch.setattr("workers.tasks.run_instance_move.import_files_move.delay", lambda *a: queued.append(a))
    monkeypatch.setattr("api.services.storage.download_file", lambda b, o: b"PK-zip:" + o.encode())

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


URL = "/api/v1/migration/move/plans/00000000-0000-0000-0000-000000000001/import-files"
ADMIN = {"X-User-Role": "admin"}


def test_route_queues_the_files_with_the_chosen_date_format(monkeypatch):
    db = _DB()
    c, queued = _client(monkeypatch, db)
    r = c.post(URL, json={"date_format": "mm/dd/yyyy", "rebase_template_ids": ["t1"]}, headers=ADMIN)
    assert r.status_code == 200 and r.json() == {"status": "queued"}
    assert queued[0][2:] == (["t1"], "%m/%d/%Y")
    assert any("UPDATE move_plans SET import_files" in s for s, _ in db.calls)
    assert c.post(URL, json={"date_format": "dd.mm.yy"}, headers=ADMIN).status_code == 422


def test_route_downloads_only_finished_files(monkeypatch):
    c, _ = _client(monkeypatch, _DB({"status": "queued"}))
    assert c.get(URL, headers=ADMIN).status_code == 409
    c, _ = _client(monkeypatch, _DB({"status": "completed", "object": "move-import/x.zip", "count": 3,
                                     "sha256": "ab"}))
    r = c.get(URL, headers=ADMIN)
    assert r.status_code == 200 and r.content == b"PK-zip:move-import/x.zip" and r.headers["x-meridian-files"] == "3"


def test_plan_out_shows_the_import_files_status_without_the_object_name():
    from api.routes.instance_move import _plan_out

    out = _plan_out({"id": 1, "source_system_id": 2, "target_system_id": 3, "modules": [], "mode": "cleansed",
                     "plan": {}, "import_files": {"status": "completed", "object": "secret/path", "count": 2}})
    assert out["import_files"] == {"status": "completed", "count": 2}
