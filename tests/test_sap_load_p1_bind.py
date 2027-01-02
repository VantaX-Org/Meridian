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
    """_guarded with the server flags on, no sandbox, and the real _work on the fake target of test_staging_load."""
    from api.config import settings
    import api.services.sandbox as sandbox

    monkeypatch.setattr(settings, "staging_load_function", "Z_LOAD")
    monkeypatch.setattr(settings, "live_writeback_enabled", True)
    monkeypatch.setattr(sandbox, "held_back", lambda *a: _false())
    monkeypatch.setattr(route, "_set_rls", _noop)
    monkeypatch.setattr(route, "_audit", _noop)
    monkeypatch.setattr(route, "_store_log", lambda *a: None)
    work, conn, opened, rid = _route_work(monkeypatch, "QAS", rules=_stored())
    state = {}
    monkeypatch.setattr(route, "_load_approval", lambda db, t, r: _ret(state["approval"]))

    async def call(user, testrun=False, filled=None):
        return await route._guarded(_Db(), SimpleNamespace(id=uuid.uuid4()), _req(user), rid, testrun, None, {}, filled)

    return SimpleNamespace(call=call, conn=conn, opened=opened, rid=rid, state=state)


async def _false():
    return False


async def _ret(v):
    return v


A_ROWS = pd.DataFrame({"MATNR": ["F1", "F2"], "MAKTX": ["x", "y"]})
B_ROWS = pd.DataFrame({"MATNR": ["F1", "F2"], "MAKTX": ["x", "z"]})


@pytest.mark.anyio
async def test_approved_workbook_a_loads(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0]))
    out = await guarded.call(OTHER, filled=a)
    assert out["source"] == "filled" and [r["status"] for r in out["results"]] == ["written"]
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
    assert guarded.opened == [] and _zload(guarded.conn) == []


@pytest.mark.anyio
async def test_the_approver_cannot_start_the_load(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], by=OTHER))
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 403 and guarded.opened == []


@pytest.mark.anyio
async def test_the_run_approval_does_not_cover_a_workbook(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], decision=None), decision="approved", decided_by=APPROVER)
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and "does not cover a workbook" in e.value.detail and guarded.opened == []
    guarded.state["approval"] = _approval(guarded.rid, None, decision="approved", decided_by=APPROVER)
    with pytest.raises(HTTPException) as e:  # no workbook was ever dry-run on the run
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and guarded.opened == []


@pytest.mark.anyio
async def test_an_approval_older_than_the_upload_is_refused(guarded):
    a = _filled_for(guarded.rid, A_ROWS)
    guarded.state["approval"] = _approval(guarded.rid, _wb(a[0], decided_at=NOW, uploaded_at=NOW + datetime.timedelta(minutes=5)))
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER, filled=a)
    assert e.value.status_code == 409 and "predates" in e.value.detail and guarded.opened == []


@pytest.mark.anyio
async def test_a_test_run_of_a_workbook_needs_no_approval(guarded):
    guarded.state["approval"] = _approval(guarded.rid)
    out = await guarded.call(OTHER, testrun=True, filled=_filled_for(guarded.rid, A_ROWS))
    assert [kw["IV_TESTRUN"] for _, kw in _zload(guarded.conn)] == ["X"] and out["source"] == "filled"


@pytest.mark.anyio
async def test_the_run_table_load_keeps_the_run_approval(guarded):
    guarded.state["approval"] = _approval(guarded.rid)
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER)
    assert e.value.status_code == 409 and "approval by a second user" in e.value.detail and guarded.opened == []
    guarded.state["approval"] = _approval(guarded.rid, decision="approved", decided_by=OTHER)
    with pytest.raises(HTTPException) as e:
        await guarded.call(OTHER)
    assert e.value.status_code == 403
    # an approved workbook on the run changes nothing for the cleaned tables
    guarded.state["approval"] = _approval(guarded.rid, _wb(b"other"), decision="approved", decided_by=APPROVER)
    out = await guarded.call(OTHER)
    assert out["source"] == "run" and [r["status"] for r in out["results"]] == ["written"]


@pytest.mark.anyio
async def test_the_dry_run_keeps_the_workbook_sha_and_counts(monkeypatch):
    work, conn, _, rid = _route_work(monkeypatch, "QAS", rules=_stored())
    monkeypatch.setattr(route, "_set_rls", _noop)
    monkeypatch.setattr(route, "_audit", _noop)
    a = _filled_for(rid, A_ROWS)
    db = _Db()
    out = await route.staging_filled_dry_run(rid, _req(PREP), UploadFile(io.BytesIO(a[0]), filename="a.xlsx"),
                                             None, db, SimpleNamespace(id=uuid.uuid4()), "x", None, None)
    rec = out["workbook"]
    assert rec["sha256"] == hashlib.sha256(a[0]).hexdigest() and rec["name"] == "a.xlsx" and rec["by"] == PREP
    assert rec["tables"] == {out["checks"][0]["table"]: 2} and rec["ok"] and rec["checks_failed"] == 0
    assert any("SET staging_filled" in q for q, _ in db.sql) and _zload(conn) == []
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
