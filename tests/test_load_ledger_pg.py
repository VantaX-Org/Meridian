"""The load ledger on a real Postgres (migration 264, api/services/migration/load_ledger.py): one active load job per
run and destination, a job claimed once (a retried task sends nothing), the approved payload stored by its sha256
and pinned by the approval, a reconcile that refuses records other than the approved ones, reconciliations kept per
destination, and the old table names still readable as views."""
import json
import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.services.migration import load_ledger as ledger
from sap.cloud_layouts import records_hash

pytestmark = pytest.mark.skipif(not os.getenv("MERIDIAN_TEST_DB_URL"), reason="requires MERIDIAN_TEST_DB_URL")

A = {"Item": [{"ItemID": "I1", "Name": "n"}]}
B = {"Item": [{"ItemID": "I1", "Name": "changed"}]}


@pytest.fixture
def seeded():
    eng = create_engine(os.environ["MERIDIAN_TEST_DB_URL"])
    tid, sid, rid, uid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    with eng.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :id)"), {"id": tid})
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        c.execute(text("INSERT INTO users (id, tenant_id, email, name) VALUES (:u, :t, :e, 'Approver')"),
                  {"u": uid, "t": tid, "e": f"{uid}@example.invalid"})
        c.execute(text("INSERT INTO sap_systems (id, tenant_id, name, system_type) VALUES (:s, :t, 'S4', "
                       "'s4hana_cloud')"), {"s": sid, "t": tid})
        c.execute(text("INSERT INTO migration_runs (id, tenant_id, mode, dest_system_id) VALUES (:r, :t, 'x', :s)"),
                  {"r": rid, "t": tid, "s": sid})
    s = Session(eng)
    s.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": tid})
    s.info["approver"] = uid
    yield s, tid, rid
    s.rollback()
    s.close()
    with eng.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tid})
        for t in ("load_jobs", "load_reconciliations", "load_payloads", "load_records", "load_approvals",
                  "migration_runs", "sap_systems", "users"):
            c.execute(text(f"DELETE FROM {t} WHERE tenant_id = :t"), {"t": tid})
        if not c.execute(text("SELECT 1 FROM audit_log WHERE tenant_id = :t LIMIT 1"), {"t": tid}).first():
            c.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tid})  # audit_log is append-only: kept then
    eng.dispose()


def test_one_active_job_per_run_and_destination_and_a_job_is_claimed_once(seeded):
    s, tid, rid = seeded
    job = ledger.enqueue_job(s, tid, rid, "s4hana_cloud", records_hash(A), {}, None)
    s.commit()
    with pytest.raises(ledger.JobBusy):
        ledger.enqueue_job(s, tid, rid, "s4hana_cloud", records_hash(A), {}, None)
    other = ledger.enqueue_job(s, tid, rid, "btp", records_hash(A), {}, None)  # another destination is not blocked
    assert other["status"] == "queued"
    assert ledger.claim_job(s, tid, job["job_id"])["status"] == "running"
    assert ledger.claim_job(s, tid, job["job_id"]) is None  # a redelivered task finds it running: sends nothing
    ledger.finish_job(s, tid, job["job_id"], "completed", {"status": "completed"})
    s.commit()
    assert ledger.job(s, tid, rid, "s4hana_cloud", job["job_id"])["status"] == "completed"
    assert ledger.claim_job(s, tid, job["job_id"]) is None
    again = ledger.enqueue_job(s, tid, rid, "s4hana_cloud", records_hash(A), {}, None)  # finished: a new one may start
    assert again["job_id"] != job["job_id"]


def test_a_job_left_by_a_lost_worker_is_failed_before_a_new_one(seeded):
    s, tid, rid = seeded
    job = ledger.enqueue_job(s, tid, rid, "ariba", records_hash(A), {}, None)
    s.execute(text("UPDATE load_jobs SET created_at = now() - interval '3 hours' WHERE id = CAST(:j AS uuid)"),
              {"j": job["job_id"]})
    ledger.enqueue_job(s, tid, rid, "ariba", records_hash(A), {}, None)
    old = ledger.job(s, tid, rid, "ariba", job["job_id"])
    assert old["status"] == "failed" and old["error_status"] == 504 and "reconcile" in old["error"]


def test_the_payload_is_content_addressed_and_the_reconcile_reads_only_the_approved_one(seeded):
    s, tid, rid = seeded
    sha_a, sha_b = records_hash(A), records_hash(B)
    with pytest.raises(ValueError):
        ledger.put_payload(s, tid, rid, "s4hana_cloud", A, sha_b, None)
    ledger.put_payload(s, tid, rid, "s4hana_cloud", A, sha_a, None)
    assert ledger.payload(s, tid, sha_a) == A
    # the approval pins A; a later dry run of B does not drop it
    s.execute(text("INSERT INTO load_approvals (tenant_id, run_id, decision, decided_by, workbook_sha256) "
                   "VALUES (:t, :r, 'approved', :u, :w)"), {"t": tid, "r": rid, "w": sha_a, "u": s.info["approver"]})
    s.execute(ledger.APPROVE_PAYLOAD_SQL, {"t": tid, "w": sha_a, "r": rid, "u": None})
    ledger.put_payload(s, tid, rid, "s4hana_cloud", B, sha_b, None)
    assert ledger.payload(s, tid, sha_a) == A
    # the load sent A
    ledger.store(s, tid, rid, "s4hana_cloud", [{"set": "Item", "key": "ItemID=I1", "op": "create",
                                                "status": "created", "http_code": 201, "message": ""}],
                 payload_sha256=sha_a)
    assert ledger.reconcile_payload(s, tid, rid, "s4hana_cloud", None, records_hash, None) == (sha_a, A)
    assert ledger.reconcile_payload(s, tid, rid, "s4hana_cloud", A, records_hash, None) == (sha_a, A)
    with pytest.raises(ledger.PayloadRefused):  # altered records are refused, never compared
        ledger.reconcile_payload(s, tid, rid, "s4hana_cloud", B, records_hash, None)
    # a stored body altered in the database is refused on read
    s.execute(text("UPDATE load_payloads SET body = :b WHERE sha256 = :h"), {"b": json.dumps(B), "h": sha_a})
    with pytest.raises(ValueError):
        ledger.payload(s, tid, sha_a)


def test_a_load_from_before_payloads_is_reconciled_only_with_approved_records(seeded):
    s, tid, rid = seeded
    ledger.store(s, tid, rid, "concur", [{"object": "Users", "key": "emp:E1", "status": "created"}])  # no payload
    with pytest.raises(ledger.PayloadRefused):
        ledger.reconcile_payload(s, tid, rid, "concur", None, records_hash, None)
    with pytest.raises(ledger.PayloadRefused):  # not approved
        ledger.reconcile_payload(s, tid, rid, "concur", A, records_hash, None)
    s.execute(text("INSERT INTO load_approvals (tenant_id, run_id, decision, decided_by, workbook_sha256) "
                   "VALUES (:t, :r, 'approved', :u, :w)"),
              {"t": tid, "r": rid, "w": records_hash(A), "u": s.info["approver"]})
    assert ledger.reconcile_payload(s, tid, rid, "concur", A, records_hash, None) == (records_hash(A), A)
    assert ledger.payload(s, tid, records_hash(A)) == A  # kept from then on


def test_reconciliations_are_kept_per_destination(seeded):
    s, tid, rid = seeded
    ledger.save_reconcile(s, tid, rid, "ariba", "a" * 64, {"summary": {"records": 1}, "by": "u"})
    ledger.save_reconcile(s, tid, rid, "concur", "c" * 64, {"summary": {"records": 2}, "by": "u"})
    ledger.save_reconcile(s, tid, rid, "ariba", "a" * 64, {"summary": {"records": 3}, "by": "u"})
    assert [r["summary"]["records"] for r in ledger.reconciliations(s, tid, rid, "ariba")] == [3, 1]
    assert [r["summary"]["records"] for r in ledger.reconciliations(s, tid, rid, "concur")] == [2]


def test_the_old_tables_read_as_views_of_the_ledger(seeded):
    s, tid, rid = seeded
    ledger.store(s, tid, rid, "s4hana_cloud", [{"set": "Item", "key": "ItemID=I1", "op": "create", "status": "created",
                                                "http_code": 201, "target_key": "I1"}])
    ledger.store(s, tid, rid, "concur", [{"object": "Users", "key": "emp:E1", "status": "pending",
                                          "provision_id": "p-1"}])
    ledger.store(s, tid, rid, "fieldglass", [{"object": "cost_center", "key": f"k{i}", "op": "A", "status": "received",
                                              "http_code": 200, "file_sha256": "f" * 64} for i in range(3)])
    q = lambda sql: s.execute(text(sql), {"r": rid}).fetchall()  # noqa: E731
    assert q("SELECT entity_set, record_key, target_key FROM s4_load_records WHERE run_id = :r") == [
        ("Item", "ItemID=I1", "I1")]
    assert q("SELECT object, provision_id FROM cloud_load_records WHERE run_id = :r") == [("Users", "p-1")]
    assert q("SELECT object, records, status FROM fieldglass_uploads WHERE run_id = :r") == [
        ("cost_center", 3, "received")]
    assert ledger.file_status(s, tid, rid, "fieldglass") == {"cost_center": "received"}
    assert ledger.records(s, tid, rid, "concur")["counts"] == {"pending": 1}
    assert ledger.loaded(s, tid, rid, "concur")[("Users", "emp:E1")]["provision_id"] == "p-1"


def test_the_worker_sends_a_job_once_and_records_a_refusal(seeded, monkeypatch):
    """workers/tasks/run_destination_load.execute on the real ledger: the approved payload is read by its sha256,
    the destination's load runs once however often the task is delivered, and a gate refusal lands on the job."""
    import workers.db as wdb
    from api.services import jobs as registry
    from api.services.live_write_gate import LiveWriteRefused
    from api.services.migration import destinations as dst
    from workers.tasks import run_destination_load as task

    s, tid, rid = seeded
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: s.get_bind())
    for f in ("update_job", "finish_job"):
        monkeypatch.setattr(registry, f, lambda *a, **k: None)
    sent: list = []

    def load(self, sess, tenant_id, run_id, records, options, starter, job_id=None):
        sent.append((records, options, job_id))
        return {"status": "completed", "sets": {"Item": {"records": 1}}}
    monkeypatch.setattr(dst.S4HanaCloud, "load", load)
    sha = records_hash(A)
    ledger.put_payload(s, tid, rid, "s4hana_cloud", A, sha, None)
    job = ledger.enqueue_job(s, tid, rid, "s4hana_cloud", sha, {"changeset_size": 2}, None)
    s.commit()
    assert task.execute(tid, job["job_id"])["status"] == "completed"
    assert task.execute(tid, job["job_id"])["status"] == "skipped"  # redelivered: nothing sent again
    assert sent == [(A, {"changeset_size": 2}, job["job_id"])]
    assert ledger.job(s, tid, rid, "s4hana_cloud", job["job_id"])["result"]["status"] == "completed"

    def refuse(self, *a, **k):
        raise LiveWriteRefused(403, "Live write-back is disabled.", "disabled")
    monkeypatch.setattr(dst.S4HanaCloud, "load", refuse)
    job2 = ledger.enqueue_job(s, tid, rid, "s4hana_cloud", sha, {}, None)
    s.commit()
    assert task.execute(tid, job2["job_id"]) == {"status": "refused", "error": "Live write-back is disabled.",
                                                  "error_status": 403}
    got = ledger.job(s, tid, rid, "s4hana_cloud", job2["job_id"])
    assert (got["status"], got["error_status"]) == ("refused", 403)
    audit = s.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 's4_load' "
                           "AND method = 'TASK'"), {"t": tid}).scalar()
    assert audit == 2


def test_a_second_load_request_is_refused_while_one_is_queued(seeded, monkeypatch):
    """api/routes/loads.enqueue, the request side of POST /runs/{id}/load/{destination}/load: the job is recorded and
    handed to the worker; a second request for the same run and destination is refused with 409 and sends nothing;
    records that are not the approved ones are refused before any job exists."""
    import workers.db as wdb
    from api.routes import loads
    from api.services import jobs as registry
    from api.services.migration import destinations as dst
    from workers.celery_app import celery_app

    s, tid, rid = seeded
    s.execute(text("UPDATE migration_runs SET status = 'analysed' WHERE id = :r"), {"r": rid})
    s.commit()
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: s.get_bind())
    monkeypatch.setattr(registry, "start_job", lambda *a, **k: None)
    tasks: list = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args: tasks.append((name, args)))
    d = dst.get("s4hana_cloud")
    with pytest.raises(dst.LoadRefused) as e:
        loads.enqueue(tid, rid, d, B, records_hash(A), {}, None)
    assert e.value.status == 409 and not tasks
    out = loads.enqueue(tid, rid, d, A, records_hash(A), {"changeset_size": 1}, None)
    assert out["status"] == "queued" and tasks == [(task_name(), [tid, out["job_id"]])]
    assert ledger.payload(s, tid, records_hash(A)) == A  # kept for the worker under the approved sha256
    with pytest.raises(dst.LoadRefused) as e:
        loads.enqueue(tid, rid, d, None, records_hash(A), {}, None)
    assert e.value.status == 409 and "queued or running" in e.value.detail and len(tasks) == 1
    with pytest.raises(dst.LoadRefused) as e:  # a BTP destination is not this run's target
        loads.enqueue(tid, rid, dst.get("btp"), A, records_hash(A), {}, None)
    assert e.value.status == 422


def task_name() -> str:
    from workers.tasks.run_destination_load import TASK
    return TASK


def test_the_staging_load_is_queued_on_its_dry_run_payload_and_the_worker_sends_it(seeded, monkeypatch):
    """The Migration Cockpit staging load on the shared worker path: the dry run's payload (here a workbook's bytes,
    kept as base64 and verified on read) is the only thing a job can name; a job for another payload than the run's
    last dry run, or for one Meridian does not hold, is refused before anything is queued; the worker reads the bytes
    back by their sha256 and hands them to the staging destination once, and the audit row keeps each table."""
    import hashlib

    import pandas as pd

    import workers.db as wdb
    from api.routes import staging_load as stl
    from api.services import jobs as registry
    from api.services.migration import destinations as dst
    from api.services.migration import staging_load as sl
    from workers.celery_app import celery_app
    from workers.tasks import run_destination_load as task

    s, tid, rid = seeded
    wb = b"PK\x03\x04 a workbook, not text \xff\x00"
    sha = hashlib.sha256(wb).hexdigest()
    s.execute(text("UPDATE migration_runs SET status = 'analysed', staging_filled = CAST(:j AS jsonb) WHERE id = :r"),
              {"r": rid, "j": json.dumps({"sha256": sha, "source": "filled", "name": "filled.xlsx",
                                          "tables": {"/MIG/S_MARA": 2}})})
    s.commit()
    monkeypatch.setattr(wdb, "get_sync_engine", lambda: s.get_bind())
    for f in ("start_job", "update_job", "finish_job"):
        monkeypatch.setattr(registry, f, lambda *a, **k: None)
    tasks: list = []
    monkeypatch.setattr(celery_app, "send_task", lambda name, args: tasks.append((name, args)))

    with pytest.raises(dst.LoadRefused) as e:  # the dry run kept nothing under this sha256 yet, and no file came
        stl._enqueue(tid, rid, sha, {"path": "hana_sql"}, None, None)
    assert e.value.status == 409 and "not stored" in e.value.detail and not tasks
    with pytest.raises(dst.LoadRefused) as e:  # not the run's last dry run
        stl._enqueue(tid, rid, "0" * 64, {"path": "hana_sql"}, None, (wb, "filled.xlsx"))
    assert e.value.status == 409 and "last dry run" in e.value.detail and not tasks
    out = stl._enqueue(tid, rid, sha, {"path": "hana_sql", "migration_object": "Z_MATERIAL"}, None,
                       (wb, "filled.xlsx"))
    assert out["status"] == "queued" and tasks == [(task_name(), [tid, out["job_id"]])]
    assert ledger.raw(s, tid, sha) == wb
    assert s.execute(text("SELECT body FROM load_payloads WHERE sha256 = :h"), {"h": sha}).scalar().startswith(ledger.RAW)
    job = ledger.job(s, tid, rid, "staging", out["job_id"])
    assert job["options"] == {"path": "hana_sql", "migration_object": "Z_MATERIAL", "source": "filled",
                              "name": "filled.xlsx"}

    sent: list = []

    def send_job(tenant_id, run_id, payload, options, starter, job_id):
        sent.append((payload, options["source"], job_id))
        return {"status": "completed", "path": "hana_sql",
                "results": [{"table": "/MIG/S_MARA", "status": "written", "rows": 2}]}
    monkeypatch.setattr(stl, "send_job", send_job)
    assert task.execute(tid, out["job_id"])["status"] == "completed"
    assert task.execute(tid, out["job_id"])["status"] == "skipped"  # redelivered: nothing sent again
    assert sent == [(wb, "filled", out["job_id"])]
    after = s.execute(text("SELECT after_json FROM audit_log WHERE tenant_id = :t AND action = 'staging_load' "
                           "AND method = 'TASK'"), {"t": tid}).scalar()
    assert after["results"] == [{"table": "/MIG/S_MARA", "status": "written", "rows": 2, "reason": None}]
    assert after["path"] == "hana_sql" and after["records_sha256"] == sha

    # the run's rows: their document is text, kept as it is, and reads back to rows that hash the same
    fields = [sl.StagingField("MATNR", True, "CHAR", 40), sl.StagingField("ERSDA", False, "DATS", 8)]
    doc = sl.rows_doc([("/MIG/S_MARA", pd.DataFrame({"MATNR": ["M1"], "ERSDA": ["2026-12-31"]}), fields)])
    ledger.put_raw(s, tid, rid, "staging", doc, hashlib.sha256(doc).hexdigest(), None, 1)
    assert ledger.raw(s, tid, hashlib.sha256(doc).hexdigest()) == doc
    frames = sl.rows_frames(doc)
    assert frames["/MIG/S_MARA"].to_dict(orient="records") == [{"MATNR": "M1", "ERSDA": "20261231"}]
    assert sl.rows_sha256([("/MIG/S_MARA", frames["/MIG/S_MARA"], fields)]) == hashlib.sha256(doc).hexdigest()
