"""A filled workbook's staging load is bound to the bytes its approver saw, offline with fakes.

The dry run keeps the workbook's sha256 on the run (migration_runs.staging_filled); the load approval of a workbook
names that sha256 (load_approvals.workbook_sha256); a real load of any other bytes, or with an approval older than the
upload, or approved by the user starting the load, is refused before the target is opened. The load of the run's
cleaned tables keeps its run approval as before. Staging names and values are synthetic."""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from api.routes import migration as mig
from api.routes import staging_load as route
from tests.test_sap_load_p1_join import _filled_for, _stored, _zload
from tests.test_staging_load import _route_work

PREP, APPROVER, OTHER = (str(uuid.UUID(int=i)) for i in (11, 12, 13))
NOW = datetime.datetime(2027, 1, 1, 12, tzinfo=datetime.timezone.utc)


class _Db:
    """Just enough AsyncSession for the routes: the statements are kept, scalar() answers ``prev``."""

    def __init__(self, prev=None):
        self.prev, self.sql = prev, []

    async def execute(self, stmt, params=None):
        self.sql.append((str(stmt), params or {}))
        return SimpleNamespace(scalar=lambda: self.prev)

    async def commit(self):
        pass

    async def rollback(self):
        pass


def _req(user):
    return SimpleNamespace(state=SimpleNamespace(local_user_id=user))


async def _noop(*a, **k):
    return None


def _approval(rid, wb=None, decision=None, decided_by=None):
    return mig.LoadApprovalOut(run_id=rid, prepared_by=uuid.UUID(PREP), decision=decision,
                               decided_by=uuid.UUID(decided_by) if decided_by else None,
                               workbook=mig.WorkbookApprovalOut(**wb) if wb else None)


def _wb(data: bytes, *, decision="approved", by=APPROVER, decided_at=NOW, uploaded_at=NOW - datetime.timedelta(hours=1)):
    return {"sha256": hashlib.sha256(data).hexdigest(), "name": "filled.xlsx", "uploaded_by": PREP,
            "uploaded_at": uploaded_at, "tables": {"/MIG/S_MARA": 2}, "ok": True, "decision": decision,
            "decided_by": by if decision else None, "decided_at": decided_at if decision else None}


@pytest.fixture
def guarded(monkeypatch):
    """_guarded with the server flags on, no sandbox, the legacy function module path and the real _work on the fake
    target of test_staging_load. A real load is queued (``queued``: what _enqueue got, no database); ``send`` is the
    worker's half, send_job on that job's payload."""
    from api.config import settings
    import api.services.sandbox as sandbox

    monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr(sandbox, "held_back", lambda *a: _false())
    monkeypatch.setattr(route, "_set_rls", _noop)
    monkeypatch.setattr(route, "_audit", _noop)
    monkeypatch.setattr(route, "_store_log", lambda *a: None)
    monkeypatch.setattr(route, "_ledger", lambda *a, **k: None)
    work, conn, opened, rid = _route_work(monkeypatch, "QAS", rules=_stored())
    state: dict = {}
    queued: list = []
    monkeypatch.setattr(route, "_load_approval", lambda db, t, r: _ret(state["approval"]))

    def enqueue(tenant_id, run_id, sha, options, starter, filled):
        queued.append({"sha": sha, "starter": starter, "options": {
            **options, "source": "filled" if filled else "run", "name": filled[1] if filled else None}})
        return {"status": "queued", "job_id": f"job-{len(queued)}", "records_sha256": sha}
    monkeypatch.setattr(route, "_enqueue", enqueue)

    async def call(user, testrun=False, filled=None, prev=None):
        return await route._guarded(_Db(prev), SimpleNamespace(id=uuid.uuid4()), _req(user), rid, testrun, None, {},
                                    filled, path="function_module")

    def send(payload):
        job = queued[-1]
        return route.send_job("t", rid, payload, job["options"], job["starter"], "job-1")

    return SimpleNamespace(call=call, send=send, conn=conn, opened=opened, rid=rid, state=state, queued=queued,
                           work=work)


async def _false():
    return False


async def _ret(v):
    return v


A_ROWS = pd.DataFrame({"MATNR": ["F1", "F2"], "MAKTX": ["x", "y"]})
B_ROWS = pd.DataFrame({"MATNR": ["F1", "F2"], "MAKTX": ["x", "z"]})


@pytest.mark.anyio
async def test_approved_workbook_a_is_queued_and_the_worker_loads_it(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0]))
    out = await guarded.call(OTHER, filled=a)
    assert out["status"] == "queued" and guarded.queued[0]["sha"] == hashlib.sha256(a[0]).hexdigest()
    assert guarded.queued[0]["options"]["path"] == "function_module" and guarded.opened == []  # nothing sent yet
    got = guarded.send(a[0])
    assert got["source"] == "filled" and [r["status"] for r in got["results"]] == ["written"]
    assert got["status"] == "completed" and got["written"]
    assert [kw["IV_TESTRUN"] for _, kw in _zload(guarded.conn)] == ["X", ""]


@pytest.mark.anyio
async def test_workbook_b_is_refused_when_a_was_approved(guarded):
    a, b = _filled_for(guarded.rid, A_ROWS), _filled_for(guarded.rid, B_ROWS)
    assert a[0] != b[0]
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0]))
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=b)
    sha_b = hashlib.sha256(b[0]).hexdigest()
    assert e.value.status_code == 409 and sha_b[:12] in e.value.detail and "not the one checked and approved" in e.value.detail
    assert guarded.queued == [] and guarded.opened == [] and _zload(guarded.conn) == []


@pytest.mark.anyio
async def test_the_approver_cannot_start_the_load(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], by=OTHER))
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 403 and guarded.queued == [] and guarded.opened == []


@pytest.mark.anyio
async def test_the_run_approval_does_not_cover_a_workbook(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], decision=None), decision="approved", decided_by=APPROVER)
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and "does not cover a workbook" in e.value.detail and guarded.queued == []
    guarded.state["approval"] = _approval(guarded.rid, None, decision="approved", decided_by=APPROVER)
    with pytest.raises(HTTPException) as e:  # no workbook was ever dry-run on the run
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and guarded.queued == []


@pytest.mark.anyio
async def test_an_approval_older_than_the_upload_is_refused(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], decided_at=NOW, uploaded_at=NOW + datetime.timedelta(minutes=5)))
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and "predates" in e.value.detail and guarded.queued == []


@pytest.mark.anyio
async def test_a_test_run_of_a_workbook_needs_no_approval_and_runs_at_once(guarded):
    guarded.state["approval"] = _approval(guarded.rid)
    out = await guarded.call(OTHER, testrun=True, filled=_filled_for(guarded.rid, A_ROWS))
    assert [kw["IV_TESTRUN"] for _, kw in _zload(guarded.conn)] == ["X"] and out["source"] == "filled"
    assert guarded.queued == []


@pytest.mark.anyio
async def test_the_run_table_load_sends_the_approved_rows_of_its_dry_run(guarded):
    """The run's cleaned records: the dry run keeps the rows' document under rows_sha256; the load needs a dry run of
    the run's rows and a second user's approval of exactly them; the worker sends the rows of that document."""
    dry = guarded.work("t", guarded.rid, None, {}, "dry")
    doc, sha = dry.pop("_payload"), dry["rows_sha256"]
    assert hashlib.sha256(doc).hexdigest() == sha
    guarded.opened.clear()  # the dry run read the target's staging tables; nothing below may open it
    prev = {"sha256": sha, "source": "run", "name": "Cleaned records"}
    guarded.state["approval"] = _approval(guarded.rid)
    with pytest.raises(HTTPException) as e:  # no dry run of the run's rows waits for a load
        await guarded.call(OTHER)
    assert e.value.status_code == 409 and "No dry run" in e.value.detail
    with pytest.raises(HTTPException) as e:  # the dry run is not approved
        await guarded.call(OTHER, prev=prev)
    assert e.value.status_code == 409 and guarded.queued == []
    rows_wb = {**_wb(b"", by=APPROVER), "sha256": sha, "name": "Cleaned records"}
    guarded.state["approval"] = _approval(guarded.rid, {**rows_wb, "by": OTHER, "decided_by": OTHER})
    with pytest.raises(HTTPException) as e:  # the approver cannot start it
        await guarded.call(OTHER, prev=prev)
    assert e.value.status_code == 403
    guarded.state["approval"] = _approval(guarded.rid, rows_wb)
    out = await guarded.call(OTHER, prev=prev)
    assert out["status"] == "queued" and guarded.queued[0]["sha"] == sha
    assert guarded.queued[0]["options"]["source"] == "run" and guarded.opened == []
    got = guarded.send(doc)
    assert got["source"] == "run" and [r["status"] for r in got["results"]] == ["written"]
    assert got["rows_sha256"] == sha and got["status"] == "completed"


def test_the_worker_checks_the_approval_again_before_it_sends(guarded, monkeypatch):
    """The gate runs again in the worker: an approval that no longer names this payload (a newer dry run, another
    approval) refuses the job before the target is opened, and nothing is written."""
    from api.services import live_write_gate as gate

    dry = guarded.work("t", guarded.rid, None, {}, "dry")
    doc = dry.pop("_payload")
    guarded.opened.clear()
    guarded.queued.append({"sha": dry["rows_sha256"], "starter": OTHER, "options": {"path": "function_module",
                                                                                     "source": "run"}})
    monkeypatch.setattr(gate, "load_approval", lambda s, t, run, sha=None: gate.Approval(
        "approved", "approver", "0" * 64, {"tgt": "x"}))
    with pytest.raises(gate.LiveWriteRefused) as e:
        guarded.send(doc)
    assert e.value.status == 409 and guarded.opened == [] and _zload(guarded.conn) == []


@pytest.mark.anyio
async def test_the_dry_run_keeps_the_workbook_sha_and_counts(monkeypatch):
    work, conn, _, rid = _route_work(monkeypatch, "QAS", rules=_stored())
    monkeypatch.setattr(route, "_set_rls", _noop)
    monkeypatch.setattr(route, "_audit", _noop)
    a = _filled_for(rid, A_ROWS)
    db = _Db()
    kept: list = []
    monkeypatch.setattr(route, "_keep_payload", lambda *a: kept.append(a))
    out = await route.staging_filled_dry_run(rid, _req(PREP), UploadFile(io.BytesIO(a[0]), filename="a.xlsx"),
                                             None, db, SimpleNamespace(id=uuid.uuid4()), "x", None, None,
                                             "function_module", None)
    rec = out["workbook"]
    assert rec["sha256"] == hashlib.sha256(a[0]).hexdigest() and rec["name"] == "a.xlsx" and rec["by"] == PREP
    assert rec["tables"] == {out["checks"][0]["table"]: 2} and rec["ok"] and rec["checks_failed"] == 0
    assert any("SET staging_filled" in q for q, _ in db.sql) and _zload(conn) == []
    # the bytes are kept as the load's payload under the sha256 the approver approves
    assert [(k[2], k[3]) for k in kept] == [(a[0], rec["sha256"])]
    # the same bytes checked again keep their first upload time; other bytes get a new one
    again = route._workbook_record(a[0], "a.xlsx", PREP, out, {"sha256": rec["sha256"], "at": "2026-12-31T00:00:00+00:00"})
    assert again["at"] == "2026-12-31T00:00:00+00:00"
    assert route._workbook_record(b"other", "b.xlsx", PREP, out, again)["at"] != again["at"]


@pytest.mark.anyio
async def test_decide_binds_the_workbook_and_refuses_its_uploader(monkeypatch):
    rid = uuid.uuid4()
    data = b"workbook"
    wb = {**_wb(data, decision=None), "uploaded_by": PREP}
    monkeypatch.setattr(mig, "_set_rls", _noop)
    monkeypatch.setattr(mig, "_audit", _noop)
    monkeypatch.setattr(mig, "_load_approval", lambda db, t, r: _ret(_approval(rid, wb)))
    bound = {"00000000-0000-0000-0000-00000000000b": "f" * 64}  # the target as it is, bound to the approval

    async def _bound(db, t, ids):
        return bound
    monkeypatch.setattr("api.services.live_write_gate.bound_targets_async", _bound)
    tenant = SimpleNamespace(id=uuid.uuid4())
    sha = wb["sha256"]

    with pytest.raises(HTTPException) as e:  # the uploader cannot approve the file they sent
        await mig.decide_load_approval(rid, mig.LoadApprovalIn(decision="approved", workbook_sha256=sha), _req(PREP), _Db(), tenant, "x")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:  # only the last dry-run workbook can be decided
        await mig.decide_load_approval(rid, mig.LoadApprovalIn(decision="approved", workbook_sha256="0" * 64), _req(APPROVER), _Db(), tenant, "x")
    assert e.value.status_code == 409
    db = _Db()
    await mig.decide_load_approval(rid, mig.LoadApprovalIn(decision="approved", workbook_sha256=sha), _req(APPROVER), db, tenant, "x")
    (q, p), = [x for x in db.sql if "INSERT INTO load_approvals" in x[0]]
    assert "workbook_sha256" in q and p["w"] == sha and p["u"] == APPROVER
    assert "bound_targets" in q and json.loads(p["b"]) == bound
    db = _Db()  # without a hash the decision is the run's, as before
    await mig.decide_load_approval(rid, mig.LoadApprovalIn(decision="approved"), _req(APPROVER), db, tenant, "x")
    assert [p["w"] for q, p in db.sql if "INSERT INTO load_approvals" in q] == [None]


def test_check_workbook_approval_rule():
    wb = _wb(b"a")
    sha = wb["sha256"]
    assert mig.check_workbook_approval(wb, sha, OTHER) is None
    assert mig.check_workbook_approval(None, sha, OTHER)[0] == 409
    assert mig.check_workbook_approval(wb, "f" * 64, OTHER)[0] == 409
    assert mig.check_workbook_approval({**wb, "decision": "rejected"}, sha, OTHER)[0] == 409
    assert mig.check_workbook_approval(wb, sha, APPROVER)[0] == 403
    assert mig.check_workbook_approval(wb, sha, None)[0] == 403
