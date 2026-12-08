"""Finished jobs are copied to Postgres (job_history) and read back once Redis has let them go;
stale_job_count feeds the StuckJobs alert."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from api.services import jobs, task_progress
from tests.test_jobs import FakeRedis
from tests.test_jobs import redis  # noqa: F401  (fixture)

TID = "11111111-2222-3333-4444-555555555555"


class StaleRedis(FakeRedis):
    def scan_iter(self, match="*", count=None):
        prefix = match.rstrip("*")
        return [k for k in self.z if k.startswith(prefix)]

    def zrangebyscore(self, k, lo, hi):
        return [m for m, s in self.z.get(k, {}).items() if s <= hi]


@pytest.fixture
def persisted(monkeypatch):
    saved: list[dict] = []
    monkeypatch.setattr(jobs, "_persist", lambda tid, job: saved.append(dict(job)))
    return saved


def test_finish_and_cancel_persist_the_final_job(redis, persisted):  # noqa: F811
    jobs.start_job(TID, "up-1", "upload", "file.csv")
    jobs.finish_job(TID, "up-1", "completed")
    jobs.start_job(TID, "up-2", "upload", "other.csv")
    jobs.mark_cancelled(TID, "up-2", by="u1", by_label="Demo User")
    assert [(j["id"], j["status"]) for j in persisted] == [("up-1", "completed"), ("up-2", "cancelled")]
    jobs.finish_job(TID, "up-2", "completed")      # cancelled stays cancelled, nothing new written
    assert len(persisted) == 2


def test_list_jobs_tops_up_from_history_and_redis_copy_wins(redis, monkeypatch):  # noqa: F811
    jobs.start_job(TID, "live", "upload", "live.csv")
    old = {"id": "old", "status": "completed", "updated_at": 1.0}
    stale_copy = {"id": "live", "status": "completed", "updated_at": 2.0}
    monkeypatch.setattr(jobs, "history", lambda tid, limit=50, job_id=None: [stale_copy, old])
    listed = jobs.list_jobs(TID, include_history=True)
    assert [j["id"] for j in listed] == ["live", "old"]
    assert listed[0]["status"] == "running"
    assert [j["id"] for j in jobs.list_jobs(TID)] == ["live"]                 # history only when asked
    assert [j["id"] for j in jobs.list_jobs(TID, include_history=True, active_only=True)] == ["live"]


def test_history_serves_when_redis_is_gone(monkeypatch):
    monkeypatch.setattr(jobs, "_redis_client", lambda: None)
    rows = [{"id": "a", "status": "completed", "updated_at": 5.0}]
    monkeypatch.setattr(jobs, "history", lambda tid, limit=50, job_id=None: [r for r in rows if job_id in (None, r["id"])])
    assert jobs.list_jobs(TID, include_history=True) == rows
    assert jobs.get_job_or_history(TID, "a") == rows[0]
    assert jobs.get_job_or_history(TID, "missing") is None


def _fake_session(monkeypatch, *, fail: bool = False, rows=()):
    session = MagicMock()
    if fail:
        session.execute.side_effect = RuntimeError("db down")
    else:
        session.execute.return_value.all.return_value = list(rows)

    @contextmanager
    def factory(tid):
        yield session
    monkeypatch.setattr(jobs, "_db_session", factory)
    return session


def test_persist_upserts_then_prunes_and_history_decodes(monkeypatch):
    session = _fake_session(monkeypatch, rows=[({"id": "a"},), ('{"id": "b"}',)])
    jobs._persist(TID, {"id": "a", "kind": "upload", "status": "completed", "finished_at": 10.0})
    sqls = [str(c.args[0]) for c in session.execute.call_args_list]
    assert "ON CONFLICT (tenant_id, job_id)" in sqls[0] and sqls[1].startswith("DELETE FROM job_history")
    assert session.execute.call_args_list[1].args[1]["days"] == jobs.HISTORY_KEEP_DAYS
    assert jobs.history(TID) == [{"id": "a"}, {"id": "b"}]


def test_non_uuid_tenant_and_db_errors_are_swallowed(monkeypatch):
    session = _fake_session(monkeypatch)
    jobs._persist("t1", {"id": "a", "status": "completed"})
    assert jobs.history("t1") == []
    session.execute.assert_not_called()
    _fake_session(monkeypatch, fail=True)
    jobs._persist(TID, {"id": "a", "status": "completed"})                    # logged, not raised
    assert jobs.history(TID) == []


def test_stale_job_count(monkeypatch):
    r = StaleRedis()
    monkeypatch.setattr(task_progress, "_redis_instance", r)
    monkeypatch.setattr(jobs, "_redis_client", lambda: r)
    now = [1000.0]
    monkeypatch.setattr(jobs, "_now", lambda: now[0])
    jobs.start_job(TID, "old-run", "upload", "a.csv")
    jobs.start_job(TID, "old-done", "upload", "b.csv")
    jobs.finish_job(TID, "old-done", "completed")
    jobs.start_job("t2", "old-queued", "upload", "c.csv", status="queued")
    now[0] = 1000.0 + jobs.STALE_SECONDS + 1
    jobs.start_job(TID, "fresh", "upload", "d.csv")
    assert jobs.stale_job_count() == 2
    monkeypatch.setattr(jobs, "_redis_client", lambda: None)
    with pytest.raises(RuntimeError):
        jobs.stale_job_count()
